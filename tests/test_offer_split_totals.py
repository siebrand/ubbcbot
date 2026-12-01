"""Per-customer totals before and after a split (offer-split-design.md, OS-2; D2, D3, N1, N2): a pure function over
the orders of both offers"""

from decimal import Decimal

from models.entities import Order
from services.offer_split import SplitSide, customer_changes, involved_orders


def order(customer, box, quantity, total, offer_id=12, status="ordered"):
    return Order(
        customer_id=customer,
        box_id=box,
        offer_id=offer_id,
        quantity=quantity,
        unit_price=Decimal(total) / quantity,
        total_price=Decimal(total),
        status=status,
    )


def by_customer(changes):
    return {change.customer_id: change for change in changes}


class TestInvolvedOrders:
    def test_only_orders_in_the_boxes_and_not_cancelled(self):
        kept = order("jan", "b1", 1, "10")
        orders = [kept, order("jan", "b1", 1, "10", status="cancelled"), order("jan", "old", 1, "10")]

        assert involved_orders(orders, {"b1"}) == [kept]

    def test_without_boxes_every_order_takes_part(self):
        orders = [order("jan", "c1", 1, "0"), order("piet", "c2", 2, "0")]

        assert involved_orders(orders, None) == orders


class TestCopyA:
    """/split_offer: every customer has the same orders in both offers, the copies at €0 until the split is finished"""

    def test_old_total_is_what_they_paid_and_new_total_both_parts(self):
        original = SplitSide(12, "Duo A", Decimal("6"), [order("jan", "b1", 2, "20")], {"b1"})
        copy = SplitSide(57, "Duo B", Decimal("4"), [order("jan", "c1", 2, "0", offer_id=57)])

        [change] = customer_changes("copy", "Duo A+B", original, copy)

        assert change.customer_id == "jan"
        assert change.old_name == "Duo A+B"
        assert change.old_quantity == 2
        assert change.old_total == Decimal("20")
        assert [(line.offer_id, line.name, line.quantity, line.unit_price, line.total) for line in change.lines] == [
            (12, "Duo A", 2, Decimal("6"), Decimal("12")),
            (57, "Duo B", 2, Decimal("4"), Decimal("8")),
        ]
        assert change.new_total == Decimal("20")
        assert change.changed is True  # the names changed

    def test_a_customer_with_several_orders_gets_one_change(self):
        original = SplitSide(12, "A", Decimal("5"), [order("jan", "b1", 1, "10"), order("jan", "b2", 3, "30")])
        copy = SplitSide(57, "B", Decimal("5"), [order("jan", "c1", 1, "0", 57), order("jan", "c2", 3, "0", 57)])

        [change] = customer_changes("copy", "AB", original, copy)

        assert change.old_quantity == 4
        assert change.old_total == Decimal("40")
        assert [(line.quantity, line.total) for line in change.lines] == [(4, Decimal("20")), (4, Decimal("20"))]
        assert change.new_total == Decimal("40")


class TestMoveB:
    """/move_boxes: the moved orders keep their old price until the split is finished"""

    def test_a_moved_customer(self):
        original = SplitSide(12, "Trio A+B", Decimal("8"), [], {"b1"})
        copy = SplitSide(57, "Trio C", Decimal("3"), [order("jan", "c1", 2, "22", offer_id=57)])

        [change] = customer_changes("move", "Trio", original, copy)

        assert change.old_name == "Trio"
        assert change.old_quantity == 2
        assert change.old_total == Decimal("22")
        assert [(line.offer_id, line.name, line.quantity, line.total) for line in change.lines] == [
            (57, "Trio C", 2, Decimal("6"))
        ]
        assert change.new_total == Decimal("6")
        assert change.changed is True

    def test_a_customer_in_both_offers(self):
        original = SplitSide(12, "Trio A+B", Decimal("8"), [order("jan", "b1", 1, "11")], {"b1"})
        copy = SplitSide(57, "Trio C", Decimal("3"), [order("jan", "c1", 1, "11", offer_id=57)])

        [change] = customer_changes("move", "Trio", original, copy)

        assert change.old_quantity == 2
        assert change.old_total == Decimal("22")
        assert change.new_total == Decimal("11")

    def test_a_customer_who_stayed_sees_only_the_original_change(self):
        original = SplitSide(12, "Trio A+B", Decimal("8"), [order("piet", "b1", 1, "11")], {"b1"})
        copy = SplitSide(57, "Trio C", Decimal("3"), [order("jan", "c1", 1, "11", offer_id=57)])

        piet = by_customer(customer_changes("move", "Trio", original, copy))["piet"]

        assert [(line.offer_id, line.name, line.total) for line in piet.lines] == [(12, "Trio A+B", Decimal("8"))]
        assert piet.old_total == Decimal("11")
        assert piet.new_total == Decimal("8")
        assert piet.changed is True

    def test_a_customer_who_stayed_without_a_change_is_not_changed(self):
        original = SplitSide(12, "Trio", Decimal("11"), [order("piet", "b1", 1, "11")], {"b1"})
        copy = SplitSide(57, "Trio C", Decimal("3"), [order("jan", "c1", 1, "11", offer_id=57)])

        changes = by_customer(customer_changes("move", "Trio", original, copy))

        assert changes["piet"].changed is False
        assert changes["piet"].old_total == changes["piet"].new_total == Decimal("11")
        assert changes["jan"].changed is True


class TestWhatIsLeftOut:
    def test_cancelled_orders_count_nowhere(self):
        original = SplitSide(
            12, "A", Decimal("5"), [order("jan", "b1", 1, "10"), order("jan", "b1", 5, "50", status="cancelled")]
        )
        copy = SplitSide(
            57, "B", Decimal("5"), [order("jan", "c1", 1, "0", 57), order("piet", "c1", 1, "0", 57, "cancelled")]
        )

        [change] = customer_changes("copy", "AB", original, copy)

        assert change.customer_id == "jan"
        assert change.old_quantity == 1
        assert change.old_total == Decimal("10")

    def test_boxes_of_an_earlier_round_are_not_part_of_the_split(self):
        earlier = order("jan", "delivered-earlier", 3, "30")
        original = SplitSide(12, "A", Decimal("5"), [earlier, order("jan", "b1", 1, "10")], {"b1"})
        copy = SplitSide(57, "B", Decimal("5"), [order("jan", "c1", 1, "0", 57)])

        [change] = customer_changes("copy", "AB", original, copy)

        assert change.old_quantity == 1
        assert change.old_total == Decimal("10")
        assert change.lines[0].quantity == 1

    def test_an_unchanged_customer_needs_no_message(self):
        # Same name for both, the original keeps its price and the copy stays at €0
        original = SplitSide(12, "AB", Decimal("10"), [order("jan", "b1", 1, "10")])
        copy = SplitSide(57, "AB", Decimal("0"), [order("jan", "c1", 1, "0", 57)])

        [change] = customer_changes("copy", "AB", original, copy)

        assert change.changed is False

    def test_only_the_total_changed(self):
        original = SplitSide(12, "AB", Decimal("9"), [order("jan", "b1", 1, "10")])
        copy = SplitSide(57, "AB", Decimal("0"), [order("jan", "c1", 1, "0", 57)])

        [change] = customer_changes("copy", "AB", original, copy)

        assert change.changed is True
        assert change.new_total == Decimal("9")

    def test_customers_come_in_a_fixed_order(self):
        original = SplitSide(12, "A", Decimal("1"), [order("piet", "b1", 1, "1"), order("an", "b1", 1, "1")])
        copy = SplitSide(57, "B", Decimal("1"), [])

        assert [c.customer_id for c in customer_changes("copy", "AB", original, copy)] == ["an", "piet"]
