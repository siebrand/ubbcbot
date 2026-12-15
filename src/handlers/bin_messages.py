"""How BIN rules are written in messages, for the customer and the admin handlers. All text is HTML: rule text, notes
and offer names are escaped."""

import re
import time

from handlers.base_handler import BaseHandler
from handlers.customer.pause_commands import running_pause
from models.entities import AuthorizationStatus, BinRule, OfferStatus
from services.bin_matching import matches, matches_for_offer, style_hints
from services.bin_rule_parser import BinRuleError

PREVIEW_OFFERS = 20  # a new rule is tried on this many of the last published offers
REMOVE_BUTTONS_PER_ROW = 5
RULES_PER_PAGE = 10  # in /bin and /bins
UNPUBLISHED_STATUSES = (OfferStatus.DRAFT.value, OfferStatus.IMPORT.value)
SKIP_ALL = "*"  # in Offer.bin_skip: no BIN at all for the offer

# A rule whose note holds the word ABO (a subscription) buys also while its customer paused their orders (/pause)
_SUBSCRIPTION = re.compile(r"\bABO\b", re.IGNORECASE)


def is_subscription(rule: BinRule) -> bool:
    """Whether the rule is a subscription: ABO in its note (set by the admin with /bin_for … note: ABO)"""
    return bool(rule.note and _SUBSCRIPTION.search(rule.note))


def rules_in_force(db, rules: list[BinRule], now: float) -> list[BinRule]:
    """The rules that may buy now: those of a customer who paused their orders (/pause) are left out, except a
    subscription (is_subscription). Left out, they are not shown in the draft or /bin_test and buy nothing."""
    paused: dict[str, bool] = {}
    kept = []
    for rule in rules:
        if rule.customer_id not in paused:
            customer = db.get_customer(rule.customer_id)
            paused[rule.customer_id] = bool(customer and running_pause(customer, now) is not None)
        if not paused[rule.customer_id] or is_subscription(rule):
            kept.append(rule)
    return kept


def draft_bin_section(handler: BaseHandler, offer, reader: int, html: bool) -> tuple[str, list[list[dict]]]:
    """The BIN section of a draft offer for the admin: who would buy it when it is published, and buttons to leave
    out a customer or all of BIN for this offer (or take them back). Matches are computed on every display, so rules
    and name or price edits since are taken into account; leaving out is stored per customer (Offer.bin_skip).

    ``html``: the text goes into an HTML message (names and rules escaped); otherwise into a plain one. Without a
    matching rule the text is empty: the caller adds no section."""

    def text(value: str) -> str:
        return handler._escape_html(value) if html else value

    rules = handler.db.list_bin_rules()
    if rules is None:
        return handler._t("bin_draft_read_failed", reader), []
    found = []
    for bin_match in matches_for_offer(offer, rules_in_force(handler.db, rules, time.time())):
        bin_customer = handler.db.get_customer(bin_match.customer_id)
        if bin_customer:  # rules of a customer record that no longer exists buy nothing
            found.append((bin_match, bin_customer))
    if not found:
        return "", []  # no rule matches: nothing to say

    skip = set(offer.bin_skip or [])
    all_left_out = SKIP_ALL in skip
    header = handler._t("bin_draft_header", reader, count=len(found))
    if all_left_out:
        header += " " + handler._t("bin_draft_all_left_out", reader)
    lines = [header]
    rows: list[list[dict]] = []
    for match, customer in found:
        name = " ".join(part for part in (customer.first_name, customer.last_name) if part) or handler._t(
            "unknown", reader
        )
        rule = f"<code>{text(match.rule.condition)}</code>" if html else match.rule.condition
        line = f"• {text(name)} — {match.quantity}× — {rule}"
        if customer.authorization_status != AuthorizationStatus.APPROVED.value:
            line += f" ({handler._t('bin_not_approved', reader)})"
        left_out = customer.customer_id in skip
        if left_out:
            line += f" ({handler._t('bin_left_out', reader)})"
        lines.append(line)
        if not all_left_out and left_out:
            data = f"bin_unskip_{offer.offer_id}_{customer.customer_id}"
            rows.append([{"text": f"↩️ {name}", "callback_data": data}])
        elif not all_left_out:
            data = f"bin_skip_{offer.offer_id}_{customer.customer_id}"
            rows.append([{"text": f"🚫 {name}", "callback_data": data}])
    if all_left_out:
        rows.append(
            [{"text": handler._t("bin_unskip_all_btn", reader), "callback_data": f"bin_unskip_all_{offer.offer_id}"}]
        )
    else:
        rows.append(
            [{"text": handler._t("bin_skip_all_btn", reader), "callback_data": f"bin_skip_all_{offer.offer_id}"}]
        )
    return "\n".join(lines), rows


class BinMessages(BaseHandler):
    def rule_line(self, number: int, rule: BinRule, reader: int) -> str:
        """One rule in a list: number, quantity, the rule as typed without its quantity, who added it and the note"""
        line = f"{number}. {rule.quantity}× <code>{self._escape_html(rule.condition)}</code>"
        if rule.created_by == "admin":
            line += f" ({self._t('bin_added_by_admin', reader)})"
        if rule.note:
            line += f"\n    📝 {self._escape_html(rule.note)}"
        return line

    def rule_summary(self, rule: BinRule, reader: int) -> str:
        """The parts of a rule as understood, one per line"""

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

    def rule_error_message(self, error: BinRuleError, reader: int, usage_key: str = "bin_usage_hint") -> str:
        params = {key: self._escape_html(str(value)) for key, value in error.params.items()}
        return self._t(error.key, reader, **params) + "\n\n" + self._t(usage_key, reader)

    def preview_parts(self, rule: BinRule, reader: int) -> list[str]:
        """Which of the last published offers the rule would have bought, and a hint for each plain word that is a
        style of one of them (the rule probably meant ``style:<word>``)"""
        recent = self.recent_published_offers()
        bought = [offer for offer in recent if matches(rule, offer)]
        if bought:
            lines = [self._t("bin_preview_header", reader, count=len(recent))]
            lines += [f"• #{offer.offer_id} {self._escape_html(offer.name)}" for offer in bought]
            parts = ["\n".join(lines)]
        else:
            parts = [self._t("bin_preview_none", reader, count=len(recent))]
        for style in style_hints(rule, recent):
            parts.append(self._t("bin_style_hint", reader, style=self._escape_html(style)))
        return parts

    def recent_published_offers(self) -> list:
        """The last PREVIEW_OFFERS offers that were published, newest first"""
        published = [offer for offer in self.db.list_offers() if offer.status not in UNPUBLISHED_STATUSES]
        return sorted(published, key=lambda offer: offer.offer_id, reverse=True)[:PREVIEW_OFFERS]

    @staticmethod
    def remove_keyboard(buttons: list[dict]) -> list[list[dict]]:
        """🗑 buttons, REMOVE_BUTTONS_PER_ROW to a row"""
        per_row = REMOVE_BUTTONS_PER_ROW
        return [buttons[start : start + per_row] for start in range(0, len(buttons), per_row)]
