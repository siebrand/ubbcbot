"""Splitting an offer (offer-split-design.md): which boxes and orders take part, the copy of an offer with its boxes
and orders (OS-3), and what each customer had before the split and has after it (OS-2).

No database here: the caller reads the offers, boxes and orders and writes the result. Before the split is finished
nothing changed financially (D2): the copies of /split_offer cost €0 and the orders moved by /move_boxes keep their
old price, so what a customer paid before the split is the sum of their orders in both offers. That is the "was"
total, without a snapshot.
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal
from enum import Enum

from models.entities import Box, BoxStatus, Offer, Order, OrderStatus, SplitKind, SplitRole

# DynamoDB refuses a transaction of more items (D11)
MAX_TRANSACTION_ITEMS = 100


class SplitWrite(Enum):
    """The outcome of a write of a split"""

    DONE = "done"
    TOO_LARGE = "too_large"  # more than one transaction holds (D11): nothing written
    CHANGED = "changed"  # something changed since it was read: nothing written
    FAILED = "failed"  # the database refused for another reason: nothing written
    NOT_PENDING = "not_pending"  # no split is pending on the offer (finished, cancelled or never split)
    NOT_ORDERED = "not_ordered"  # an order or box of the split is no longer ordered (D12): nothing written
    PAYMENT_REQUESTED = "payment_requested"  # an order of the split awaits payment or was paid (D10): nothing written
    FINISHING = "finishing"  # finishing began, the split can no longer be cancelled (B9): nothing written


# Up to here an order of a split gets its new price when the split is finished (D10). From awaiting_payment on the
# amount was asked for: then the finish is refused.
REPRICEABLE_ORDER_STATUSES = (
    OrderStatus.PENDING.value,
    OrderStatus.ORDERED.value,
    OrderStatus.RECEIVED_PARTIAL_DELAYED.value,
    OrderStatus.READY_FOR_LABELING.value,
    OrderStatus.LABELING_COMPLETED.value,
)


@dataclass
class FinishResult:
    """The outcome of finishing a split. ``first``: this call began finishing (only then are the customers told,
    B9). ``blocking``: the orders that await payment or were paid, when that refused the finish."""

    outcome: SplitWrite
    first: bool = False
    blocking: list[Order] = field(default_factory=list)


def ordered_boxes(boxes: Iterable[Box]) -> list[Box]:
    """The boxes that take part in a split: ordered at the wholesaler, not delivered (D3), oldest first"""
    return sorted((box for box in boxes if box.status == BoxStatus.ORDERED.value), key=lambda box: str(box.created_at))


@dataclass
class SplitState:
    """Both offers of a split with all their boxes and orders, as read (see DynamoDBService.read_split)"""

    original: Offer
    copy: Offer
    original_boxes: list[Box]
    copy_boxes: list[Box]
    original_orders: list[Order]
    copy_orders: list[Order]

    @property
    def kind(self) -> str:
        return self.original.split_kind or ""

    @property
    def pending(self) -> bool:
        return bool(self.original.split_pending)

    @property
    def original_box_ids(self) -> set[str]:
        """The boxes of the original that take part (D4); every box of the copy does"""
        return set(self.original.split_box_ids or [])

    def involved_original_orders(self) -> list[Order]:
        return involved_orders(self.original_orders, self.original_box_ids)

    def involved_copy_orders(self) -> list[Order]:
        return involved_orders(self.copy_orders, None)

    def involved_boxes(self) -> list[Box]:
        return [box for box in self.original_boxes if box.box_id in self.original_box_ids] + list(self.copy_boxes)

    def not_ordered(self) -> list[Order]:
        """The orders of the split that are no longer ordered (delivered, labeled, ...): then it cannot be undone"""
        return [
            order
            for order in self.involved_original_orders() + self.involved_copy_orders()
            if order.status != OrderStatus.ORDERED.value
        ]

    def payment_requested(self) -> list[Order]:
        """The orders of the split whose amount was asked for (awaiting payment or later): they refuse the finish"""
        return [
            order
            for order in self.involved_original_orders() + self.involved_copy_orders()
            if order.status not in REPRICEABLE_ORDER_STATUSES
        ]

    def new_prices(self) -> list[tuple[Order, Decimal, Decimal]]:
        """Every order of the split with the unit and total price of its offer (D10)"""
        return [
            (order, offer.price_per_unit, offer.price_per_unit * int(order.quantity))
            for offer, orders in (
                (self.original, self.involved_original_orders()),
                (self.copy, self.involved_copy_orders()),
            )
            for order in orders
        ]

    def all_boxes_ordered(self) -> bool:
        return all(box.status == BoxStatus.ORDERED.value for box in self.involved_boxes())

    def changes(self) -> list[CustomerChange]:
        """Per customer: before and after, with the current name and price of both offers (OS-2)"""
        original = SplitSide(
            self.original.offer_id,
            self.original.name,
            self.original.price_per_unit,
            self.original_orders,
            self.original_box_ids,
        )
        copy = SplitSide(self.copy.offer_id, self.copy.name, self.copy.price_per_unit, self.copy_orders)
        return customer_changes(self.kind, self.original.split_old_name or self.original.name, original, copy)


def boxes_to_move(boxes: Iterable[Box], count: int) -> list[Box]:
    """/move_boxes: the last ``count`` ordered boxes on created_at (D8), oldest first"""
    split_boxes = ordered_boxes(boxes)
    return split_boxes[len(split_boxes) - count :] if count > 0 else []


def copy_transaction_size(boxes: int, orders: int) -> int:
    """The items of the transaction of /split_offer: the copy and the original, and per box and per order a check of
    the original and its copy (offer-split-design.md, B4)"""
    return 2 + 2 * (boxes + orders)


def move_transaction_size(boxes: int, orders: int) -> int:
    """The items of the transaction of /move_boxes: the copy, the original and every moved box and order (D11)"""
    return 2 + boxes + orders


def build_split_copy(
    original: Offer, copy_id: int, boxes: list[Box], orders: list[Order]
) -> tuple[Offer, list[tuple[Box, Box]], list[tuple[Order, Order]]]:
    """The copy of /split_offer (offer-split-design.md, D6 and D7): the offer, and each box and each order paired with
    its copy. ``boxes`` are the ordered boxes of the original, ``orders`` the orders in them that are not cancelled.

    The copy is never published (no images yet, no BIN); its orders cost nothing until the split is finished (D2).
    """
    now = datetime.now(UTC)
    copy = Offer(
        offer_id=copy_id,
        supplier_name=original.supplier_name,
        name=original.name,
        description=original.description,
        images=[],
        price_per_unit=original.price_per_unit,
        wholesale_box_size=original.wholesale_box_size,
        max_quantity=original.max_quantity,
        status=original.status,
        created_at=now,
        packaging=original.packaging,
        bin_skip=[],
        split_kind=SplitKind.COPY.value,
        split_partner=original.offer_id,
        split_role=SplitRole.COPY.value,
        split_pending=True,
    )
    box_pairs = [
        (box, replace(box, box_id=str(uuid.uuid4()), offer_id=copy_id, status=BoxStatus.ORDERED.value)) for box in boxes
    ]
    copy_box_ids = {box.box_id: copied.box_id for box, copied in box_pairs}
    order_pairs = [
        (
            order,
            Order(
                order_id=str(uuid.uuid4()),
                customer_id=order.customer_id,
                box_id=copy_box_ids[order.box_id],
                offer_id=copy_id,
                quantity=int(order.quantity),
                received_quantity=0,
                unit_price=Decimal("0"),
                total_price=Decimal("0"),
                credit_applied=Decimal("0"),
                payment_link=None,
                status=order.status,
                placed_by_admin=order.placed_by_admin,
                created_at=order.created_at,
                update_date=now,
                bin_rule_id=order.bin_rule_id,
            ),
        )
        for order in orders
    ]
    return copy, box_pairs, order_pairs


def build_move_copy(original: Offer, copy_id: int) -> Offer:
    """The copy of /move_boxes (D6): the original without boxes, orders or images; the boxes move to it (D8)"""
    copy, _, _ = build_split_copy(original, copy_id, [], [])
    copy.split_kind = SplitKind.MOVE.value
    return copy


@dataclass(frozen=True)
class SplitSide:
    """One offer of a split: its current name and price, its orders, and the boxes that take part in the split
    (None: all of them, as for the copy; D4). Orders in other boxes (an earlier, delivered round) are left out (D3)."""

    offer_id: int
    name: str
    price: Decimal
    orders: list[Order]
    box_ids: set[str] | None = None


@dataclass(frozen=True)
class OfferLine:
    """What a customer has in one offer after the split"""

    offer_id: int
    name: str
    quantity: int
    unit_price: Decimal
    total: Decimal


@dataclass
class CustomerChange:
    """One customer of a split: before (old name, quantity, total) and after (a line per offer), N1 and N2"""

    customer_id: str
    old_name: str
    old_quantity: int = 0
    old_total: Decimal = Decimal("0")
    lines: list[OfferLine] = field(default_factory=list)

    @property
    def new_total(self) -> Decimal:
        return sum((line.total for line in self.lines), Decimal("0"))

    @property
    def changed(self) -> bool:
        """False when the name of every offer and the total stay the same: then the customer gets no message (N1)"""
        renamed = any(line.name != self.old_name for line in self.lines)
        return renamed or self.new_total != self.old_total


def involved_orders(orders: Iterable[Order], box_ids: set[str] | None) -> list[Order]:
    """The orders that take part in a split: not cancelled, and in one of ``box_ids`` (None: in any box)"""
    return [
        order
        for order in orders
        if order.status != OrderStatus.CANCELLED.value and (box_ids is None or order.box_id in box_ids)
    ]


def customer_changes(kind: str, old_name: str, original: SplitSide, copy: SplitSide) -> list[CustomerChange]:
    """Per customer with an order in the split: the old name, quantity and total, and the new lines, ordered by
    customer id.

    The old total is the sum of what the orders of both offers cost now (D2). The old quantity: with a copy (A) every
    customer has the same units in both offers, so it is what they ordered in the original; with moved boxes (B) the
    units of both offers were one order.
    """
    changes: dict[str, CustomerChange] = {}
    for side in (original, copy):
        quantities: dict[str, int] = {}
        for order in involved_orders(side.orders, side.box_ids):
            change = changes.setdefault(order.customer_id, CustomerChange(order.customer_id, old_name))
            change.old_total += order.total_price or Decimal("0")
            if kind == SplitKind.MOVE.value or side is original:
                change.old_quantity += int(order.quantity)
            quantities[order.customer_id] = quantities.get(order.customer_id, 0) + int(order.quantity)
        for customer_id, quantity in quantities.items():
            changes[customer_id].lines.append(
                OfferLine(side.offer_id, side.name, quantity, side.price, side.price * quantity)
            )
    return [changes[customer_id] for customer_id in sorted(changes)]
