"""BIN for the admin: /bin_for adds a rule for a customer or guest, /bins lists all rules (🗑 removes one), /bin_test
shows which rules match an offer, without ordering."""

import logging
import re
import time
from collections.abc import Callable
from typing import Any

from handlers.bin_messages import RULES_PER_PAGE, BinMessages, rules_in_force
from models.entities import AuthorizationStatus, BinRule, EditContext
from services.bin_matching import BinMatch, matches_for_offer
from services.bin_rule_parser import BinRuleError, parse
from utils.pagination import PaginationUtils

logger = logging.getLogger()

BIN_FOR_SELECT = "bin_for_customer_select"  # edit context: the rule of a /bin_for that waits for the customer choice
MAX_CHOICES = 10  # customers offered as a button when a name matches more than one
# The list a 🗑 under /bins was tapped in (in its button data): one customer's rules, or all rules
SCOPE_CUSTOMER = "c"
SCOPE_ALL = "a"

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
        """Handle /bin_for <customer> <rule> [note: <text>]: a rule for an approved customer or a guest. When more
        than one customer matches, the admin picks one (bin_for_customer_<customer_id>); the rule waits in an edit
        context until then."""
        if len(args) < 2:
            self._send_message(chat_id, self._t("bin_for_usage", chat_id), parse_mode="HTML")
            return {"status": "usage"}

        text = " ".join(args[1:])
        rule = self._parse_admin_rule(chat_id, text)
        if not isinstance(rule, BinRule):
            return rule

        found = self._matching_customers(chat_id, args[0], AuthorizationStatus.APPROVED.value)
        if not found:
            return {"status": "user_not_found"}
        if len(found) > 1:
            self.db.create_edit_context(EditContext(chat_id=chat_id, edit_type=BIN_FOR_SELECT, entity_id=text))
            self._send_customer_choice(chat_id, args[0], found, lambda customer_id: f"bin_for_customer_{customer_id}")
            return {"status": "disambiguation_shown"}
        return self._add_admin_rule(chat_id, found[0], rule)

    def handle_bin_for_customer_select(self, chat_id: int, customer_id: str) -> dict[str, Any]:
        """The customer picked after /bin_for matched more than one (bin_for_customer_<customer_id>)"""
        context = self.db.get_edit_context_by_chat_id(chat_id)
        if not context or context.edit_type != BIN_FOR_SELECT:
            self._send_message(chat_id, self._t("bin_for_choice_expired", chat_id))
            return {"status": "expired"}
        self.db.delete_edit_context(context.context_id)

        customer = self.db.get_customer(customer_id)
        if not customer or customer.authorization_status != AuthorizationStatus.APPROVED.value:
            self._send_message(chat_id, self._t("user_not_found", chat_id, identifier=customer_id[:8]))
            return {"status": "user_not_found"}
        rule = self._parse_admin_rule(chat_id, context.entity_id)
        if not isinstance(rule, BinRule):
            return rule
        return self._add_admin_rule(chat_id, customer, rule)

    def _parse_admin_rule(self, chat_id: int, text: str) -> BinRule | dict[str, Any]:
        """The rule (with its note) of ``<rule> [note: <text>]``; when it is not valid, the admin is told what is
        wrong and the result is returned instead"""
        rule_text, note = split_note(text)
        rule = parse(rule_text)
        if isinstance(rule, BinRuleError):
            self._send_message(chat_id, self.rule_error_message(rule, chat_id, "bin_for_usage_hint"), parse_mode="HTML")
            return {"status": "invalid_rule"}
        rule.note = note
        return rule

    def _add_admin_rule(self, chat_id: int, customer, rule: BinRule) -> dict[str, Any]:
        rule.customer_id = customer.customer_id
        rule.created_by = "admin"
        if not self.db.create_bin_rule(rule):
            self._send_message(chat_id, self._t("bin_save_failed", chat_id), parse_mode="HTML")
            return {"status": "error"}

        logger.info(f"BIN rule {rule.rule_id} added by the admin")
        self._tell_customer(customer, "bin_customer_notice_added", rule)
        parts = [
            self._t("bin_for_added", chat_id, name=self._html_customer_name(customer)),
            self.rule_summary(rule, chat_id),
        ]
        if rule.note:
            parts.append(f"📝 {self._escape_html(rule.note)}")
        parts += self.preview_parts(rule, chat_id)
        self._send_message(chat_id, "\n\n".join(parts), parse_mode="HTML")
        return {"status": "success", "rule_id": rule.rule_id}

    def _tell_customer(self, customer, key: str, rule: BinRule) -> None:
        """Tell the customer that the admin added or removed one of their rules. Guests get nothing (they have no
        Telegram), nor does the admin about their own rules. Sent before the admin's answer; a failure does not
        affect it."""
        if not customer or customer.telegram_user_id == self.admin_user_id:
            return
        note = f"\n📝 {self._escape_html(rule.note)}" if rule.note else ""
        self._notify_customer(
            customer, key, parse_mode="HTML", quantity=rule.quantity, rule=self._escape_html(rule.condition), note=note
        )

    def _matching_customers(self, chat_id: int, identifier: str, status_filter: str | None) -> list:
        """The customers that ``identifier`` matches (as /create_order_for: name, username or customer ID prefix).
        None: the admin is told."""
        found = self.validator.match_customers(identifier, self.validator.load_customers(status_filter))
        if not found:
            self._send_message(chat_id, self._t("user_not_found", chat_id, identifier=identifier))
        return found

    def _send_customer_choice(self, chat_id: int, identifier: str, found: list, callback: Callable[[str], str]) -> None:
        """More than one customer matches: a button for each (the first MAX_CHOICES), as the other admin commands
        that take a customer do"""
        buttons = []
        for customer in found[:MAX_CHOICES]:
            name = " ".join(part for part in (customer.first_name, customer.last_name) if part)
            username = f" (@{customer.username})" if customer.username else ""
            buttons.append([{"text": f"📝 {name}{username}", "callback_data": callback(customer.customer_id)}])
        buttons.append([{"text": self._t("cancel", chat_id), "callback_data": "cancel_action"}])
        self._send_message(
            chat_id,
            self._t("bin_choose_customer", chat_id, identifier=identifier),
            reply_markup={"inline_keyboard": buttons},
        )

    # --- /bins --------------------------------------------------------------------------------------------

    def handle_bins(self, chat_id: int, args: list) -> dict[str, Any]:
        """Handle /bins [customer]: all rules grouped by customer, or the rules of one customer. When more than one
        customer matches, the admin picks one (the button opens that customer's first page)."""
        if not args:
            return self.handle_bins_page(chat_id, 1)
        identifier = " ".join(args)
        found = self._matching_customers(chat_id, identifier, None)
        if not found:
            return {"status": "user_not_found"}
        if len(found) > 1:
            self._send_customer_choice(chat_id, identifier, found, lambda customer_id: f"page_bins_{customer_id}_1")
            return {"status": "disambiguation_shown"}
        return self.handle_bins_page(chat_id, 1, found[0].customer_id)

    def handle_bins_page(self, chat_id: int, page: int, customer_id: str | None = None) -> dict[str, Any]:
        """A page of /bins (page_bins_<page>, or page_bins_<customer_id>_<page> for one customer)"""
        return self._send_bins(chat_id, page, customer_id)

    def _send_bins(self, chat_id: int, page: int, customer_id: str | None, prefix: str = "") -> dict[str, Any]:
        """All rules, or those of one customer (``customer_id``), RULES_PER_PAGE to a page; a page past the end is the
        last one (after a removal). Each 🗑 carries the list and the page, so the same list comes back after it."""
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
        total_pages = (len(numbered) + RULES_PER_PAGE - 1) // RULES_PER_PAGE
        page = min(max(page, 1), total_pages)
        page_items, _ = PaginationUtils.paginate_list(numbered, page, RULES_PER_PAGE)
        scope = SCOPE_CUSTOMER if customer_id else SCOPE_ALL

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
            data = f"bin_admin_remove_{rule.rule_id}_{scope}_{page}"
            buttons.append({"text": f"🗑 {number}", "callback_data": data})
        lines.append(self._t("bins_footer", chat_id))

        pages = PaginationUtils.build_pagination_keyboard(page, total_pages, "bins", customer_id or "", enhanced=True)
        keyboard = {"inline_keyboard": self.remove_keyboard(buttons) + pages["inline_keyboard"]}
        self._send_message(chat_id, prefix + "\n\n".join(lines), parse_mode="HTML", reply_markup=keyboard)
        return {"status": "success", "rules": len(rules), "page": page}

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

    def handle_admin_remove_rule(
        self, chat_id: int, rule_id: str, scope: str = SCOPE_ALL, page: int = 1
    ) -> dict[str, Any]:
        """🗑 under /bins (bin_admin_remove_<rule_id>_<scope>_<page>): remove any rule, then the list it was tapped
        in again at the same page: that customer's rules (scope c) or all rules (scope a). Older buttons carry no
        scope: all rules, the first page."""
        rule = self.db.get_bin_rule(rule_id)
        if not rule:  # whose list it was is unknown now: all rules
            return self._send_bins(chat_id, page, None, self._t("bin_rule_not_found", chat_id) + "\n\n")
        list_customer = rule.customer_id if scope == SCOPE_CUSTOMER else None
        if not self.db.delete_bin_rule(rule.rule_id):
            return self._send_bins(chat_id, page, list_customer, self._t("bin_remove_failed", chat_id) + "\n\n")

        logger.info(f"BIN rule {rule.rule_id} removed by the admin")
        self._tell_customer(self.db.get_customer(rule.customer_id), "bin_customer_notice_removed", rule)
        name = self._customer_names({rule.customer_id})[rule.customer_id]
        removed = self._t(
            "bin_admin_removed", chat_id, name=name, quantity=rule.quantity, rule=self._escape_html(rule.condition)
        )
        self._send_bins(chat_id, page, list_customer, removed + "\n\n")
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
        exists, and of a paused customer (except a subscription), are left out, as publishing does."""
        found = []
        for match in matches_for_offer(offer, rules_in_force(self.db, rules, offer, time.time())):
            customer = self.db.get_customer(match.customer_id)
            if customer:
                found.append((match, customer))
        return found

    def match_line(self, match: BinMatch, customer, reader: int) -> str:
        """• Customer — 2× — the rule, and a warning when the customer is not approved (then nothing is bought)"""
        line = (
            f"• {self._html_customer_name(customer)} — {match.quantity}× — "
            f"<code>{self._escape_html(match.rule.condition)}</code>"
        )
        if customer.authorization_status != AuthorizationStatus.APPROVED.value:
            line += f" ({self._t('bin_not_approved', reader)})"
        return line
