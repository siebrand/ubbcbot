import logging
from typing import Any

from handlers.admin.base_box_workflow_handler import BaseBoxWorkflowHandler, OfferCompletion
from models.entities import Box, BoxStatus, DeliveryAction, OfferStatus, Order, OrderStatus
from services.box_refill import ORDERED_BOX_STATUSES
from services.box_status_manager import BoxStatusManager
from services.wholesaler_delivery import WholesalerDeliveryService
from utils.edit_context import EditContextManager

logger = logging.getLogger()

# A delivered order that /revert_delivery sets back to ordered; from awaiting payment on it is not reverted
REVERTIBLE_ORDER_STATUSES = {OrderStatus.READY_FOR_LABELING.value, OrderStatus.LABELING_COMPLETED.value}
PAYMENT_ORDER_STATUSES = {OrderStatus.AWAITING_PAYMENT.value, OrderStatus.COMPLETED.value}


class WholesaleDeliveryHandler(BaseBoxWorkflowHandler):
    callback_prefix = "wd"
    checklist_title_key = "checklist_delivery_title"
    checklist_confirm_key = "checklist_delivery_confirm"
    no_offers_key = "no_ordered_offers_for_supplier"

    def _workflow_suppliers(self) -> list:
        return self.db.get_suppliers_with_ordered_offers()

    def _workflow_offers(self, supplier_name: str) -> list:
        return self.db.get_ordered_offers_by_supplier(supplier_name)

    def _open_work(self, offer_id: int) -> tuple[int, int]:
        """The ordered boxes of the offer and the units ordered in them"""
        boxes = self._ordered_boxes(offer_id)
        return len(boxes), sum(self._ordered_units(box.box_id) for box in boxes)

    def __init__(self, db, admin_user_id: int, environment: str, telegram_token: str):
        super().__init__(db, admin_user_id, environment, telegram_token)
        box_status_manager = BoxStatusManager(db)
        self.delivery_service = WholesalerDeliveryService(
            db, box_status_manager, admin_user_id, notify_shortage=self._tell_customer_of_shortage
        )

    def _tell_customer_of_shortage(self, customer_id: str, offer_id: int, kind: str, units: int) -> None:
        """Tell a customer that units of their order come later ("delayed") or not at all ("cancelled")"""
        offer = self.db.get_offer(offer_id)
        product = f"[{offer_id}] {offer.name}" if offer else f"[{offer_id}]"
        self._notify_customer(
            self.db.get_customer(customer_id), f"wholesale_units_{kind}", units=units, product=product
        )

    def _ordered_boxes(self, offer_id: int) -> list[Box]:
        """The boxes of an offer that are ordered and not yet delivered"""
        return [box for box in self.db.get_boxes_by_offer(offer_id) if box.status == BoxStatus.ORDERED.value]

    def _box_orders(self, box_id: str) -> list[Order]:
        """The orders of the box still to be delivered: its ordered orders. Cancelled orders, and orders that were
        already delivered (a partial delivery leaves them in the box), are not expected from the wholesaler."""
        return [order for order in self.db.get_orders_by_box(box_id) if order.status == OrderStatus.ORDERED.value]

    def _ordered_units(self, box_id: str) -> int:
        """The units of the box still to be delivered (_box_orders)"""
        return sum(order.quantity for order in self._box_orders(box_id))

    @staticmethod
    def _find_box(box_id_short: str, boxes: list[Box]) -> Box | None:
        """The box whose id starts with the short id from a button"""
        return next((box for box in boxes if box.box_id.startswith(box_id_short)), None)

    def handle_process_delivery(self, chat_id: int, user_id: int, args: list[str]) -> dict[str, Any]:
        """Start wholesale delivery drill-down interface"""
        if not self._is_admin(user_id):
            return self._send_message(chat_id, self._t("admin_only", user_id))

        suppliers = self.db.get_suppliers_with_ordered_offers()
        if not suppliers:
            return self._send_message(
                chat_id, self._t("no_ordered_offers", user_id), reply_markup=self._build_admin_menu_keyboard()
            )

        keyboard = self._build_supplier_keyboard(suppliers, "wd")
        return self._send_message(chat_id, self._t("select_supplier_for_delivery", user_id), reply_markup=keyboard)

    def handle_supplier_selection(self, chat_id: int, supplier_id_short: str) -> dict[str, Any]:
        """The supplier's ordered offers as a checklist, nothing ticked"""
        return self.show_offer_checklist(chat_id, supplier_id_short, set())

    def handle_offer_selection(self, chat_id: int, offer_id: int, supplier_id_short: str) -> dict[str, Any]:
        """Handle offer selection and show boxes"""
        boxes = self._ordered_boxes(offer_id)
        return super().handle_offer_selection(
            chat_id,
            offer_id,
            supplier_id_short,
            "wd",
            lambda oid: boxes,  # Use ordered boxes
            "select_box_for_delivery",
            add_complete_button=True,  # Enable complete delivery button
        )

    def handle_box_selection(
        self, chat_id: int, box_id_short: str, offer_id: int, supplier_id_short: str
    ) -> dict[str, Any]:
        """Handle box selection and show triage options"""
        return super().handle_box_selection(
            chat_id,
            box_id_short,
            offer_id,
            supplier_id_short,
            self.db.get_boxes_by_offer_with_orders,
            self._build_triage_keyboard,
            "box_delivery_triage",
        )

    def handle_back_navigation(self, chat_id: int, target: str, *args) -> dict[str, Any]:
        """Handle back button navigation"""
        return super().handle_back_navigation(
            chat_id,
            target,
            "wd",
            self.db.get_suppliers_with_ordered_offers,
            self.db.get_ordered_offers_by_supplier,
            self.db.get_boxes_by_offer_with_orders,
            "select_supplier_for_delivery",
            "select_offer_for_delivery",
            "select_box_for_delivery",
            "no_ordered_offers_for_supplier",
            *args,
        )

    def _build_triage_keyboard(self, box_id: str, offer_id: int, supplier_id_short: str) -> dict[str, Any]:
        """Build triage interface keyboard"""
        box_id_short = box_id[:8]
        keyboard = [
            [
                {
                    "text": self._t("full_delivery_btn", user_id=self.admin_user_id),
                    "callback_data": (
                        f"wd_action:{DeliveryAction.FULL.value}:{box_id_short}:{offer_id}:{supplier_id_short}"
                    ),
                }
            ],
            [
                {
                    "text": self._t("delayed_delivery_btn", user_id=self.admin_user_id),
                    "callback_data": (
                        f"wd_action:{DeliveryAction.DELAYED.value}:{box_id_short}:{offer_id}:{supplier_id_short}"
                    ),
                }
            ],
            [
                {
                    "text": self._t("cancel", user_id=self.admin_user_id),
                    "callback_data": (
                        f"wd_action:{DeliveryAction.CANCEL.value}:{box_id_short}:{offer_id}:{supplier_id_short}"
                    ),
                }
            ],
            [
                {
                    "text": self._t("incomplete_delivery_btn", user_id=self.admin_user_id),
                    "callback_data": (
                        f"wd_action:{DeliveryAction.INCOMPLETE.value}:{box_id_short}:{offer_id}:{supplier_id_short}"
                    ),
                }
            ],
            [
                {
                    "text": self._t("back_to_boxes", user_id=self.admin_user_id),
                    "callback_data": f"wd_back:boxes:{offer_id}:{supplier_id_short}",
                }
            ],
        ]

        return {"inline_keyboard": keyboard}

    def handle_delivery_action(
        self, chat_id: int, action: str, box_id_short: str, offer_id: int, supplier_id_short: str
    ) -> dict[str, Any]:
        """Handle delivery action selection"""
        box = self._find_box(box_id_short, self.db.get_boxes_by_offer_with_orders(offer_id))
        if not box:
            return self._send_message(chat_id, self._t("box_not_found", chat_id))

        total_units = self._ordered_units(box.box_id)
        if not self._box_orders(box.box_id):
            # Nothing ordered in it (cancelled, or moved by /refill_boxes force): no order to deliver or cancel
            return self._handle_empty_box(chat_id, box, action)

        if action == DeliveryAction.FULL.value:
            return self._handle_full_delivery(chat_id, box.box_id)
        elif action == DeliveryAction.DELAYED.value:
            return self._handle_delayed_delivery(chat_id, box.box_id)
        elif action == DeliveryAction.CANCEL.value:
            return self._handle_cancelled_delivery(chat_id, box.box_id)
        elif action == DeliveryAction.INCOMPLETE.value:
            return self._handle_incomplete_delivery(chat_id, box.box_id, total_units, offer_id, supplier_id_short)

        logger.warning(f"Unknown delivery action: {action}")
        return {"status": "unknown_action"}

    def _handle_empty_box(self, chat_id: int, box: Box, action: str) -> dict[str, Any]:
        """A box ordered at the wholesaler without ordered orders in it. Cancelled: it does not come, so it is
        removed (only while still empty and ordered). Delivered in full: it came, so it is delivered, and its room
        can be ordered at once. Delayed: it stays ordered. Incomplete: nothing to split, so the admin picks again."""
        if action == DeliveryAction.CANCEL.value:
            if not self.db.delete_box_if_empty(box.box_id, ORDERED_BOX_STATUSES):
                return self._send_message(chat_id, self._t("delivery_processing_failed", chat_id))
            key = "empty_box_cancelled"
        elif action == DeliveryAction.FULL.value:
            if not self.box_status_manager.mark_box_as_delivered(box.box_id):
                return self._send_message(chat_id, self._t("delivery_processing_failed", chat_id))
            key = "empty_box_delivered"
        elif action == DeliveryAction.DELAYED.value:
            key = "empty_box_delayed"
        else:
            return self._send_message(chat_id, self._t("empty_box_incomplete", chat_id, box_id=box.box_id[:8]))
        self._check_offer_status_after_change(box.offer_id)
        self._send_message(chat_id, self._t(key, chat_id, box_id=box.box_id[:8]))
        return self._continue_workflow_for_offer(chat_id, int(box.offer_id))

    def _process_box_delivery(self, box_id: str, units_received: int, is_delayed: bool) -> bool:
        """Process a box delivery, then recompute the offer status.

        A delivery changes which boxes count for availability. The status check
        syncs the announcements when the status changes.
        """
        success = self.delivery_service.process_wholesaler_delivery(box_id, units_received, is_delayed)
        if success:
            box = self.db.get_box(box_id)
            if box:
                self._check_offer_status_after_change(box.offer_id)
        return success

    def _handle_full_delivery(self, chat_id: int, box_id: str) -> dict[str, Any]:
        """Handle full delivery - all units received"""
        success = self._process_box_delivery(box_id, self._ordered_units(box_id), False)

        if success:
            self._send_message(chat_id, self._t("full_delivery_processed", chat_id, box_id=box_id[:8]))
            # Continue workflow by showing remaining boxes
            return self._continue_workflow_after_action(chat_id, box_id)
        else:
            return self._send_message(chat_id, self._t("delivery_processing_failed", chat_id))

    def _handle_delayed_delivery(self, chat_id: int, box_id: str) -> dict[str, Any]:
        """Handle delayed delivery - no units received but coming later"""
        success = self._process_box_delivery(box_id, 0, True)

        if success:
            self._send_message(chat_id, self._t("delayed_delivery_processed", chat_id, box_id=box_id[:8]))
            # Continue workflow by showing remaining boxes
            return self._continue_workflow_after_action(chat_id, box_id)
        else:
            return self._send_message(chat_id, self._t("delivery_processing_failed", chat_id))

    def _handle_cancelled_delivery(self, chat_id: int, box_id: str) -> dict[str, Any]:
        """Handle cancelled delivery - no units received and won't come"""
        success = self._process_box_delivery(box_id, 0, False)

        if success:
            self._send_message(chat_id, self._t("cancelled_delivery_processed", chat_id, box_id=box_id[:8]))
            # Continue workflow by showing remaining boxes
            return self._continue_workflow_after_action(chat_id, box_id)
        else:
            return self._send_message(chat_id, self._t("delivery_processing_failed", chat_id))

    def _handle_incomplete_delivery(
        self, chat_id: int, box_id: str, total_units: int, offer_id: int, supplier_id: str
    ) -> dict[str, Any]:
        """Handle incomplete delivery - prompt for received quantity"""
        EditContextManager(self.db, self._t, self._send_message).store_edit_context(
            chat_id, "incomplete_delivery", f"{box_id}:{total_units}:{offer_id}:{supplier_id}"
        )
        return self._send_message(
            chat_id,
            self._t("enter_received_quantity", chat_id, total_units=total_units),
            reply_markup={
                "force_reply": True,
                "input_field_placeholder": self._t("placeholder_enter_number_range", chat_id, max=total_units),
            },
        )

    def handle_incomplete_delivery_reply(self, chat_id: int, received_text: str, context_data: str) -> dict[str, Any]:
        """Handle reply for incomplete delivery quantity"""
        try:
            parts = context_data.split(":")
            box_id, total_units, offer_id, supplier_id = parts[0], int(parts[1]), int(parts[2]), parts[3]
            received_units = int(received_text.strip())
        except ValueError, IndexError:
            return self._send_message(chat_id, self._t("invalid_number_format", chat_id))

        if received_units < 0 or received_units > total_units:
            return self._send_message(chat_id, self._t("invalid_quantity_range", chat_id, max_units=total_units))
        if received_units == total_units:
            return self._handle_full_delivery(chat_id, box_id)
        # Fewer units than ordered (or none): the rest is delayed or cancelled
        return self._show_incomplete_options(chat_id, box_id, offer_id, supplier_id, received_units)

    def _show_incomplete_options(
        self, chat_id: int, box_id: str, offer_id: int, supplier_id: str, received_units: int
    ) -> dict[str, Any]:
        """Show options for handling remaining units after partial delivery"""
        box_id_short = box_id[:8]
        keyboard = [
            [
                {
                    "text": self._t("remaining_delayed_btn", chat_id),
                    "callback_data": f"wd_partial:delayed:{box_id_short}:{received_units}",
                }
            ],
            [
                {
                    "text": self._t("remaining_cancelled_btn", chat_id),
                    "callback_data": f"wd_partial:cancel:{box_id_short}:{received_units}",
                }
            ],
        ]

        return self._send_message(
            chat_id,
            self._t("choose_remaining_action", chat_id, received_units=received_units),
            reply_markup={"inline_keyboard": keyboard},
        )

    def handle_partial_action(
        self, chat_id: int, action: str, box_id_short: str, received_units: int
    ) -> dict[str, Any]:
        """Handle action for remaining units in partial delivery"""
        # The button holds only the start of the box id, and no offer
        box = self._find_box(box_id_short, self.db.get_all_boxes())
        if not box:
            return self._send_message(chat_id, self._t("box_not_found", chat_id))

        is_delayed = action == "delayed"
        if not self._process_box_delivery(box.box_id, received_units, is_delayed):
            return self._send_message(chat_id, self._t("delivery_processing_failed", chat_id))

        action_text = self._t("remaining_action_delayed" if is_delayed else "remaining_action_cancelled", chat_id)
        self._send_message(
            chat_id,
            self._t(
                "partial_delivery_processed",
                chat_id,
                box_id=box.box_id[:8],
                received_units=received_units,
                action=action_text,
            ),
        )
        return self._continue_workflow_after_action(chat_id, box.box_id)

    def handle_complete_delivery(self, chat_id: int, offer_id: int, supplier_id_short: str) -> dict[str, Any]:
        """Handle complete delivery for all boxes in an offer"""
        ordered_boxes = self._ordered_boxes(offer_id)
        if not ordered_boxes:
            return self._send_message(chat_id, self._t("no_ordered_offers", chat_id))

        # Show confirmation
        keyboard = [
            [
                {
                    "text": self._t("confirm", user_id=chat_id),
                    "callback_data": f"wd_confirm_complete:{offer_id}:{supplier_id_short}",
                }
            ],
            [
                {
                    "text": self._t("cancel", user_id=chat_id),
                    "callback_data": f"wd_back:boxes:{offer_id}:{supplier_id_short}",
                }
            ],
        ]

        return self._send_message(
            chat_id,
            self._t("complete_delivery_confirmation", chat_id, box_count=len(ordered_boxes)),
            reply_markup={"inline_keyboard": keyboard},
        )

    def handle_confirm_complete_delivery(self, chat_id: int, offer_id: int, supplier_id_short: str) -> dict[str, Any]:
        """Confirm and execute complete delivery for all boxes"""
        if not self._ordered_boxes(offer_id):
            return self._send_message(chat_id, self._t("no_ordered_offers", chat_id))

        processed_count = self.complete_offer(offer_id).boxes
        if processed_count > 0:
            self._send_message(chat_id, self._t("complete_delivery_success", chat_id, box_count=processed_count))
            # Continue workflow by showing remaining boxes or go back to supplier selection
            return self._continue_workflow_after_complete_delivery(chat_id, offer_id, supplier_id_short)
        else:
            return self._send_message(chat_id, self._t("delivery_processing_failed", chat_id))

    def complete_offer(self, offer_id: int) -> OfferCompletion:
        """Deliver every ordered box of the offer in full (as the "complete delivery" button does)"""
        result = OfferCompletion()
        for box in self._ordered_boxes(offer_id):
            units = self._ordered_units(box.box_id)
            if not self._box_orders(box.box_id):
                # A box without ordered orders came in full: delivered, its room can be ordered at once
                delivered = self.box_status_manager.mark_box_as_delivered(box.box_id) is not None
                if delivered:
                    self._check_offer_status_after_change(offer_id)
            else:
                delivered = self._process_box_delivery(box.box_id, units, False)
            if delivered:
                result.boxes += 1
                result.units += units
            else:
                result.failed_boxes += 1
        return result

    def _delivery_to_revert(self, offer_id: int) -> tuple[list[Box], list[Order], bool]:
        """The delivered boxes of the offer, the orders in them that go back to ordered (ready for labeling or
        labeled), and whether a payment was already asked for an order in them (then nothing is reverted)"""
        boxes = [box for box in self.db.get_boxes_by_offer(offer_id) if box.status == BoxStatus.DELIVERED.value]
        box_ids = {box.box_id for box in boxes}
        in_boxes = [order for order in self.db.get_orders_by_offer(offer_id) if order.box_id in box_ids]
        orders = [order for order in in_boxes if order.status in REVERTIBLE_ORDER_STATUSES]
        paid = any(order.status in PAYMENT_ORDER_STATUSES for order in in_boxes)
        return boxes, orders, paid

    def _check_revert(self, chat_id: int, args: list[str]):
        """The offer and what goes back, or the result of a refusal (already told to the admin)"""
        error = self._validate_args(args, 1, "usage_revert_delivery", chat_id)
        if error:
            return None, None, error
        offer, error = self._validate_and_get_offer(args, chat_id)
        if error:
            return None, None, error
        boxes, orders, paid = self._delivery_to_revert(offer.offer_id)
        if not boxes:
            return (
                None,
                None,
                self._send_error(chat_id, "revert_delivery_nothing", "nothing_delivered", offer_id=offer.offer_id),
            )
        if paid:
            return (
                None,
                None,
                self._send_error(chat_id, "revert_delivery_refused_paid", "payment_requested", offer_id=offer.offer_id),
            )
        return offer, (boxes, orders), None

    def handle_revert_delivery(self, chat_id: int, args: list[str]) -> dict[str, Any]:
        """/revert_delivery <offer>: ask to set a delivery that did not really happen (the wrong product came) back
        to waiting for the wholesaler"""
        offer, delivery, error = self._check_revert(chat_id, args)
        if error:
            return error
        boxes, orders = delivery
        text = self._t(
            "revert_delivery_confirm",
            chat_id,
            offer_id=offer.offer_id,
            name=self._escape_html(offer.name),
            boxes=len(boxes),
            orders=len(orders),
            units=sum(order.quantity for order in orders),
        )
        keyboard = {
            "inline_keyboard": [
                [
                    {
                        "text": self._t("revert_delivery_btn", chat_id),
                        "callback_data": f"revert_delivery_confirm_{offer.offer_id}",
                    }
                ],
                [{"text": self._t("back_to_admin_menu", chat_id), "callback_data": "admin:main"}],
            ]
        }
        self._send_message(chat_id, text, reply_markup=keyboard)
        return {"status": "confirmation_required"}

    def handle_confirm_revert_delivery(self, chat_id: int, offer_id: int) -> dict[str, Any]:
        """Set the delivered boxes of the offer back to ordered, their delivered orders back to ordered with nothing
        received, and the offer to active (room in a box) or sold out, in one write. Customers are not told: the
        delivery is processed again when the right product comes."""
        offer, delivery, error = self._check_revert(chat_id, [str(offer_id)])
        if error:
            return error
        boxes, orders = delivery
        # As the offer status after a change without delivered boxes (BoxStatusManager)
        all_boxes = self.db.get_boxes_by_offer(offer.offer_id)
        has_room = any(box.current_quantity < box.max_capacity for box in all_boxes)
        new_status = OfferStatus.ACTIVE.value if has_room else OfferStatus.SOLD_OUT.value

        box_ids = [box.box_id for box in boxes]
        if not self.db.revert_delivery(offer.offer_id, offer.status, new_status, box_ids, orders):
            return self._send_error(chat_id, "revert_delivery_failed", "error")

        logger.info(f"Delivery of offer {offer.offer_id} reverted: {len(boxes)} boxes, {len(orders)} orders")
        self.sync_offer_messages(offer.offer_id)
        return self._send_success(
            chat_id,
            "revert_delivery_done",
            offer_id=offer.offer_id,
            boxes=len(boxes),
            orders=len(orders),
            status=self._t(f"status_{new_status}", chat_id),
        )

    def _continue_workflow_after_complete_delivery(
        self, chat_id: int, offer_id: int, supplier_id_short: str
    ) -> dict[str, Any]:
        """Continue workflow after complete delivery - check if any boxes remain"""
        if self._ordered_boxes(offer_id):
            # Still have boxes, show them
            return self.handle_offer_selection(chat_id, offer_id, supplier_id_short)
        else:
            # No more boxes for this offer, go back to main wholesale delivery menu
            return self.handle_process_delivery(chat_id, self.admin_user_id, [])

    def _continue_workflow_after_action(self, chat_id: int, processed_box_id: str) -> dict[str, Any]:
        """Show the boxes still to process for the same offer, or else the supplier's offers"""
        box = self.db.get_box(processed_box_id)
        if not box:
            return {"status": "offer_not_found"}
        return self._continue_workflow_for_offer(chat_id, int(box.offer_id))

    def _continue_workflow_for_offer(self, chat_id: int, offer_id: int) -> dict[str, Any]:
        """Show the boxes of the offer still to process, or else the supplier's offers"""
        offer = self.db.get_offer(offer_id)
        if not offer:
            return {"status": "offer_not_found"}

        supplier = self.db.get_supplier_by_name(offer.supplier_name)
        if self._ordered_boxes(offer.offer_id):
            return self.handle_offer_selection(
                chat_id, offer.offer_id, supplier.supplier_id[:8] if supplier else "unknown"
            )
        if supplier:
            return self.handle_supplier_selection(chat_id, supplier.supplier_id[:8])
        return self.handle_process_delivery(chat_id, self.admin_user_id, [])
