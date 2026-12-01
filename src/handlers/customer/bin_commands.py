"""BIN ("buy it now") for customers: /bin lists your rules, /bin_add adds one, 🗑 removes one.

A rule buys every offer that matches it when the offer is published (services/bin_matching.py). Rule text and notes
are free text: they are escaped in every message and never logged.
"""

import logging
import os
from typing import Any

from handlers.bin_messages import RULES_PER_PAGE, BinMessages
from models.entities import BinRule
from services.bin_rule_parser import BinRuleError, parse
from utils.pagination import PaginationUtils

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
        """Handle /bin: your rules, RULES_PER_PAGE to a page, each with a 🗑 button"""
        return self.handle_bin_page(chat_id, user_id, 1)

    def handle_bin_page(self, chat_id: int, user_id: int, page: int) -> dict[str, Any]:
        """A page of /bin (page_bin_<page>). Always the rules of the user who taps: the button carries no customer."""
        customer = self._own_customer(chat_id, user_id)
        if not customer:
            return {"status": "not_found"}
        return self._send_rule_list(chat_id, user_id, customer, page=page)

    def _send_rule_list(self, chat_id: int, user_id: int, customer, prefix: str = "", page: int = 1) -> dict[str, Any]:
        rules = self.db.list_bin_rules_by_customer(customer.customer_id)
        if rules is None:
            self._send_message(chat_id, prefix + self._t("bin_read_failed", user_id), parse_mode="HTML")
            return {"status": "error"}
        if not rules:
            text = prefix + self._t("bin_list_empty", user_id) + "\n\n" + self._t("bin_usage", user_id)
            self._send_message(chat_id, text + self._help_link(user_id), parse_mode="HTML")
            return {"status": "success", "rules": 0}

        # Numbered over all pages; a page past the end (after a removal) is the last one
        total_pages = (len(rules) + RULES_PER_PAGE - 1) // RULES_PER_PAGE
        page = min(max(page, 1), total_pages)
        page_items, _ = PaginationUtils.paginate_list(list(enumerate(rules, 1)), page, RULES_PER_PAGE)

        lines = [self._t("bin_list_header", user_id, count=len(rules))]
        buttons = []
        for number, rule in page_items:
            lines.append(self.rule_line(number, rule, user_id))
            buttons.append({"text": f"🗑 {number}", "callback_data": f"bin_remove_{rule.rule_id}_{page}"})
        lines.append(self._t("bin_list_footer", user_id))
        pages = PaginationUtils.build_pagination_keyboard(page, total_pages, "bin")
        keyboard = {"inline_keyboard": self.remove_keyboard(buttons) + pages["inline_keyboard"]}
        text = prefix + "\n\n".join(lines) + self._help_link(user_id)
        self._send_message(chat_id, text, parse_mode="HTML", reply_markup=keyboard)
        return {"status": "success", "rules": len(rules), "page": page}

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
        self._tell_admin("bin_admin_notice_added", user_id, customer, rule)
        self._send_message(chat_id, self.rule_added_message(rule, user_id), parse_mode="HTML")
        return {"status": "success", "rule_id": rule.rule_id}

    def rule_added_message(self, rule: BinRule, reader: int) -> str:
        """The rule as understood, the recent offers it would have bought, and a hint when a word is a style"""
        parts = [self._t("bin_added", reader), self.rule_summary(rule, reader), *self.preview_parts(rule, reader)]
        return "\n\n".join(parts)

    # --- 🗑 -----------------------------------------------------------------------------------------------

    def handle_remove_rule(self, chat_id: int, user_id: int, rule_id: str, page: int = 1) -> dict[str, Any]:
        """🗑 under /bin (bin_remove_<rule_id>_<page>). Button data is client-supplied: only the customer's own rule
        is removed (the admin may remove any); anyone else's or an unknown rule is "not found". Then the list again,
        on the page the button was on."""
        customer = self._own_customer(chat_id, user_id)
        if not customer:
            return {"status": "not_found"}

        rule = self.db.get_bin_rule(rule_id)
        if not rule or (rule.customer_id != customer.customer_id and not self._is_admin(user_id)):
            prefix = self._t("bin_rule_not_found", user_id) + "\n\n"
            self._send_rule_list(chat_id, user_id, customer, prefix, page)
            return {"status": "rule_not_found"}

        if not self.db.delete_bin_rule(rule.rule_id):
            prefix = self._t("bin_remove_failed", user_id) + "\n\n"
            self._send_rule_list(chat_id, user_id, customer, prefix, page)
            return {"status": "error"}

        logger.info(f"BIN rule {rule.rule_id} removed")
        self._tell_admin("bin_admin_notice_removed", user_id, customer, rule)
        prefix = (
            self._t("bin_rule_removed", user_id, quantity=rule.quantity, rule=self._escape_html(rule.condition))
            + "\n\n"
        )
        self._send_rule_list(chat_id, user_id, customer, prefix, page)
        return {"status": "success"}

    def _tell_admin(self, key: str, user_id: int, customer, rule: BinRule) -> None:
        """A notice to the admin, in the admin's language, when a customer adds or removes a rule themselves. Not for
        the admin's own changes. Sent before the customer's answer; a failure does not affect the customer."""
        if self._is_admin(user_id):
            return
        text = self._t(
            key,
            self.admin_user_id,
            name=self._html_customer_name(customer),
            quantity=rule.quantity,
            rule=self._escape_html(rule.condition),
        )
        if rule.note:
            text += f"\n📝 {self._escape_html(rule.note)}"
        self._send_message(self.admin_user_id, text, parse_mode="HTML")

    def _own_customer(self, chat_id: int, user_id: int):
        customer = self.db.get_customer_by_telegram_id(user_id)
        if not customer:
            self._send_message(chat_id, self._t("customer_not_found", user_id))
        return customer
