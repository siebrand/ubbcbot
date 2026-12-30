"""/move_boxes <offer> <count> (offer-split-design.md, OS-9; D5, D8, N8): the last ordered boxes and who is in them,
confirming and cancelling the preview, against the (moto) database"""

from decimal import Decimal
from unittest.mock import Mock

import pytest

from handlers.admin.offer_split_commands import OfferSplitCommands
from models.entities import AuthorizationStatus, Box, Customer, Offer, Order
from services.database import DynamoDBService
from services.offer_cache import OfferCache
from services.offer_split import SplitWrite
from services.user_cache import UserCache
from tests.constants import ADMIN_ID


@pytest.fixture
def db(dynamodb):
    UserCache.invalidate_cache()
    OfferCache.invalidate_cache()
    service = DynamoDBService()
    service.create_offer(
        Offer(offer_id=12, name="Trio", price_per_unit=Decimal("11"), wholesale_box_size=6, status="sold_out")
    )
    service.system_repo.table.put_item(Item={"counter_name": "offer_id", "value": 56})
    service.copy_split_images = Mock(return_value=True)
    yield service
    UserCache.invalidate_cache()
    OfferCache.invalidate_cache()


@pytest.fixture
def handler(db):
    handler = OfferSplitCommands(db, ADMIN_ID, "prod", "token")
    handler.sent = []
    handler._send_message = Mock(
        side_effect=lambda chat, text, parse_mode=None, reply_markup=None, **kw: (
            handler.sent.append((chat, text, reply_markup)) or {"success": True}
        )
    )
    handler._notify_customer = Mock()
    handler.sync_offer_messages = Mock()
    return handler


def customer(db, telegram_id, first_name):
    return db.create_customer(
        Customer(
            telegram_user_id=telegram_id, first_name=first_name, authorization_status=AuthorizationStatus.APPROVED.value
        )
    )


def box(db, box_id, quantity, created_at, status="ordered"):
    assert db.create_box(
        Box(box_id=box_id, offer_id=12, max_capacity=6, current_quantity=quantity, status=status, created_at=created_at)
    )


def order(db, who, box_id, quantity, status="ordered"):
    created = Order(
        customer_id=who.customer_id,
        box_id=box_id,
        offer_id=12,
        quantity=quantity,
        unit_price=Decimal("11"),
        total_price=Decimal("11") * quantity,
        status=status,
    )
    assert db.order_repo.create_order(created)
    return created


@pytest.fixture
def three_boxes(db):
    an, jan, piet = customer(db, 101, "An"), customer(db, 102, "Jan"), customer(db, 103, "<Piet>")
    box(db, "b1", 2, "2026-11-01T10:00:00+00:00")
    box(db, "b2", 2, "2026-11-01T11:00:00+00:00")
    box(db, "b3", 1, "2026-11-01T12:00:00+00:00")
    order(db, an, "b1", 2)
    order(db, jan, "b2", 2)
    order(db, piet, "b3", 1)
    return an, jan, piet


def buttons(handler) -> list[str]:
    markup = handler.sent[-1][2]
    return [b["callback_data"] for row in markup["inline_keyboard"] for b in row]


def last_text(handler) -> str:
    return handler.sent[-1][1]


class TestThePreview:
    def test_it_names_who_is_in_the_last_boxes_and_changes_nothing(self, db, handler, three_boxes):
        assert handler.handle_move_boxes(ADMIN_ID, ["12", "2"]) == {"status": "confirmation_required"}

        text = last_text(handler)
        assert handler._t("split_preview_line", ADMIN_ID, name="Jan", units=2) in text
        assert handler._t("split_preview_line", ADMIN_ID, name="&lt;Piet&gt;", units=1) in text
        assert "An:" not in text
        assert buttons(handler) == ["move_go_12_2", "split_no_12"]
        assert db.get_offer(57) is None

    @pytest.mark.parametrize("args", [[], ["12"], ["12", "two"], ["x", "1"]])
    def test_without_an_offer_and_a_count(self, handler, args):
        assert handler.handle_move_boxes(ADMIN_ID, args)["status"] in ("invalid_args", "invalid_format")
        assert last_text(handler) == handler._t("usage_move_boxes", ADMIN_ID)

    @pytest.mark.parametrize("count", ["0", "3", "-1"])
    def test_both_offers_keep_an_ordered_box(self, handler, three_boxes, count):
        assert handler.handle_move_boxes(ADMIN_ID, ["12", count]) == {"status": "invalid_count"}
        assert last_text(handler) == handler._t("move_boxes_refused_count", ADMIN_ID, offer_id=12, boxes=3)

    def test_the_conditions_of_split_offer_apply(self, db, handler, three_boxes):
        box(db, "b4", 1, "2026-11-01T13:00:00+00:00", status="open")

        assert handler.handle_move_boxes(ADMIN_ID, ["12", "1"]) == {"status": "refused_open_boxes"}

    def test_more_than_one_transaction_holds(self, db, handler):
        box(db, "b1", 1, "2026-11-01T10:00:00+00:00")
        box(db, "b2", 6, "2026-11-01T11:00:00+00:00")
        order(db, customer(db, 100, "A"), "b1", 1)
        for n in range(98):
            order(db, customer(db, 200 + n, f"K{n}"), "b2", 1)

        assert handler.handle_move_boxes(ADMIN_ID, ["12", "1"]) == {"status": "too_large"}


class TestConfirming:
    def test_the_boxes_move_to_a_copy_with_its_images(self, db, handler, three_boxes):
        assert handler.handle_confirm_move_boxes(ADMIN_ID, 12, 2)["status"] == "split"

        assert sorted(b.box_id for b in db.get_boxes_by_offer(57)) == ["b2", "b3"]
        assert db.get_offer(57).split_kind == "move"
        db.copy_split_images.assert_called_once()
        handler.sync_offer_messages.assert_not_called()
        handler._notify_customer.assert_not_called()

    def test_the_conditions_are_checked_again(self, db, handler, three_boxes):
        handler.handle_move_boxes(ADMIN_ID, ["12", "2"])
        db.update_box("b1", {"status": "delivered"})

        assert handler.handle_confirm_move_boxes(ADMIN_ID, 12, 2) == {"status": "invalid_count"}
        assert db.get_offer(57) is None

    def test_a_second_tap_does_not_move_again(self, db, handler, three_boxes):
        handler.handle_confirm_move_boxes(ADMIN_ID, 12, 1)

        assert handler.handle_confirm_move_boxes(ADMIN_ID, 12, 1)["status"] == "split_pending"
        assert db.get_offer(58) is None

    def test_a_write_that_is_refused(self, db, handler, three_boxes):
        db.move_boxes_to_copy = Mock(return_value=(SplitWrite.FAILED, None))

        assert handler.handle_confirm_move_boxes(ADMIN_ID, 12, 1) == {"status": "error"}
        assert last_text(handler) == handler._t("split_write_failed", ADMIN_ID)

    def test_an_unknown_offer(self, handler):
        assert handler.handle_confirm_move_boxes(ADMIN_ID, 99, 1) == {"status": "offer_not_found"}


def test_the_usage_says_to_finish_before_processing_the_delivery(handler):
    """N8: otherwise customers are also told about the same shortfall"""
    assert "/process_delivery" in handler._t("usage_move_boxes", ADMIN_ID)
