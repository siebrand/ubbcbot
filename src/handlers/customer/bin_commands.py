"""BIN ("buy it now") for customers: /bin lists your rules, /bin_add adds one, 🗑 removes one.

A rule buys every offer that matches it when the offer is published (services/bin_matching.py). Rule text and notes
are free text: they are escaped in every message and never logged.
"""

import logging
from typing import Any

from handlers.base_handler import BaseHandler
from models.entities import BinRule, OfferStatus
from services.bin_matching import matches, style_hints
from services.bin_rule_parser import BinRuleError, parse

logger = logging.getLogger()

CUSTOMER_MAX_QUANTITY = 5  # the order limit of a customer (utils/validation.py)
PREVIEW_OFFERS = 20  # /bin_add looks back this many published offers
REMOVE_BUTTONS_PER_ROW = 5
UNPUBLISHED_STATUSES = (OfferStatus.DRAFT.value, OfferStatus.IMPORT.value)


class CustomerBinCommands(BaseHandler):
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
            self._send_message(chat_id, text, parse_mode="HTML")
            return {"status": "success", "rules": 0}

        lines = [self._t("bin_list_header", user_id, count=len(rules))]
        buttons = []
        for number, rule in enumerate(rules, 1):
            lines.append(self.rule_line(number, rule, user_id))
            buttons.append({"text": f"🗑 {number}", "callback_data": f"bin_remove_{rule.rule_id}"})
        lines.append(self._t("bin_list_footer", user_id))
        keyboard = {
            "inline_keyboard": [
                buttons[start : start + REMOVE_BUTTONS_PER_ROW]
                for start in range(0, len(buttons), REMOVE_BUTTONS_PER_ROW)
            ]
        }
        self._send_message(chat_id, prefix + "\n\n".join(lines), parse_mode="HTML", reply_markup=keyboard)
        return {"status": "success", "rules": len(rules)}

    def rule_line(self, number: int, rule: BinRule, reader: int) -> str:
        """One rule in a list (HTML): number, quantity, the rule as typed, who added it and the note"""
        line = f"{number}. {rule.quantity}× <code>{self._escape_html(rule.text)}</code>"
        if rule.created_by == "admin":
            line += f" ({self._t('bin_added_by_admin', reader)})"
        if rule.note:
            line += f"\n    📝 {self._escape_html(rule.note)}"
        return line

    # --- /bin_add -----------------------------------------------------------------------------------------

    def handle_bin_add(self, chat_id: int, user_id: int, args: list) -> dict[str, Any]:
        """Handle /bin_add <rule>: save it, and answer with the rule as understood and what it would have bought"""
        if not args:
            self._send_message(chat_id, self._t("bin_usage", user_id), parse_mode="HTML")
            return {"status": "usage"}
        customer = self._own_customer(chat_id, user_id)
        if not customer:
            return {"status": "not_found"}

        rule = parse(" ".join(args), CUSTOMER_MAX_QUANTITY)
        if isinstance(rule, BinRuleError):
            self._send_message(chat_id, self.rule_error_message(rule, user_id), parse_mode="HTML")
            return {"status": "invalid_rule"}

        rule.customer_id = customer.customer_id
        rule.created_by = "customer"
        if not self.db.create_bin_rule(rule):
            self._send_message(chat_id, self._t("bin_save_failed", user_id), parse_mode="HTML")
            return {"status": "error"}

        logger.info(f"BIN rule {rule.rule_id} added by its customer")
        self._send_message(chat_id, self.rule_added_message(rule, user_id), parse_mode="HTML")
        return {"status": "success", "rule_id": rule.rule_id}

    def rule_error_message(self, error: BinRuleError, reader: int) -> str:
        params = {key: self._escape_html(str(value)) for key, value in error.params.items()}
        return self._t(error.key, reader, **params) + "\n\n" + self._t("bin_usage_hint", reader)

    def rule_added_message(self, rule: BinRule, reader: int) -> str:
        """The rule as understood, the recent offers it would have bought, and a hint when a word is a style"""
        parts = [self._t("bin_added", reader), self.rule_summary(rule, reader)]

        recent = self._recent_published_offers()
        bought = [offer for offer in recent if matches(rule, offer)]
        if bought:
            lines = [self._t("bin_preview_header", reader, count=len(recent))]
            lines += [f"• #{offer.offer_id} {self._escape_html(offer.name)}" for offer in bought]
            parts.append("\n".join(lines))
        else:
            parts.append(self._t("bin_preview_none", reader, count=len(recent)))

        for style in style_hints(rule, recent):
            parts.append(self._t("bin_style_hint", reader, style=self._escape_html(style)))
        return "\n\n".join(parts)

    def rule_summary(self, rule: BinRule, reader: int) -> str:
        """The parts of a rule, one per line (HTML)"""

        def joined(values: list[str]) -> str:
            return ", ".join(f"<code>{self._escape_html(value)}</code>" for value in values)

        lines = []
        if rule.words:
            lines.append(f"{self._t('bin_part_words', reader)}: {joined(rule.words)}")
        if rule.sizes:
            lines.append(f"{self._t('bin_part_sizes', reader)}: {joined(rule.sizes)}")
        if rule.styles:
            lines.append(f"{self._t('bin_part_styles', reader)}: {joined(rule.styles)}")
        if rule.exclude:
            lines.append(f"{self._t('bin_part_exclude', reader)}: {joined(rule.exclude)}")
        if rule.max_price is not None:
            lines.append(f"{self._t('bin_part_price', reader)}: €{rule.max_price:.2f}")
        lines.append(f"{self._t('bin_part_quantity', reader)}: {rule.quantity}")
        return "\n".join(lines)

    def _recent_published_offers(self) -> list:
        """The last PREVIEW_OFFERS offers that were published, newest first"""
        published = [offer for offer in self.db.list_offers() if offer.status not in UNPUBLISHED_STATUSES]
        return sorted(published, key=lambda offer: offer.offer_id, reverse=True)[:PREVIEW_OFFERS]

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
