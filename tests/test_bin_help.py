"""The BIN help page (GET /bin-help), its URL, /bin_help and the link at the end of the BIN messages"""

import os
import re
from unittest.mock import patch

import pytest

import handlers.webhook as webhook
from handlers.api import privacy as pages
from handlers.customer.bin_commands import CustomerBinCommands
from models.entities import Customer
from services.database import DynamoDBService
from services.user_cache import UserCache
from tests.constants import ADMIN_ID

URL = "https://abc123.execute-api.eu-north-1.amazonaws.com/test/bin-help"


def get(resource: str | None) -> dict:
    return pages.handler({"resource": resource} if resource else {}, None)


def text_of(body: str) -> str:
    return " ".join(body.split())


class TestPage:
    def test_each_path_serves_its_own_page_and_title(self):
        privacy, bin_help = get("/privacy")["body"], get("/bin-help")["body"]

        assert "<title>Privacyverklaring UBBC Bot</title>" in privacy
        assert "<title>BIN: automatisch bestellen | UBBC Bot</title>" in bin_help
        assert "<h1>BIN: automatisch bestellen</h1>" in bin_help
        assert "Kitano ICT" in privacy
        assert "Kitano ICT" not in bin_help

    def test_without_a_path_the_privacy_statement(self):
        assert get(None)["body"] == get("/privacy")["body"]

    def test_an_unknown_path_is_not_found(self):
        response = get("/../../etc/passwd")

        assert response["statusCode"] == 404
        assert "root:" not in response["body"]

    def test_the_page_renders_its_tables_and_code(self):
        body = get("/bin-help")["body"]

        assert get("/bin-help")["statusCode"] == 200
        assert body.count("<table>") == 2
        assert "<code>/bin_add 2x folkingebrew style:ipa</code>" in body
        assert "| Je stuurt |" not in body
        assert '<img class="logo"' in body

    def test_the_page_is_in_line_with_the_bot(self):
        body = text_of(get("/bin-help")["body"])

        assert "Laatst bijgewerkt: 2026-12-01" in body
        assert "Maximaal 3." in body
        assert "Hoogstens 3." in body
        assert "/bin" in body
        assert "/my_data" in body
        assert "/privacy" in body

    def test_no_tonen_in_the_page(self):
        with open(pages._BIN_HELP_PATH, encoding="utf-8") as f:
            source = f.read()

        assert not re.search(r"\b(toon|toont|tonen|getoond|toonde|toonden)\b", source, re.IGNORECASE)

    def test_an_error_gives_the_error_page_of_that_page(self, monkeypatch):
        monkeypatch.setattr(pages, "_cached_pages", {})
        with patch.object(pages, "_safe_open", side_effect=OSError("gone")):
            response = get("/bin-help")

        assert response["statusCode"] == 500
        assert "De BIN-uitleg is tijdelijk niet beschikbaar." in response["body"]


class TestUrl:
    EVENT = {"headers": {"Host": "abc123.execute-api.eu-north-1.amazonaws.com"}, "requestContext": {"stage": "test"}}

    def test_derived_from_the_request(self, monkeypatch):
        monkeypatch.delenv("BIN_HELP_URL", raising=False)
        monkeypatch.delenv("PRIVACY_URL", raising=False)

        webhook._ensure_public_urls(self.EVENT)

        assert os.environ["BIN_HELP_URL"] == URL
        assert os.environ["PRIVACY_URL"] == URL.replace("bin-help", "privacy")

    def test_one_set_does_not_keep_the_other_from_being_set(self, monkeypatch):
        monkeypatch.setenv("PRIVACY_URL", "https://preset/privacy")
        monkeypatch.delenv("BIN_HELP_URL", raising=False)

        webhook._ensure_public_urls(self.EVENT)

        assert os.environ["PRIVACY_URL"] == "https://preset/privacy"
        assert os.environ["BIN_HELP_URL"] == URL


JAN = 101


@pytest.fixture
def handler(dynamodb, monkeypatch):
    monkeypatch.setenv("BIN_HELP_URL", URL)
    UserCache.invalidate_cache()
    db = DynamoDBService()
    db.create_customer(Customer(telegram_user_id=JAN, first_name="Jan", authorization_status="approved"))
    handler = CustomerBinCommands(db, ADMIN_ID, "test", "token")
    with patch.object(handler, "_send_message", return_value={"success": True}) as send:
        handler.sent = send
        yield handler
    UserCache.invalidate_cache()


def last_text(handler) -> str:
    return handler.sent.call_args.args[1]


class TestCommandAndLinks:
    def test_bin_help_sends_the_link(self, handler):
        assert handler.handle_bin_help(JAN, JAN, []) == {"status": "success"}

        assert last_text(handler) == handler._t("bin_help_info", JAN, url=URL)
        assert URL in last_text(handler)

    def test_the_link_ends_the_rule_list(self, handler):
        handler.handle_bin_add(JAN, JAN, ["tommie"])

        handler.handle_bin(JAN, JAN, [])

        assert last_text(handler).endswith(handler._t("bin_help_link", JAN, url=URL))

    def test_the_link_ends_the_empty_list(self, handler):
        handler.handle_bin(JAN, JAN, [])

        assert last_text(handler).endswith(handler._t("bin_help_link", JAN, url=URL))

    def test_the_link_ends_the_bin_add_examples(self, handler):
        handler.handle_bin_add(JAN, JAN, [])

        assert last_text(handler) == handler._t("bin_usage", JAN) + "\n\n" + handler._t("bin_help_link", JAN, url=URL)

    @pytest.mark.parametrize("rule", [["4x", "tommie"], ["tommie", "abv:8"], ["i*a"], ["33cl"]])
    def test_the_link_ends_every_bin_add_error(self, handler, rule):
        handler.handle_bin_add(JAN, JAN, rule)

        assert last_text(handler).endswith(handler._t("bin_help_link", JAN, url=URL))

    def test_no_link_while_the_url_is_unknown(self, handler, monkeypatch):
        monkeypatch.delenv("BIN_HELP_URL")

        handler.handle_bin_add(JAN, JAN, [])

        assert last_text(handler) == handler._t("bin_usage", JAN)
