"""Values shared by the tests. Import them (``from tests.constants import ADMIN_ID``); never copy them into a test."""

# The admin's Telegram ID in tests: deliberately not the real one (that is in samconfig.toml, and only the deploy and
# tests/test_command_menu.py read it there). Positive, like every private chat: negative IDs are groups and guests.
ADMIN_ID = 99000001
