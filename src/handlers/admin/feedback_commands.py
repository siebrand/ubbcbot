"""/feedback for the admin: the bug reports and ideas of customers, newest first. Each open one has three buttons:
✅ done (the customer is thanked), 🚫 rejected (the customer is told) and 🗑 delete (silent, permanent). Closed ones
stay until they are deleted; /feedback all lists them too, with only the 🗑. The text is escaped in every message and
never logged."""

import logging
from typing import Any

from handlers.base_handler import BaseHandler
from models.entities import Feedback, FeedbackKind, FeedbackStatus
from utils.pagination import PaginationUtils
from utils.timezone import to_cet_string

logger = logging.getLogger()

FEEDBACK_PER_PAGE = 4  # a text is at most 800 characters (handlers/customer/feedback_commands.py); a message 4096
QUOTE_LENGTH = 100  # characters of the text quoted in the message to the customer
ICONS = {FeedbackKind.BUG.value: "🐞", FeedbackKind.IDEA.value: "💡"}
STATUS_ICONS = {FeedbackStatus.DONE.value: "✅", FeedbackStatus.REJECTED.value: "🚫"}
ALL = "all"  # /feedback all: the closed ones too
ALL_SUFFIX = "_a"  # at the end of a button of the "all" list, so the same list is sent again after the action


class AdminFeedbackCommands(BaseHandler):
    def handle_feedback(self, chat_id: int, args: list | None = None) -> dict[str, Any]:
        """Handle /feedback [all]: the open bug reports and ideas (with all: the closed ones too), newest first"""
        show_all = bool(args and args[0].lower() == ALL)
        return self.handle_feedback_page(chat_id, 1, show_all)

    def handle_feedback_page(self, chat_id: int, page: int, show_all: bool = False, prefix: str = "") -> dict[str, Any]:
        """A page of /feedback (page_feedback_<page>, page_feedback_all_<page>). A page past the end (after an
        action) is the last one."""
        found = self.db.list_feedback()
        if found is None:
            self._send_message(chat_id, prefix + self._t("feedback_read_failed", chat_id), parse_mode="HTML")
            return {"status": "error"}
        if not show_all:
            found = [feedback for feedback in found if feedback.status == FeedbackStatus.OPEN.value]
        if not found:
            empty = "feedback_empty_all" if show_all else "feedback_empty"
            self._send_message(chat_id, prefix + self._t(empty, chat_id), parse_mode="HTML")
            return {"status": "success", "feedback": 0}

        total_pages = (len(found) + FEEDBACK_PER_PAGE - 1) // FEEDBACK_PER_PAGE
        page = min(max(page, 1), total_pages)
        page_items, _ = PaginationUtils.paginate_list(list(enumerate(found, 1)), page, FEEDBACK_PER_PAGE)

        header = "feedback_header_all" if show_all else "feedback_header"
        parts = [self._t(header, chat_id, count=len(found))]
        rows = []
        list_page = f"{page}{ALL_SUFFIX}" if show_all else str(page)  # where the buttons lead back to
        for number, feedback in page_items:
            parts.append(self._feedback_entry(number, feedback, chat_id))
            fid = feedback.feedback_id
            row = []
            if feedback.status == FeedbackStatus.OPEN.value:
                row.append({"text": f"✅ {number}", "callback_data": f"feedback_done_{fid}_{list_page}"})
                row.append({"text": f"🚫 {number}", "callback_data": f"feedback_reject_{fid}_{list_page}"})
            row.append({"text": f"🗑 {number}", "callback_data": f"feedback_remove_{fid}_{list_page}"})
            rows.append(row)
        parts.append(self._t("feedback_footer", chat_id))

        pages = PaginationUtils.build_pagination_keyboard(page, total_pages, "feedback", ALL if show_all else "")
        keyboard = {"inline_keyboard": rows + pages["inline_keyboard"]}
        self._send_message(chat_id, prefix + "\n\n".join(parts), parse_mode="HTML", reply_markup=keyboard)
        return {"status": "success", "feedback": len(found), "page": page}

    def _feedback_entry(self, number: int, feedback: Feedback, reader: int) -> str:
        """1. 🐞 <b>Name</b> · 2026-12-01 14:05, a ✅ or 🚫 when closed, and the text on the next line"""
        customer = self.db.get_customer(feedback.customer_id)
        name = self._html_customer_name(customer) if customer else self._t("feedback_unknown_customer", reader)
        icon = ICONS.get(feedback.kind, "•")
        when = to_cet_string(feedback.created_at, "%Y-%m-%d %H:%M")
        closed = f" · {STATUS_ICONS[feedback.status]}" if feedback.status in STATUS_ICONS else ""
        return f"{number}. {icon} <b>{name}</b> · {when}{closed}\n{self._escape_html(feedback.text)}"

    # --- the buttons ----------------------------------------------------------------------------------------

    def handle_close_feedback(
        self, chat_id: int, feedback_id: str, status: str, page: int = 1, show_all: bool = False
    ) -> dict[str, Any]:
        """✅ (feedback_done_<id>_<page>) or 🚫 (feedback_reject_<id>_<page>): close it and tell the customer, then
        the same page again. Only open feedback is closed, once: a second tap tells the customer nothing."""
        feedback = self.db.get_feedback(feedback_id)
        if not feedback:
            return self.handle_feedback_page(chat_id, page, show_all, self._t("feedback_not_found", chat_id) + "\n\n")
        outcome = self.db.close_feedback(feedback_id, status)
        if outcome == "not_open":
            prefix = self._t("feedback_already_closed", chat_id) + "\n\n"
            return self.handle_feedback_page(chat_id, page, show_all, prefix)
        if outcome != "closed":
            prefix = self._t("feedback_close_failed", chat_id) + "\n\n"
            return self.handle_feedback_page(chat_id, page, show_all, prefix)

        logger.info(f"Feedback {feedback_id} closed as {status} by the admin")
        told = self._tell_customer(feedback, status)
        key = f"feedback_closed_{status}" if told else f"feedback_closed_{status}_not_told"
        self.handle_feedback_page(chat_id, page, show_all, self._t(key, chat_id) + "\n\n")
        return {"status": "success", "customer_told": told}

    def _tell_customer(self, feedback: Feedback, status: str) -> bool:
        """The customer's report or idea (the start of it), and what became of it, in their own language"""
        customer = self.db.get_customer(feedback.customer_id)
        if not customer or customer.telegram_user_id == self.admin_user_id:
            return False
        quote = feedback.text if len(feedback.text) <= QUOTE_LENGTH else feedback.text[:QUOTE_LENGTH].rstrip() + "…"
        key = f"feedback_customer_{feedback.kind}_{status}"
        result = self._notify_customer(customer, key, parse_mode="HTML", text=self._escape_html(quote))
        return bool(result.get("success"))

    def handle_remove_feedback(
        self, chat_id: int, feedback_id: str, page: int = 1, show_all: bool = False
    ) -> dict[str, Any]:
        """🗑 (feedback_remove_<id>_<page>): delete it for good, silently, then the same page again"""
        if not self.db.get_feedback(feedback_id):
            return self.handle_feedback_page(chat_id, page, show_all, self._t("feedback_not_found", chat_id) + "\n\n")
        if not self.db.delete_feedback(feedback_id):
            prefix = self._t("feedback_remove_failed", chat_id) + "\n\n"
            return self.handle_feedback_page(chat_id, page, show_all, prefix)
        logger.info(f"Feedback {feedback_id} removed by the admin")
        self.handle_feedback_page(chat_id, page, show_all, self._t("feedback_removed", chat_id) + "\n\n")
        return {"status": "success"}
