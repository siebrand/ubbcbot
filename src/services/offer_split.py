"""Splitting an offer (offer-split-design.md): what each customer had before the split and has after it.

Pure functions, no database: the caller reads the orders and passes the offers with their current (new) name and
price. Before the split is finished nothing changed financially (D2): the copies of /split_offer cost €0 and the
orders moved by /move_boxes keep their old price, so what a customer paid before the split is the sum of their
orders in both offers. That is the "was" total, without a snapshot.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal

from models.entities import Order, OrderStatus, SplitKind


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
