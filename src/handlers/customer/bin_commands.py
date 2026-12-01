"""BIN ("buy it now") for customers: /bin lists your rules, /bin_add adds one, 🗑 removes one.

A rule buys every offer that matches it when the offer is published (services/bin_matching.py). Rule text and notes
are free text: they are escaped in every message and never logged.
"""

import logging
import os
from typing import Any

from handlers.bin_messages import BinMessages
from models.entities import BinRule
from services.bin_rule_parser import BinRuleError, parse

logger = logging.getLogger()


class CustomerBinCommands(BinMessages):
    # --- /bin_help ----------------------------------------------------------------------------------------

    def handle_bin_help(self, chat_id: int, user_id: int, args: list | None = None) -> dict[str, Any]:
        """Handle /bin_help: a link to the help page (Dutch, like the privacy statement)"""
        url = os.environ.get("BIN_HELP_URL", "")
        self._send_message(chat_id, self._t("bin_help_info", user_id, url=url), parse_mode="HTML")
        return {"status": "success"}

    def _help_link(self, reader: int) -> str:
        """The link to the help page, to end a message with; nothing while the URL is not known yet"""
        url = os.environ.get("BIN_HELP_URL")
        return "\n\n" + self._t("bin_help_link", reader, url=url) if url else ""

    # --- /bin ---------------------------------------------------------------------------------------------

    def handle_bin(self, chat_id: int, user_id: int, args: list | None = None) -> dict[str, Any]:
        """Handle /bin: your rules, each with a 🗑 button"""
        customer = self._own_customer(chat_id, user_id)
        if not customer:
            return {"status": "not_found"}
        return self._send_rule_list(chat_id, user_id, customer)

    def _send_rule_list(self, chat_id: int, user_id: int, customer, prefix: str = "") -> dict[str, Any]:
        rules = self.db.list_bin_rules_by_customer(customer.customer_id)
        if rules is None:
            self._send_message(chat_id, prefix + self._t("bin_read_failed", user_id), parse_mode="HTML")
            return {"status": "error"}
        if not rules:
            text = prefix + self._t("bin_list_empty", user_id) + "\n\n" + self._t("bin_usage", user_id)
            self._send_message(chat_id, text + self._help_link(user_id), parse_mode="HTML")
            return {"status": "success", "rules": 0}

        lines = [self._t("bin_list_header", user_id, count=len(rules))]
        buttons = []
        for number, rule in enumerate(rules, 1):
            lines.append(self.rule_line(number, rule, user_id))
            buttons.append({"text": f"🗑 {number}", "callback_data": f"bin_remove_{rule.rule_id}"})
        lines.append(self._t("bin_list_footer", user_id))
        keyboard = {"inline_keyboard": self.remove_keyboard(buttons)}
        text = prefix + "\n\n".join(lines) + self._help_link(user_id)
        self._send_message(chat_id, text, parse_mode="HTML", reply_markup=keyboard)
        return {"status": "success", "rules": len(rules)}

    # --- /bin_add -----------------------------------------------------------------------------------------

    def handle_bin_add(self, chat_id: int, user_id: int, args: list) -> dict[str, Any]:
        """Handle /bin_add <rule>: save it, and answer with the rule as understood and what it would have bought"""
        if not args:
            self._send_message(chat_id, self._t("bin_usage", user_id) + self._help_link(user_id), parse_mode="HTML")
            return {"status": "usage"}
        customer = self._own_customer(chat_id, user_id)
        if not customer:
            return {"status": "not_found"}

        rule = parse(" ".join(args))
        if isinstance(rule, BinRuleError):
            message = self.rule_error_message(rule, user_id) + self._help_link(user_id)
            self._send_message(chat_id, message, parse_mode="HTML")
            return {"status": "invalid_rule"}

        rule.customer_id = customer.customer_id
        rule.created_by = "customer"
        if not self.db.create_bin_rule(rule):
            self._send_message(chat_id, self._t("bin_save_failed", user_id), parse_mode="HTML")
            return {"status": "error"}

        logger.info(f"BIN rule {rule.rule_id} added by its customer")
        self._send_message(chat_id, self.rule_added_message(rule, user_id), parse_mode="HTML")
        return {"status": "success", "rule_id": rule.rule_id}

    def rule_added_message(self, rule: BinRule, reader: int) -> str:
        """The rule as understood, the recent offers it would have bought, and a hint when a word is a style"""
        parts = [self._t("bin_added", reader), self.rule_summary(rule, reader), *self.preview_parts(rule, reader)]
        return "\n\n".join(parts)

    # --- 🗑 -----------------------------------------------------------------------------------------------

    def handle_remove_rule(self, chat_id: int, user_id: int, rule_id: str) -> dict[str, Any]:
        """🗑 under /bin (bin_remove_<rule_id>). Button data is client-supplied: only the customer's own rule is
        removed (the admin may remove any); anyone else's or an unknown rule is "not found". Then the list again."""
        customer = self._own_customer(chat_id, user_id)
        if not customer:
            return {"status": "not_found"}

        rule = self.db.get_bin_rule(rule_id)
        if not rule or (rule.customer_id != customer.customer_id and not self._is_admin(user_id)):
            prefix = self._t("bin_rule_not_found", user_id) + "\n\n"
            self._send_rule_list(chat_id, user_id, customer, prefix)
            return {"status": "rule_not_found"}

        if not self.db.delete_bin_rule(rule.rule_id):
            prefix = self._t("bin_remove_failed", user_id) + "\n\n"
            self._send_rule_list(chat_id, user_id, customer, prefix)
            return {"status": "error"}

        logger.info(f"BIN rule {rule.rule_id} removed")
        prefix = (
            self._t("bin_rule_removed", user_id, quantity=rule.quantity, rule=self._escape_html(rule.text)) + "\n\n"
        )
        self._send_rule_list(chat_id, user_id, customer, prefix)
        return {"status": "success"}

    def _own_customer(self, chat_id: int, user_id: int):
        customer = self.db.get_customer_by_telegram_id(user_id)
        if not customer:
            self._send_message(chat_id, self._t("customer_not_found", user_id))
        return customer
