"""/feedback for the admin: the bug reports and ideas of customers, newest first, each with a 🗑 that removes it.
The text is escaped in every message and never logged."""

import logging
from typing import Any

from handlers.base_handler import BaseHandler
from models.entities import Feedback, FeedbackKind
from utils.pagination import PaginationUtils
from utils.timezone import to_cet_string

logger = logging.getLogger()

FEEDBACK_PER_PAGE = 4  # a text is at most 800 characters (handlers/customer/feedback_commands.py); a message 4096
ICONS = {FeedbackKind.BUG.value: "🐞", FeedbackKind.IDEA.value: "💡"}


class AdminFeedbackCommands(BaseHandler):
    def handle_feedback(self, chat_id: int, args: list | None = None) -> dict[str, Any]:
        """Handle /feedback: all bug reports and ideas, newest first"""
        return self.handle_feedback_page(chat_id, 1)

    def handle_feedback_page(self, chat_id: int, page: int, prefix: str = "") -> dict[str, Any]:
        """A page of /feedback (page_feedback_<page>). A page past the end (after a removal) is the last one."""
        found = self.db.list_feedback()
        if found is None:
            self._send_message(chat_id, prefix + self._t("feedback_read_failed", chat_id), parse_mode="HTML")
            return {"status": "error"}
        if not found:
            self._send_message(chat_id, prefix + self._t("feedback_empty", chat_id), parse_mode="HTML")
            return {"status": "success", "feedback": 0}

        total_pages = (len(found) + FEEDBACK_PER_PAGE - 1) // FEEDBACK_PER_PAGE
        page = min(max(page, 1), total_pages)
        page_items, _ = PaginationUtils.paginate_list(list(enumerate(found, 1)), page, FEEDBACK_PER_PAGE)

        parts = [self._t("feedback_header", chat_id, count=len(found))]
        buttons = []
        for number, feedback in page_items:
            parts.append(self._feedback_entry(number, feedback, chat_id))
            buttons.append({"text": f"🗑 {number}", "callback_data": f"feedback_remove_{feedback.feedback_id}_{page}"})
        parts.append(self._t("feedback_footer", chat_id))

        pages = PaginationUtils.build_pagination_keyboard(page, total_pages, "feedback")
        keyboard = {"inline_keyboard": [buttons] + pages["inline_keyboard"]}
        self._send_message(chat_id, prefix + "\n\n".join(parts), parse_mode="HTML", reply_markup=keyboard)
        return {"status": "success", "feedback": len(found), "page": page}

    def _feedback_entry(self, number: int, feedback: Feedback, reader: int) -> str:
        """1. 🐞 <b>Name</b> · 2026-12-01 14:05, and the text on the next line"""
        customer = self.db.get_customer(feedback.customer_id)
        name = self._html_customer_name(customer) if customer else self._t("feedback_unknown_customer", reader)
        icon = ICONS.get(feedback.kind, "•")
        when = to_cet_string(feedback.created_at, "%Y-%m-%d %H:%M")
        return f"{number}. {icon} <b>{name}</b> · {when}\n{self._escape_html(feedback.text)}"

    def handle_remove_feedback(self, chat_id: int, feedback_id: str, page: int = 1) -> dict[str, Any]:
        """🗑 under /feedback (feedback_remove_<feedback_id>_<page>): remove it, then the same page again"""
        if not self.db.get_feedback(feedback_id):
            return self.handle_feedback_page(chat_id, page, self._t("feedback_not_found", chat_id) + "\n\n")
        if not self.db.delete_feedback(feedback_id):
            return self.handle_feedback_page(chat_id, page, self._t("feedback_remove_failed", chat_id) + "\n\n")
        logger.info(f"Feedback {feedback_id} removed by the admin")
        self.handle_feedback_page(chat_id, page, self._t("feedback_removed", chat_id) + "\n\n")
        return {"status": "success"}
