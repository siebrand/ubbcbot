from typing import Any

from handlers.admin.wholesale_delivery_handler import WholesaleDeliveryHandler
from handlers.base_handler import BaseHandler


class WholesaleDeliveryCommands(BaseHandler):
    def __init__(self, db, admin_user_id: int, environment: str, telegram_token: str):
        super().__init__(db, admin_user_id, environment, telegram_token)
        self.delivery_handler = WholesaleDeliveryHandler(db, admin_user_id, environment, telegram_token)

    def handle_process_delivery(self, chat_id: int, user_id: int, args: list[str]) -> dict[str, Any]:
        """Handle /wholesale_delivery command"""
        if not self._is_admin(user_id):
            return self._send_message(chat_id, self._t("admin_only", user_id))

        return self.delivery_handler.handle_process_delivery(chat_id, user_id, args)

    def handle_incomplete_delivery_reply(
        self, chat_id: int, user_id: int, text: str, context_data: str
    ) -> dict[str, Any]:
        """Handle reply for incomplete delivery quantity input"""
        if not self._is_admin(user_id):
            return self._send_message(chat_id, self._t("admin_only", user_id))

        return self.delivery_handler.handle_incomplete_delivery_reply(chat_id, text, context_data)

    # The checklist of a supplier's offers (see BaseBoxWorkflowHandler)
    def handle_checklist_toggle(self, chat_id: int, message_id: int, markup, offer_id: int, supplier_id: str):
        return self.delivery_handler.handle_checklist_toggle(chat_id, message_id, markup, offer_id, supplier_id)

    def handle_checklist_select(self, chat_id: int, message_id: int, supplier_id: str, everything: bool, markup=None):
        return self.delivery_handler.handle_checklist_select(chat_id, message_id, supplier_id, everything, markup)

    def handle_checklist_page(self, chat_id: int, message_id: int, page: int, supplier_id: str):
        return self.delivery_handler.handle_checklist_page(chat_id, message_id, page, supplier_id)

    def handle_checklist_bulk(self, chat_id: int, message_id: int, markup, supplier_id: str):
        return self.delivery_handler.handle_checklist_bulk(chat_id, message_id, markup, supplier_id)

    def handle_checklist_back(self, chat_id: int, message_id: int, markup, supplier_id: str):
        return self.delivery_handler.handle_checklist_back(chat_id, message_id, markup, supplier_id)

    def handle_checklist_confirm(self, chat_id: int, message_id: int, markup, supplier_id: str):
        return self.delivery_handler.handle_checklist_confirm(chat_id, message_id, markup, supplier_id)

    def handle_supplier_selection(self, chat_id: int, supplier_id: str) -> dict[str, Any]:
        """Handle supplier selection"""
        return self.delivery_handler.handle_supplier_selection(chat_id, supplier_id)

    def handle_offer_selection(self, chat_id: int, offer_id: int, supplier_id: str) -> dict[str, Any]:
        """Handle offer selection"""
        return self.delivery_handler.handle_offer_selection(chat_id, offer_id, supplier_id)

    def handle_box_selection(self, chat_id: int, box_id: str, offer_id: int, supplier_id: str) -> dict[str, Any]:
        """Handle box selection"""
        return self.delivery_handler.handle_box_selection(chat_id, box_id, offer_id, supplier_id)

    def handle_delivery_action(
        self, chat_id: int, action: str, box_id: str, offer_id: int, supplier_id: str
    ) -> dict[str, Any]:
        """Handle delivery action"""
        return self.delivery_handler.handle_delivery_action(chat_id, action, box_id, offer_id, supplier_id)

    def handle_partial_action(self, chat_id: int, action: str, box_id: str, received_units: int) -> dict[str, Any]:
        """Handle partial delivery action"""
        return self.delivery_handler.handle_partial_action(chat_id, action, box_id, received_units)

    def handle_back_navigation(self, chat_id: int, target: str, *args) -> dict[str, Any]:
        """Handle back navigation"""
        return self.delivery_handler.handle_back_navigation(chat_id, target, *args)

    def handle_complete_delivery(self, chat_id: int, offer_id: int, supplier_id: str) -> dict[str, Any]:
        """Handle complete delivery"""
        return self.delivery_handler.handle_complete_delivery(chat_id, offer_id, supplier_id)

    def handle_confirm_complete_delivery(self, chat_id: int, offer_id: int, supplier_id: str) -> dict[str, Any]:
        """Handle confirm complete delivery"""
        return self.delivery_handler.handle_confirm_complete_delivery(chat_id, offer_id, supplier_id)

    def handle_revert_delivery(self, chat_id: int, args: list[str]) -> dict[str, Any]:
        """/revert_delivery <offer>: ask to set a delivery back to waiting for the wholesaler"""
        return self.delivery_handler.handle_revert_delivery(chat_id, args)

    def handle_confirm_revert_delivery(self, chat_id: int, offer_id: int) -> dict[str, Any]:
        """Set the delivery of the offer back to waiting for the wholesaler"""
        return self.delivery_handler.handle_confirm_revert_delivery(chat_id, offer_id)
