"""New members of the group: welcomed with a button, removed when they do not tap it within two minutes."""

import json
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock, patch

import pytest

import member_check
from models.entities import AuthorizationStatus, Customer, CustomerCredit
from services.bot_service import BotService
from services.database import DynamoDBService
from services.member_gate import CHECK_DELAY_SECONDS, MemberGate, callback_data
from services.telegram_client import TelegramResponse
from services.user_cache import UserCache
from tests.constants import ADMIN_ID

GROUP = -1001234567890
OTHER_GROUP = -1009999999999
BOT_ID = 1234567890  # the id in the fake token of conftest
TOKEN = "1234567890:XXX-abcdefghijklmnopqrstuvwxyz_0123"
NEWCOMER = 777001
FUNCTION_ARN = "arn:aws:lambda:eu-north-1:123456789012:function:ubbc-bot-test-member-check"
ROLE_ARN = "arn:aws:iam::123456789012:role/member-check-scheduler"
WELCOME_ID = 1  # the message_id the telegram_api fixture answers with


@pytest.fixture
def db(dynamodb):
    UserCache.invalidate_cache()
    yield DynamoDBService()
    UserCache.invalidate_cache()


@pytest.fixture
def scheduler(monkeypatch):
    monkeypatch.setenv("MEMBER_CHECK_FUNCTION_ARN", FUNCTION_ARN)
    monkeypatch.setenv("MEMBER_CHECK_ROLE_ARN", ROLE_ARN)
    with patch("services.member_gate.boto3.client") as client:
        yield client.return_value


@pytest.fixture
def gate(db, scheduler, telegram_api, monkeypatch):
    monkeypatch.setenv("DEFAULT_GROUP_ID", str(GROUP))
    return MemberGate(db, ADMIN_ID, "test", TOKEN)


def calls(telegram_api, method):
    """The payloads of every call of this Bot API method"""
    return [call.args[2] for call in telegram_api.call_args_list if call.args[1] == method]


def join(member_id=NEWCOMER, added_by=None, chat_id=GROUP, **member):
    member = {"id": member_id, "is_bot": False, "first_name": "Nieuw", **member}
    return {
        "message_id": 50,
        "chat": {"id": chat_id},
        "from": {"id": member_id if added_by is None else added_by},
        "new_chat_members": [member],
    }


def tap(tapper, member_id=NEWCOMER, chat_id=GROUP):
    return {
        "id": "q1",
        "from": {"id": tapper, "first_name": "Tikker"},
        "message": {"chat": {"id": chat_id}, "message_id": WELCOME_ID},
        "data": callback_data(member_id),
    }


def customer(db, telegram_user_id=NEWCOMER, status=AuthorizationStatus.UNAUTHORIZED.value):
    created = db.create_customer(
        Customer(
            telegram_user_id=telegram_user_id,
            username="nieuw",
            first_name="Nieuw",
            last_name="Lid",
            is_guest=False,
            contact_info=None,
            authorization_status=status,
        )
    )
    assert created
    return created


class TestJoining:
    def test_a_newcomer_is_welcomed_in_the_group_with_a_button_in_dutch(self, gate, telegram_api):
        result = gate.handle_new_members(join(first_name="<Jan>"))

        assert result == {"status": "new_members", "challenged": 1}
        [welcome] = calls(telegram_api, "sendMessage")
        assert welcome["chat_id"] == GROUP
        assert welcome["parse_mode"] == "HTML"
        assert "Welkom bij UBBC" in welcome["text"]
        assert f'<a href="tg://user?id={NEWCOMER}">&lt;Jan&gt;</a>' in welcome["text"]
        assert "2 minuten" in welcome["text"]
        [[button]] = welcome["reply_markup"]["inline_keyboard"]
        assert button["callback_data"] == f"member_ok_{NEWCOMER}"

    def test_the_newcomer_is_remembered_and_checked_two_minutes_later(self, gate, db, scheduler):
        before = datetime.now(UTC).replace(microsecond=0)
        gate.handle_new_members(join())
        after = datetime.now(UTC)

        assert db.get_pending_member(GROUP, NEWCOMER)["welcome_message_id"] == WELCOME_ID
        [call] = scheduler.create_schedule.call_args_list
        schedule = call.kwargs
        at = datetime.strptime(schedule["ScheduleExpression"], "at(%Y-%m-%dT%H:%M:%S)").replace(tzinfo=UTC)
        assert before + timedelta(seconds=120) <= at <= after + timedelta(seconds=120)
        assert schedule["ScheduleExpressionTimezone"] == "UTC"
        assert schedule["FlexibleTimeWindow"] == {"Mode": "OFF"}
        assert CHECK_DELAY_SECONDS == 120

    def test_the_schedule_calls_the_check_with_the_member_and_deletes_itself(self, gate, scheduler):
        gate.handle_new_members(join())

        schedule = scheduler.create_schedule.call_args.kwargs
        assert schedule["ActionAfterCompletion"] == "DELETE"
        assert schedule["Target"]["Arn"] == FUNCTION_ARN
        assert schedule["Target"]["RoleArn"] == ROLE_ARN
        assert json.loads(schedule["Target"]["Input"]) == {"chat_id": GROUP, "user_id": NEWCOMER}

    def test_the_schedule_name_is_allowed_by_the_webhooks_policy_and_by_scheduler(self, gate, scheduler):
        """template.yaml lets the webhook create ubbc-bot-<env>-member-* only; Scheduler allows 64 characters"""
        gate.handle_new_members(join(member_id=9_999_999_999))

        name = scheduler.create_schedule.call_args.kwargs["Name"]
        assert name.startswith("ubbc-bot-test-member-")
        assert re.fullmatch(r"[0-9a-zA-Z_.-]{1,64}", name)
        assert len(name.replace("-test-", "-prod-")) <= 64

    def test_without_the_scheduler_settings_nobody_is_checked(self, db, scheduler, telegram_api, monkeypatch):
        monkeypatch.setenv("DEFAULT_GROUP_ID", str(GROUP))
        monkeypatch.delenv("MEMBER_CHECK_ROLE_ARN", raising=False)
        gate = MemberGate(db, ADMIN_ID, "test", TOKEN)

        assert gate.handle_new_members(join())["challenged"] == 0
        assert db.get_pending_member(GROUP, NEWCOMER) is None
        scheduler.create_schedule.assert_not_called()

    @pytest.mark.parametrize(
        "update",
        [
            join(member_id=ADMIN_ID),
            join(member_id=BOT_ID, is_bot=True),
            join(added_by=ADMIN_ID),
        ],
        ids=["the admin", "the bot itself", "added by the admin"],
    )
    def test_not_checked(self, gate, telegram_api, scheduler, db, update):
        assert gate.handle_new_members(update)["challenged"] == 0
        assert calls(telegram_api, "sendMessage") == []
        scheduler.create_schedule.assert_not_called()

    def test_an_approved_customer_who_rejoins_is_not_checked(self, gate, db, telegram_api):
        customer(db, status=AuthorizationStatus.APPROVED.value)

        assert gate.handle_new_members(join())["challenged"] == 0
        assert db.get_pending_member(GROUP, NEWCOMER) is None

    def test_a_customer_who_is_not_approved_is_checked(self, gate, db):
        customer(db)

        assert gate.handle_new_members(join())["challenged"] == 1

    def test_someone_added_by_another_member_is_checked(self, gate):
        assert gate.handle_new_members(join(added_by=4444))["challenged"] == 1

    def test_only_the_ubbc_group_is_guarded(self, gate):
        assert gate.guards(GROUP)
        assert not gate.guards(OTHER_GROUP)
        assert not gate.guards(ADMIN_ID)

    def test_without_a_group_nothing_is_guarded(self, db, monkeypatch):
        monkeypatch.delenv("DEFAULT_GROUP_ID", raising=False)

        assert not MemberGate(db, ADMIN_ID, "test", TOKEN).guards(GROUP)

    def test_no_welcome_sent_means_no_check(self, gate, db, scheduler, telegram_api):
        telegram_api.return_value = TelegramResponse(ok=False, status_code=403)

        assert gate.handle_new_members(join())["challenged"] == 0
        assert db.get_pending_member(GROUP, NEWCOMER) is None
        scheduler.create_schedule.assert_not_called()

    def test_when_the_check_cannot_be_scheduled_the_welcome_is_withdrawn(self, gate, db, scheduler, telegram_api):
        scheduler.create_schedule.side_effect = RuntimeError("AccessDenied")

        assert gate.handle_new_members(join())["challenged"] == 0
        assert db.get_pending_member(GROUP, NEWCOMER) is None
        assert calls(telegram_api, "deleteMessage") == [{"chat_id": GROUP, "message_id": WELCOME_ID}]


class TestTheButton:
    def test_the_newcomer_taps_it_in_time(self, gate, db, telegram_api):
        gate.handle_new_members(join())

        result = gate.handle_callback(tap(NEWCOMER))

        assert result == {"status": "member_verified", "user_id": NEWCOMER}
        assert db.get_pending_member(GROUP, NEWCOMER) is None
        assert {"chat_id": GROUP, "message_id": WELCOME_ID} in calls(telegram_api, "deleteMessage")
        [answer] = calls(telegram_api, "answerCallbackQuery")
        assert "welkom" in answer["text"]

    def test_someone_else_cannot_tap_it_for_the_newcomer(self, gate, db, telegram_api):
        gate.handle_new_members(join())

        result = gate.handle_callback(tap(4444))

        assert result == {"status": "not_your_button"}
        assert db.get_pending_member(GROUP, NEWCOMER) is not None
        assert calls(telegram_api, "deleteMessage") == []

    def test_the_admin_can_let_a_newcomer_in(self, gate, db):
        gate.handle_new_members(join())

        assert gate.handle_callback(tap(ADMIN_ID))["status"] == "member_verified"
        assert db.get_pending_member(GROUP, NEWCOMER) is None

    def test_a_second_tap_does_nothing(self, gate):
        gate.handle_new_members(join())
        gate.handle_callback(tap(NEWCOMER))

        assert gate.handle_callback(tap(NEWCOMER)) == {"status": "member_not_pending"}

    def test_the_button_is_recognised(self):
        assert MemberGate.owns_callback(f"member_ok_{NEWCOMER}")
        assert not MemberGate.owns_callback("member_ok_x")
        assert not MemberGate.owns_callback("order_1_2")
        assert not MemberGate.owns_callback(None)


class TestTwoMinutesLater:
    def test_a_member_who_tapped_in_time_stays(self, gate, telegram_api):
        gate.handle_new_members(join())
        gate.handle_callback(tap(NEWCOMER))

        assert gate.expire(GROUP, NEWCOMER) == {"status": "member_verified"}
        assert calls(telegram_api, "banChatMember") == []

    def test_a_member_who_did_not_tap_is_banned_with_all_messages_and_deleted_as_customer(self, gate, db, telegram_api):
        gate.handle_new_members(join())
        joined = customer(db)  # registered meanwhile, e.g. by /start in a private chat

        result = gate.expire(GROUP, NEWCOMER)

        assert result == {"status": "member_removed", "banned": True, "customer": "deleted"}
        assert calls(telegram_api, "banChatMember") == [
            {"chat_id": GROUP, "user_id": NEWCOMER, "revoke_messages": True}
        ]
        assert {"chat_id": GROUP, "message_id": WELCOME_ID} in calls(telegram_api, "deleteMessage")
        UserCache.invalidate_cache()
        assert db.get_customer_by_telegram_id(NEWCOMER) is None
        assert db.get_customer(joined.customer_id) is None
        assert db.get_pending_member(GROUP, NEWCOMER) is None

    def test_the_admin_is_told(self, gate, telegram_api):
        gate.handle_new_members(join(first_name="Spammer"))

        gate.expire(GROUP, NEWCOMER)

        [report] = [p for p in calls(telegram_api, "sendMessage") if p["chat_id"] == ADMIN_ID]
        assert "Spammer" in report["text"]
        assert str(NEWCOMER) in report["text"]

    def test_a_customer_with_credit_is_banned_but_kept(self, gate, db, telegram_api):
        gate.handle_new_members(join())
        joined = customer(db)
        assert db.create_customer_credit(
            CustomerCredit(customer_id=joined.customer_id, current_balance=Decimal("5.00"))
        )

        result = gate.expire(GROUP, NEWCOMER)

        assert result["customer"] == "kept"
        assert db.get_customer(joined.customer_id) is not None
        [report] = [p for p in calls(telegram_api, "sendMessage") if p["chat_id"] == ADMIN_ID]
        assert "tegoed" in report["text"] or "credit" in report["text"]

    def test_when_the_ban_fails_the_admin_is_asked_to_check_the_bots_rights(self, gate, telegram_api):
        gate.handle_new_members(join())

        def answer(client, method, payload=None, **kwargs):
            return TelegramResponse(ok=method != "banChatMember", result={"message_id": WELCOME_ID})

        telegram_api.side_effect = answer

        assert gate.expire(GROUP, NEWCOMER)["banned"] is False
        [report] = [p for p in calls(telegram_api, "sendMessage") if p["chat_id"] == ADMIN_ID]
        assert "verbannen" in report["text"] or "ban users" in report["text"]

    def test_the_service_message_about_the_removal_is_deleted(self, gate, telegram_api):
        message = {"message_id": 60, "chat": {"id": GROUP}, "from": {"id": BOT_ID}, "left_chat_member": {}}

        gate.handle_member_left(message)

        assert calls(telegram_api, "deleteMessage") == [{"chat_id": GROUP, "message_id": 60}]

    def test_a_member_who_leaves_by_themselves_is_left_alone(self, gate, telegram_api):
        message = {"message_id": 60, "chat": {"id": GROUP}, "from": {"id": NEWCOMER}, "left_chat_member": {}}

        gate.handle_member_left(message)

        assert calls(telegram_api, "deleteMessage") == []


class TestTheCheckLambda:
    def _run(self, event, gate):
        with patch.object(BotService, "get_instance", return_value=Mock(member_gate=gate)):
            return member_check.lambda_handler(event, None)

    def test_the_member_in_the_event_is_checked(self):
        """The event is the schedule's Input, as the gate wrote it"""
        gate = Mock(**{"expire.return_value": {"status": "member_removed"}})

        result = self._run({"chat_id": GROUP, "user_id": NEWCOMER}, gate)

        gate.expire.assert_called_once_with(GROUP, NEWCOMER)
        assert result == {"status": "member_removed"}

    @pytest.mark.parametrize("event", [{}, {"chat_id": GROUP}, {"chat_id": "x", "user_id": 1}, None])
    def test_an_event_without_a_member_does_nothing(self, event):
        gate = Mock()

        assert self._run(event, gate) == {"status": "invalid_event"}
        gate.expire.assert_not_called()

    def test_an_error_is_raised_so_lambda_retries_the_call(self):
        gate = Mock(**{"expire.side_effect": RuntimeError("boom")})

        with pytest.raises(RuntimeError):
            self._run({"chat_id": GROUP, "user_id": NEWCOMER}, gate)


class TestProcessUpdate:
    """How BotService hands the group's newcomers to the gate"""

    @pytest.fixture
    def bot(self):
        bot = BotService.__new__(BotService)
        bot.admin_user_id = ADMIN_ID
        bot.db = Mock()
        bot.db.mark_update_processed.return_value = True
        bot.callback_handler = Mock()
        bot.command_router = Mock()
        bot._expire_exports_on_admin_update = Mock()
        bot._register_customer_if_needed = Mock()
        bot.member_gate = Mock()
        bot.member_gate.owns_callback.side_effect = MemberGate.owns_callback
        bot.member_gate.guards.side_effect = lambda chat_id: chat_id == GROUP
        bot.member_gate.is_pending.return_value = False
        return bot

    def test_a_join_goes_to_the_gate_and_registers_nobody(self, bot):
        update = {"update_id": 1, "message": join()}

        bot.process_update(update)

        bot.member_gate.handle_new_members.assert_called_once_with(update["message"])
        bot._register_customer_if_needed.assert_not_called()

    def test_a_join_elsewhere_is_handled_as_before(self, bot):
        bot.process_update({"update_id": 1, "message": join(chat_id=OTHER_GROUP)})

        bot.member_gate.handle_new_members.assert_not_called()
        bot._register_customer_if_needed.assert_called_once()

    def test_a_newcomer_who_has_not_tapped_is_not_registered_or_answered(self, bot):
        bot.member_gate.is_pending.return_value = True
        message = {"message_id": 5, "chat": {"id": GROUP}, "from": {"id": NEWCOMER}, "text": "/start"}

        assert bot.process_update({"update_id": 1, "message": message}) == {"status": "pending_member"}
        bot._register_customer_if_needed.assert_not_called()
        bot.command_router.route_command.assert_not_called()

    def test_the_button_goes_to_the_gate_not_the_callback_handler(self, bot):
        bot.member_gate.handle_callback.return_value = {"status": "member_verified", "user_id": NEWCOMER}
        query = tap(NEWCOMER)

        bot.process_update({"update_id": 1, "callback_query": query})

        bot.member_gate.handle_callback.assert_called_once_with(query)
        bot.callback_handler.handle_callback_query.assert_not_called()
        bot._register_customer_if_needed.assert_called_once_with(query["from"])

    def test_the_admin_letting_someone_in_does_not_register_the_admin(self, bot):
        bot.member_gate.handle_callback.return_value = {"status": "member_verified", "user_id": NEWCOMER}

        bot.process_update({"update_id": 1, "callback_query": tap(ADMIN_ID)})

        bot._register_customer_if_needed.assert_not_called()

    def test_other_buttons_still_go_to_the_callback_handler(self, bot):
        query = {**tap(NEWCOMER), "data": "order_1_2"}

        bot.process_update({"update_id": 1, "callback_query": query})

        bot.callback_handler.handle_callback_query.assert_called_once_with(query)
