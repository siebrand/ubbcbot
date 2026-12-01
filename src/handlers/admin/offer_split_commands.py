"""Splitting an offer after it was ordered at the wholesaler (offer-split-design.md).

/split_offer (A, OS-8): the offer is delivered and paid in two parts; a copy gets the same customers.
/move_boxes (B, OS-9): not everything was delivered; the last ordered boxes, with their orders, go to a copy.
The split screen (OS-10): both offers, what each customer had and will have, and prompts of its own for the name, price
and description of both (D14: the offer only, no announcement is synced).
Every command and button here is the admin's (admin_command, admin-only routes): nothing a customer can reach.
"""

import logging
from decimal import Decimal, InvalidOperation
from typing import Any

from handlers.admin.offer.base import OfferBaseHandler
from models.entities import BoxStatus, Offer, OfferStatus, Order, OrderStatus
from services.offer_split import (
    MAX_TRANSACTION_ITEMS,
    CustomerChange,
    SplitState,
    SplitWrite,
    boxes_to_move,
    copy_transaction_size,
    involved_orders,
    move_transaction_size,
    ordered_boxes,
)
from utils.edit_context import EditContextManager
from utils.message_split import split_messages
from utils.offer_name import clean_offer_name
from utils.telegram_entities import entities_to_html

logger = logging.getLogger()

# How many customers the preview names; the rest is a count
PREVIEW_LINES = 20

# The messages of a phase-1 write that wrote nothing
WRITE_REFUSALS = {
    SplitWrite.TOO_LARGE: ("split_refused_too_large", "too_large"),
    SplitWrite.CHANGED: ("split_write_changed", "changed"),
    SplitWrite.FAILED: ("split_write_failed", "error"),
}


# The edit buttons of the split screen: callback word, prompt type (ANSWER_ROUTES), prompt text, placeholder
EDIT_FIELDS = {
    "name": ("split_name", "split_enter_name", "placeholder_offer_name"),
    "price": ("split_price", "split_enter_price", "placeholder_offer_price"),
    "desc": ("split_description", "split_enter_description", "placeholder_offer_description"),
}

# A description is at most this long, as with /update_offer_description
MAX_DESCRIPTION = 1000


def parse_price(text: str) -> Decimal | None:
    """A price per unit as typed: "6,50", "6.5", "€ 6": more than 0, less than 10000, at most two decimals"""
    cleaned = (text or "").replace("€", "").strip().replace(",", ".")
    try:
        price = Decimal(cleaned)
    except InvalidOperation:
        return None
    exponent = price.as_tuple().exponent
    if not price.is_finite() or not isinstance(exponent, int) or exponent < -2 or not 0 < price < 10000:
        return None
    return price


class OfferSplitCommands(OfferBaseHandler):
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
        logger.info(f"Offer {original.offer_id} split: copy {copy_id}")
        if not self.db.copy_split_images(original, copy_id):
            self._send_message(
                chat_id, self._t("split_images_failed", chat_id, offer_id=original.offer_id, copy_id=copy_id)
            )
        self._send_message(chat_id, self._t("split_offer_done", chat_id, offer_id=original.offer_id, copy_id=copy_id))
        self.show_split_screen(chat_id, original.offer_id)
        return {"status": "split"}

    def _pending_screen(self, chat_id: int, offer: Offer, status: str) -> dict[str, Any] | None:
        """An offer with a pending split: the split screen again instead of a new split (OS-10)"""
        if not offer.split_pending:
            return None
        self.show_split_screen(chat_id, offer.offer_id)
        return {"status": status}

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
        screen = self._pending_screen(chat_id, offer, "split_screen")
        if screen:
            return screen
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
        screen = self._pending_screen(chat_id, offer, "split_pending")
        if screen:
            return screen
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

    def handle_move_boxes(self, chat_id: int, args: list) -> dict[str, Any]:
        """/move_boxes <offer> <count>: the last ordered boxes and who is in them, with [Confirm] [Cancel] (OS-9).
        On an offer with a pending split the split screen again; then the count may be left out."""
        offer, error = self._offer_from_args(chat_id, args, "usage_move_boxes")
        if error or offer is None:
            return error or {"status": "error"}
        screen = self._pending_screen(chat_id, offer, "split_screen")
        if screen:
            return screen
        error = self._validate_args(args, 2, "usage_move_boxes", chat_id)
        if error:
            return error
        count, error = self._parse_int_arg(args[1], "usage_move_boxes", chat_id)
        if error or count is None:
            return error or {"status": "invalid_format"}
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
        screen = self._pending_screen(chat_id, offer, "split_pending")
        if screen:
            return screen
        _, _, error = self._check_move_boxes(chat_id, offer, count)
        if error:
            return error
        boxes = self.db.get_boxes_by_offer(offer.offer_id)
        orders = self.db.get_orders_by_offer(offer.offer_id)
        result, copy_id = self.db.move_boxes_to_copy(offer, boxes, orders, count)
        return self._after_phase_one(chat_id, offer, result, copy_id)

    # --- the split screen (OS-10) ---------------------------------------------------------------------------

    def _offer_line(self, chat_id: int, offer: Offer, boxes: int, orders: list[Order]) -> str:
        return self._t(
            "split_screen_offer",
            chat_id,
            offer_id=offer.offer_id,
            name=self._escape_html(offer.name),
            price=offer.price_per_unit,
            boxes=boxes,
            customers=len({order.customer_id for order in orders}),
        )

    def _change_lines(self, chat_id: int, state: SplitState) -> str:
        """Per customer the old and the new total, as the customers will see it (N1, N2); at most PREVIEW_LINES"""
        customers = {customer.customer_id: customer for customer in self.db.get_all_customers()}
        rows = sorted(
            ((self._html_customer_name(customers.get(change.customer_id)), change) for change in state.changes()),
            key=lambda row: row[0],
        )
        lines = [
            self._t("split_screen_line", chat_id, name=name, old=change.old_total, new=change.new_total)
            if change.changed
            else self._t("split_screen_line_same", chat_id, name=name, old=change.old_total)
            for name, change in rows[:PREVIEW_LINES]
        ]
        if len(rows) > PREVIEW_LINES:
            lines.append(self._t("split_preview_more", chat_id, count=len(rows) - PREVIEW_LINES))
        return "\n".join(lines)

    def _screen_keyboard(self, chat_id: int, state: SplitState) -> dict[str, Any]:
        rows = []
        for offer in (state.original, state.copy):
            offer_id = offer.offer_id
            rows.append(
                [
                    {
                        "text": self._t("split_edit_name_btn", chat_id, offer_id=offer_id),
                        "callback_data": f"split_edit_name_{offer_id}",
                    },
                    {
                        "text": self._t("split_edit_price_btn", chat_id, offer_id=offer_id),
                        "callback_data": f"split_edit_price_{offer_id}",
                    },
                    {
                        "text": self._t("split_edit_desc_btn", chat_id, offer_id=offer_id),
                        "callback_data": f"split_edit_desc_{offer_id}",
                    },
                ]
            )
        original_offer_id = state.original.offer_id
        rows.append(
            [
                {
                    "text": self._t("split_finish_tell_btn", chat_id),
                    "callback_data": f"split_fin_tell_{original_offer_id}",
                },
                {
                    "text": self._t("split_finish_quiet_btn", chat_id),
                    "callback_data": f"split_fin_quiet_{original_offer_id}",
                },
            ]
        )
        rows.append([{"text": self._t("split_undo_btn", chat_id), "callback_data": f"split_undo_{original_offer_id}"}])
        return {"inline_keyboard": rows}

    def show_split_screen(self, chat_id: int, offer_id: int) -> dict[str, Any]:
        """The split screen of the split of ``offer_id`` (the original or the copy): both offers with their name,
        price, boxes and customers, per customer the old and new total, and the edit buttons"""
        state = self.db.read_split(offer_id)
        if not state or not state.pending:
            return self._send_error(chat_id, "split_not_pending", "not_pending", offer_id=offer_id)
        original_orders = state.involved_original_orders()
        text = self._t(
            "split_screen",
            chat_id,
            original_id=state.original.offer_id,
            copy_id=state.copy.offer_id,
            kind=self._t(f"split_kind_{state.kind}", chat_id),
            original=self._offer_line(chat_id, state.original, len(state.original_box_ids), original_orders),
            copy=self._offer_line(chat_id, state.copy, len(state.copy_boxes), state.involved_copy_orders()),
            lines=self._change_lines(chat_id, state),
        )
        self._send_message(chat_id, text, parse_mode="HTML", reply_markup=self._screen_keyboard(chat_id, state))
        return {"status": "split_screen"}

    def _editable_split(self, chat_id: int, offer_id: int) -> tuple[SplitState | None, dict | None]:
        """The split of the offer, while its offers may still be changed; else the error that was sent (D14)"""
        state = self.db.read_split(offer_id)
        if not state or not state.pending:
            return None, self._send_error(chat_id, "split_not_pending", "not_pending", offer_id=offer_id)
        if state.original.split_finishing:
            return None, self._send_error(chat_id, "split_finishing_no_edit", "finishing", offer_id=offer_id)
        return state, None

    def handle_split_edit_prompt(self, chat_id: int, field: str, offer_id: int) -> dict[str, Any]:
        """✏️ on the split screen: ask for the new name, price or description (a prompt of its own, D14)"""
        state, error = self._editable_split(chat_id, offer_id)
        if error or state is None:
            return error or {"status": "error"}
        offer = state.original if state.original.offer_id == offer_id else state.copy
        edit_type, prompt_key, placeholder_key = EDIT_FIELDS[field]
        EditContextManager(self.db, self._t, self._send_message).store_edit_context(chat_id, edit_type, str(offer_id))
        self._send_message(
            chat_id,
            self._t(prompt_key, chat_id, offer_id=offer_id, name=offer.name, price=offer.price_per_unit),
            reply_markup={"force_reply": True, "input_field_placeholder": self._t(placeholder_key, chat_id)},
        )
        return {"status": "text_input_required"}

    def _save_and_show(self, chat_id: int, state: SplitState, offer_id: int, updates: dict[str, Any]) -> dict:
        """Write the change (no sync, D14) and show the screen again"""
        if not self.db.update_split_offer(state, offer_id, updates):
            self._send_message(chat_id, self._t("split_edit_failed", chat_id, offer_id=offer_id))
            self.show_split_screen(chat_id, offer_id)
            return {"status": "error"}
        logger.info(f"Offer {offer_id} of a split changed: {', '.join(updates)}")
        return self.show_split_screen(chat_id, offer_id)

    def _invalid(self, chat_id: int, offer_id: int, error_key: str) -> dict[str, Any]:
        self._send_message(chat_id, self._t(error_key, chat_id))
        self.show_split_screen(chat_id, offer_id)
        return {"status": "invalid"}

    def _answer_offer_id(self, chat_id: int, entity_id: str) -> tuple[int | None, dict | None]:
        try:
            return int(entity_id), None
        except ValueError:
            return None, self._send_error(chat_id, "split_not_pending", "not_pending", offer_id=entity_id)

    def handle_split_name_answer(self, chat_id: int, entity_id: str, text: str) -> dict[str, Any]:
        """The new name typed after ✏️ Name (prompt split_name)"""
        offer_id, error = self._answer_offer_id(chat_id, entity_id)
        if offer_id is None:
            return error or {"status": "error"}
        state, error = self._editable_split(chat_id, offer_id)
        if state is None:
            return error or {"status": "error"}
        name = clean_offer_name(text)
        if not name:
            return self._invalid(chat_id, offer_id, "split_name_empty")
        valid, error_key = self._validate_offer_name(name)
        if not valid:
            return self._invalid(chat_id, offer_id, error_key)
        return self._save_and_show(chat_id, state, offer_id, {"name": name})

    def handle_split_price_answer(self, chat_id: int, entity_id: str, text: str) -> dict[str, Any]:
        """The new price per unit typed after ✏️ Price (prompt split_price). The orders get it when the split is
        finished (D2, D10)."""
        offer_id, error = self._answer_offer_id(chat_id, entity_id)
        if offer_id is None:
            return error or {"status": "error"}
        state, error = self._editable_split(chat_id, offer_id)
        if state is None:
            return error or {"status": "error"}
        price = parse_price(text)
        if price is None:
            return self._invalid(chat_id, offer_id, "split_price_invalid")
        return self._save_and_show(chat_id, state, offer_id, {"price_per_unit": price})

    def handle_split_description_answer(
        self, chat_id: int, entity_id: str, text: str, entities: list
    ) -> dict[str, Any]:
        """The new description typed after ✏️ Description (prompt split_description); its formatting is kept"""
        offer_id, error = self._answer_offer_id(chat_id, entity_id)
        if offer_id is None:
            return error or {"status": "error"}
        state, error = self._editable_split(chat_id, offer_id)
        if state is None:
            return error or {"status": "error"}
        description = (entities_to_html(text, entities) if entities else text or "").strip()
        if len(description) > MAX_DESCRIPTION:
            return self._invalid(chat_id, offer_id, "description_too_long")
        valid, error_key = self._validate_html_content(description)
        if not valid:
            return self._invalid(chat_id, offer_id, error_key)
        return self._save_and_show(chat_id, state, offer_id, {"description": description})

    # --- finish or cancel (OS-11) ---------------------------------------------------------------------------

    def _customer_message(self, customer, kind: str, change: CustomerChange) -> dict:
        """The message to one customer about the split (N2), in their own language, through _notify_customer (N5:
        guests are skipped). Names of offers are escaped."""
        reader = customer.telegram_user_id if customer.telegram_user_id and customer.telegram_user_id > 0 else None
        lines = "\n".join(
            self._t(
                "split_customer_line",
                reader,
                name=self._escape_html(line.name),
                quantity=line.quantity,
                unit=line.unit_price,
                total=line.total,
            )
            for line in change.lines
        )
        return self._notify_customer(
            customer,
            "split_customer_message",
            parse_mode="HTML",
            old_name=self._escape_html(change.old_name),
            old_quantity=change.old_quantity,
            old_total=change.old_total,
            reason=self._t(f"split_reason_{kind}", reader),
            lines=lines,
            new_total=change.new_total,
        )

    def _tell_customers(self, kind: str, changes: list[CustomerChange]) -> dict[str, list[CustomerChange]]:
        """One message per customer whose name or total changes (N1), after the finish (N3). A failure is logged
        without personal data and stops nothing. Returns the changes per outcome: sent, unchanged, guests, failed."""
        customers = {customer.customer_id: customer for customer in self.db.get_all_customers()}
        outcome: dict[str, list[CustomerChange]] = {"sent": [], "unchanged": [], "guests": [], "failed": []}
        for change in changes:
            customer = customers.get(change.customer_id)
            if not change.changed:
                outcome["unchanged"].append(change)
                continue
            if not customer or customer.is_guest or not customer.telegram_user_id or customer.telegram_user_id < 0:
                outcome["guests"].append(change)
                continue
            try:
                result = self._customer_message(customer, kind, change)
            except Exception as e:
                logger.error(f"Split message to a customer failed: {type(e).__name__}")
                result = {"success": False}
            outcome["sent" if result.get("success") else "failed"].append(change)
        return outcome

    def _send_summary(
        self, chat_id: int, state: SplitState, outcome: dict[str, list[CustomerChange]] | None, changes: list
    ) -> None:
        """The admin's summary (N7): per customer the old and the new total, how many messages went out, and who got
        none (guest, no change, failed). ``outcome`` None: finished without messages."""
        customers = {customer.customer_id: customer for customer in self.db.get_all_customers()}

        def line(change: CustomerChange) -> str:
            name = self._html_customer_name(customers.get(change.customer_id))
            return self._t("split_screen_line", chat_id, name=name, old=change.old_total, new=change.new_total)

        ids = {"original_id": state.original.offer_id, "copy_id": state.copy.offer_id}
        parts = [self._t("split_finished", chat_id, **ids)]
        if outcome is None:
            parts.append(self._t("split_summary_quiet", chat_id))
            parts.append("\n".join(line(change) for change in changes))
        else:
            parts.append(self._t("split_summary_sent", chat_id, count=len(outcome["sent"])))
            for key in ("sent", "unchanged", "guests", "failed"):
                if outcome[key]:
                    title = self._t(f"split_summary_{key}", chat_id) if key != "sent" else ""
                    lines = [line(change) for change in outcome[key]]
                    parts.append("\n".join(([title] if title else []) + lines))
        for message in split_messages(parts):
            self._send_message(chat_id, message, parse_mode="HTML")

    def handle_finish_split(self, chat_id: int, offer_id: int, tell: bool) -> dict[str, Any]:
        """✅ Finish (and tell the customers): every order of the split gets the price of its offer (OS-6), then,
        only for the finish that began it (B9) and when ``tell``, one message per customer with a change (N1-N5),
        and a summary for the admin (N7)"""
        state = self.db.read_split(offer_id)
        if not state or not state.pending:
            return self._send_error(chat_id, "split_not_pending", "not_pending", offer_id=offer_id)
        # Before anything is written: the old totals are the prices as they are now (D2)
        changes = state.changes()
        result = self.db.finish_split(state)
        ids = {"original_id": state.original.offer_id, "copy_id": state.copy.offer_id}
        if result.outcome is SplitWrite.PAYMENT_REQUESTED:
            orders = ", ".join(order.order_id[:8] for order in result.blocking[:5])
            return self._send_error(chat_id, "split_finish_refused_paid", "payment_requested", orders=orders, **ids)
        if result.outcome is SplitWrite.NOT_PENDING:
            return self._send_error(chat_id, "split_not_pending", "not_pending", offer_id=offer_id)
        if result.outcome is not SplitWrite.DONE:
            return self._send_error(chat_id, "split_finish_failed", "changed", **ids)
        logger.info(f"Split of offer {state.original.offer_id} finished (first: {result.first}, tell: {tell})")
        if not result.first:
            # A finish after one that stopped halfway: some prices were new already, so the "was" totals are wrong
            self._send_message(chat_id, self._t("split_finished_again", chat_id, **ids))
            return {"status": "finished"}
        self._send_summary(chat_id, state, self._tell_customers(state.kind, changes) if tell else None, changes)
        return {"status": "finished"}

    def handle_cancel_split(self, chat_id: int, offer_id: int) -> dict[str, Any]:
        """↩️ Cancel the split (D12): back to how it was before, except for the name, price and description. The
        customers were never told, so they are not told now."""
        state = self.db.read_split(offer_id)
        if not state or not state.pending:
            return self._send_error(chat_id, "split_not_pending", "not_pending", offer_id=offer_id)
        result = self.db.cancel_split_as_read(state)
        ids = {"original_id": state.original.offer_id, "copy_id": state.copy.offer_id}
        refusals = {
            SplitWrite.NOT_PENDING: ("split_not_pending", "not_pending"),
            SplitWrite.FINISHING: ("split_cancel_refused_finishing", "finishing"),
            SplitWrite.NOT_ORDERED: ("split_cancel_refused_delivered", "not_ordered"),
        }
        if result is SplitWrite.DONE:
            logger.info(f"Split of offer {state.original.offer_id} cancelled")
            return self._send_success(chat_id, f"split_cancelled_{state.kind}", "cancelled", **ids)
        key, status = refusals.get(result, ("split_cancel_failed", "changed"))
        return self._send_error(chat_id, key, status, offer_id=offer_id, **ids)
