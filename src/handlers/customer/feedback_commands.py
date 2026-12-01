"""Bug reports and ideas: /bug <text> and /idea <text>. Saved for the admin (who reads them with /feedback and gets a
notice of each one); the customer cannot read them back.

The text is free text typed by people. It is cleaned (control and invisible formatting characters are removed, so it
cannot break or disguise a message), limited in length, escaped in every HTML message and never logged.
"""

import logging
import unicodedata
from datetime import UTC, datetime, timedelta
from typing import Any

from handlers.base_handler import BaseHandler
from models.entities import Feedback, FeedbackKind

logger = logging.getLogger()

MAX_LENGTH = 800  # characters: /feedback lists a few to a page and a Telegram message holds 4096
MAX_PER_DAY = 5  # per customer, in the last 24 hours (the admin has no limit)

# Format characters that are kept: the zero-width (non-)joiner is part of emoji and some scripts
_KEPT_FORMAT_CHARACTERS = {"‌", "‍"}
# Control, format (such as right-to-left overrides), surrogate, private use and unassigned characters
_REMOVED_CATEGORIES = {"Cc", "Cf", "Cs", "Co", "Cn"}


def clean_text(text: str) -> str:
    """The text without characters that could break or disguise a message, and without whitespace around it"""
    kept = (
        character
        for character in text
        if character in _KEPT_FORMAT_CHARACTERS or unicodedata.category(character) not in _REMOVED_CATEGORIES
    )
    return "".join(kept).strip()


class CustomerFeedbackCommands(BaseHandler):
    def handle_bug(self, chat_id: int, user_id: int, args: list) -> dict[str, Any]:
        """Handle /bug <text>: report something that does not work"""
        return self._submit(chat_id, user_id, args, FeedbackKind.BUG)

    def handle_idea(self, chat_id: int, user_id: int, args: list) -> dict[str, Any]:
        """Handle /idea <text>: suggest a feature or an improvement"""
        return self._submit(chat_id, user_id, args, FeedbackKind.IDEA)

    def _submit(self, chat_id: int, user_id: int, args: list, kind: FeedbackKind) -> dict[str, Any]:
        text = clean_text(" ".join(args or []))
        if not text:
            self._send_message(chat_id, self._t(f"feedback_{kind.value}_usage", user_id))
            return {"status": "usage"}
        if len(text) > MAX_LENGTH:
            self._send_message(chat_id, self._t("feedback_too_long", user_id, max=MAX_LENGTH, length=len(text)))
            return {"status": "too_long"}

        customer = self.db.get_customer_by_telegram_id(user_id)
        if not customer:
            self._send_message(chat_id, self._t("customer_not_found", user_id))
            return {"status": "not_found"}

        if not self._is_admin(user_id):
            earlier = self.db.list_feedback_by_customer(customer.customer_id)
            if earlier is None:
                self._send_message(chat_id, self._t("feedback_save_failed", user_id))
                return {"status": "error"}
            since = datetime.now(UTC) - timedelta(days=1)
            if sum(1 for feedback in earlier if feedback.created_at > since) >= MAX_PER_DAY:
                self._send_message(chat_id, self._t("feedback_limit", user_id, max=MAX_PER_DAY))
                return {"status": "limit"}

        feedback = Feedback(customer_id=customer.customer_id, kind=kind.value, text=text)
        if not self.db.create_feedback(feedback):
            self._send_message(chat_id, self._t("feedback_save_failed", user_id))
            return {"status": "error"}

        logger.info(f"Feedback {feedback.feedback_id} ({kind.value}) saved")
        if not self._is_admin(user_id):
            self._tell_admin(customer, feedback)
        self._send_message(chat_id, self._t(f"feedback_{kind.value}_thanks", user_id))
        return {"status": "success", "feedback_id": feedback.feedback_id}

    def _tell_admin(self, customer, feedback: Feedback) -> None:
        """A notice to the admin with the text, escaped. A failure does not affect the customer: it is saved."""
        text = self._t(
            f"feedback_admin_notice_{feedback.kind}",
            self.admin_user_id,
            name=self._html_customer_name(customer),
            text=self._escape_html(feedback.text),
        )
        self._send_message(self.admin_user_id, text, parse_mode="HTML")
