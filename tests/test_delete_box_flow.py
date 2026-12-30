"""/delete_box against the (mocked) database: which boxes it deletes, by full or short id, and which it refuses."""

from decimal import Decimal
from unittest.mock import Mock

import pytest

from handlers.admin.offer.boxes import DELETE_BOX_MATCHES_SHOWN, DELETE_BOX_MIN_ID_LENGTH, BoxManagementHandler
from models.entities import AuthorizationStatus, Box, Customer, Offer, OfferStatus, Order
from services.database import DynamoDBService
from services.user_cache import UserCache
from tests.constants import ADMIN_ID

PRICE = Decimal("2.50")


@pytest.fixture
def db(dynamodb):
    UserCache.invalidate_cache()
    service = DynamoDBService()
    service.create_offer(
        Offer(offer_id=7, name="Pils", price_per_unit=PRICE, wholesale_box_size=6, status=OfferStatus.ACTIVE.value)
    )
    yield service
    UserCache.invalidate_cache()


@pytest.fixture
def handler(db):
    handler = BoxManagementHandler(db, ADMIN_ID, "prod", "token")
    handler.sent = []

    def send(chat, text, **kwargs):
        handler.sent.append((chat, text, kwargs))
        return {"success": True}

    handler._send_message = Mock(side_effect=send)
    handler.sync_offer_messages = Mock()
    return handler


def box(db, box_id, quantity=0, status="open", offer_id=7):
    assert db.create_box(
        Box(box_id=box_id, offer_id=offer_id, max_capacity=6, current_quantity=quantity, status=status)
    )


def order(db, box_id, status="pending"):
    jan = db.create_customer(
        Customer(telegram_user_id=42, first_name="Jan", authorization_status=AuthorizationStatus.APPROVED.value)
    )
    assert db.order_repo.create_order(
        Order(
            order_id=f"order-{box_id}",
            customer_id=jan.customer_id,
            box_id=box_id,
            offer_id=7,
            quantity=2,
            unit_price=PRICE,
            total_price=PRICE * 2,
            status=status,
        )
    )


class TestDeleted:
    def test_an_empty_open_box_by_its_full_id(self, handler, db):
        box(db, "aaaa1111-full-id")

        result = handler.handle_delete_box(ADMIN_ID, ["aaaa1111-full-id"])

        assert result == {"status": "deleted", "box_id": "aaaa1111-full-id", "offer_id": 7}
        assert db.get_box("aaaa1111-full-id") is None
        assert "aaaa1111" in handler.sent[-1][1]
        handler.sync_offer_messages.assert_called_once_with(7)

    def test_by_the_short_id_from_list_boxes(self, handler, db):
        box(db, "aaaa1111-full-id")
        box(db, "bbbb2222-full-id")

        assert handler.handle_delete_box(ADMIN_ID, ["aaaa1111"])["status"] == "deleted"
        assert db.get_box("aaaa1111-full-id") is None
        assert db.get_box("bbbb2222-full-id") is not None

    def test_the_short_id_in_capitals(self, handler, db):
        box(db, "aaaa1111-full-id")

        assert handler.handle_delete_box(ADMIN_ID, ["AAAA1111"])["status"] == "deleted"

    def test_an_empty_full_box(self, handler, db):
        box(db, "aaaa1111-full-id", status="full")

        assert handler.handle_delete_box(ADMIN_ID, ["aaaa1111"])["status"] == "deleted"

    def test_an_exact_id_wins_over_longer_ids_that_start_with_it(self, handler, db):
        box(db, "aaaa1111")
        box(db, "aaaa1111-longer")

        assert handler.handle_delete_box(ADMIN_ID, ["aaaa1111"])["box_id"] == "aaaa1111"
        assert db.get_box("aaaa1111-longer") is not None

    def test_a_box_with_only_cancelled_orders(self, handler, db):
        box(db, "aaaa1111-full-id")
        order(db, "aaaa1111-full-id", status="cancelled")

        assert handler.handle_delete_box(ADMIN_ID, ["aaaa1111"])["status"] == "deleted"


class TestRefused:
    @pytest.mark.parametrize("args", [[], ["a", "b"]])
    def test_usage(self, handler, args):
        assert handler.handle_delete_box(ADMIN_ID, args) == {"status": "invalid_args"}
        assert "/delete_box" in handler.sent[-1][1]

    def test_unknown_id(self, handler, db):
        box(db, "aaaa1111-full-id")

        assert handler.handle_delete_box(ADMIN_ID, ["cccc1111"]) == {"status": "box_not_found"}

    @pytest.mark.parametrize("box_id", ["a", "aaaa111"])
    def test_an_id_shorter_than_the_short_id_is_not_matched(self, handler, db, box_id):
        """Fewer characters than /list_boxes shows would match many boxes: nothing is looked up"""
        box(db, "aaaa1111-full-id")
        db.get_all_boxes = Mock(wraps=db.get_all_boxes)

        assert handler.handle_delete_box(ADMIN_ID, [box_id]) == {"status": "id_too_short"}
        assert f"{DELETE_BOX_MIN_ID_LENGTH} tekens" in handler.sent[-1][1]
        db.get_all_boxes.assert_not_called()
        assert db.get_box("aaaa1111-full-id") is not None

    def test_a_short_id_of_several_boxes_lists_them(self, handler, db):
        box(db, "aaaa1111-one")
        box(db, "aaaa1111-two")

        assert handler.handle_delete_box(ADMIN_ID, ["aaaa1111"]) == {"status": "ambiguous", "matches": 2}
        text = handler.sent[-1][1]
        assert "aaaa1111-one (7)" in text
        assert "aaaa1111-two (7)" in text
        assert "en nog" not in text
        assert db.get_box("aaaa1111-one") is not None
        assert db.get_box("aaaa1111-two") is not None

    def test_a_short_id_of_many_boxes_lists_a_few_and_counts_the_rest(self, handler, db):
        """However many boxes share the short id, the answer is one short message"""
        box_ids = [f"aaaa1111-{i:04d}" for i in range(120)]
        for box_id in box_ids:
            box(db, box_id)

        assert handler.handle_delete_box(ADMIN_ID, ["aaaa1111"]) == {"status": "ambiguous", "matches": 120}
        assert len(handler.sent) == 1
        text = handler.sent[0][1]
        assert len(text) < 4000
        assert [box_id for box_id in box_ids if box_id in text] == box_ids[:DELETE_BOX_MATCHES_SHOWN]
        assert f"… en nog {120 - DELETE_BOX_MATCHES_SHOWN}" in text

    def test_a_box_with_units(self, handler, db):
        box(db, "aaaa1111-full-id", quantity=2)

        assert handler.handle_delete_box(ADMIN_ID, ["aaaa1111"]) == {"status": "box_not_empty"}
        assert db.get_box("aaaa1111-full-id") is not None

    def test_a_box_that_an_order_still_points_to(self, handler, db):
        """The quantity says empty, but an order is in it: the box is kept (/audit_offer sorts it out)"""
        box(db, "aaaa1111-full-id")
        order(db, "aaaa1111-full-id")

        assert handler.handle_delete_box(ADMIN_ID, ["aaaa1111"]) == {"status": "box_not_empty"}
        assert db.get_box("aaaa1111-full-id") is not None

    def test_an_ordered_box_points_to_process_delivery(self, handler, db):
        box(db, "aaaa1111-full-id", status="ordered")

        assert handler.handle_delete_box(ADMIN_ID, ["aaaa1111"]) == {"status": "box_ordered"}
        assert "/process_delivery" in handler.sent[-1][1]
        assert db.get_box("aaaa1111-full-id") is not None

    def test_a_delivered_box(self, handler, db):
        box(db, "aaaa1111-full-id", status="delivered")

        assert handler.handle_delete_box(ADMIN_ID, ["aaaa1111"]) == {"status": "box_delivered"}
        assert db.get_box("aaaa1111-full-id") is not None

    @pytest.mark.parametrize("status", [OfferStatus.COMPLETED.value, OfferStatus.INACTIVE.value])
    def test_a_box_of_a_closed_offer(self, handler, db, status):
        db.update_offer(7, {"status": status})
        box(db, "aaaa1111-full-id")

        assert handler.handle_delete_box(ADMIN_ID, ["aaaa1111"]) == {"status": "offer_closed"}
        assert db.get_box("aaaa1111-full-id") is not None

    def test_a_box_of_an_offer_being_split(self, handler, db):
        db.update_offer(7, {"split_pending": True})
        box(db, "aaaa1111-full-id")

        assert handler.handle_delete_box(ADMIN_ID, ["aaaa1111"]) == {"status": "split_pending"}
        assert db.get_box("aaaa1111-full-id") is not None

    def test_a_box_filled_after_it_was_read_is_kept(self, handler, db):
        """The delete is conditional: an order that joins the box between the check and the delete keeps it"""
        box(db, "aaaa1111-full-id")
        db.delete_box_if_empty = Mock(return_value=False)

        assert handler.handle_delete_box(ADMIN_ID, ["aaaa1111"]) == {"status": "not_deleted"}
        handler.sync_offer_messages.assert_not_called()
