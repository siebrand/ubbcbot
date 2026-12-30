"""BIN in a draft offer: who would buy it when it is published, and leaving out one customer or all"""

import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest

from handlers.admin.offer_commands import OfferCommands
from handlers.customer.info_commands import InfoCommands
from models.entities import BinRule, Customer, Offer, OfferStatus
from services.database import DynamoDBService
from services.offer_cache import OfferCache
from services.user_cache import UserCache
from tests.constants import ADMIN_ID


@pytest.fixture
def db(dynamodb):
    UserCache.invalidate_cache()
    OfferCache.invalidate_cache()
    yield DynamoDBService()
    UserCache.invalidate_cache()
    OfferCache.invalidate_cache()


def add_customer(db, telegram_id, first_name, status="approved") -> Customer:
    customer = Customer(telegram_user_id=telegram_id, first_name=first_name, authorization_status=status)
    db.create_customer(customer)
    return customer


def add_rule(db, customer, text, age=0, quantity=1, **fields) -> BinRule:
    rule = BinRule(
        customer_id=customer.customer_id,
        text=text,
        quantity=quantity,
        created_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(days=age),
        **fields,
    )
    if not rule.words and not rule.styles:
        rule.words = text.split()
    db.create_bin_rule(rule)
    return rule


@pytest.fixture
def people(db):
    anna = add_customer(db, 101, "Anna")
    bert = add_customer(db, 102, "Bert")
    add_rule(db, anna, "folkingebrew style:ipa", age=1, quantity=2, words=["folkingebrew"], styles=["ipa"])
    add_rule(db, bert, "style:ipa", age=2, styles=["ipa"])
    add_rule(db, add_customer(db, 103, "Carl"), "tommie")  # matches nothing
    return {"anna": anna, "bert": bert}


@pytest.fixture
def draft(db):
    offer = Offer(
        supplier_name="Wholesaler",
        name="Folkingebrew Hop (IPA) 33cl",
        price_per_unit=Decimal("4.00"),
        wholesale_box_size=24,
        status=OfferStatus.DRAFT.value,
    )
    db.create_offer(offer)
    return offer


@pytest.fixture
def offers(db):
    handler = OfferCommands(db, ADMIN_ID, "test", "token")
    handler.sync_offer_messages = lambda *a, **k: None
    handler._get_bot_username = lambda: "ubbc_test_bot"
    with patch.object(handler, "_send_message", return_value={"success": True, "message_id": 1}) as send:
        handler.sent = send
        yield handler


def last_text(handler) -> str:
    return handler.sent.call_args.args[1]


def buttons(handler) -> list[tuple[str, str]]:
    rows = handler.sent.call_args.kwargs["reply_markup"]["inline_keyboard"]
    return [(b["text"], b["callback_data"]) for row in rows for b in row]


def assert_no_bin_section(handler) -> None:
    """Without a matching rule a draft has no BIN section at all: no line about it, no empty lines left behind"""
    text = last_text(handler)
    assert "BIN" not in text
    assert text == text.rstrip()


def bin_buttons(handler) -> list[tuple[str, str]]:
    return [b for b in buttons(handler) if b[1].startswith("bin_")]


class TestSection:
    def test_the_matches_in_the_edit_interface(self, offers, draft, people):
        offers.handle_edit_offer_interface(ADMIN_ID, draft.offer_id)

        text = last_text(offers)
        assert text.endswith("🛒 BIN (2):\n• Anna — 2× — folkingebrew style:ipa\n• Bert — 1× — style:ipa")
        anna, bert = people["anna"].customer_id, people["bert"].customer_id
        assert bin_buttons(offers) == [
            ("🚫 Anna", f"bin_skip_{draft.offer_id}_{anna}"),
            ("🚫 Bert", f"bin_skip_{draft.offer_id}_{bert}"),
            (offers._t("bin_skip_all_btn", ADMIN_ID), f"bin_skip_all_{draft.offer_id}"),
        ]

    def test_right_after_create_offer_too_before_the_publish_button(self, db, offers, people):
        with patch.object(offers, "_validate_supplier", return_value=(True, None)):
            offers.handle_create_offer(ADMIN_ID, ["Wholesaler", "Folkingebrew", "Hop", "(IPA)", "33cl", "4.00", "24"])

        assert "• Anna — 2× — folkingebrew style:ipa" in last_text(offers)
        data = [b[1] for b in buttons(offers)]
        offer_id = data[-2].removeprefix("publish_offer_")
        assert data[-2] == f"publish_offer_{offer_id}"
        assert data[-3] == f"bin_skip_all_{offer_id}"  # the BIN buttons come right before publish

    def test_a_paused_customer_is_not_shown(self, db, offers, draft, people):
        db.update_customer(people["anna"].customer_id, {"paused_until": int(time.time()) + 3600})

        offers.handle_edit_offer_interface(ADMIN_ID, draft.offer_id)

        assert last_text(offers).endswith("🛒 BIN (1):\n• Bert — 1× — style:ipa")
        assert [b[0] for b in bin_buttons(offers)][:1] == ["🚫 Bert"]

    def test_a_paused_customer_with_a_subscription_rule_is_shown_for_an_abo_offer(self, db, offers, draft):
        db.update_offer(draft.offer_id, {"name": "Folkingebrew Hop (ABO) 33cl"})
        anna = add_customer(db, 101, "Anna")
        db.update_customer(anna.customer_id, {"paused_until": int(time.time()) + 3600})
        add_rule(db, anna, "folkingebrew style:abo", words=["folkingebrew"], styles=["abo"])
        add_rule(db, anna, "hop", age=1, quantity=3)  # not a subscription: left out while paused

        offers.handle_edit_offer_interface(ADMIN_ID, draft.offer_id)

        assert last_text(offers).endswith("🛒 BIN (1):\n• Anna — 1× — folkingebrew style:abo")

    def test_a_paused_customer_with_a_subscription_rule_is_not_shown_for_another_offer(self, db, offers, draft):
        anna = add_customer(db, 101, "Anna")
        db.update_customer(anna.customer_id, {"paused_until": int(time.time()) + 3600})
        add_rule(db, anna, "folkingebrew", note="ABO maandelijks")

        offers.handle_edit_offer_interface(ADMIN_ID, draft.offer_id)

        assert_no_bin_section(offers)

    def test_no_match(self, offers, draft, db):
        add_rule(db, add_customer(db, 104, "Dirk"), "alvinne")

        offers.handle_edit_offer_interface(ADMIN_ID, draft.offer_id)

        assert_no_bin_section(offers)
        assert bin_buttons(offers) == []

    def test_no_match_in_the_offer_view_either(self, db, draft):
        add_rule(db, add_customer(db, 104, "Dirk"), "alvinne")
        info = InfoCommands(db, ADMIN_ID, "test", "token")
        with patch.object(info, "_send_message", return_value={"success": True, "message_id": 1}) as send:
            info.sent = send
            info.handle_view_offer(ADMIN_ID, ADMIN_ID, [str(draft.offer_id)])

        assert "BIN" not in last_text(info)

    def test_no_match_right_after_create_offer(self, offers, db):
        with patch.object(offers, "_validate_supplier", return_value=(True, None)):
            offers.handle_create_offer(ADMIN_ID, ["Wholesaler", "Alvinne", "33cl", "4.00", "24"])

        assert_no_bin_section(offers)

    def test_not_for_a_published_offer(self, db, offers, draft, people):
        db.update_offer(draft.offer_id, {"status": OfferStatus.ACTIVE.value})

        offers.handle_edit_offer_interface(ADMIN_ID, draft.offer_id)

        assert "BIN" not in last_text(offers)
        assert bin_buttons(offers) == []

    def test_a_customer_who_is_not_approved_is_marked(self, db, offers, draft):
        add_rule(db, add_customer(db, 105, "Eva", status="unauthorized"), "folkingebrew")

        offers.handle_edit_offer_interface(ADMIN_ID, draft.offer_id)

        assert f"• Eva — 1× — folkingebrew ({offers._t('bin_not_approved', ADMIN_ID)})" in last_text(offers)

    def test_a_deleted_customer_is_left_out(self, db, offers, draft):
        db.create_bin_rule(BinRule(customer_id="deadbeef-0000-0000-0000-000000000000", words=["hop"], text="hop"))

        offers.handle_edit_offer_interface(ADMIN_ID, draft.offer_id)

        assert_no_bin_section(offers)

    def test_a_read_failure_is_said(self, db, offers, draft):
        with patch.object(db, "list_bin_rules", return_value=None):
            offers.handle_edit_offer_interface(ADMIN_ID, draft.offer_id)

        assert last_text(offers).endswith(offers._t("bin_draft_read_failed", ADMIN_ID))


class TestLeavingOut:
    def test_skip_and_unskip_one(self, db, offers, draft, people):
        anna = people["anna"].customer_id

        offers.handle_bin_skip(ADMIN_ID, str(draft.offer_id), anna)

        assert db.get_offer(draft.offer_id).bin_skip == [anna]
        assert f"• Anna — 2× — folkingebrew style:ipa ({offers._t('bin_left_out', ADMIN_ID)})" in last_text(offers)
        assert ("↩️ Anna", f"bin_unskip_{draft.offer_id}_{anna}") in bin_buttons(offers)

        offers.handle_bin_unskip(ADMIN_ID, str(draft.offer_id), anna)

        assert db.get_offer(draft.offer_id).bin_skip == []
        assert ("🚫 Anna", f"bin_skip_{draft.offer_id}_{anna}") in bin_buttons(offers)

    def test_skipping_twice_stores_it_once(self, db, offers, draft, people):
        anna = people["anna"].customer_id

        offers.handle_bin_skip(ADMIN_ID, str(draft.offer_id), anna)
        offers.handle_bin_skip(ADMIN_ID, str(draft.offer_id), anna)

        assert db.get_offer(draft.offer_id).bin_skip == [anna]

    def test_skip_and_unskip_all(self, db, offers, draft, people):
        anna = people["anna"].customer_id
        offers.handle_bin_skip(ADMIN_ID, str(draft.offer_id), anna)

        offers.handle_bin_skip_all(ADMIN_ID, str(draft.offer_id))

        assert db.get_offer(draft.offer_id).bin_skip == [anna, "*"]
        assert offers._t("bin_draft_all_left_out", ADMIN_ID) in last_text(offers)
        assert bin_buttons(offers) == [(offers._t("bin_unskip_all_btn", ADMIN_ID), f"bin_unskip_all_{draft.offer_id}")]

        offers.handle_bin_unskip_all(ADMIN_ID, str(draft.offer_id))

        assert db.get_offer(draft.offer_id).bin_skip == [anna]  # the one left out on its own stays left out
        assert offers._t("bin_draft_all_left_out", ADMIN_ID) not in last_text(offers)

    def test_only_a_draft(self, db, offers, draft, people):
        db.update_offer(draft.offer_id, {"status": OfferStatus.ACTIVE.value})

        result = offers.handle_bin_skip_all(ADMIN_ID, str(draft.offer_id))

        assert result == {"status": "not_draft"}
        assert db.get_offer(draft.offer_id).bin_skip == []
        assert last_text(offers) == offers._t("bin_skip_not_draft", ADMIN_ID, offer_id=draft.offer_id)

    def test_an_unknown_offer(self, offers):
        assert offers.handle_bin_skip_all(ADMIN_ID, "999") == {"status": "offer_not_found"}

    def test_a_failed_write(self, db, offers, draft, people):
        with patch.object(db, "update_offer", return_value=False):
            assert offers.handle_bin_skip_all(ADMIN_ID, str(draft.offer_id)) == {"status": "error"}

        assert last_text(offers) == offers._t("bin_skip_failed", ADMIN_ID)

    def test_leaving_out_survives_a_new_rule(self, db, offers, draft, people):
        anna = people["anna"].customer_id
        offers.handle_bin_skip(ADMIN_ID, str(draft.offer_id), anna)
        add_rule(db, people["anna"], "hop", age=9, quantity=3)

        offers.handle_edit_offer_interface(ADMIN_ID, draft.offer_id)

        assert f"• Anna — 3× — hop ({offers._t('bin_left_out', ADMIN_ID)})" in last_text(offers)


class TestRedrawAfterAnEdit:
    def test_after_a_name_edit_the_matches_follow_the_name(self, offers, draft, people):
        offers.handle_update_offer_name(ADMIN_ID, [str(draft.offer_id), "Folkingebrew", "Hop", "(DIPA)", "33cl"])

        text = last_text(offers)
        assert "Anna" not in text
        assert "Bert" not in text
        assert_no_bin_section(offers)

    def test_after_a_price_edit_a_maximum_price_counts(self, db, offers, draft):
        add_rule(db, add_customer(db, 106, "Fien"), "hop", max_price=Decimal("5.00"))

        offers.handle_update_offer_price(ADMIN_ID, [str(draft.offer_id), "6.00"])
        assert "Fien" not in last_text(offers)

        offers.handle_update_offer_price(ADMIN_ID, [str(draft.offer_id), "5.00"])
        assert "• Fien — 1× — hop" in last_text(offers)


class TestAdminDraftView:
    @pytest.fixture
    def info(self, db):
        handler = InfoCommands(db, ADMIN_ID, "test", "token")
        with patch.object(handler, "_send_message", return_value={"success": True}) as send:
            handler.sent = send
            yield handler

    def test_the_section_is_in_the_view_with_the_publish_button(self, info, draft, people):
        info.handle_view_offer(ADMIN_ID, ADMIN_ID, [str(draft.offer_id)])

        assert "• Anna — 2× — <code>folkingebrew style:ipa</code>" in last_text(info)
        assert info.sent.call_args.kwargs["parse_mode"] == "HTML"
        data = [b[1] for b in buttons(info)]
        assert data[-1] == f"publish_offer_{draft.offer_id}"
        assert f"bin_skip_all_{draft.offer_id}" in data

    def test_names_and_rules_are_escaped(self, db, info, draft):
        add_rule(db, add_customer(db, 107, "<b>Evil</b>"), "hop <i>", words=["hop"])

        info.handle_view_offer(ADMIN_ID, ADMIN_ID, [str(draft.offer_id)])

        assert "• &lt;b&gt;Evil&lt;/b&gt; — 1× — <code>hop &lt;i&gt;</code>" in last_text(info)

    def test_not_for_customers(self, db, info, draft, people):
        info.handle_view_offer(101, 101, [str(draft.offer_id)])

        assert "BIN" not in last_text(info)
