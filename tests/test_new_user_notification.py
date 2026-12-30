"""The admin's notification of a new customer awaiting approval: text, buttons and the translations it needs."""

from unittest.mock import Mock, create_autospec

import pytest

from handlers.base_handler import BaseHandler
from services.bot_service import BotService
from services.database import DynamoDBService
from services.translator import text
from tests.constants import ADMIN_ID

CUSTOMER_ID = "c-1"


@pytest.fixture
def bot():
    service = BotService.__new__(BotService)
    service.admin_user_id = ADMIN_ID
    service.environment = "test"
    service.db = create_autospec(DynamoDBService, instance=True)
    service.db.get_customer_by_telegram_id.return_value = Mock(language="en")
    service.base_handler = BaseHandler(service.db, ADMIN_ID, "test", "token")
    service.base_handler._send_message = Mock(return_value={"success": True})
    return service


def sent(bot):
    """(chat, text, keyboard) of the one message the admin got"""
    bot.base_handler._send_message.assert_called_once()
    call = bot.base_handler._send_message.call_args
    return call.args[0], call.args[1], call.kwargs["reply_markup"]


def test_the_admin_gets_the_name_username_and_id_with_approve_and_reject_buttons(bot):
    user_data = {"id": 123456789, "first_name": "John", "last_name": "Doe", "username": "johndoe"}

    bot._notify_admin_new_user_pending(user_data, Mock(customer_id=CUSTOMER_ID))

    chat, message, keyboard = sent(bot)
    assert chat == ADMIN_ID
    assert "👤 John Doe" in message
    assert "@johndoe" in message
    assert "123456789" in message
    callbacks = [button["callback_data"] for row in keyboard["inline_keyboard"] for button in row]
    assert callbacks == [f"approve_user_{CUSTOMER_ID}", f"reject_user_{CUSTOMER_ID}"]


def test_a_user_without_last_name_has_only_the_first_name(bot):
    bot._notify_admin_new_user_pending({"id": 1, "first_name": "Jane", "username": "jane_user"}, Mock(customer_id="c"))

    assert "👤 Jane\n" in sent(bot)[1]


def test_a_user_without_username_is_shown_as_no_username(bot):
    bot._notify_admin_new_user_pending({"id": 1, "first_name": "Bob", "last_name": "Smith"}, Mock(customer_id="c"))

    assert "@no_username" in sent(bot)[1]


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_the_notification_text_fills_in_in_both_languages(lang):
    message = text(lang, "new_user_pending_notification", name="Name X", username="user_x", telegram_user_id=77)

    assert "Name X" in message
    assert "@user_x" in message
    assert "77" in message
    assert "{" not in message
