"""How BIN rules are written in messages, for the customer and the admin handlers. All text is HTML: rule text, notes
and offer names are escaped."""

from handlers.base_handler import BaseHandler
from models.entities import BinRule, OfferStatus
from services.bin_matching import matches, style_hints
from services.bin_rule_parser import BinRuleError

PREVIEW_OFFERS = 20  # a new rule is tried on this many of the last published offers
REMOVE_BUTTONS_PER_ROW = 5
UNPUBLISHED_STATUSES = (OfferStatus.DRAFT.value, OfferStatus.IMPORT.value)


class BinMessages(BaseHandler):
    def rule_line(self, number: int, rule: BinRule, reader: int) -> str:
        """One rule in a list: number, quantity, the rule as typed, who added it and the note"""
        line = f"{number}. {rule.quantity}× <code>{self._escape_html(rule.text)}</code>"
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
