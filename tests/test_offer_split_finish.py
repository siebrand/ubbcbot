"""Repricing the orders of a split and closing it (offer-split-design.md, OS-6; D10), against the (moto) database"""

from decimal import Decimal

import pytest

from models.entities import Box, Offer, Order
from services.database import DynamoDBService
from services.offer_cache import OfferCache
from services.offer_split import SplitWrite


@pytest.fixture
def db(dynamodb):
    OfferCache.invalidate_cache()
    service = DynamoDBService()
    service.create_offer(
        Offer(offer_id=12, name="Duo A+B", price_per_unit=Decimal("10"), wholesale_box_size=6, status="sold_out")
    )
    service.system_repo.table.put_item(Item={"counter_name": "offer_id", "value": 56})
    yield service
    OfferCache.invalidate_cache()


def box(db, box_id, quantity, created_at, status="ordered"):
    assert db.create_box(
        Box(box_id=box_id, offer_id=12, max_capacity=6, current_quantity=quantity, status=status, created_at=created_at)
    )


def order(db, customer, box_id, quantity, status="ordered", credit="0"):
    created = Order(
        customer_id=customer,
        box_id=box_id,
        offer_id=12,
        quantity=quantity,
        unit_price=Decimal("10"),
        total_price=Decimal("10") * quantity,
        credit_applied=Decimal(credit),
        status=status,
    )
    assert db.order_repo.create_order(created)
    return created


@pytest.fixture
def boxes(db):
    box(db, "earlier", 6, "2026-10-01T10:00:00+00:00", status="delivered")
    order(db, "kees", "earlier", 6, status="completed")
    box(db, "b1", 2, "2026-11-01T10:00:00+00:00")
    box(db, "b2", 3, "2026-11-01T11:00:00+00:00")
    order(db, "an", "b1", 2)
    order(db, "jan", "b2", 2)
    order(db, "piet", "b2", 1)
    order(db, "gone", "b2", 1, status="cancelled")


def split(db, kind):
    offer, all_boxes, orders = db.get_offer(12), db.get_boxes_by_offer(12), db.get_orders_by_offer(12)
    if kind == "copy":
        assert db.create_split_copy(offer, all_boxes, orders) == (SplitWrite.DONE, 57)
    else:
        assert db.move_boxes_to_copy(offer, all_boxes, orders, 1) == (SplitWrite.DONE, 57)
    db.update_offer(12, {"name": "Duo A", "price_per_unit": Decimal("6")})
    db.update_offer(57, {"name": "Duo B", "price_per_unit": Decimal("4")})


def prices(db, offer_id):
    return {(o.customer_id, o.status): (o.unit_price, o.total_price) for o in db.get_orders_by_offer(offer_id)}


class TestFinishing:
    def test_a_copy_every_order_gets_the_price_of_its_offer(self, db, boxes):
        split(db, "copy")

        result = db.finish_split(db.read_split(12))

        assert (result.outcome, result.first) == (SplitWrite.DONE, True)
        assert prices(db, 12) == {
            ("kees", "completed"): (Decimal("10"), Decimal("60")),  # an earlier round: untouched (D3)
            ("an", "ordered"): (Decimal("6"), Decimal("12")),
            ("jan", "ordered"): (Decimal("6"), Decimal("12")),
            ("piet", "ordered"): (Decimal("6"), Decimal("6")),
            ("gone", "cancelled"): (Decimal("10"), Decimal("10")),  # cancelled: untouched
        }
        assert prices(db, 57) == {
            ("an", "ordered"): (Decimal("4"), Decimal("8")),
            ("jan", "ordered"): (Decimal("4"), Decimal("8")),
            ("piet", "ordered"): (Decimal("4"), Decimal("4")),
        }

    def test_moved_boxes_every_order_gets_the_price_of_its_offer(self, db, boxes):
        split(db, "move")

        assert db.finish_split(db.read_split(57)).outcome is SplitWrite.DONE

        assert prices(db, 12)[("an", "ordered")] == (Decimal("6"), Decimal("12"))
        assert prices(db, 57) == {
            ("jan", "ordered"): (Decimal("4"), Decimal("8")),
            ("piet", "ordered"): (Decimal("4"), Decimal("4")),
            ("gone", "cancelled"): (Decimal("10"), Decimal("10")),
        }

    @pytest.mark.parametrize("kind", ["copy", "move"])
    def test_the_split_is_closed_and_its_origin_stays(self, db, boxes, kind):
        split(db, kind)

        db.finish_split(db.read_split(12))

        original, copy = db.get_offer(12), db.get_offer(57)
        assert (original.split_pending, copy.split_pending) == (False, False)
        assert original.split_finishing is False
        assert original.split_box_ids == []
        assert (original.split_kind, original.split_partner, original.split_role) == (kind, 57, "original")
        assert (copy.split_kind, copy.split_partner, copy.split_role) == (kind, 12, "copy")

    def test_the_credit_of_an_order_stays(self, db):
        box(db, "b1", 2, "2026-11-01T10:00:00+00:00")
        jan = order(db, "jan", "b1", 2, credit="3")
        split(db, "copy")

        db.finish_split(db.read_split(12))

        assert db.get_order(jan.order_id).credit_applied == Decimal("3")

    @pytest.mark.parametrize("status", ["ready_for_labeling", "labeling_completed"])
    def test_delivered_and_labeled_orders_are_repriced(self, db, boxes, status):
        split(db, "copy")
        an = next(o for o in db.get_orders_by_offer(12) if o.customer_id == "an")
        db.order_repo.update_order(an.order_id, {"status": status})

        assert db.finish_split(db.read_split(12)).outcome is SplitWrite.DONE

        assert db.get_order(an.order_id).total_price == Decimal("12")

    def test_after_finishing_it_cannot_be_finished_or_cancelled(self, db, boxes):
        split(db, "copy")
        db.finish_split(db.read_split(12))

        assert db.finish_split(db.read_split(12)).outcome is SplitWrite.NOT_PENDING
        assert db.cancel_split(12) is SplitWrite.NOT_PENDING
        assert db.get_offer(57) is not None


class TestRefused:
    @pytest.mark.parametrize("status", ["awaiting_payment", "completed"])
    @pytest.mark.parametrize("on", [12, 57])
    def test_once_a_payment_was_asked(self, db, boxes, status, on):
        split(db, "copy")
        asked = next(o for o in db.get_orders_by_offer(on) if o.customer_id == "jan")
        db.order_repo.update_order(asked.order_id, {"status": status})

        result = db.finish_split(db.read_split(12))

        assert result.outcome is SplitWrite.PAYMENT_REQUESTED
        assert [o.order_id for o in result.blocking] == [asked.order_id]
        assert prices(db, 12)[("an", "ordered")] == (Decimal("10"), Decimal("20"))
        assert db.get_offer(12).split_pending is True
        assert db.get_offer(12).split_finishing is False

    def test_an_order_that_changed_after_it_was_read(self, db, boxes):
        split(db, "copy")
        state = db.read_split(12)
        jan = next(o for o in db.get_orders_by_offer(57) if o.customer_id == "jan")
        db.order_repo.update_order(jan.order_id, {"status": "ready_for_labeling"})

        assert db.finish_split(state).outcome is SplitWrite.CHANGED

        assert db.get_offer(12).split_pending is True


class TestAgain:
    def test_a_second_finish_after_a_half_one_completes_it_without_being_first(self, db, boxes):
        split(db, "copy")
        state = db.read_split(12)
        # The first finish claimed the split and repriced one order, then stopped
        assert db.offer_repo.claim_split_finish(state.original, state.copy.offer_id) is True
        an = next(o for o in state.original_orders if o.customer_id == "an")
        assert db.set_order_price(an, Decimal("6"), Decimal("12"))

        result = db.finish_split(db.read_split(12))

        assert (result.outcome, result.first) == (SplitWrite.DONE, False)
        assert prices(db, 12)[("an", "ordered")] == (Decimal("6"), Decimal("12"))
        assert prices(db, 57)[("an", "ordered")] == (Decimal("4"), Decimal("8"))
        assert db.get_offer(12).split_pending is False

    def test_a_split_that_is_being_finished_cannot_be_cancelled(self, db, boxes):
        split(db, "move")
        state = db.read_split(12)
        db.offer_repo.claim_split_finish(state.original, state.copy.offer_id)

        assert db.cancel_split(12) is SplitWrite.FINISHING
        assert db.cancel_split_as_read(state) is SplitWrite.CHANGED  # read before the claim: the write refuses

        assert db.get_offer(57) is not None


class TestInParts:
    def test_more_than_a_transaction_holds_is_written_in_parts(self, db):
        orders = []
        for n in range(150):
            created = order(db, f"c{n}", "b1", 1)
            orders.append((created, Decimal("6"), Decimal("6")))

        assert db.order_repo.set_prices_as_read(orders) is True

        assert {o.total_price for o in db.get_orders_by_offer(12)} == {Decimal("6")}

    def test_a_part_that_fails_stops_the_rest(self, db):
        first = order(db, "an", "b1", 1)
        changed = order(db, "jan", "b1", 1)
        db.order_repo.update_order(changed.order_id, {"quantity": 2})

        assert db.order_repo.set_prices_as_read([(first, Decimal("6"), Decimal("6")), (changed, 6, 6)]) is False
