"""The admin's own orders are never announced in the group, whatever way they are placed; other orders still are."""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from handlers.admin.order.order_placement import OrderPlacement
from handlers.customer.order_commands import CustomerOrderCommands
from models.entities import AuthorizationStatus, Customer, Offer
from services.database import DynamoDBService
from services.user_cache import UserCache
from tests.constants import ADMIN_ID

CUSTOMER_ID = 101
GROUP_ID = -100777


class FakeTelegram:
    """Records every message sent through TelegramClient"""

    sent: list = []

    def __init__(self, token):
        pass

    def call(self, method, data=None, get=False):
        if method == "sendMessage":
            FakeTelegram.sent.append((data["chat_id"], data["text"]))
        return SimpleNamespace(ok=True, message_id=1, result={"username": "ubbc_bot"}, status_code=200, body="")


@pytest.fixture
def telegram(monkeypatch):
    monkeypatch.setenv("DEFAULT_GROUP_ID", str(GROUP_ID))
    FakeTelegram.sent = []
    with patch("handlers.base_handler.TelegramClient", FakeTelegram):
        yield FakeTelegram


@pytest.fixture
def db(dynamodb):
    UserCache.invalidate_cache()
    service = DynamoDBService()
    service.create_offer(
        Offer(offer_id=7, name="Pils", price_per_unit=Decimal("2.50"), wholesale_box_size=6, status="active")
    )
    yield service
    UserCache.invalidate_cache()


def add_customer(db, telegram_id, name, is_guest=False):
    return db.create_customer(
        Customer(
            telegram_user_id=telegram_id,
            first_name=name,
            is_guest=is_guest,
            authorization_status=AuthorizationStatus.APPROVED.value,
        )
    )


def sent_to(telegram, chat_id) -> list[str]:
    return [text for chat, text in telegram.sent if chat == chat_id]


@pytest.fixture
def orders(db, telegram):
    handler = CustomerOrderCommands(db, ADMIN_ID, "prod", "token")
    handler.sync_offer_messages = lambda *a, **k: None
    return handler


@pytest.fixture
def placement(db, telegram):
    handler = OrderPlacement(db, ADMIN_ID, "prod", "token")
    handler.sync_offer_messages = lambda *a, **k: None
    return handler


class TestCreateOrder:
    def test_the_admins_own_order_is_confirmed_but_not_announced(self, db, orders, telegram):
        admin = add_customer(db, ADMIN_ID, "Admin")

        result = orders.handle_create_order(ADMIN_ID, ADMIN_ID, ["7", "2"])

        assert result == {"status": "success"}
        assert [o.quantity for o in db.get_orders_by_customer(admin.customer_id)] == [2]
        assert sent_to(telegram, GROUP_ID) == []
        [confirmation] = sent_to(telegram, ADMIN_ID)  # the confirmation, no copy of a group message
        assert "Pils" in confirmation

    def test_a_customers_order_is_still_announced(self, db, orders, telegram):
        add_customer(db, CUSTOMER_ID, "Jan")

        result = orders.handle_create_order(CUSTOMER_ID, CUSTOMER_ID, ["7", "2"])

        assert result == {"status": "success"}
        [announcement] = sent_to(telegram, GROUP_ID)
        assert "Jan" in announcement
        assert sent_to(telegram, ADMIN_ID) == [announcement]  # the admin's copy of the group message


class TestOrderFor:
    def test_an_order_for_the_admin_is_not_announced(self, db, placement, telegram):
        admin = add_customer(db, ADMIN_ID, "Admin")

        result = placement.handle_create_order_for_quantity_select(ADMIN_ID, admin.customer_id, "7", "1")

        assert result == {"status": "success"}
        assert [o.quantity for o in db.get_orders_by_customer(admin.customer_id)] == [1]
        assert sent_to(telegram, GROUP_ID) == []

    def test_an_order_for_a_customer_is_still_announced(self, db, placement, telegram):
        jan = add_customer(db, CUSTOMER_ID, "Jan")

        result = placement.handle_create_order_for_quantity_select(ADMIN_ID, jan.customer_id, "7", "1")

        assert result == {"status": "success"}
        [announcement] = sent_to(telegram, GROUP_ID)
        assert "Jan" in announcement

    def test_an_order_for_a_guest_is_still_not_announced(self, db, placement, telegram):
        guest = add_customer(db, -1, "Gast", is_guest=True)

        result = placement.handle_create_order_for_quantity_select(ADMIN_ID, guest.customer_id, "7", "1")

        assert result == {"status": "success"}
        assert sent_to(telegram, GROUP_ID) == []


class TestAnnounceOrderFor:
    @pytest.mark.parametrize(
        ("telegram_id", "is_guest", "announced"),
        [(ADMIN_ID, False, False), (-1, True, False), (CUSTOMER_ID, False, True)],
    )
    def test_who_is_announced(self, db, orders, telegram, telegram_id, is_guest, announced):
        customer = add_customer(db, telegram_id, "Naam", is_guest=is_guest)

        orders.announce_order_for(customer, db.get_offer(7), 1)

        assert bool(sent_to(telegram, GROUP_ID)) is announced
