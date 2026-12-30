"""/pause for customers and /remove_pause for the admin, and the order refusal while paused, against the (mocked)
database"""

import time
from decimal import Decimal
from unittest.mock import patch

import pytest

from handlers.customer.order_commands import CustomerOrderCommands
from handlers.customer.pause_commands import DAY_SECONDS, MAX_PAUSE_DAYS, PauseCommands, pause_end_text
from models.entities import BinRule, Customer, Offer, OfferStatus
from services.database import DynamoDBService
from services.user_cache import UserCache
from tests.constants import ADMIN_ID

JAN = 101
PIET = 102


@pytest.fixture
def db(dynamodb):
    UserCache.invalidate_cache()
    yield DynamoDBService()
    UserCache.invalidate_cache()


def add_customer(db, telegram_id: int, first_name: str, paused_until: int | None = None, **fields) -> Customer:
    customer = Customer(
        telegram_user_id=telegram_id,
        first_name=first_name,
        authorization_status="approved",
        paused_until=paused_until,
        **fields,
    )
    db.create_customer(customer)
    return customer


@pytest.fixture
def jan(db):
    return add_customer(db, JAN, "Jan", last_name="Jansen")


@pytest.fixture
def handler(db):
    pause = PauseCommands(db, ADMIN_ID, "test", "token")
    with patch.object(pause, "_send_message", return_value={"success": True}) as send:
        pause.sent = send
        yield pause


def fresh(db, customer) -> Customer:
    UserCache.invalidate_cache()  # as BotService.process_update does for the sender of every update
    return db.get_customer(customer.customer_id)


def texts(handler) -> list[str]:
    return [c.args[1] for c in handler.sent.call_args_list]


def buttons(handler) -> list[str]:
    markup = handler.sent.call_args.kwargs.get("reply_markup") or {"inline_keyboard": []}
    return [b["callback_data"] for row in markup["inline_keyboard"] for b in row]


def in_days(days: int) -> int:
    return int(time.time()) + days * DAY_SECONDS


class TestPause:
    def test_asks_for_a_confirmation_and_changes_nothing_yet(self, db, handler, jan):
        result = handler.handle_pause(JAN, JAN, ["14"])

        assert result == {"status": "confirmation_required"}
        assert buttons(handler) == [f"pause_ok_{JAN}_14", "cancel_confirmation"]
        assert "14" in texts(handler)[-1]
        assert fresh(db, jan).paused_until is None

    @pytest.mark.parametrize("args", [[], ["0"], ["-3"], ["abc"], ["1.5"], ["7", "days"], [str(MAX_PAUSE_DAYS + 1)]])
    def test_anything_but_a_positive_whole_number_of_days_gets_the_usage(self, handler, jan, args):
        assert handler.handle_pause(JAN, JAN, args) == {"status": "invalid_args"}
        assert texts(handler) == [handler._t("pause_usage", JAN, max_days=MAX_PAUSE_DAYS)]

    def test_the_usage_also_says_until_when_a_running_pause_lasts(self, db, handler):
        until = in_days(3)
        add_customer(db, JAN, "Jan", paused_until=until)

        handler.handle_pause(JAN, JAN, [])

        assert texts(handler)[-1].startswith(handler._t("pause_running", JAN, until=pause_end_text(until)))

    def test_confirming_pauses_from_the_tap(self, db, handler, jan):
        before = int(time.time())

        result = handler.handle_confirm_pause(JAN, JAN, JAN, 14)

        assert result == {"status": "success"}
        until = fresh(db, jan).paused_until
        assert before + 14 * DAY_SECONDS <= until <= int(time.time()) + 14 * DAY_SECONDS
        assert texts(handler)[0] == handler._t("pause_done", JAN, until=pause_end_text(until))

    def test_the_admin_is_warned(self, db, handler, jan):
        handler.handle_confirm_pause(JAN, JAN, JAN, 2)

        [text] = [c.args[1] for c in handler.sent.call_args_list if c.args[0] == ADMIN_ID]
        until = fresh(db, jan).paused_until
        label = f"Jan Jansen ({jan.customer_id[:8]})"
        assert text == handler._t("pause_admin_note", ADMIN_ID, label=label, until=pause_end_text(until), days=2)
        assert text.startswith("⚠️")

    def test_only_the_customer_who_asked_can_confirm(self, db, handler, jan):
        add_customer(db, PIET, "Piet")

        result = handler.handle_confirm_pause(PIET, PIET, JAN, 14)

        assert result == {"status": "not_yours"}
        assert fresh(db, jan).paused_until is None

    @pytest.mark.parametrize("days", [0, MAX_PAUSE_DAYS + 1])
    def test_a_button_with_days_out_of_range_does_nothing(self, db, handler, jan, days):
        assert handler.handle_confirm_pause(JAN, JAN, JAN, days) == {"status": "invalid_args"}
        assert fresh(db, jan).paused_until is None

    def test_a_running_pause_can_be_made_longer(self, db, handler):
        jan = add_customer(db, JAN, "Jan", paused_until=in_days(2))

        assert handler.handle_pause(JAN, JAN, ["10"]) == {"status": "confirmation_required"}
        assert handler.handle_confirm_pause(JAN, JAN, JAN, 10) == {"status": "success"}
        assert fresh(db, jan).paused_until >= in_days(10) - 5

    def test_a_running_pause_cannot_be_made_shorter(self, db, handler):
        until = in_days(10)
        jan = add_customer(db, JAN, "Jan", paused_until=until)

        assert handler.handle_pause(JAN, JAN, ["2"]) == {"status": "already_paused"}
        assert handler.handle_confirm_pause(JAN, JAN, JAN, 2) == {"status": "already_paused"}
        assert fresh(db, jan).paused_until == until

    def test_an_unknown_user_must_register(self, handler):
        assert handler.handle_pause(JAN, JAN, ["3"]) == {"status": "unauthorized"}


@pytest.fixture
def order_handler(db):
    orders = CustomerOrderCommands(db, ADMIN_ID, "test", "token")
    with patch.object(orders, "_send_message", return_value={"success": True}) as send:
        orders.sent = send
        yield orders


@pytest.fixture
def offer(db):
    offer = Offer(
        supplier_name="Wholesaler", name="Tripel", price_per_unit=Decimal("3"), status=OfferStatus.ACTIVE.value
    )
    db.create_offer(offer)
    return offer


class TestOrderingWhilePaused:
    def test_a_paused_customer_cannot_order(self, db, order_handler, offer):
        until = in_days(5)
        add_customer(db, JAN, "Jan", paused_until=until)

        result = order_handler.handle_create_order(JAN, JAN, [str(offer.offer_id), "1"])

        assert result == {"status": "validation_failed"}
        assert db.get_orders_by_offer(offer.offer_id) == []
        order_handler.sent.assert_called_once_with(
            JAN, order_handler._t("order_paused", JAN, until=pause_end_text(until))
        )

    def test_the_refusal_goes_to_the_private_chat_not_the_group(self, db, order_handler, offer):
        add_customer(db, JAN, "Jan", paused_until=in_days(5))

        order_handler.handle_create_order(-100123, JAN, [str(offer.offer_id), "1"])

        assert order_handler.sent.call_args.args[0] == JAN

    def test_after_the_pause_the_customer_can_order_again(self, db, order_handler, offer):
        jan = add_customer(db, JAN, "Jan", paused_until=int(time.time()) - 1)

        _, customer = order_handler._get_offer_and_customer(JAN, JAN, offer.offer_id)

        assert customer.customer_id == jan.customer_id
        order_handler.sent.assert_not_called()


class TestListPause:
    def test_nobody_paused(self, db, handler, jan):
        add_customer(db, PIET, "Piet", paused_until=int(time.time()) - 1)  # a pause that has ended

        assert handler.handle_list_pause(ADMIN_ID) == {"status": "success", "paused": 0}
        assert texts(handler) == [handler._t("list_pause_none", ADMIN_ID)]

    def test_the_paused_customers_the_first_to_end_on_top_with_a_button_each(self, db, handler):
        late = add_customer(db, JAN, "Jan", paused_until=in_days(20), last_name="Jansen", username="jj")
        soon = add_customer(db, PIET, "Piet", paused_until=in_days(3) - 60)
        add_customer(db, 103, "Kees")  # not paused

        assert handler.handle_list_pause(ADMIN_ID) == {"status": "success", "paused": 2}

        assert texts(handler)[-1].split("\n") == [
            handler._t("list_pause_header", ADMIN_ID, count=2),
            "",
            f"• Piet ({soon.customer_id[:8]})",
            "  " + handler._t("list_pause_until", ADMIN_ID, until=pause_end_text(soon.paused_until), days=3),
            "",
            f"• Jan Jansen (@jj, {late.customer_id[:8]})",
            "  " + handler._t("list_pause_until", ADMIN_ID, until=pause_end_text(late.paused_until), days=20),
        ]
        assert buttons(handler) == [f"unpause_select_{soon.customer_id}", f"unpause_select_{late.customer_id}"]

    def test_what_the_bin_rules_do(self, db, handler):
        jan = add_customer(db, JAN, "Jan", paused_until=in_days(5))
        db.create_bin_rule(BinRule(customer_id=jan.customer_id, words=["tommie"], text="tommie", note="ABO"))
        db.create_bin_rule(
            BinRule(customer_id=jan.customer_id, words=["funky"], styles=["abo"], text="funky style:abo")
        )
        db.create_bin_rule(BinRule(customer_id=jan.customer_id, words=["kriek"], text="kriek"))
        db.create_bin_rule(BinRule(customer_id=jan.customer_id, words=["sjef"], text="sjef", note="abonnement"))

        handler.handle_list_pause(ADMIN_ID)

        assert "  " + handler._t("list_pause_bin", ADMIN_ID, active=2, stopped=2) in texts(handler)[-1]


class TestRemovePause:
    def test_without_a_name_the_usage(self, handler):
        assert handler.handle_remove_pause(ADMIN_ID, []) == {"status": "invalid_args"}
        assert texts(handler) == [handler._t("usage_remove_pause", ADMIN_ID)]

    def test_one_paused_match_asks_for_a_confirmation(self, db, handler):
        jan = add_customer(db, JAN, "Jan", paused_until=in_days(5))

        assert handler.handle_remove_pause(ADMIN_ID, ["jan"]) == {"status": "confirmation_required"}
        assert buttons(handler) == [f"unpause_ok_{jan.customer_id}", "cancel_action"]
        assert fresh(db, jan).paused_until is not None

    def test_only_paused_customers_match(self, db, handler):
        """Two customers named Jan, one paused: no list, straight to the confirmation of the paused one"""
        paused = add_customer(db, JAN, "Jan", paused_until=in_days(5))
        add_customer(db, PIET, "Jan")
        add_customer(db, 103, "Jan", paused_until=int(time.time()) - 1)  # a pause that has ended

        handler.handle_remove_pause(ADMIN_ID, ["jan"])

        assert buttons(handler) == [f"unpause_ok_{paused.customer_id}", "cancel_action"]

    def test_several_paused_matches_get_a_list(self, db, handler):
        first = add_customer(db, JAN, "Jan", paused_until=in_days(5))
        second = add_customer(db, PIET, "Jan", paused_until=in_days(6))

        result = handler.handle_remove_pause(ADMIN_ID, ["jan"])

        assert result["status"] == "disambiguation_shown"
        assert sorted(buttons(handler)) == sorted(
            [f"unpause_select_{first.customer_id}", f"unpause_select_{second.customer_id}", "cancel_action"]
        )

    def test_no_paused_match(self, db, handler):
        add_customer(db, JAN, "Jan")

        assert handler.handle_remove_pause(ADMIN_ID, ["jan"])["status"] == "user_not_found"
        assert texts(handler) == [handler._t("remove_pause_not_found", ADMIN_ID, identifier="jan")]

    def test_picking_from_the_list_asks_for_a_confirmation(self, db, handler):
        jan = add_customer(db, JAN, "Jan", paused_until=in_days(5))

        assert handler.handle_remove_pause_select(ADMIN_ID, jan.customer_id) == {"status": "confirmation_required"}
        assert buttons(handler) == [f"unpause_ok_{jan.customer_id}", "cancel_action"]

    def test_confirming_ends_the_pause_and_tells_the_customer(self, db, handler):
        jan = add_customer(db, JAN, "Jan", paused_until=in_days(5))

        assert handler.handle_confirm_remove_pause(ADMIN_ID, jan.customer_id) == {"status": "success"}

        assert fresh(db, jan).paused_until is None
        chats = [c.args[0] for c in handler.sent.call_args_list]
        assert chats == [JAN, ADMIN_ID]
        assert texts(handler)[0] == handler._t("pause_removed_customer", JAN)

    def test_confirming_twice_does_not_tell_the_customer_again(self, db, handler):
        jan = add_customer(db, JAN, "Jan", paused_until=in_days(5))
        handler.handle_confirm_remove_pause(ADMIN_ID, jan.customer_id)
        handler.sent.reset_mock()

        assert handler.handle_confirm_remove_pause(ADMIN_ID, jan.customer_id) == {"status": "not_paused"}
        assert [c.args[0] for c in handler.sent.call_args_list] == [ADMIN_ID]

    def test_an_unknown_customer(self, handler):
        assert handler.handle_confirm_remove_pause(ADMIN_ID, "nobody")["status"] == "user_not_found"
