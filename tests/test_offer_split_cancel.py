"""Undoing a pending split (offer-split-design.md, OS-5; D12), against the (moto) database: both kinds go back to how
they were before phase 1, except for the name, price and description, in one transaction"""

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


def order(db, customer, box_id, quantity, status="ordered"):
    created = Order(
        customer_id=customer,
        box_id=box_id,
        offer_id=12,
        quantity=quantity,
        unit_price=Decimal("10"),
        total_price=Decimal("10") * quantity,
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


def snapshot(dynamodb):
    """Every box and order as stored"""
    boxes = sorted(dynamodb.Table("ubbc-bot-test-boxes").scan()["Items"], key=lambda item: item["box_id"])
    orders = sorted(dynamodb.Table("ubbc-bot-test-orders").scan()["Items"], key=lambda item: item["order_id"])
    return boxes, orders


def split(db, kind):
    offer, all_boxes, orders = db.get_offer(12), db.get_boxes_by_offer(12), db.get_orders_by_offer(12)
    if kind == "copy":
        result = db.create_split_copy(offer, all_boxes, orders)
    else:
        result = db.move_boxes_to_copy(offer, all_boxes, orders, 1)
    assert result == (SplitWrite.DONE, 57)


@pytest.mark.parametrize("kind", ["copy", "move"])
class TestBackToBefore:
    def test_boxes_orders_and_offer_are_as_before(self, db, dynamodb, boxes, kind):
        before = snapshot(dynamodb)
        offer_before = db.get_offer(12)
        split(db, kind)

        assert db.cancel_split(12) is SplitWrite.DONE

        assert snapshot(dynamodb) == before
        assert db.get_offer(57) is None
        assert db.get_offer(12) == offer_before

    def test_it_can_be_cancelled_from_the_copy(self, db, dynamodb, boxes, kind):
        before = snapshot(dynamodb)
        split(db, kind)

        assert db.cancel_split(57) is SplitWrite.DONE

        assert snapshot(dynamodb) == before
        assert db.get_offer(57) is None

    def test_name_price_and_description_changed_in_phase_2_stay(self, db, boxes, kind):
        split(db, kind)
        db.update_offer(12, {"name": "Duo A", "price_per_unit": Decimal("6"), "description": "Alleen A"})

        assert db.cancel_split(12) is SplitWrite.DONE

        offer = db.get_offer(12)
        assert (offer.name, offer.price_per_unit, offer.description) == ("Duo A", Decimal("6"), "Alleen A")
        assert offer.split_pending is False
        assert (offer.split_kind, offer.split_partner, offer.split_old_name) == (None, None, None)

    def test_the_offer_can_be_split_again(self, db, boxes, kind):
        split(db, kind)
        assert db.cancel_split(12) is SplitWrite.DONE
        db.system_repo.table.put_item(Item={"counter_name": "offer_id", "value": 56})

        split(db, kind)

    def test_cancelling_twice_changes_nothing(self, db, dynamodb, boxes, kind):
        split(db, kind)
        assert db.cancel_split(12) is SplitWrite.DONE
        after = snapshot(dynamodb)

        assert db.cancel_split(12) is SplitWrite.NOT_PENDING
        assert snapshot(dynamodb) == after

    @pytest.mark.parametrize("on", ["original", "copy"])
    def test_refused_once_something_was_delivered(self, db, dynamodb, boxes, kind, on):
        split(db, kind)
        offer_id = 12 if on == "original" else 57
        [delivered, *_] = [o for o in db.get_orders_by_offer(offer_id) if o.status == "ordered"]
        db.order_repo.update_order(delivered.order_id, {"status": "ready_for_labeling"})
        db.update_box(delivered.box_id, {"status": "delivered"})
        before = snapshot(dynamodb)

        assert db.cancel_split(12) is SplitWrite.NOT_ORDERED

        assert snapshot(dynamodb) == before
        assert db.get_offer(57) is not None
        assert db.get_offer(12).split_pending is True

    def test_refused_when_something_changed_after_it_was_read(self, db, boxes, kind):
        split(db, kind)
        state = db.read_split(12)
        [copied, *_] = [o for o in db.get_orders_by_offer(57) if o.status == "ordered"]
        db.order_repo.update_order(copied.order_id, {"status": "ready_for_labeling"})

        assert db.cancel_split_as_read(state) is SplitWrite.CHANGED

        assert db.get_offer(57) is not None
        assert db.get_offer(12).split_pending is True


def test_an_offer_without_a_split(db, boxes):
    assert db.cancel_split(12) is SplitWrite.NOT_PENDING
    assert db.cancel_split(99) is SplitWrite.NOT_PENDING


def test_the_images_of_the_copy_are_removed(db, boxes, monkeypatch):
    removed = []

    def delete_offer_images(offer_id):
        removed.append(offer_id)
        return True

    monkeypatch.setattr(db.images, "delete_offer_images", delete_offer_images)
    split(db, "copy")

    assert db.cancel_split(12) is SplitWrite.DONE

    assert removed == [57]


def test_read_split_finds_both_offers_from_either_side(db, boxes):
    split(db, "copy")

    for offer_id in (12, 57):
        state = db.read_split(offer_id)
        assert (state.original.offer_id, state.copy.offer_id, state.kind, state.pending) == (12, 57, "copy", True)
        assert len(state.copy_boxes) == 2
        assert len(state.involved_copy_orders()) == 3
        assert len(state.involved_original_orders()) == 3  # not the cancelled one, not the earlier round
    assert db.read_split(99) is None
