"""Moving the last ordered boxes of an offer to a copy in one transaction (offer-split-design.md, OS-4; D8, D11),
against the (moto) database"""

from decimal import Decimal

import pytest

from models.entities import Box, Offer, Order
from services.database import DynamoDBService
from services.offer_cache import OfferCache
from services.offer_split import SplitWrite, boxes_to_move


@pytest.fixture
def db(dynamodb):
    OfferCache.invalidate_cache()
    service = DynamoDBService()
    service.create_offer(
        Offer(
            offer_id=12,
            supplier_name="Brouwerij",
            name="Trio",
            price_per_unit=Decimal("11"),
            wholesale_box_size=6,
            status="sold_out",
        )
    )
    service.system_repo.table.put_item(Item={"counter_name": "offer_id", "value": 56})
    yield service
    OfferCache.invalidate_cache()


def box(db, box_id, quantity, created_at, status="ordered"):
    created = Box(
        box_id=box_id, offer_id=12, max_capacity=6, current_quantity=quantity, status=status, created_at=created_at
    )
    assert db.create_box(created)
    return created


def order(db, customer, box_id, quantity, status="ordered"):
    created = Order(
        customer_id=customer,
        box_id=box_id,
        offer_id=12,
        quantity=quantity,
        unit_price=Decimal("11"),
        total_price=Decimal("11") * quantity,
        status=status,
    )
    assert db.order_repo.create_order(created)
    return created


def three_boxes(db):
    """b1, b2 and b3, created in that order (b2 stored first, to show the order comes from created_at)"""
    box(db, "b2", 2, "2026-11-01T11:00:00+00:00")
    box(db, "b1", 2, "2026-11-01T10:00:00+00:00")
    box(db, "b3", 1, "2026-11-01T12:00:00+00:00")
    order(db, "an", "b1", 2)
    order(db, "jan", "b2", 2)
    order(db, "piet", "b3", 1)


def move(db, count):
    return db.move_boxes_to_copy(db.get_offer(12), db.get_boxes_by_offer(12), db.get_orders_by_offer(12), count)


class TestWhichBoxes:
    def test_the_last_ordered_boxes_on_created_at(self):
        boxes = [
            Box(box_id="b2", status="ordered", created_at="2026-11-01T11:00:00+00:00"),
            Box(box_id="old", status="delivered", created_at="2026-11-01T13:00:00+00:00"),
            Box(box_id="b1", status="ordered", created_at="2026-11-01T10:00:00+00:00"),
            Box(box_id="b3", status="ordered", created_at="2026-11-01T12:00:00+00:00"),
        ]

        assert [b.box_id for b in boxes_to_move(boxes, 2)] == ["b2", "b3"]
        assert [b.box_id for b in boxes_to_move(boxes, 1)] == ["b3"]


class TestMoving:
    def test_the_last_boxes_and_their_orders_go_to_the_copy(self, db):
        three_boxes(db)

        assert move(db, 2) == (SplitWrite.DONE, 57)

        assert sorted(b.box_id for b in db.get_boxes_by_offer(57)) == ["b2", "b3"]
        assert [b.box_id for b in db.get_boxes_by_offer(12)] == ["b1"]
        assert sorted(o.customer_id for o in db.get_orders_by_offer(57)) == ["jan", "piet"]
        assert [o.customer_id for o in db.get_orders_by_offer(12)] == ["an"]

    def test_nothing_else_changes_about_boxes_and_orders(self, db):
        three_boxes(db)

        move(db, 1)

        [moved_box] = db.get_boxes_by_offer(57)
        assert (moved_box.box_id, moved_box.current_quantity, moved_box.status) == ("b3", 1, "ordered")
        [moved] = db.get_orders_by_offer(57)
        assert (moved.box_id, moved.quantity, moved.status) == ("b3", 1, "ordered")
        assert (moved.unit_price, moved.total_price) == (Decimal("11"), Decimal("11"))  # the old price (D2)

    def test_the_copy_and_the_original_record_the_split(self, db):
        three_boxes(db)

        move(db, 1)

        copy = db.get_offer(57)
        assert (copy.name, copy.price_per_unit, copy.status, copy.images) == ("Trio", Decimal("11"), "sold_out", [])
        assert (copy.split_kind, copy.split_partner, copy.split_role, copy.split_pending) == ("move", 12, "copy", True)
        original = db.get_offer(12)
        assert (original.split_kind, original.split_partner, original.split_role) == ("move", 57, "original")
        assert original.split_pending is True
        assert original.split_box_ids == ["b1", "b2"]
        assert original.split_old_name == "Trio"

    def test_cancelled_orders_move_with_their_box(self, db):
        three_boxes(db)
        order(db, "kees", "b3", 1, status="cancelled")

        move(db, 1)

        assert sorted(o.customer_id for o in db.get_orders_by_offer(57)) == ["kees", "piet"]

    def test_a_delivered_round_stays(self, db):
        three_boxes(db)
        box(db, "earlier", 6, "2026-12-01T10:00:00+00:00", status="delivered")
        order(db, "kees", "earlier", 6, status="completed")

        move(db, 1)

        assert [b.box_id for b in db.get_boxes_by_offer(57)] == ["b3"]
        assert "kees" in {o.customer_id for o in db.get_orders_by_offer(12)}
        assert db.get_offer(12).split_box_ids == ["b1", "b2"]

    def test_no_order_created_events(self, db, dynamodb):
        three_boxes(db)

        move(db, 2)

        assert dynamodb.Table("ubbc-bot-test-order-history").scan()["Items"] == []

    @pytest.mark.parametrize("count", [0, 3, 4])
    def test_both_offers_keep_at_least_one_ordered_box(self, db, count):
        three_boxes(db)

        assert move(db, count) == (SplitWrite.FAILED, None)

        assert db.get_offer(57) is None
        assert len(db.get_boxes_by_offer(12)) == 3


class TestAllOrNothing:
    def test_an_order_changed_since_it_was_read(self, db):
        three_boxes(db)
        read = db.get_offer(12), db.get_boxes_by_offer(12), db.get_orders_by_offer(12)
        piet = next(o for o in read[2] if o.customer_id == "piet")
        db.order_repo.update_order(piet.order_id, {"status": "ready_for_labeling"})

        assert db.move_boxes_to_copy(*read, 2) == (SplitWrite.CHANGED, None)

        assert db.get_offer(57) is None
        assert len(db.get_boxes_by_offer(12)) == 3
        assert len(db.get_orders_by_offer(12)) == 3
        assert db.get_offer(12).split_pending is False

    def test_an_order_moved_into_a_box_since_it_was_read(self, db):
        three_boxes(db)
        read = db.get_offer(12), db.get_boxes_by_offer(12), db.get_orders_by_offer(12)
        db.box_repo.update_box("b3", {"current_quantity": 2})

        assert db.move_boxes_to_copy(*read, 1)[0] is SplitWrite.CHANGED
        assert db.get_box("b3").offer_id == 12

    def test_a_box_delivered_since_it_was_read(self, db):
        three_boxes(db)
        read = db.get_offer(12), db.get_boxes_by_offer(12), db.get_orders_by_offer(12)
        db.update_box("b3", {"status": "delivered"})

        assert db.move_boxes_to_copy(*read, 1)[0] is SplitWrite.CHANGED
        assert db.get_offer(57) is None

    def test_an_offer_with_a_pending_split(self, db):
        three_boxes(db)
        read = db.get_offer(12), db.get_boxes_by_offer(12), db.get_orders_by_offer(12)
        db.update_offer(12, {"split_pending": True})

        assert db.move_boxes_to_copy(*read, 1)[0] is SplitWrite.CHANGED


class TestTheSize:
    def test_more_than_a_transaction_holds_is_refused(self, db):
        # 2 + 2 moved boxes + 97 orders = 101
        box(db, "b1", 1, "2026-11-01T10:00:00+00:00")
        box(db, "b2", 6, "2026-11-01T11:00:00+00:00")
        box(db, "b3", 6, "2026-11-01T12:00:00+00:00")
        order(db, "an", "b1", 1)
        for n in range(97):
            order(db, f"c{n}", "b2" if n % 2 else "b3", 1)

        assert move(db, 2) == (SplitWrite.TOO_LARGE, None)

        assert db.get_offer(57) is None
        assert len(db.get_boxes_by_offer(12)) == 3

    def test_the_largest_move_that_fits(self, db):
        box(db, "b1", 1, "2026-11-01T10:00:00+00:00")
        box(db, "b2", 6, "2026-11-01T11:00:00+00:00")
        box(db, "b3", 6, "2026-11-01T12:00:00+00:00")
        order(db, "an", "b1", 1)
        for n in range(96):
            order(db, f"c{n}", "b2" if n % 2 else "b3", 1)

        assert move(db, 2)[0] is SplitWrite.DONE
        assert len(db.get_orders_by_offer(57)) == 96
