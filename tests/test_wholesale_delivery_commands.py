"""WholesaleDeliveryCommands: the admin gate, and that every other method passes its arguments on unchanged"""

from unittest.mock import Mock, create_autospec

import pytest

from handlers.admin.wholesale_delivery_commands import WholesaleDeliveryCommands
from handlers.admin.wholesale_delivery_handler import WholesaleDeliveryHandler
from tests.constants import ADMIN_ID

CUSTOMER_ID = ADMIN_ID + 1
CHAT_ID = 55
RESULT = {"status": "from the delivery handler"}


@pytest.fixture
def commands():
    commands = WholesaleDeliveryCommands(Mock(), ADMIN_ID, "prod", "token")
    commands.delivery_handler = create_autospec(WholesaleDeliveryHandler, instance=True)
    commands._send_message = Mock(return_value={"status": "sent"})
    return commands


@pytest.mark.parametrize(
    ("method", "args", "handler_args"),
    [
        ("handle_process_delivery", (CHAT_ID, ADMIN_ID, ["5"]), (CHAT_ID, ADMIN_ID, ["5"])),
        ("handle_incomplete_delivery_reply", (CHAT_ID, ADMIN_ID, "7", "ctx"), (CHAT_ID, "7", "ctx")),
    ],
)
class TestAdminOnly:
    def test_the_admin_reaches_the_delivery_handler(self, commands, method, args, handler_args):
        delegate = getattr(commands.delivery_handler, method)
        delegate.return_value = RESULT

        assert getattr(commands, method)(*args) == RESULT

        delegate.assert_called_once_with(*handler_args)

    def test_anyone_else_is_refused_and_nothing_is_delegated(self, commands, method, args, handler_args):
        not_admin = (args[0], CUSTOMER_ID, *args[2:])

        assert getattr(commands, method)(*not_admin) == {"status": "sent"}

        getattr(commands.delivery_handler, method).assert_not_called()
        chat, message = commands._send_message.call_args.args
        assert chat == CHAT_ID
        assert message == commands._t("admin_only", CUSTOMER_ID)


@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("handle_checklist_toggle", (CHAT_ID, 1, {"inline_keyboard": []}, 7, "sup")),
        ("handle_checklist_select", (CHAT_ID, 1, "sup", True, {"inline_keyboard": []})),
        ("handle_checklist_page", (CHAT_ID, 1, 2, "sup")),
        ("handle_checklist_bulk", (CHAT_ID, 1, {"inline_keyboard": []}, "sup")),
        ("handle_checklist_back", (CHAT_ID, 1, {"inline_keyboard": []}, "sup")),
        ("handle_checklist_confirm", (CHAT_ID, 1, {"inline_keyboard": []}, "sup")),
        ("handle_supplier_selection", (CHAT_ID, "sup")),
        ("handle_offer_selection", (CHAT_ID, 7, "sup")),
        ("handle_box_selection", (CHAT_ID, "box-1", 7, "sup")),
        ("handle_delivery_action", (CHAT_ID, "delivered", "box-1", 7, "sup")),
        ("handle_partial_action", (CHAT_ID, "cancelled", "box-1", 4)),
        ("handle_back_navigation", (CHAT_ID, "offers", "sup", 7)),
        ("handle_complete_delivery", (CHAT_ID, 7, "sup")),
        ("handle_confirm_complete_delivery", (CHAT_ID, 7, "sup")),
        ("handle_revert_delivery", (CHAT_ID, ["7"])),
        ("handle_confirm_revert_delivery", (CHAT_ID, 7)),
    ],
)
def test_the_arguments_and_the_answer_pass_through_unchanged(commands, method, args):
    delegate = getattr(commands.delivery_handler, method)
    delegate.return_value = RESULT

    assert getattr(commands, method)(*args) == RESULT

    delegate.assert_called_once_with(*args)
