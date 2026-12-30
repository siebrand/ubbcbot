"""No payment request for the orders of a pending split (offer-split-design.md, OS-12; D13): their price is not final
until the split is finished. The overview says which offers it left out."""

import json
from unittest.mock import Mock

import pytest

from handlers.admin.delivery_overview_handler import DeliveryOverviewHandler
from models.entities import Customer, Offer, Order
from services.database import DynamoDBService
from tests.constants import ADMIN_ID


def order(order_id, offer_id, quantity=1, received=1):
    return Order(
        order_id=order_id, offer_id=offer_id, quantity=quantity, received_quantity=received, status="labeling_completed"
    )


@pytest.fixture
def env():
    db = Mock(spec=DynamoDBService)
    offers = {
        12: Offer(offer_id=12, name="Duo A", split_pending=True),
        57: Offer(offer_id=57, name="Duo B", split_pending=True),
        7: Offer(offer_id=7, name="Pils"),
    }
    db.get_offer.side_effect = lambda offer_id: offers.get(int(offer_id))
    handler = DeliveryOverviewHandler(db, ADMIN_ID, "prod", "token")
    handler._send_message = Mock(return_value={"success": True})
    handler._store_context = Mock()
    return handler, db


def stored_customers(handler) -> list[dict]:
    return json.loads(handler._store_context.call_args.args[2])["customers_data"]


def texts(handler) -> list[str]:
    return [c.args[1] for c in handler._send_message.call_args_list]


def test_orders_of_both_offers_of_a_pending_split_are_left_out(env):
    handler, db = env
    jan = Customer(customer_id="jan", telegram_user_id=101)
    db.get_approved_customers_with_orders.return_value = [
        (jan, [order("a", 12), order("b", 57), order("c", 7), order("d", 57, quantity=2, received=1)])
    ]

    assert handler.start_send_overviews(ADMIN_ID) == {"status": "awaiting_payment_link"}

    [customer] = stored_customers(handler)
    assert customer["delivered_order_ids"] == ["c"]
    assert customer["delayed_order_ids"] == []
    assert handler._t("split_overview_skipped", ADMIN_ID, offers="12, 57") in texts(handler)


def test_a_customer_with_only_orders_of_a_split_is_left_out(env):
    handler, db = env
    db.get_approved_customers_with_orders.return_value = [
        (Customer(customer_id="jan", telegram_user_id=101), [order("a", 12)]),
        (Customer(customer_id="piet", telegram_user_id=102), [order("c", 7)]),
    ]

    handler.start_send_overviews(ADMIN_ID)

    assert [c["customer_id"] for c in stored_customers(handler)] == ["piet"]


def test_when_only_orders_of_a_split_are_ready_nobody_is_asked(env):
    handler, db = env
    db.get_approved_customers_with_orders.return_value = [
        (Customer(customer_id="jan", telegram_user_id=101), [order("a", 12), order("b", 57)])
    ]

    handler.start_send_overviews(ADMIN_ID)

    handler._store_context.assert_not_called()
    assert handler._t("split_overview_skipped", ADMIN_ID, offers="12, 57") in texts(handler)
    assert handler._t("no_customers_ready_overview", ADMIN_ID) in texts(handler)


def test_without_a_split_nothing_is_said(env):
    handler, db = env
    db.get_approved_customers_with_orders.return_value = [
        (Customer(customer_id="piet", telegram_user_id=102), [order("c", 7)])
    ]

    handler.start_send_overviews(ADMIN_ID)

    assert not any("12" in text for text in texts(handler))
    assert stored_customers(handler)[0]["delivered_order_ids"] == ["c"]


def test_an_offer_that_no_longer_exists_does_not_hold_the_overview_back(env):
    handler, db = env
    db.get_approved_customers_with_orders.return_value = [
        (Customer(customer_id="piet", telegram_user_id=102), [order("x", 99)])
    ]

    handler.start_send_overviews(ADMIN_ID)

    assert stored_customers(handler)[0]["delivered_order_ids"] == ["x"]
