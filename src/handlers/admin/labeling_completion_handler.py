import logging
from typing import Any

from handlers.admin.base_box_workflow_handler import BaseBoxWorkflowHandler, OfferCompletion
from models.entities import BoxStatus, OfferStatus, Order, OrderStatus

logger = logging.getLogger()


class LabelingCompletionHandler(BaseBoxWorkflowHandler):
    callback_prefix = "lc"
    checklist_title_key = "checklist_labeling_title"
    checklist_confirm_key = "checklist_labeling_confirm"
    no_offers_key = "no_ready_for_labeling_offers_for_supplier"
    no_work_key = "no_ready_for_labeling_offers"

    def __init__(self, db, admin_user_id: int, environment: str, telegram_token: str):
        super().__init__(db, admin_user_id, environment, telegram_token)

    def _workflow_suppliers(self) -> list:
        return self.db.get_suppliers_with_ready_for_labeling_offers()

    def _workflow_offers(self, supplier_name: str) -> list:
        return self.db.get_ready_for_labeling_offers_by_supplier(supplier_name)

    def _open_work(self, offer_id: int) -> tuple[int, int]:
        """The boxes of the offer with orders to label, and the units of those orders"""
        boxes = self.db.get_boxes_by_offer_with_ready_orders(offer_id)
        return len(boxes), sum(o.quantity for box in boxes for o in self._box_orders(box.box_id))

    def _box_orders(self, box_id: str) -> list[Order]:
        """The orders of the box still to label"""
        return [o for o in self.db.get_orders_by_box(box_id) if o.status == OrderStatus.READY_FOR_LABELING.value]

    def handle_process_labeling(self, chat_id: int, user_id: int, args: list[str]) -> dict[str, Any]:
        """Start labeling completion drill-down interface"""
        if not self._is_admin(user_id):
            return self._send_message(chat_id, self._t("admin_only", user_id))

        suppliers = self.db.get_suppliers_with_ready_for_labeling_offers()
        if not suppliers:
            return self._send_message(
                chat_id,
                self._t("no_ready_for_labeling_offers", user_id),
                reply_markup=self._build_admin_menu_keyboard(),
            )

        keyboard = self._build_supplier_keyboard(suppliers, "lc")
        return self._send_message(chat_id, self._t("select_supplier_for_labeling", user_id), reply_markup=keyboard)

    def handle_supplier_selection(self, chat_id: int, supplier_id_short: str) -> dict[str, Any]:
        """The supplier's offers with orders to label as a checklist, nothing ticked"""
        return self.show_offer_checklist(chat_id, supplier_id_short, set())

    def handle_offer_selection(self, chat_id: int, offer_id: int, supplier_id_short: str) -> dict[str, Any]:
        """Handle offer selection and show boxes"""
        return super().handle_offer_selection(
            chat_id,
            offer_id,
            supplier_id_short,
            "lc",
            self.db.get_boxes_by_offer_with_ready_orders,
            "select_box_for_labeling",
            add_complete_button=True,
        )

    def handle_box_selection(
        self, chat_id: int, box_id_short: str, offer_id: int, supplier_id_short: str
    ) -> dict[str, Any]:
        """Handle box selection and show labeling completion option"""
        return super().handle_box_selection(
            chat_id,
            box_id_short,
            offer_id,
            supplier_id_short,
            self.db.get_boxes_by_offer_with_ready_orders,
            self._build_labeling_keyboard,
            "box_delivery_triage",
        )

    def handle_back_navigation(self, chat_id: int, target: str, *args) -> dict[str, Any]:
        """Handle back button navigation"""
        return super().handle_back_navigation(
            chat_id,
            target,
            "lc",
            self.db.get_suppliers_with_ready_for_labeling_offers,
            self.db.get_ready_for_labeling_offers_by_supplier,
            self.db.get_boxes_by_offer_with_ready_orders,
            "select_supplier_for_labeling",
            "select_offer_for_labeling",
            "select_box_for_labeling",
            "no_ready_for_labeling_offers_for_supplier",
            *args,
        )

    def _build_labeling_keyboard(self, box_id: str, offer_id: int, supplier_id_short: str) -> dict[str, Any]:
        """Build labeling completion keyboard"""
        box_id_short = box_id[:8]
        keyboard = [
            [
                {
                    "text": self._t("complete_labeling_btn", self.admin_user_id),
                    "callback_data": f"lc_action:complete:{box_id_short}:{offer_id}:{supplier_id_short}",
                }
            ],
            [
                {
                    "text": self._t("back_to_boxes", self.admin_user_id),
                    "callback_data": f"lc_back:boxes:{offer_id}:{supplier_id_short}",
                }
            ],
        ]

        return {"inline_keyboard": keyboard}

    def handle_labeling_action(
        self, chat_id: int, action: str, box_id_short: str, offer_id: int, supplier_id_short: str
    ) -> dict[str, Any]:
        """Handle labeling completion action"""
        if action != "complete":
            return self._send_message(chat_id, self._t("unknown_action", chat_id))

        # Find the full box_id from the shortened version
        boxes = self.db.get_boxes_by_offer_with_ready_orders(offer_id)
        box = None
        for b in boxes:
            if b.box_id.startswith(box_id_short):
                box = b
                break

        if not box:
            return self._send_message(chat_id, self._t("box_not_found", chat_id))

        # Get all orders for this box that are in READY_FOR_LABELING status
        orders = self.db.get_orders_by_box(box.box_id)
        ready_orders = [o for o in orders if o.status == OrderStatus.READY_FOR_LABELING.value]

        if not ready_orders:
            return self._send_message(chat_id, self._t("no_labeling_orders", chat_id, box_id=box.box_id[:8]))

        # Update all ready orders to LABELING_COMPLETED
        updated_count = 0
        for order in ready_orders:
            if self.db.update_order(
                order.order_id,
                {"status": OrderStatus.LABELING_COMPLETED.value},
                admin_id=self.admin_user_id,
                reason="Labeling completed",
            ):
                updated_count += 1

        if updated_count > 0:
            # Check if offer should be completed (only if sold out and all boxes delivered)
            self._check_and_update_offer_status(offer_id)

            # Check if there are more boxes to process
            remaining_boxes = self.db.get_boxes_by_offer_with_ready_orders(offer_id)

            if remaining_boxes:
                # More boxes to process - go back to boxes list
                keyboard = {
                    "inline_keyboard": [
                        [
                            {
                                "text": self._t("back_to_boxes", chat_id),
                                "callback_data": f"lc_back:boxes:{offer_id}:{supplier_id_short}",
                            }
                        ]
                    ]
                }
            else:
                # No more boxes - go back to supplier offers list
                keyboard = {
                    "inline_keyboard": [
                        [
                            {
                                "text": self._t("back_to_offers", chat_id),
                                "callback_data": f"lc_sup:{supplier_id_short}",
                            }
                        ]
                    ]
                }

            return self._send_message(
                chat_id,
                self._t("labeling_completed_success", chat_id, box_id=box.box_id[:8], updated_count=updated_count),
                reply_markup=keyboard,
            )
        else:
            return self._send_message(chat_id, self._t("delivery_processing_failed", chat_id))

    def handle_complete_labeling(self, chat_id: int, offer_id: int, supplier_id_short: str) -> dict[str, Any]:
        """Handle complete labeling for all boxes in an offer"""
        all_boxes = self.db.get_boxes_by_offer_with_ready_orders(offer_id)

        if not all_boxes:
            return self._send_message(chat_id, self._t("no_ready_for_labeling_offers", chat_id))

        keyboard = [
            [
                {
                    "text": self._t("confirm", chat_id),
                    "callback_data": f"lc_confirm_complete:{offer_id}:{supplier_id_short}",
                }
            ],
            [
                {
                    "text": self._t("cancel", chat_id),
                    "callback_data": f"lc_back:boxes:{offer_id}:{supplier_id_short}",
                }
            ],
        ]

        return self._send_message(
            chat_id,
            self._t("complete_labeling_confirmation", chat_id, box_count=len(all_boxes)),
            reply_markup={"inline_keyboard": keyboard},
        )

    def handle_confirm_complete_labeling(self, chat_id: int, offer_id: int, supplier_id_short: str) -> dict[str, Any]:
        """Confirm and execute complete labeling for all boxes"""
        all_boxes = self.db.get_boxes_by_offer_with_ready_orders(offer_id)

        if not all_boxes:
            return self._send_message(chat_id, self._t("no_ready_for_labeling_offers", chat_id))

        if self.complete_offer(offer_id).units > 0:
            self._send_message(chat_id, self._t("complete_labeling_success", chat_id, box_count=len(all_boxes)))
            return self.handle_process_labeling(chat_id, self.admin_user_id, [])
        else:
            return self._send_message(chat_id, self._t("delivery_processing_failed", chat_id))

    def complete_offer(self, offer_id: int) -> OfferCompletion:
        """Mark every order of the offer that is ready for labeling as labeled (as the "complete labeling" button
        does); then the offer is completed when it is sold out and nothing is left to label"""
        result = OfferCompletion()
        for box in self.db.get_boxes_by_offer_with_ready_orders(offer_id):
            ready = [
                o for o in self.db.get_orders_by_box(box.box_id) if o.status == OrderStatus.READY_FOR_LABELING.value
            ]
            labeled = [
                o
                for o in ready
                if self.db.update_order(
                    o.order_id,
                    {"status": OrderStatus.LABELING_COMPLETED.value},
                    admin_id=self.admin_user_id,
                    reason="Labeling completed - batch",
                )
            ]
            if labeled:
                result.boxes += 1
                result.units += sum(o.quantity for o in labeled)
            if len(labeled) < len(ready):
                result.failed_boxes += 1
        if result.units:
            self._check_and_update_offer_status(offer_id)
        return result

    def _check_and_update_offer_status(self, offer_id: int):
        """Check if offer should be completed: must be SOLD_OUT, all boxes DELIVERED and nothing left to label"""
        try:
            offer = self.db.get_offer(offer_id)
            if not offer or offer.status != OfferStatus.SOLD_OUT.value:
                return  # Only complete offers that are already sold out

            boxes = self.db.get_boxes_by_offer(offer_id)
            if not boxes:
                return

            # Check if all boxes are delivered
            all_delivered = all(box.status == BoxStatus.DELIVERED.value for box in boxes)

            # ... and labeled: a delivered box that still has orders to label keeps the offer sold out
            if all_delivered and self.db.get_boxes_by_offer_with_ready_orders(offer_id):
                return

            if all_delivered and self.db.update_offer(offer_id, {"status": OfferStatus.COMPLETED.value}):
                logger.info(f"Updated offer {offer_id} status to COMPLETED - sold out and all boxes delivered")
                # The announcements show the new status (and lose their order buttons)
                self.sync_offer_messages(offer_id)
        except Exception as e:
            logger.error(f"Error checking offer status for offer {offer_id}: {e}")
