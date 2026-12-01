"""BIN for the admin: /bin_for adds a rule for a customer or guest, /bins lists all rules (🗑 removes one), /bin_test
shows which rules match an offer, without ordering."""

import logging
import re
from typing import Any

from handlers.bin_messages import BinMessages
from models.entities import AuthorizationStatus, BinRule
from services.bin_matching import BinMatch, matches_for_offer
from services.bin_rule_parser import BinRuleError, parse
from utils.pagination import PaginationUtils

logger = logging.getLogger()

ADMIN_MAX_QUANTITY = 10  # the /order_for limit
RULES_PER_PAGE = 10
_NOTE = re.compile(r"(?:^|\s)note:", re.IGNORECASE)


def split_note(text: str) -> tuple[str, str | None]:
    """The rule and the note of ``<rule> note: <text>``: everything after ``note:`` is the note"""
    found = _NOTE.search(text)
    if not found:
        return text, None
    note = text[found.end() :].strip()
    return text[: found.start()].strip(), note or None


class AdminBinCommands(BinMessages):
    # --- /bin_for -----------------------------------------------------------------------------------------

    def handle_bin_for(self, chat_id: int, args: list) -> dict[str, Any]:
        """Handle /bin_for <customer> <rule> [note: <text>]: a rule for an approved customer or a guest"""
        if len(args) < 2:
            self._send_message(chat_id, self._t("bin_for_usage", chat_id), parse_mode="HTML")
            return {"status": "usage"}

        customer, error = self._one_customer(chat_id, args[0], AuthorizationStatus.APPROVED.value)
        if error:
            return error

        rule_text, note = split_note(" ".join(args[1:]))
        rule = parse(rule_text, ADMIN_MAX_QUANTITY)
        if isinstance(rule, BinRuleError):
            self._send_message(chat_id, self.rule_error_message(rule, chat_id, "bin_for_usage_hint"), parse_mode="HTML")
            return {"status": "invalid_rule"}

        rule.customer_id = customer.customer_id
        rule.created_by = "admin"
        rule.note = note
        if not self.db.create_bin_rule(rule):
            self._send_message(chat_id, self._t("bin_save_failed", chat_id), parse_mode="HTML")
            return {"status": "error"}

        logger.info(f"BIN rule {rule.rule_id} added by the admin")
        parts = [
            self._t("bin_for_added", chat_id, name=self._html_customer_name(customer)),
            self.rule_summary(rule, chat_id),
        ]
        if note:
            parts.append(f"📝 {self._escape_html(note)}")
        parts += self.preview_parts(rule, chat_id)
        self._send_message(chat_id, "\n\n".join(parts), parse_mode="HTML")
        return {"status": "success", "rule_id": rule.rule_id}

    def _one_customer(self, chat_id: int, identifier: str, status_filter: str | None):
        """The one customer that ``identifier`` matches (as /order_for: name, username or customer ID prefix). None
        or more than one: the admin is told, and asked for a more specific name."""
        found = self.validator.match_customers(identifier, self.validator.load_customers(status_filter))
        if not found:
            self._send_message(chat_id, self._t("user_not_found", chat_id, identifier=identifier))
            return None, {"status": "user_not_found"}
        if len(found) > 1:
            candidates = self._format_customer_candidates(found)
            self._send_message(
                chat_id, self._t("bin_customer_ambiguous", chat_id, identifier=identifier, candidates=candidates)
            )
            return None, {"status": "ambiguous"}
        return found[0], None

    # --- /bins --------------------------------------------------------------------------------------------

    def handle_bins(self, chat_id: int, args: list) -> dict[str, Any]:
        """Handle /bins [customer]: all rules grouped by customer, or the rules of one customer"""
        customer_id = None
        if args:
            customer, error = self._one_customer(chat_id, " ".join(args), None)
            if error:
                return error
            customer_id = customer.customer_id
        return self.handle_bins_page(chat_id, 1, customer_id)

    def handle_bins_page(self, chat_id: int, page: int, customer_id: str | None = None) -> dict[str, Any]:
        """A page of /bins (page_bins_<page>, or page_bins_<customer_id>_<page> for one customer)"""
        return self._send_bins(chat_id, page, customer_id)

    def _send_bins(self, chat_id: int, page: int, customer_id: str | None, prefix: str = "") -> dict[str, Any]:
        rules = self.db.list_bin_rules_by_customer(customer_id) if customer_id else self.db.list_bin_rules()
        if rules is None:
            self._send_message(chat_id, prefix + self._t("bin_read_failed", chat_id), parse_mode="HTML")
            return {"status": "error"}

        names = self._customer_names({rule.customer_id for rule in rules} | ({customer_id} if customer_id else set()))
        if not rules:
            if customer_id:
                text = self._t("bins_empty_customer", chat_id, name=names[customer_id])
            else:
                text = self._t("bins_empty", chat_id)
            self._send_message(chat_id, prefix + text, parse_mode="HTML")
            return {"status": "success", "rules": 0}

        # Grouped by customer (by name), each customer's rules oldest first; numbered over all pages
        def by_customer(rule: BinRule) -> tuple:
            return names[rule.customer_id].casefold(), rule.customer_id, rule.created_at

        numbered = list(enumerate(sorted(rules, key=by_customer), 1))
        page_items, total_pages = PaginationUtils.paginate_list(numbered, page, RULES_PER_PAGE)

        if customer_id:
            header = self._t("bins_header_customer", chat_id, name=names[customer_id], count=len(rules))
        else:
            header = self._t("bins_header", chat_id, count=len(rules))
        lines = [header]
        buttons = []
        current = None
        for number, rule in page_items:
            if rule.customer_id != current and not customer_id:
                current = rule.customer_id
                lines.append(f"<b>{names[current]}</b>")
            lines.append(self.rule_line(number, rule, chat_id))
            buttons.append({"text": f"🗑 {number}", "callback_data": f"bin_admin_remove_{rule.rule_id}"})
        lines.append(self._t("bins_footer", chat_id))

        pages = PaginationUtils.build_pagination_keyboard(page, total_pages, "bins", customer_id or "")
        keyboard = {"inline_keyboard": self.remove_keyboard(buttons) + pages["inline_keyboard"]}
        self._send_message(chat_id, prefix + "\n\n".join(lines), parse_mode="HTML", reply_markup=keyboard)
        return {"status": "success", "rules": len(rules)}

    def _customer_names(self, customer_ids: set[str]) -> dict[str, str]:
        """Customer ID → full name (escaped), or "unknown customer" for a record that no longer exists"""
        names = {}
        for customer_id in customer_ids:
            customer = self.db.get_customer(customer_id)
            if customer:
                names[customer_id] = self._html_customer_name(customer)
            else:
                names[customer_id] = self._t("bin_unknown_customer", self.admin_user_id, customer_id=customer_id[:8])
        return names

    def handle_admin_remove_rule(self, chat_id: int, rule_id: str) -> dict[str, Any]:
        """🗑 under /bins (bin_admin_remove_<rule_id>): remove any rule, then the list again"""
        rule = self.db.get_bin_rule(rule_id)
        if not rule:
            return self._send_bins(chat_id, 1, None, self._t("bin_rule_not_found", chat_id) + "\n\n")
        if not self.db.delete_bin_rule(rule.rule_id):
            return self._send_bins(chat_id, 1, None, self._t("bin_remove_failed", chat_id) + "\n\n")

        logger.info(f"BIN rule {rule.rule_id} removed by the admin")
        name = self._customer_names({rule.customer_id})[rule.customer_id]
        removed = self._t(
            "bin_admin_removed", chat_id, name=name, quantity=rule.quantity, rule=self._escape_html(rule.text)
        )
        self._send_bins(chat_id, 1, None, removed + "\n\n")
        return {"status": "success"}

    # --- /bin_test ----------------------------------------------------------------------------------------

    def handle_bin_test(self, chat_id: int, args: list) -> dict[str, Any]:
        """Handle /bin_test <offer_id>: who BIN would buy the offer for, without ordering. Any offer status."""
        error = self._validate_args(args, 1, "bin_test_usage", chat_id)
        if error:
            return error
        offer_id, error = self._parse_int_arg(args[0], "invalid_format", chat_id)
        if error:
            return error
        offer = self.db.get_offer(offer_id)
        if not offer:
            self._send_message(chat_id, self._t("offer_not_found", chat_id))
            return {"status": "offer_not_found"}

        rules = self.db.list_bin_rules()
        if rules is None:
            self._send_message(chat_id, self._t("bin_read_failed", chat_id), parse_mode="HTML")
            return {"status": "error"}

        found = self.offer_matches(offer, rules)
        name = self._escape_html(offer.name)
        if not found:
            self._send_message(
                chat_id, self._t("bin_test_none", chat_id, offer_id=offer.offer_id, name=name), parse_mode="HTML"
            )
            return {"status": "success", "matches": 0}
        lines = [self._t("bin_test_header", chat_id, offer_id=offer.offer_id, name=name, count=len(found))]
        lines += [self.match_line(match, customer, chat_id) for match, customer in found]
        self._send_message(chat_id, "\n".join(lines), parse_mode="HTML")
        return {"status": "success", "matches": len(found)}

    def offer_matches(self, offer, rules: list[BinRule]) -> list[tuple[BinMatch, Any]]:
        """The matches of an offer with their customer, oldest rule first. Rules of a customer record that no longer
        exists are left out, as publishing does."""
        found = []
        for match in matches_for_offer(offer, rules):
            customer = self.db.get_customer(match.customer_id)
            if customer:
                found.append((match, customer))
        return found

    def match_line(self, match: BinMatch, customer, reader: int) -> str:
        """• Customer — 2× — the rule, and a warning when the customer is not approved (then nothing is bought)"""
        line = (
            f"• {self._html_customer_name(customer)} — {match.quantity}× — "
            f"<code>{self._escape_html(match.rule.text)}</code>"
        )
        if customer.authorization_status != AuthorizationStatus.APPROVED.value:
            line += f" ({self._t('bin_not_approved', reader)})"
        return line
