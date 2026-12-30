"""/my_credit: what a customer sees of their own credit balance"""

from decimal import Decimal
from unittest.mock import Mock

import pytest

from handlers.customer.credit_commands import CustomerCreditCommands
from models.entities import AuthorizationStatus, Customer, CustomerCredit
from services.database import DynamoDBService
from services.user_cache import UserCache
from tests.constants import ADMIN_ID

USER_ID = 4242


@pytest.fixture
def db(dynamodb):
    UserCache.invalidate_cache()
    service = DynamoDBService()
    yield service
    UserCache.invalidate_cache()


@pytest.fixture
def jan(db):
    return db.create_customer(
        Customer(
            telegram_user_id=USER_ID,
            first_name="Jan",
            language="nl",
            authorization_status=AuthorizationStatus.APPROVED.value,
        )
    )


@pytest.fixture
def handler(db):
    handler = CustomerCreditCommands(db, ADMIN_ID, "prod", "token")
    handler._send_message = Mock(return_value={"success": True})
    return handler


def answer(handler) -> str:
    handler._send_message.assert_called_once()
    return handler._send_message.call_args.args[1]


def test_a_customer_without_credit_is_told_so(handler, jan):
    assert handler.handle_my_credit(USER_ID, USER_ID) == {"status": "success"}

    assert answer(handler) == "Je hebt geen tegoedsaldo"


@pytest.mark.parametrize(("balance", "shown"), [("12.5", "€12.50"), ("-3", "€-3.00")])
def test_the_balance_is_shown_in_euros_with_cents(handler, db, jan, balance, shown):
    db.create_customer_credit(CustomerCredit(customer_id=jan.customer_id, current_balance=Decimal(balance)))

    assert handler.handle_my_credit(USER_ID, USER_ID) == {"status": "success"}

    assert shown in answer(handler)


def test_a_zero_balance_is_the_same_as_no_credit(handler, db, jan):
    db.create_customer_credit(CustomerCredit(customer_id=jan.customer_id, current_balance=Decimal("0")))

    handler.handle_my_credit(USER_ID, USER_ID)

    assert answer(handler) == "Je hebt geen tegoedsaldo"


def test_someone_who_is_not_registered_is_sent_to_register(handler):
    assert handler.handle_my_credit(777, 777) == {"status": "unauthorized"}

    assert "/start" in answer(handler)
