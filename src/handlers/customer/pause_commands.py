"""/pause <days>: a customer stops themselves from ordering for a number of days. /remove_pause <customer> (admin):
the pause ends early.

The pause is the customer's own choice, and only the admin can end it early: a new /pause can make a running pause
longer, never shorter. While paused, handle_create_order refuses every order of the customer (command, button, deep
link) and their BIN rules are left out (not shown, nothing bought), except a subscription: a rule with ABO in it
(``style:abo``) or in its note buys an offer with "(ABO)" in its name (handlers/bin_messages.py, rules_in_force).
Orders the admin places for the customer (/create_order_for, an import) are not stopped.
"""

import logging
import time
from datetime import UTC, datetime
from typing import Any

from handlers.base_handler import BaseHandler
from services.bin_matching import is_subscription
from utils.message_split import split_messages
from utils.timezone import to_cet_string

logger = logging.getLogger()

DAY_SECONDS = 24 * 60 * 60
MAX_PAUSE_DAYS = 30


def running_pause(customer, now: float) -> int | None:
    """When the customer's running pause ends (epoch seconds), or None when they are not paused"""
    return int(customer.paused_until) if customer.paused_until is not None and customer.is_paused(now) else None


def pause_end_text(paused_until: int) -> str:
    """The end of a pause as the customer and the admin read it (CET)"""
    return to_cet_string(datetime.fromtimestamp(int(paused_until), UTC), "%Y-%m-%d %H:%M")


class PauseCommands(BaseHandler):
    def _customer_label(self, customer) -> str:
        """Plain-text label for admin messages: the name plus the short customer ID to tell namesakes apart"""
        name = f"{customer.first_name or ''} {customer.last_name or ''}".strip() or self._t("unknown", user_id=None)
        return f"{name} ({customer.customer_id[:8]})"

    # --- /pause (customers) ---------------------------------------------------------------------------------

    def handle_pause(self, chat_id: int, user_id: int, args: list) -> dict[str, Any]:
        """Handle /pause <days>: ask the customer to confirm that they cannot order for that many days. Answered in
        the private chat, and the button carries the user, so nobody else can confirm it."""
        customer = self.db.get_customer_by_telegram_id(user_id)
        if not customer:
            return self._send_error(chat_id, "must_register", "unauthorized", user_id=user_id)

        now = time.time()
        running = running_pause(customer, now)
        days = self._parse_days(args)
        if days is None:
            text = self._t("pause_usage", user_id, max_days=MAX_PAUSE_DAYS)
            if running is not None:
                text = self._t("pause_running", user_id, until=pause_end_text(running)) + "\n\n" + text
            self._send_message(chat_id, text)
            return {"status": "invalid_args"}

        until = int(now) + days * DAY_SECONDS
        if running is not None and running >= until:
            return self._refuse_shorter(chat_id, user_id, running)

        buttons = [
            [
                {"text": self._t("pause_confirm_btn", user_id), "callback_data": f"pause_ok_{user_id}_{days}"},
                {"text": self._t("cancel", user_id), "callback_data": "cancel_confirmation"},
            ]
        ]
        text = self._t("pause_confirm", user_id, days=days, until=pause_end_text(until))
        self._send_message(chat_id, text, reply_markup={"inline_keyboard": buttons})
        return {"status": "confirmation_required"}

    @staticmethod
    def _parse_days(args: list) -> int | None:
        """The number of days: a whole number from 1 to MAX_PAUSE_DAYS, otherwise None"""
        if len(args) != 1 or not args[0].isdigit():
            return None
        days = int(args[0])
        return days if 1 <= days <= MAX_PAUSE_DAYS else None

    def _refuse_shorter(self, chat_id: int, user_id: int, running: int) -> dict[str, Any]:
        """A pause that ends before the running one: only the admin ends a pause early"""
        self._send_message(chat_id, self._t("pause_already_longer", user_id, until=pause_end_text(running)))
        return {"status": "already_paused"}

    def handle_confirm_pause(self, chat_id: int, user_id: int, button_user: int, days: int) -> dict[str, Any]:
        """The confirm button of /pause (pause_ok_<user>_<days>): only the customer who asked may tap it. The pause
        runs from the tap."""
        if button_user != user_id:
            self._send_message(chat_id, self._t("pause_not_yours", user_id))
            return {"status": "not_yours"}
        if not 1 <= days <= MAX_PAUSE_DAYS:
            self._send_message(chat_id, self._t("pause_usage", user_id, max_days=MAX_PAUSE_DAYS))
            return {"status": "invalid_args"}

        # The sender of every update is read afresh (BotService.process_update), so this is the current pause
        customer = self.db.get_customer_by_telegram_id(user_id)
        if not customer:
            return self._send_error(chat_id, "must_register", "unauthorized", user_id=user_id)

        now = time.time()
        until = int(now) + days * DAY_SECONDS
        running = running_pause(customer, now)
        if running is not None and running >= until:
            return self._refuse_shorter(chat_id, user_id, running)

        if not self.db.update_customer(customer.customer_id, {"paused_until": until}):
            self._send_message(chat_id, self._t("pause_failed", user_id))
            return {"status": "error"}

        logger.info(f"Customer {customer.customer_id} paused ordering for {days} days")
        self._send_message(chat_id, self._t("pause_done", user_id, until=pause_end_text(until)))
        if not self._is_admin(user_id):
            admin = self.admin_user_id
            note = self._t(
                "pause_admin_note", admin, label=self._customer_label(customer), until=pause_end_text(until), days=days
            )
            self._send_message(admin, note)
        return {"status": "success"}

    # --- /list_pause (admin) --------------------------------------------------------------------------------

    def handle_list_pause(self, chat_id: int) -> dict[str, Any]:
        """Handle /list_pause: every customer with a running pause, the one that ends first on top: name, username and
        short ID, until when and how many days are left, and what their BIN rules do (a subscription still buys). A
        button per customer ends the pause (after a confirmation, as /remove_pause)."""
        now = time.time()
        paused = sorted(
            (c for c in self.validator.load_customers() if c.is_paused(now)), key=lambda c: int(c.paused_until)
        )
        if not paused:
            self._send_message(chat_id, self._t("list_pause_none", chat_id))
            return {"status": "success", "paused": 0}

        rules = self.db.list_bin_rules() or []
        blocks = [self._t("list_pause_header", chat_id, count=len(paused))]
        buttons = []
        for customer in paused:
            until = int(customer.paused_until)
            days_left = -(-(until - int(now)) // DAY_SECONDS)  # whole days, rounded up
            username = f"@{customer.username}, " if customer.username else ""
            name = f"{customer.first_name or ''} {customer.last_name or ''}".strip() or self._t("unknown", chat_id)
            lines = [
                f"• {name} ({username}{customer.customer_id[:8]})",
                "  " + self._t("list_pause_until", chat_id, until=pause_end_text(until), days=days_left),
            ]
            own = [rule for rule in rules if rule.customer_id == customer.customer_id]
            subscriptions = sum(1 for rule in own if is_subscription(rule))
            if own:
                lines.append(
                    "  " + self._t("list_pause_bin", chat_id, active=subscriptions, stopped=len(own) - subscriptions)
                )
            blocks.append("\n".join(lines))
            buttons.append([{"text": f"▶️ {name}", "callback_data": f"unpause_select_{customer.customer_id}"}])

        messages = split_messages(blocks)
        for message in messages[:-1]:
            self._send_message(chat_id, message)
        self._send_message(chat_id, messages[-1], reply_markup={"inline_keyboard": buttons})
        return {"status": "success", "paused": len(paused)}

    # --- /remove_pause (admin) ------------------------------------------------------------------------------

    def handle_remove_pause(self, chat_id: int, args: list) -> dict[str, Any]:
        """Handle /remove_pause <customer>: of the paused customers, the one meant (a list of buttons when the name
        matches more than one), then a confirmation"""
        if not args:
            self._send_message(chat_id, self._t("usage_remove_pause", chat_id))
            return {"status": "invalid_args"}

        now = time.time()
        customer, error = self._find_customer_with_disambiguation(
            " ".join(args),
            chat_id,
            "unpause_select",
            only=lambda candidate: candidate.is_paused(now),
            not_found_key="remove_pause_not_found",
        )
        if error:
            return error
        return self._ask_remove_pause(chat_id, customer)

    def handle_remove_pause_select(self, chat_id: int, customer_id: str) -> dict[str, Any]:
        """The customer picked from the list of /remove_pause"""
        customer = self.db.get_customer(customer_id)
        if not customer:
            self._send_message(chat_id, self._t("user_not_found", chat_id, identifier=customer_id))
            return {"status": "user_not_found"}
        return self._ask_remove_pause(chat_id, customer)

    def _ask_remove_pause(self, chat_id: int, customer) -> dict[str, Any]:
        label = self._customer_label(customer)
        running = running_pause(customer, time.time())
        if running is None:
            self._send_message(chat_id, self._t("remove_pause_not_paused", chat_id, label=label))
            return {"status": "not_paused"}
        buttons = [
            [
                {"text": self._t("remove_pause_btn", chat_id), "callback_data": f"unpause_ok_{customer.customer_id}"},
                {"text": self._t("cancel", chat_id), "callback_data": "cancel_action"},
            ]
        ]
        text = self._t("remove_pause_confirm", chat_id, label=label, until=pause_end_text(running))
        self._send_message(chat_id, text, reply_markup={"inline_keyboard": buttons})
        return {"status": "confirmation_required"}

    def handle_confirm_remove_pause(self, chat_id: int, customer_id: str) -> dict[str, Any]:
        """The confirm button of /remove_pause: the pause ends now, and the customer is told"""
        customer = self.db.get_customer(customer_id)
        if not customer:
            self._send_message(chat_id, self._t("user_not_found", chat_id, identifier=customer_id))
            return {"status": "user_not_found"}
        label = self._customer_label(customer)
        if running_pause(customer, time.time()) is None:
            self._send_message(chat_id, self._t("remove_pause_not_paused", chat_id, label=label))
            return {"status": "not_paused"}

        if not self.db.update_customer(customer.customer_id, {"paused_until": None}):
            self._send_message(chat_id, self._t("remove_pause_failed", chat_id, label=label))
            return {"status": "error"}

        logger.info(f"Admin removed the pause of customer {customer.customer_id}")
        self._notify_customer(customer, "pause_removed_customer")
        self._send_message(chat_id, self._t("remove_pause_done", chat_id, label=label))
        return {"status": "success"}
