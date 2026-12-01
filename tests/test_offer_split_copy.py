"""Copying an offer with its ordered boxes and orders in one transaction (offer-split-design.md, OS-3; D6, D7, D11),
against the (moto) database"""

from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError

import repositories.offer_repository as offer_repository
from models.entities import Box, Offer, Order
from services.database import DynamoDBService
from services.offer_cache import OfferCache
from services.offer_split import MAX_TRANSACTION_ITEMS, SplitWrite


@pytest.fixture
def db(dynamodb):
    OfferCache.invalidate_cache()
    service = DynamoDBService()
    service.create_offer(
        Offer(
            offer_id=12,
            supplier_name="Brouwerij",
            name="Duo A+B",
            description="<b>Twee</b> bieren",
            price_per_unit=Decimal("10"),
            wholesale_box_size=6,
            max_quantity=4,
            status="sold_out",
            images=["https://ubbc-bot-test-images.s3.amazonaws.com/offers/12/a.jpg"],
            bin_skip=["*"],
        )
    )
    service.system_repo.table.put_item(Item={"counter_name": "offer_id", "value": 56})
    yield service
    OfferCache.invalidate_cache()


def box(db, box_id, quantity, status="ordered", created_at="2026-11-01T10:00:00+00:00"):
    created = Box(
        box_id=box_id, offer_id=12, max_capacity=6, current_quantity=quantity, status=status, created_at=created_at
    )
    assert db.create_box(created)
    return created


def order(db, customer, box_id, quantity, status="ordered", **extra):
    created = Order(
        customer_id=customer,
        box_id=box_id,
        offer_id=12,
        quantity=quantity,
        unit_price=Decimal("10"),
        total_price=Decimal("10") * quantity,
        status=status,
        created_at="2026-11-02T10:00:00+00:00",
        **extra,
    )
    assert db.order_repo.create_order(created)
    return created


def copy_offer(db):
    original = db.get_offer(12)
    boxes = db.get_boxes_by_offer(12)
    orders = db.get_orders_by_offer(12)
    return db.create_split_copy(original, boxes, orders)


def events(dynamodb):
    return dynamodb.Table("ubbc-bot-test-order-history").scan()["Items"]


class TestTheCopy:
    def test_the_copy_offer_is_the_original_without_publication(self, db):
        box(db, "b1", 2)
        order(db, "jan", "b1", 2)

        result, copy_id = copy_offer(db)

        assert result is SplitWrite.DONE
        assert copy_id == 57
        copy = db.get_offer(57)
        assert (copy.supplier_name, copy.name, copy.description) == ("Brouwerij", "Duo A+B", "<b>Twee</b> bieren")
        assert (copy.price_per_unit, copy.wholesale_box_size, copy.max_quantity) == (Decimal("10"), 6, 4)
        assert copy.status == "sold_out"
        assert copy.bin_skip == []
        assert copy.images == []  # copied after the transaction (OS-7)
        assert (copy.split_kind, copy.split_partner, copy.split_role) == ("copy", 12, "copy")
        assert copy.split_pending is True
        assert copy.split_box_ids == []

    def test_the_original_records_the_split(self, db):
        box(db, "b1", 2)
        box(db, "b2", 1)
        order(db, "jan", "b1", 2)
        order(db, "piet", "b2", 1)

        copy_offer(db)

        original = db.get_offer(12)
        assert (original.split_kind, original.split_partner, original.split_role) == ("copy", 57, "original")
        assert original.split_pending is True
        assert sorted(original.split_box_ids) == ["b1", "b2"]
        assert original.split_old_name == "Duo A+B"
        assert (original.name, original.price_per_unit, original.status) == ("Duo A+B", Decimal("10"), "sold_out")

    def test_each_ordered_box_and_order_is_copied_at_no_cost(self, db):
        box(db, "b1", 3, created_at="2026-11-01T09:00:00+00:00")
        order(db, "jan", "b1", 2, placed_by_admin=True, bin_rule_id="rule-1", credit_applied=Decimal("1"))
        order(db, "piet", "b1", 1, payment_link="https://pay")

        copy_offer(db)

        [copy_box] = db.get_boxes_by_offer(57)
        assert copy_box.box_id != "b1"
        assert (copy_box.max_capacity, copy_box.current_quantity, copy_box.status) == (6, 3, "ordered")
        assert copy_box.created_at == "2026-11-01T09:00:00+00:00"

        copies = {o.customer_id: o for o in db.get_orders_by_offer(57)}
        assert set(copies) == {"jan", "piet"}
        jan = copies["jan"]
        assert jan.box_id == copy_box.box_id
        assert (jan.quantity, jan.status, jan.placed_by_admin, jan.bin_rule_id) == (2, "ordered", True, "rule-1")
        assert jan.created_at == "2026-11-02T10:00:00+00:00"
        assert (jan.unit_price, jan.total_price, jan.credit_applied, jan.received_quantity) == (0, 0, 0, 0)
        assert copies["piet"].payment_link is None
        # The originals are untouched
        assert sorted(o.total_price for o in db.get_orders_by_offer(12)) == [Decimal("10"), Decimal("20")]

    def test_cancelled_orders_are_not_copied(self, db):
        box(db, "b1", 2)
        order(db, "jan", "b1", 2)
        order(db, "piet", "b1", 1, status="cancelled")

        copy_offer(db)

        assert [o.customer_id for o in db.get_orders_by_offer(57)] == ["jan"]

    def test_a_delivered_round_is_not_copied(self, db):
        box(db, "earlier", 6, status="delivered")
        order(db, "an", "earlier", 6, status="completed")
        box(db, "b1", 2)
        order(db, "jan", "b1", 2)

        copy_offer(db)

        assert [b.current_quantity for b in db.get_boxes_by_offer(57)] == [2]
        assert [o.customer_id for o in db.get_orders_by_offer(57)] == ["jan"]
        assert db.get_offer(12).split_box_ids == ["b1"]

    def test_no_order_created_events(self, db, dynamodb):
        box(db, "b1", 2)
        order(db, "jan", "b1", 2)

        copy_offer(db)

        assert events(dynamodb) == []


class TestAllOrNothing:
    def test_an_order_changed_since_it_was_read(self, db):
        box(db, "b1", 2)
        jan = order(db, "jan", "b1", 2)
        original, boxes, orders = db.get_offer(12), db.get_boxes_by_offer(12), db.get_orders_by_offer(12)
        db.order_repo.update_order(jan.order_id, {"status": "ready_for_labeling"})

        assert db.create_split_copy(original, boxes, orders) == (SplitWrite.CHANGED, None)

        assert db.get_offer(57) is None
        assert db.get_boxes_by_offer(57) == []
        assert db.get_orders_by_offer(57) == []
        assert db.get_offer(12).split_pending is False

    def test_a_box_delivered_since_it_was_read(self, db):
        box(db, "b1", 2)
        order(db, "jan", "b1", 2)
        original, boxes, orders = db.get_offer(12), db.get_boxes_by_offer(12), db.get_orders_by_offer(12)
        db.update_box("b1", {"status": "delivered"})

        assert db.create_split_copy(original, boxes, orders)[0] is SplitWrite.CHANGED
        assert db.get_offer(57) is None

    def test_an_offer_split_in_the_meantime(self, db):
        box(db, "b1", 2)
        order(db, "jan", "b1", 2)
        original, boxes, orders = db.get_offer(12), db.get_boxes_by_offer(12), db.get_orders_by_offer(12)
        db.update_offer(12, {"split_pending": True})

        assert db.create_split_copy(original, boxes, orders)[0] is SplitWrite.CHANGED
        assert db.get_orders_by_offer(57) == []

    def test_an_offer_whose_status_changed(self, db):
        box(db, "b1", 2)
        order(db, "jan", "b1", 2)
        original, boxes, orders = db.get_offer(12), db.get_boxes_by_offer(12), db.get_orders_by_offer(12)
        db.update_offer(12, {"status": "active"})

        assert db.create_split_copy(original, boxes, orders)[0] is SplitWrite.CHANGED

    def test_an_earlier_finished_split_does_not_stand_in_the_way(self, db):
        db.update_offer(12, {"split_kind": "move", "split_partner": 40, "split_role": "copy", "split_pending": False})
        box(db, "b1", 2)
        order(db, "jan", "b1", 2)

        assert copy_offer(db) == (SplitWrite.DONE, 57)
        assert db.get_offer(12).split_role == "original"


class TestAFailingDatabase:
    @pytest.mark.parametrize(
        "error",
        [ClientError({"Error": {"Code": "InternalServerError", "Message": "x"}}, "TransactWriteItems"), OSError()],
    )
    def test_nothing_is_written_and_it_says_so(self, db, error):
        box(db, "b1", 2)
        order(db, "jan", "b1", 2)
        client = MagicMock()
        client.transact_write_items.side_effect = error

        with patch.object(offer_repository.boto3, "client", return_value=client):
            assert copy_offer(db) == (SplitWrite.FAILED, None)

        assert db.get_offer(12).split_pending is False


class TestTheSize:
    def test_more_than_a_transaction_holds_is_refused(self, db):
        # 2 + a check and a copy per box and per order: 2 + 2 * (1 + 49) = 102
        box(db, "b1", 6)
        for n in range(49):
            order(db, f"c{n}", "b1", 1)

        assert copy_offer(db) == (SplitWrite.TOO_LARGE, None)

        assert db.get_offer(57) is None
        assert db.get_offer(12).split_pending is False

    def test_the_largest_copy_that_fits(self, db):
        box(db, "b1", 6)
        for n in range(48):
            order(db, f"c{n}", "b1", 1)

        assert copy_offer(db)[0] is SplitWrite.DONE
        assert len(db.get_orders_by_offer(57)) == 48
        assert MAX_TRANSACTION_ITEMS == 100
