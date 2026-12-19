import re
from decimal import Decimal, InvalidOperation
from typing import Any

from handlers.base_handler import BaseHandler
from models.entities import EditContext
from services.credit_service import CreditService
from utils.pagination import PaginationUtils
from utils.validation import ValidationUtils

# The largest credit or debt one /credit can issue, in euros: a typo of a few zeros is refused, not booked
MAX_CREDIT_AMOUNT = Decimal("1000")

# Customers per page of /list_credits
LIST_CREDITS_PAGE_SIZE = 10


def parse_credit_amount(text: str) -> Decimal | None:
    """The amount in euros ("2.50" or "2,50"), or None when it is not a finite, non-zero amount of whole cents
    up to MAX_CREDIT_AMOUNT"""
    try:
        amount = Decimal(text.replace(",", "."))
    except InvalidOperation:
        return None
    if not amount.is_finite() or amount == 0 or abs(amount) > MAX_CREDIT_AMOUNT:
        return None
    if amount != amount.quantize(Decimal("0.01")):
        return None
    return amount


# A quoted name (straight or curly quotes, as Telegram clients insert them) or a bare word
_TOKEN = re.compile(r"(?<!\S)[\"“”„‟]([^\"“”„‟]*)[\"“”„‟](?!\S)|(\S+)")
# A word that is meant as the amount: a number, with an optional sign and decimals (parse_credit_amount checks it)
_NUMBER = re.compile(r"^[-+]?\d+(?:[.,]\d+)?$")


def split_credit_args(args: list[str]) -> tuple[str, str, str] | None:
    """Customer, amount and reason of ``/credit <customer> <amount> [reason]``. The customer may be several words
    (``frank k 17.4``) or quoted (``"frank k" 17.4``): unquoted, it ends at the first word that is a number. None
    when there is no customer or no amount."""
    tokens = [
        (m.group(1), True) if m.group(2) is None else (m.group(2), False) for m in _TOKEN.finditer(" ".join(args))
    ]
    if tokens and tokens[0][1]:
        name_end = 1
    else:
        name_end = next((i for i, (text, _) in enumerate(tokens) if i > 0 and _NUMBER.match(text)), len(tokens))
    if name_end >= len(tokens):
        return None
    name = " ".join(text for text, _ in tokens[:name_end]).strip().lstrip("@")
    if not name:
        return None
    return name, tokens[name_end][0], " ".join(text for text, _ in tokens[name_end + 1 :])


class CreditCommands(BaseHandler):
    """Admin commands for credit management"""

    def __init__(self, db, admin_user_id, environment, telegram_token):
        super().__init__(db, admin_user_id, environment, telegram_token)
        self.credit_service = CreditService(db)
        self.validation = ValidationUtils(db, self._t)

    def handle_credit(self, chat_id: int, args: list) -> dict[str, Any]:
        """Handle /credit <customer> <amount> [reason]; the customer may be several words or quoted"""
        if len(args) < 2:
            return self._send_error(chat_id, "usage_credit", "invalid_format", user_id=chat_id)

        parts = split_credit_args(args)
        amount = parse_credit_amount(parts[1]) if parts else None
        if parts is None or amount is None:
            return self._send_error(chat_id, "invalid_amount", "invalid_format", user_id=chat_id)
        username, _, reason = parts

        # Require reason for negative amounts
        if amount < 0 and not reason:
            return self._send_error(chat_id, "reason_required_negative", "invalid_format", user_id=chat_id)

        # Find customer using validation utility
        customer, error = self.validation.find_customer_with_disambiguation(
            username, chat_id, "credit_customer", status_filter="approved"
        )

        if error:
            if error.get("status") == "disambiguation_shown":
                context = EditContext(
                    chat_id=chat_id, edit_type="credit_customer_select", entity_id=f"{amount}|{reason}"
                )
                self.db.create_edit_context(context)

            if error.get("keyboard"):
                self._send_message(chat_id, error["message"], reply_markup=error["keyboard"])
            else:
                self._send_message(chat_id, error["message"])
            return error

        # Issue credit
        return self._issue_credit_to_customer(chat_id, customer, amount, reason)

    def handle_credit_customer_select(self, chat_id: int, customer_id: str) -> dict[str, Any]:
        """Handle customer selection from disambiguation for credit command"""
        context = self.db.get_edit_context_by_chat_id(chat_id)
        if not context or context.edit_type != "credit_customer_select":
            return self._send_error(chat_id, "invalid_format", "error", user_id=chat_id)

        try:
            parts = context.entity_id.split("|", 1)
            amount = Decimal(parts[0])
            reason = parts[1] if len(parts) > 1 else ""
        except ValueError, IndexError:
            self.db.delete_edit_context(context.context_id)
            return self._send_error(chat_id, "invalid_format", "error", user_id=chat_id)

        customer = self.db.get_customer(customer_id)
        if not customer:
            self.db.delete_edit_context(context.context_id)
            return self._send_error(chat_id, "user_not_found", "error", user_id=chat_id, identifier=customer_id)

        self.db.delete_edit_context(context.context_id)
        return self._issue_credit_to_customer(chat_id, customer, amount, reason)

    def handle_list_credits(self, chat_id: int, page: int = 1) -> dict[str, Any]:
        """Every customer whose balance is not zero: the credit, highest first, then the negative balances (they owe
        money), most negative first. Each part with its total over the whole list, on every page."""
        try:
            records = self.db.get_customers_with_credit_balance(strict=True)
        except Exception:
            self._send_message(chat_id, self._t("list_credits_failed", chat_id))
            return {"status": "error"}

        credit = sorted((r for r in records if r.current_balance > 0), key=lambda r: -r.current_balance)
        debt = sorted((r for r in records if r.current_balance < 0), key=lambda r: r.current_balance)
        if not credit and not debt:
            self._send_message(chat_id, self._t("list_credits_none", chat_id))
            return {"status": "no_balances"}

        page_records, total_pages = self._paginate_list(credit + debt, page, LIST_CREDITS_PAGE_SIZE)
        lines = [self._t("list_credits_header", chat_id, page=page, total_pages=total_pages)]
        for key, part in (("list_credits_total_credit", credit), ("list_credits_total_debt", debt)):
            if part:
                total = sum((r.current_balance for r in part), Decimal("0"))
                lines.append(self._t(key, chat_id, count=len(part), amount=self._euros(total)))

        heading = None
        for record in page_records:
            part_heading = "list_credits_heading_credit" if record.current_balance > 0 else "list_credits_heading_debt"
            if part_heading != heading:
                lines += ["", self._t(part_heading, chat_id)]
                heading = part_heading
            lines.append(f"• {self._balance_holder(record.customer_id, chat_id)} {self._euros(record.current_balance)}")

        keyboard = None
        if total_pages > 1:
            keyboard = PaginationUtils.build_pagination_keyboard(page, total_pages, "credits", enhanced=True)
        self._send_message(chat_id, "\n".join(lines), reply_markup=keyboard)
        return {"status": "success"}

    def _balance_holder(self, customer_id: str, chat_id: int) -> str:
        """Full name (or "unknown") and the username of a customer; a deleted one as ✗ and the short id"""
        customer = self.db.get_customer(customer_id)
        if customer is None:
            return f"✗ {customer_id[:8]}"
        name = " ".join(filter(None, [customer.first_name, customer.last_name])) or self._t("unknown", chat_id)
        if not customer.username:
            return name
        return f"{name} ({customer.username})" if customer.is_guest else f"{name} (@{customer.username})"

    @staticmethod
    def _euros(amount: Decimal) -> str:
        return f"-€{-amount:.2f}" if amount < 0 else f"€{amount:.2f}"

    def _issue_credit_to_customer(self, chat_id: int, customer, amount: Decimal, reason: str) -> dict[str, Any]:
        """Issue credit to a customer and send notifications"""
        success = self.credit_service.issue_credit(customer.customer_id, amount, reason, chat_id)

        if success:
            # Get new balance
            new_balance = self.credit_service.get_customer_credit_balance(customer.customer_id)

            # Notify customer (in their language; guests get nothing)
            self._notify_customer(
                customer,
                "credit_notification",
                amount=amount,
                reason=reason or self._t("credit_no_reason", customer.telegram_user_id),
                balance=new_balance,
            )

            # Confirm to admin
            customer_name = f"{customer.first_name or ''} {customer.last_name or ''}".strip()
            return self._send_success(
                chat_id, "credit_issued_success", user_id=chat_id, amount=amount, customer_name=customer_name
            )
        else:
            return self._send_error(chat_id, "failed_issue_credit", "error", user_id=chat_id)
