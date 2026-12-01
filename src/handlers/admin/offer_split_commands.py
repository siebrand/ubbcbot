"""Splitting an offer after it was ordered at the wholesaler (offer-split-design.md).

/split_offer (A, OS-8): the offer is delivered and paid in two parts; a copy gets the same customers.
/move_boxes (B, OS-9): not everything was delivered; the last ordered boxes, with their orders, go to a copy.
Every command and button here is the admin's (admin_command, admin-only routes): nothing a customer can reach.
"""

import logging
from typing import Any

from handlers.base_handler import BaseHandler
from models.entities import BoxStatus, Offer, OfferStatus, Order, OrderStatus
from services.offer_split import (
    MAX_TRANSACTION_ITEMS,
    SplitWrite,
    boxes_to_move,
    copy_transaction_size,
    involved_orders,
    move_transaction_size,
    ordered_boxes,
)

logger = logging.getLogger()

# How many customers the preview names; the rest is a count
PREVIEW_LINES = 20

# The messages of a phase-1 write that wrote nothing
WRITE_REFUSALS = {
    SplitWrite.TOO_LARGE: ("split_refused_too_large", "too_large"),
    SplitWrite.CHANGED: ("split_write_changed", "changed"),
    SplitWrite.FAILED: ("split_write_failed", "error"),
}


class OfferSplitCommands(BaseHandler):
    # --- shared by /split_offer and /move_boxes -------------------------------------------------------

    def _offer_from_args(self, chat_id: int, args: list, usage_key: str) -> tuple[Offer | None, dict | None]:
        """The offer of the first argument, or the error that was sent"""
        error = self._validate_args(args, 1, usage_key, chat_id)
        if error:
            return None, error
        offer_id, error = self._parse_int_arg(args[0], usage_key, chat_id)
        if error:
            return None, error
        offer = self.db.get_offer(offer_id)
        if not offer:
            return None, self._send_error(chat_id, "offer_not_found", "offer_not_found")
        return offer, None

    def _refusal(self, chat_id: int, offer: Offer, boxes: list, orders: list[Order]) -> dict | None:
        """The conditions of D5 that both commands share; the error that was sent, or None"""
        if offer.split_pending:
            return self._send_error(
                chat_id, "split_pending_already", "split_pending", offer_id=offer.offer_id, partner=offer.split_partner
            )
        if offer.status not in (OfferStatus.ACTIVE.value, OfferStatus.SOLD_OUT.value):
            status = self._t(f"status_{offer.status}", chat_id)
            return self._send_error(
                chat_id, "split_refused_status", "refused_status", offer_id=offer.offer_id, status=status
            )
        filling = [box for box in boxes if box.status in (BoxStatus.OPEN.value, BoxStatus.FULL.value)]
        if filling:
            return self._send_error(
                chat_id, "split_refused_open_boxes", "refused_open_boxes", offer_id=offer.offer_id, boxes=len(filling)
            )
        split_boxes = ordered_boxes(boxes)
        if not split_boxes:
            return self._send_error(
                chat_id, "split_refused_nothing_ordered", "nothing_ordered", offer_id=offer.offer_id
            )
        box_ids = {box.box_id for box in split_boxes}
        late = [order for order in involved_orders(orders, box_ids) if order.status != OrderStatus.ORDERED.value]
        if late:
            return self._send_error(
                chat_id,
                "split_refused_not_ordered",
                "not_ordered",
                offer_id=offer.offer_id,
                orders=", ".join(order.order_id[:8] for order in late[:5]),
            )
        return None

    def _customer_lines(self, chat_id: int, orders: list[Order]) -> str:
        """Per customer the units, for the preview: names escaped (HTML), at most PREVIEW_LINES, then a count"""
        units: dict[str, int] = {}
        for order in orders:
            units[order.customer_id] = units.get(order.customer_id, 0) + int(order.quantity)
        customers = {customer.customer_id: customer for customer in self.db.get_all_customers()}
        named = sorted(
            (self._html_customer_name(customers.get(customer_id)), count) for customer_id, count in units.items()
        )
        lines = [
            self._t("split_preview_line", chat_id, name=name, units=count) for name, count in named[:PREVIEW_LINES]
        ]
        if len(named) > PREVIEW_LINES:
            lines.append(self._t("split_preview_more", chat_id, count=len(named) - PREVIEW_LINES))
        return "\n".join(lines)

    def _confirm_keyboard(self, chat_id: int, confirm_data: str, offer_id: int) -> dict[str, Any]:
        return {
            "inline_keyboard": [
                [
                    {"text": self._t("split_confirm_btn", chat_id), "callback_data": confirm_data},
                    {"text": self._t("split_cancel_preview_btn", chat_id), "callback_data": f"split_no_{offer_id}"},
                ]
            ]
        }

    def handle_cancel_split_preview(self, chat_id: int, offer_id: int) -> dict[str, Any]:
        """❌ under a preview: nothing was written, nothing happens"""
        return self._send_success(chat_id, "split_preview_cancelled", "cancelled", offer_id=offer_id)

    def _after_phase_one(self, chat_id: int, original: Offer, result: SplitWrite, copy_id: int | None) -> dict:
        """The images of the copy (D9) and the message to the admin after the write of phase 1"""
        if result is not SplitWrite.DONE or copy_id is None:
            key, status = WRITE_REFUSALS.get(result, ("split_write_failed", "error"))
            return self._send_error(chat_id, key, status, items=MAX_TRANSACTION_ITEMS)
        logger.info(f"Offer {original.offer_id} split ({original.split_kind or 'new'}): copy {copy_id}")
        if not self.db.copy_split_images(original, copy_id):
            self._send_message(
                chat_id, self._t("split_images_failed", chat_id, offer_id=original.offer_id, copy_id=copy_id)
            )
        return self._send_success(chat_id, "split_offer_done", "split", offer_id=original.offer_id, copy_id=copy_id)

    # --- /split_offer (A) -----------------------------------------------------------------------------------

    def _check_split_offer(self, chat_id: int, offer: Offer) -> tuple[list, list, dict | None]:
        """The boxes and orders of the offer, or the error that was sent when it cannot be split (D5, D11)"""
        boxes = self.db.get_boxes_by_offer(offer.offer_id)
        orders = self.db.get_orders_by_offer(offer.offer_id)
        error = self._refusal(chat_id, offer, boxes, orders)
        if error:
            return boxes, orders, error
        split_boxes = ordered_boxes(boxes)
        split_orders = involved_orders(orders, {box.box_id for box in split_boxes})
        size = copy_transaction_size(len(split_boxes), len(split_orders))
        if size > MAX_TRANSACTION_ITEMS:
            return (
                boxes,
                orders,
                self._send_error(chat_id, "split_refused_too_large", "too_large", items=MAX_TRANSACTION_ITEMS),
            )
        return boxes, orders, None

    def handle_split_offer(self, chat_id: int, args: list) -> dict[str, Any]:
        """/split_offer <offer>: what a copy with the same customers would hold, with [Confirm] [Cancel] (OS-8)"""
        offer, error = self._offer_from_args(chat_id, args, "usage_split_offer")
        if error or offer is None:
            return error or {"status": "error"}
        boxes, orders, error = self._check_split_offer(chat_id, offer)
        if error:
            return error
        split_boxes = ordered_boxes(boxes)
        split_orders = involved_orders(orders, {box.box_id for box in split_boxes})
        text = self._t(
            "split_offer_preview",
            chat_id,
            offer_id=offer.offer_id,
            name=self._escape_html(offer.name),
            boxes=len(split_boxes),
            orders=len(split_orders),
            units=sum(int(order.quantity) for order in split_orders),
            customers=len({order.customer_id for order in split_orders}),
            lines=self._customer_lines(chat_id, split_orders),
        )
        keyboard = self._confirm_keyboard(chat_id, f"split_go_{offer.offer_id}", offer.offer_id)
        self._send_message(chat_id, text, parse_mode="HTML", reply_markup=keyboard)
        return {"status": "confirmation_required"}

    def handle_confirm_split_offer(self, chat_id: int, offer_id: int) -> dict[str, Any]:
        """✅ under the preview: check again, then phase 1 in one transaction (OS-3) and the images (OS-7)"""
        offer = self.db.get_offer(offer_id)
        if not offer:
            return self._send_error(chat_id, "offer_not_found", "offer_not_found")
        boxes, orders, error = self._check_split_offer(chat_id, offer)
        if error:
            return error
        result, copy_id = self.db.create_split_copy(offer, boxes, orders)
        return self._after_phase_one(chat_id, offer, result, copy_id)

    # --- /move_boxes (B) ------------------------------------------------------------------------------------

    def _check_move_boxes(self, chat_id: int, offer: Offer, count: int) -> tuple[list, list, dict | None]:
        """The boxes to move and the orders in them, or the error that was sent (D5, D11)"""
        boxes = self.db.get_boxes_by_offer(offer.offer_id)
        orders = self.db.get_orders_by_offer(offer.offer_id)
        error = self._refusal(chat_id, offer, boxes, orders)
        if error:
            return [], [], error
        split_boxes = ordered_boxes(boxes)
        if not 1 <= count < len(split_boxes):
            return (
                [],
                [],
                self._send_error(
                    chat_id,
                    "move_boxes_refused_count",
                    "invalid_count",
                    offer_id=offer.offer_id,
                    boxes=len(split_boxes),
                ),
            )
        moved = boxes_to_move(split_boxes, count)
        moved_ids = {box.box_id for box in moved}
        moved_orders = [order for order in orders if order.box_id in moved_ids]
        if move_transaction_size(len(moved), len(moved_orders)) > MAX_TRANSACTION_ITEMS:
            return (
                [],
                [],
                self._send_error(chat_id, "split_refused_too_large", "too_large", items=MAX_TRANSACTION_ITEMS),
            )
        return moved, moved_orders, None

    def _offer_and_count(self, chat_id: int, args: list) -> tuple[Offer | None, int, dict | None]:
        error = self._validate_args(args, 2, "usage_move_boxes", chat_id)
        if error:
            return None, 0, error
        count, error = self._parse_int_arg(args[1], "usage_move_boxes", chat_id)
        if error or count is None:
            return None, 0, error or {"status": "invalid_format"}
        offer, error = self._offer_from_args(chat_id, args, "usage_move_boxes")
        return offer, count, error

    def handle_move_boxes(self, chat_id: int, args: list) -> dict[str, Any]:
        """/move_boxes <offer> <count>: the last ordered boxes and who is in them, with [Confirm] [Cancel] (OS-9)"""
        offer, count, error = self._offer_and_count(chat_id, args)
        if error or offer is None:
            return error or {"status": "error"}
        moved, moved_orders, error = self._check_move_boxes(chat_id, offer, count)
        if error:
            return error
        customer_orders = involved_orders(moved_orders, None)
        text = self._t(
            "move_boxes_preview",
            chat_id,
            offer_id=offer.offer_id,
            name=self._escape_html(offer.name),
            boxes=len(moved),
            orders=len(customer_orders),
            units=sum(int(order.quantity) for order in customer_orders),
            customers=len({order.customer_id for order in customer_orders}),
            lines=self._customer_lines(chat_id, customer_orders),
        )
        keyboard = self._confirm_keyboard(chat_id, f"move_go_{offer.offer_id}_{count}", offer.offer_id)
        self._send_message(chat_id, text, parse_mode="HTML", reply_markup=keyboard)
        return {"status": "confirmation_required"}

    def handle_confirm_move_boxes(self, chat_id: int, offer_id: int, count: int) -> dict[str, Any]:
        """✅ under the preview: check again, then move the boxes in one transaction (OS-4) and copy the images"""
        offer = self.db.get_offer(offer_id)
        if not offer:
            return self._send_error(chat_id, "offer_not_found", "offer_not_found")
        _, _, error = self._check_move_boxes(chat_id, offer, count)
        if error:
            return error
        boxes = self.db.get_boxes_by_offer(offer.offer_id)
        orders = self.db.get_orders_by_offer(offer.offer_id)
        result, copy_id = self.db.move_boxes_to_copy(offer, boxes, orders, count)
        return self._after_phase_one(chat_id, offer, result, copy_id)
