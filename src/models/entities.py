import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from enum import Enum


class OfferStatus(Enum):
    DRAFT = "draft"
    IMPORT = "import"
    ACTIVE = "active"
    ORDERED = "ordered"
    SOLD_OUT = "sold_out"
    COMPLETED = "completed"
    DELIVERED = "delivered"
    INACTIVE = "inactive"


class Packaging(Enum):
    """What the beer of an offer comes in. An offer stored before this field existed is a can."""

    CAN = "can"
    BOTTLE = "bottle"


class BoxStatus(Enum):
    OPEN = "open"
    FULL = "full"
    ORDERED = "ordered"
    DELIVERED = "delivered"


class OrderStatus(Enum):
    PENDING = "pending"
    ORDERED = "ordered"
    RECEIVED_PARTIAL_DELAYED = "received_partial_delayed"
    READY_FOR_LABELING = "ready_for_labeling"
    LABELING_COMPLETED = "labeling_completed"
    AWAITING_PAYMENT = "awaiting_payment"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


# An order that still takes room in a box and can be cancelled. Past these the units were delivered (and maybe
# labeled, charged or paid): such an order is not cancelled, its box and credit stay as they are (audit 6, A2).
ACTIVE_ORDER_STATUSES = (OrderStatus.PENDING.value, OrderStatus.ORDERED.value)

# The orders the admin may cancel: also a delivered one that is not labeled yet (no money is involved until the
# delivery overview, after labeling); its unit is free again in its delivered box (instant-orders-design.md, D1).
# ACTIVE_ORDER_STATUSES stays as it is: it also drives the order limits, the "active" export and /cancel_offer.
CANCELLABLE_ORDER_STATUSES = (*ACTIVE_ORDER_STATUSES, OrderStatus.READY_FOR_LABELING.value)


class DeliveryAction(Enum):
    FULL = "full"
    DELAYED = "delayed"
    CANCEL = "cancel"
    INCOMPLETE = "incomplete"


class AuthorizationStatus(Enum):
    UNAUTHORIZED = "unauthorized"
    APPROVED = "approved"
    REJECTED = "rejected"


# One letter per authorization status in button data: a customer ID is 36 characters, and Telegram refuses a whole
# message when one button's data is longer than 64 bytes
AUTHORIZATION_STATUS_CODES = {
    "a": AuthorizationStatus.APPROVED.value,
    "p": AuthorizationStatus.UNAUTHORIZED.value,
    "r": AuthorizationStatus.REJECTED.value,
}


@dataclass
class Supplier:
    supplier_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    name: str = ""
    full_name: str | None = None
    contact_email: str | None = None
    status: str = "active"
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class Offer:
    offer_id: int = 0
    supplier_name: str = ""
    name: str = ""
    description: str = ""
    images: list = field(default_factory=list)
    price_per_unit: Decimal = Decimal("0.0")
    wholesale_box_size: int = 12
    max_quantity: int | None = None
    status: str = OfferStatus.DRAFT.value
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    packaging: str = Packaging.CAN.value  # /bottle sets it to bottle
    # BIN: the customer IDs left out for this offer, or ["*"] for all. Only meaningful for a draft.
    bin_skip: list[str] = field(default_factory=list)
    # A split (offer-split-design.md, D4): "copy" (/split_offer) or "move" (/move_boxes), the offer_id of the other
    # offer, and "original" or "copy". Kind, partner and role stay after the split is finished (where the copy came
    # from); split_pending is on from the first write until it is finished or cancelled; split_box_ids are, on the
    # original, the boxes of the split that stay with it (every box of the copy takes part), empty when finished.
    split_kind: str | None = None
    split_partner: int | None = None
    split_role: str | None = None
    split_pending: bool = False
    split_box_ids: list[str] = field(default_factory=list)
    # On the original: its name when the split began, for the customer message (the split screen changes the name)
    split_old_name: str | None = None
    # On the original: finishing began (offer-split-design.md, B9). From then on the split cannot be cancelled, and
    # only the finish that set it tells the customers.
    split_finishing: bool = False


class SplitKind(Enum):
    COPY = "copy"  # A: delivered in two parts, every customer gets both (/split_offer)
    MOVE = "move"  # B: not everything was delivered, the last boxes go to a copy (/move_boxes)


class SplitRole(Enum):
    ORIGINAL = "original"
    COPY = "copy"


@dataclass
class Customer:
    customer_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    telegram_user_id: int = 0  # -1 for guest users
    username: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    language: str = "nl"  # Default to Dutch
    location: str = "Weerschijnvlinder 16, Utrecht. Ophalen i.o. @siebrand"
    authorization_status: str = AuthorizationStatus.UNAUTHORIZED.value
    subscribed_to_offers: bool = False
    is_guest: bool = False
    contact_info: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    last_data_export_at: int | None = None  # Epoch seconds of the last /my_data export (monthly limit)
    paused_until: int | None = None  # Epoch seconds: until then the customer cannot order (/pause, /remove_pause)

    def is_paused(self, now: float) -> bool:
        """Whether the customer's own /pause is still running at ``now`` (epoch seconds)"""
        return self.paused_until is not None and int(self.paused_until) > now


@dataclass
class DataExportClaim:
    """Result of trying to claim the monthly personal data export slot"""

    claimed: bool
    previous: int | None = None  # last_data_export_at before the claim (needed to release it again)
    last_export_at: int | None = None  # when the customer last exported (set when the claim was refused)


@dataclass
class Box:
    box_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    offer_id: int = 0
    current_quantity: int = 0
    max_capacity: int = 12
    status: str = BoxStatus.OPEN.value
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class Order:
    order_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    customer_id: str = ""
    box_id: str = ""
    offer_id: int = 0
    quantity: int = 1
    received_quantity: int = 0
    unit_price: Decimal = Decimal("0.0")
    total_price: Decimal = Decimal("0.0")
    # Credit used for this order when the delivery overview asked for the payment (negative: a debt charged with it).
    # What the customer pays is total_price - credit_applied.
    credit_applied: Decimal = Decimal("0")
    # The payment link of the overview batch that asked for the payment: reminders use it, not the last one
    payment_link: str | None = None
    status: str = OrderStatus.PENDING.value
    placed_by_admin: bool = False
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    update_date: datetime | None = field(default_factory=lambda: datetime.now(UTC))
    bin_rule_id: str | None = None  # the BIN rule that placed the order, when a rule did

    @property
    def amount_due(self) -> Decimal:
        """What the customer pays for this order: its price minus the credit used for it (plus a debt)"""
        return (self.total_price or Decimal("0")) - (self.credit_applied or Decimal("0"))


@dataclass
class EditContext:
    context_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    chat_id: int = 0
    edit_type: str = ""
    entity_id: str = ""
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class BinRule:
    """A BIN ("buy it now") rule: when a published offer matches, the customer buys it (services/bin_matching.py)"""

    rule_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    customer_id: str = ""
    words: list[str] = field(default_factory=list)  # normalized; all must be name words
    sizes: list[str] = field(default_factory=list)  # normalized to cl: "33cl", "2x33cl"; all must be in the contents
    styles: list[str] = field(default_factory=list)  # normalized; any must be a style of the offer
    exclude: list[str] = field(default_factory=list)  # normalized words, styles and sizes; none may match
    max_price: Decimal | None = None  # maximum price per unit
    quantity: int = 1
    text: str = ""  # the rule as typed, for display
    note: str | None = None  # set by the admin: where or when the customer asked; visible to the customer
    created_by: str = "customer"  # "customer" | "admin"
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))  # also the priority: older first

    @property
    def condition(self) -> str:
        """The rule as typed without its quantity ("2x tommie sjef" → "tommie sjef"), for a message that puts the
        quantity in front of it: otherwise it is shown twice ("2× 2x tommie sjef"). Only a first word like "2x" is a
        quantity (services/bin_rule_parser.py); "2x33cl" is a size."""
        first, _, rest = self.text.partition(" ")
        if rest and first[:-1].isdigit() and first[-1:].lower() == "x":
            return rest.strip()
        return self.text


class FeedbackKind(Enum):
    BUG = "bug"
    IDEA = "idea"


class FeedbackStatus(Enum):
    OPEN = "open"
    DONE = "done"  # closed by the admin: fixed or carried out, the customer is thanked
    REJECTED = "rejected"  # closed by the admin: not done, the customer is told


@dataclass
class Feedback:
    """A bug report or an idea sent by a customer (/bug, /idea). Only the admin reads them; the text is free text:
    escaped in every message and never logged."""

    feedback_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    customer_id: str = ""
    kind: str = FeedbackKind.BUG.value
    text: str = ""
    status: str = FeedbackStatus.OPEN.value
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    closed_at: datetime | None = None


@dataclass
class NotificationMessage:
    notification_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    offer_id: int = 0
    chat_id: int = 0
    message_id: int = 0
    kind: str = "group"  # "group" (channel announcement), "subscriber" (DM) or "export" (admin file, see below)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    # TTL: tracking rows self-expire 168h (7 days) after send. Both group and
    # subscriber rows use the same window because every message is edited (never
    # deleted) and may need reverting on sold_out -> active.
    ttl: int | None = None

    # Export rows (offer_id 0) track a CSV sent to the admin chat. ``expires_at`` (epoch seconds)
    # is when the message must be deleted; ``ttl`` is set later so the row outlives it.
    expires_at: int | None = None

    def __post_init__(self):
        # DynamoDB returns numbers as Decimal. The Telegram request needs plain ints.
        self.offer_id = int(self.offer_id)
        self.chat_id = int(self.chat_id)
        self.message_id = int(self.message_id)
        if self.ttl is not None:
            self.ttl = int(self.ttl)
        if self.expires_at is not None:
            self.expires_at = int(self.expires_at)

        if not self.ttl:
            from datetime import timedelta

            created = self.created_at
            if isinstance(created, str):
                created = datetime.fromisoformat(created)
            self.ttl = int((created + timedelta(hours=168)).timestamp())


@dataclass
class OrderHistory:
    """Analytics event for purchase reporting.

    Only two event types are recorded:
      - ORDER_CREATED:    an order was placed (answers "when do customers buy")
      - PAYMENT_RECEIVED: an order was paid (answers "top customers by spend")

    No personal data is stored here: the customer is referenced only by the
    pseudonymous ``customer_id``. Reporting resolves the real name at report
    time by looking the id up in the customers table, so right-to-be-forgotten
    is handled entirely on the customers record.

    The ``event-time-index`` GSI (hash ``event_type``, range ``changed_at``)
    serves both queries directly from the real attributes, so no composite key
    fields are needed.
    """

    history_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    customer_id: str = ""  # Pseudonymous reference; name resolved from customers table
    offer_name: str = ""  # Denormalized product name (not personal data)
    event_type: str = ""  # ORDER_CREATED | PAYMENT_RECEIVED
    changed_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    amount: Decimal | None = None  # Euro value: ordered value (CREATED) / paid value (PAYMENT_RECEIVED)

    # TTL (8 years prod, 90 days test)
    ttl: int | None = None

    def __post_init__(self):
        if not self.ttl:
            import os
            from datetime import timedelta

            environment = os.environ.get("ENVIRONMENT", "test")
            # 8 years in prod: transaction records (who paid what, for which order)
            # are kept to satisfy the fiscal retention obligation. 90 days in test.
            ttl_days = 2920 if environment == "prod" else 90  # 8 years prod, 90 days test
            expiry = self.changed_at + timedelta(days=ttl_days)
            self.ttl = int(expiry.timestamp())


@dataclass
class CustomerCredit:
    customer_id: str = ""  # Primary key
    current_balance: Decimal = Decimal("0.0")
    total_credits_issued: Decimal = Decimal("0.0")
    total_credits_used: Decimal = Decimal("0.0")
    last_updated: datetime = field(default_factory=lambda: datetime.now(UTC))
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class CreditTransaction:
    transaction_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    customer_id: str = ""
    transaction_type: str = ""  # CREDIT_ISSUED, ADJUSTMENT, APPLIED, MANUAL_ADD, MANUAL_SUBTRACT
    amount: Decimal = Decimal("0.0")  # Positive for credits, negative for usage
    balance_before: Decimal = Decimal("0.0")
    balance_after: Decimal = Decimal("0.0")
    reason: str = ""
    created_by: int = 0  # Admin user ID
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
