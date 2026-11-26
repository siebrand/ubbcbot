from typing import Any

from handlers.admin.labeling_completion_handler import LabelingCompletionHandler
from handlers.base_handler import BaseHandler
from models.entities import OrderStatus


class LabelingCommands(BaseHandler):
    def __init__(self, db, admin_user_id: int, environment: str, telegram_token: str):
        super().__init__(db, admin_user_id, environment, telegram_token)
        self.completion_handler = LabelingCompletionHandler(db, admin_user_id, environment, telegram_token)

    def handle_process_labeling(self, chat_id: int, user_id: int, args: list[str]) -> dict[str, Any]:
        """Handle /process_labeling command"""
        if not self._is_admin(user_id):
            return self._send_message(chat_id, self._t("admin_only", user_id))

        return self.completion_handler.handle_process_labeling(chat_id, user_id, args)

    # The checklist of a supplier's offers (see BaseBoxWorkflowHandler)
    def handle_checklist_toggle(self, chat_id: int, message_id: int, markup, offer_id: int, supplier_id_short: str):
        return self.completion_handler.handle_checklist_toggle(chat_id, message_id, markup, offer_id, supplier_id_short)

    def handle_checklist_select(
        self, chat_id: int, message_id: int, supplier_id_short: str, everything: bool, markup=None
    ):
        return self.completion_handler.handle_checklist_select(
            chat_id, message_id, supplier_id_short, everything, markup
        )

    def handle_checklist_page(self, chat_id: int, message_id: int, page: int, supplier_id_short: str):
        return self.completion_handler.handle_checklist_page(chat_id, message_id, page, supplier_id_short)

    def handle_checklist_bulk(self, chat_id: int, message_id: int, markup, supplier_id_short: str):
        return self.completion_handler.handle_checklist_bulk(chat_id, message_id, markup, supplier_id_short)

    def handle_checklist_back(self, chat_id: int, message_id: int, markup, supplier_id_short: str):
        return self.completion_handler.handle_checklist_back(chat_id, message_id, markup, supplier_id_short)

    def handle_checklist_confirm(self, chat_id: int, message_id: int, markup, supplier_id_short: str):
        return self.completion_handler.handle_checklist_confirm(chat_id, message_id, markup, supplier_id_short)

    def handle_supplier_selection(self, chat_id: int, supplier_id_short: str) -> dict[str, Any]:
        """Handle supplier selection"""
        return self.completion_handler.handle_supplier_selection(chat_id, supplier_id_short)

    def handle_offer_selection(self, chat_id: int, offer_id: int, supplier_id_short: str) -> dict[str, Any]:
        """Handle offer selection"""
        return self.completion_handler.handle_offer_selection(chat_id, offer_id, supplier_id_short)

    def handle_box_selection(
        self, chat_id: int, box_id_short: str, offer_id: int, supplier_id_short: str
    ) -> dict[str, Any]:
        """Handle box selection"""
        return self.completion_handler.handle_box_selection(chat_id, box_id_short, offer_id, supplier_id_short)

    def handle_labeling_action(
        self, chat_id: int, action: str, box_id_short: str, offer_id: int, supplier_id_short: str
    ) -> dict[str, Any]:
        """Handle labeling completion action"""
        return self.completion_handler.handle_labeling_action(
            chat_id, action, box_id_short, offer_id, supplier_id_short
        )

    def handle_back_navigation(self, chat_id: int, target: str, *args) -> dict[str, Any]:
        """Handle back navigation"""
        return self.completion_handler.handle_back_navigation(chat_id, target, *args)

    def handle_complete_labeling(self, chat_id: int, offer_id: int, supplier_id_short: str) -> dict[str, Any]:
        """Handle complete labeling for all boxes in an offer"""
        return self.completion_handler.handle_complete_labeling(chat_id, offer_id, supplier_id_short)

    def handle_confirm_complete_labeling(self, chat_id: int, offer_id: int, supplier_id_short: str) -> dict[str, Any]:
        """Confirm and execute complete labeling for all boxes"""
        return self.completion_handler.handle_confirm_complete_labeling(chat_id, offer_id, supplier_id_short)

    def handle_finish_labeling(self, chat_id: int, box_id: str) -> dict[str, Any]:
        """Handle finish labeling for a box (legacy method)"""
        # Get all orders for this box that are in READY_FOR_LABELING status
        orders = self.db.get_orders_by_box(box_id)
        ready_orders = [o for o in orders if o.status == OrderStatus.READY_FOR_LABELING.value]

        if not ready_orders:
            self._send_message(chat_id, self._t("no_ready_for_labeling_orders", user_id=chat_id, box_id=box_id[:8]))
            return {"status": "no_orders"}

        # Update all ready orders to LABELING_COMPLETED
        updated_count = 0
        for order in ready_orders:
            if self.db.update_order(order.order_id, {"status": OrderStatus.LABELING_COMPLETED.value}):
                updated_count += 1

        if updated_count > 0:
            self._send_message(
                chat_id,
                self._t("labeling_completed_success", user_id=chat_id, box_id=box_id[:8], updated_count=updated_count),
            )
            return {"status": "success", "updated_count": updated_count}
        else:
            self._send_message(chat_id, self._t("failed_update_orders", user_id=chat_id, box_id=box_id[:8]))
            return {"status": "error"}
