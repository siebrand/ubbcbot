"""/credit <username> <amount> [reason], against the (mocked) database"""

from decimal import Decimal
from unittest.mock import Mock

import pytest

from handlers.admin.credit_commands import CreditCommands, split_credit_args
from models.entities import AuthorizationStatus, Customer
from services.database import DynamoDBService
from services.user_cache import UserCache
from tests.constants import ADMIN_ID


@pytest.fixture
def db(dynamodb):
    UserCache.invalidate_cache()
    service = DynamoDBService()
    service.create_customer(
        Customer(
            telegram_user_id=101,
            username="jan",
            first_name="Jan",
            authorization_status=AuthorizationStatus.APPROVED.value,
        )
    )
    yield service
    UserCache.invalidate_cache()


@pytest.fixture
def handler(db):
    handler = CreditCommands(db, ADMIN_ID, "prod", "token")
    handler._send_message = Mock(return_value={"status": "sent"})
    return handler


def balance(db) -> Decimal:
    (jan,) = db.get_all_customers()
    credit = db.get_customer_credit(jan.customer_id)
    return credit.current_balance if credit else Decimal("0")


def answer(handler) -> str:
    return handler._send_message.call_args_list[-1].args[1]


class TestReason:
    def test_a_positive_amount_needs_no_reason(self, handler, db):
        handler.handle_credit(ADMIN_ID, ["jan", "5"])

        assert balance(db) == Decimal("5")
        assert answer(handler) == handler._t(
            "credit_issued_success", ADMIN_ID, amount=Decimal("5"), customer_name="Jan"
        )

    def test_a_negative_amount_needs_a_reason(self, handler, db):
        handler.handle_credit(ADMIN_ID, ["jan", "-5"])

        assert balance(db) == Decimal("0")
        assert answer(handler) == handler._t("reason_required_negative", ADMIN_ID)

    def test_a_negative_amount_with_a_reason_is_a_debt(self, handler, db):
        handler.handle_credit(ADMIN_ID, ["jan", "-5", "broken", "bottle"])

        assert balance(db) == Decimal("-5")
        (transaction,) = db.get_credit_transactions_by_customer(db.get_all_customers()[0].customer_id)
        assert transaction.reason == "broken bottle"


class TestAmount:
    @pytest.mark.parametrize("text", ["abc", "NaN", "sNaN", "Infinity", "-Infinity", "1e9", "10000", "0", "1.005", ""])
    def test_an_amount_that_is_not_a_sane_amount_of_euros_is_refused(self, handler, db, text):
        result = handler.handle_credit(ADMIN_ID, ["jan", text, "reason"])

        assert result["status"] == "invalid_format"
        assert answer(handler) == handler._t("invalid_amount", ADMIN_ID)
        assert balance(db) == Decimal("0")

    @pytest.mark.parametrize(
        ("text", "expected"), [("2.50", "2.50"), ("2,50", "2.50"), ("-0.01", "-0.01"), ("1000", "1000")]
    )
    def test_amounts_in_euros_and_cents_are_accepted(self, handler, db, text, expected):
        handler.handle_credit(ADMIN_ID, ["jan", text, "reason"])

        assert balance(db) == Decimal(expected)


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("jan 5", ("jan", "5", "")),
        ("@jan 5 kapotte fles", ("jan", "5", "kapotte fles")),
        ("frank k 17.4", ("frank k", "17.4", "")),
        ("frank k -2,50 fles 3 kapot", ("frank k", "-2,50", "fles 3 kapot")),  # the first number is the amount
        ('"frank k" 17.4', ("frank k", "17.4", "")),
        ("“frank k” 17.4 statiegeld", ("frank k", "17.4", "statiegeld")),
        ('"frank 2" 5', ("frank 2", "5", "")),  # a name with a number in it: quoted
        ("jan abc reden", None),  # no amount
        ("5 10", ("5", "10", "")),  # the first word is always (part of) the customer
        ('"frank k"', None),
    ],
)
def test_split_credit_args(line, expected):
    assert split_credit_args(line.split()) == expected


class TestCustomerOfSeveralWords:
    @pytest.fixture
    def frank(self, db):
        return db.create_customer(
            Customer(
                telegram_user_id=102,
                first_name="Frank",
                last_name="Kuipers",
                authorization_status=AuthorizationStatus.APPROVED.value,
            )
        )

    @pytest.mark.parametrize("line", ["frank k 17.4", '"frank k" 17.4', "“Frank K” 17,40"])
    def test_a_name_of_several_words_or_quoted(self, handler, db, frank, line):
        handler.handle_credit(ADMIN_ID, line.split())

        assert db.get_customer_credit(frank.customer_id).current_balance == Decimal("17.4")

    def test_a_reason_after_the_amount(self, handler, db, frank):
        handler.handle_credit(ADMIN_ID, ["frank", "k", "-5", "kapotte", "fles"])

        (transaction,) = db.get_credit_transactions_by_customer(frank.customer_id)
        assert (transaction.amount, transaction.reason) == (Decimal("-5"), "kapotte fles")
