"""/revert_delivery: a delivery that did not really happen (the wrong product came) is set back to waiting for the
wholesaler, against the (moto) database"""

from decimal import Decimal
from unittest.mock import Mock

import pytest

from handlers.admin.wholesale_delivery_handler import WholesaleDeliveryHandler
from models.entities import AuthorizationStatus, Box, Customer, Offer, Order
from services.database import DynamoDBService
from services.offer_cache import OfferCache
from services.user_cache import UserCache
from tests.constants import ADMIN_ID


@pytest.fixture
def db(dynamodb):
    UserCache.invalidate_cache()
    OfferCache.invalidate_cache()
    service = DynamoDBService()
    service.create_offer(
        Offer(offer_id=7, name="Pils", price_per_unit=Decimal("2"), wholesale_box_size=6, status="sold_out")
    )
    yield service
    UserCache.invalidate_cache()
    OfferCache.invalidate_cache()


@pytest.fixture
def jan(db):
    return db.create_customer(
        Customer(telegram_user_id=101, first_name="Jan", authorization_status=AuthorizationStatus.APPROVED.value)
    )


@pytest.fixture
def handler(db):
    handler = WholesaleDeliveryHandler(db, ADMIN_ID, "prod", "token")
    handler.sent = []
    handler._send_message = Mock(
        side_effect=lambda chat, text, **kw: (
            handler.sent.append((chat, text, kw.get("reply_markup"))) or {"success": True}
        )
    )
    handler._notify_customer = Mock()
    handler.sync_offer_messages = Mock()
    return handler


def box(db, box_id, quantity, status="delivered", capacity=6):
    assert db.create_box(
        Box(box_id=box_id, offer_id=7, max_capacity=capacity, current_quantity=quantity, status=status)
    )


def order(db, who, box_id, quantity, status="ready_for_labeling", order_id=None):
    created = Order(
        customer_id=who.customer_id,
        box_id=box_id,
        offer_id=7,
        quantity=quantity,
        received_quantity=quantity if status != "ordered" else 0,
        unit_price=Decimal("2"),
        total_price=Decimal("2") * quantity,
        status=status,
    )
    if order_id:
        created.order_id = order_id
    assert db.order_repo.create_order(created)
    return created


def confirm_button(handler) -> str:
    markup = handler.sent[-1][2]
    return [b["callback_data"] for row in markup["inline_keyboard"] for b in row][0]


class TestTheConfirmation:
    def test_it_says_what_goes_back_and_changes_nothing_yet(self, db, handler, jan):
        box(db, "b1", 6)
        order(db, jan, "b1", 4)
        order(db, jan, "b1", 2, "labeling_completed")

        assert handler.handle_revert_delivery(ADMIN_ID, ["7"]) == {"status": "confirmation_required"}

        assert confirm_button(handler) == "revert_delivery_confirm_7"
        assert (
            handler._t("revert_delivery_confirm", ADMIN_ID, offer_id=7, name="Pils", boxes=1, orders=2, units=6)
            in (handler.sent[-1][1])
        )
        assert db.get_box("b1").status == "delivered"

    def test_without_an_offer(self, handler):
        assert handler.handle_revert_delivery(ADMIN_ID, []) == {"status": "invalid_args"}
        assert handler.sent[-1][1] == handler._t("usage_revert_delivery", ADMIN_ID)

    def test_an_offer_without_delivered_boxes(self, db, handler, jan):
        box(db, "b1", 6, "ordered")
        order(db, jan, "b1", 6, "ordered")

        assert handler.handle_revert_delivery(ADMIN_ID, ["7"]) == {"status": "nothing_delivered"}

    @pytest.mark.parametrize("status", ["awaiting_payment", "completed"])
    def test_refused_once_a_payment_was_asked(self, db, handler, jan, status):
        box(db, "b1", 6)
        order(db, jan, "b1", 4)
        order(db, jan, "b1", 2, status)

        assert handler.handle_revert_delivery(ADMIN_ID, ["7"]) == {"status": "payment_requested"}
        assert handler.handle_confirm_revert_delivery(ADMIN_ID, 7) == {"status": "payment_requested"}
        assert db.get_box("b1").status == "delivered"


class TestReverting:
    def test_boxes_orders_and_offer_wait_for_the_wholesaler_again(self, db, handler, jan):
        box(db, "b1", 6)
        box(db, "b2", 4)
        box(db, "other", 2, "ordered")
        first = order(db, jan, "b1", 4)
        labeled = order(db, jan, "b1", 2, "labeling_completed")
        second = order(db, jan, "b2", 4)
        waiting = order(db, jan, "other", 2, "ordered")
        cancelled = order(db, jan, "b2", 1, "cancelled")

        assert handler.handle_confirm_revert_delivery(ADMIN_ID, 7) == {"status": "success"}

        assert {b: db.get_box(b).status for b in ("b1", "b2", "other")} == dict.fromkeys(
            ("b1", "b2", "other"), "ordered"
        )
        assert (db.get_box("b1").current_quantity, db.get_box("b2").current_quantity) == (6, 4)
        for o in (first, labeled, second, waiting):
            assert (db.get_order(o.order_id).status, db.get_order(o.order_id).received_quantity) == ("ordered", 0)
        assert db.get_order(cancelled.order_id).status == "cancelled"
        assert db.get_offer(7).status == "active"  # b2 and other still have room
        handler._notify_customer.assert_not_called()
        handler.sync_offer_messages.assert_called_once_with(7)
        assert (
            handler._t("revert_delivery_done", ADMIN_ID, offer_id=7, boxes=2, orders=3, status="actief")
            in (handler.sent[-1][1])
        )

    @pytest.mark.parametrize("before", ["sold_out", "completed", "active"])
    def test_full_boxes_make_the_offer_sold_out(self, db, handler, jan, before):
        db.update_offer(7, {"status": before})
        box(db, "b1", 6)
        order(db, jan, "b1", 6, "labeling_completed")

        handler.handle_confirm_revert_delivery(ADMIN_ID, 7)

        assert db.get_offer(7).status == "sold_out"

    def test_the_boxes_can_be_delivered_again(self, db, handler, jan):
        box(db, "b1", 6)
        order(db, jan, "b1", 6)
        handler.handle_confirm_revert_delivery(ADMIN_ID, 7)

        assert handler._open_work(7) == (1, 6)
        assert handler.complete_offer(7).boxes == 1
        assert db.get_box("b1").status == "delivered"

    def test_nothing_changes_when_an_order_changed_in_between(self, db, handler, jan):
        box(db, "b1", 6)
        first = order(db, jan, "b1", 4)
        order(db, jan, "b1", 2)
        read = db.get_orders_by_offer

        def orders_then_label(offer_id):
            orders = read(offer_id)
            db.order_repo.update_order(first.order_id, {"status": "labeling_completed"})
            return orders

        db.get_orders_by_offer = orders_then_label

        assert handler.handle_confirm_revert_delivery(ADMIN_ID, 7) == {"status": "error"}

        db.get_orders_by_offer = read
        assert db.get_box("b1").status == "delivered"
        assert {o.status for o in db.get_orders_by_offer(7)} == {"labeling_completed", "ready_for_labeling"}
        assert handler.sent[-1][1] == handler._t("revert_delivery_failed", ADMIN_ID)

    def test_a_second_confirmation_changes_nothing(self, db, handler, jan):
        box(db, "b1", 6)
        order(db, jan, "b1", 6)
        handler.handle_confirm_revert_delivery(ADMIN_ID, 7)

        assert handler.handle_confirm_revert_delivery(ADMIN_ID, 7) == {"status": "nothing_delivered"}
