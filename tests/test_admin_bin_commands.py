"""/bin_for, /bins and /bin_test for the admin, against the (mocked) database"""

import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest

from handlers.admin.bin_commands import AdminBinCommands, split_note
from models.entities import BinRule, Customer, Offer, OfferStatus
from services.bin_matching import is_subscription, is_subscription_offer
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


def add_customer(db, telegram_id, first_name, last_name=None, status="approved", is_guest=False) -> Customer:
    customer = Customer(
        telegram_user_id=telegram_id,
        first_name=first_name,
        last_name=last_name,
        authorization_status=status,
        is_guest=is_guest,
    )
    db.create_customer(customer)
    return customer


@pytest.fixture
def jan(db):
    return add_customer(db, 101, "Jan", "Jansen")


@pytest.fixture
def handler(db):
    handler = AdminBinCommands(db, ADMIN_ID, "test", "token")
    with patch.object(handler, "_send_message", return_value={"success": True}) as send:
        handler.sent = send
        yield handler


def last_text(handler) -> str:
    return handler.sent.call_args.args[1]


def callbacks(handler) -> list[str]:
    markup = handler.sent.call_args.kwargs.get("reply_markup") or {"inline_keyboard": []}
    return [b["callback_data"] for row in markup["inline_keyboard"] for b in row]


def add_rule(db, customer_id, text="tommie", age=0, **fields) -> BinRule:
    fields.setdefault("words", text.split())
    rule = BinRule(
        customer_id=customer_id,
        text=text,
        created_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(days=age),
        **fields,
    )
    db.create_bin_rule(rule)
    return rule


@pytest.mark.parametrize(
    ("note", "expected"),
    [
        ("ABO", True),
        ("abo maandelijks", True),
        ("vaste klant (ABO)", True),
        (None, False),
        ("", False),
        ("abonnement", False),  # a whole word only
        ("kabouter", False),
    ],
)
def test_a_subscription_has_the_word_abo_in_its_note(note, expected):
    assert is_subscription(BinRule(note=note)) is expected


@pytest.mark.parametrize(
    ("rule", "expected"),
    [
        (BinRule(words=["funky", "fluid"], styles=["abo"]), True),  # style:abo
        (BinRule(words=["funky", "abo"]), True),
        (BinRule(words=["funky"], styles=["ipa"]), False),
        (BinRule(words=["funky"], exclude=["abo"]), False),  # not:abo leaves subscriptions out
        (BinRule(words=["funky"], styles=["*abo*"]), False),
    ],
)
def test_a_subscription_has_abo_in_the_rule(rule, expected):
    assert is_subscription(rule) is expected


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Funky Fluid Gelato (ABO) 44cl", True),
        ("Funky Fluid Gelato (abo) 44cl", True),
        ("Funky Fluid Gelato ( ABO ) 44cl", True),
        ("Funky Fluid ABO Gelato (IPA) 44cl", False),  # (ABO), not ABO
        ("Funky Fluid Gelato (IPA / ABO) 44cl", False),
        ("Funky Fluid Gelato (IPA) 44cl", False),
        ("", False),
    ],
)
def test_a_subscription_offer_has_abo_in_brackets_in_its_name(name, expected):
    assert is_subscription_offer(Offer(name=name)) is expected


class TestSplitNote:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("2x kromme haring", ("2x kromme haring", None)),
            ("2x kromme haring note: PM 2026-11-30, t.me/x", ("2x kromme haring", "PM 2026-11-30, t.me/x")),
            ("kromme NOTE:asked twice", ("kromme", "asked twice")),
            ("kromme note:", ("kromme", None)),
            ("kromme notes: x", ("kromme notes: x", None)),  # not the keyword
            ("note: only a note", ("", "only a note")),
        ],
    )
    def test_split(self, text, expected):
        assert split_note(text) == expected


class TestBinFor:
    def test_too_few_arguments_give_the_usage(self, db, handler, jan):
        assert handler.handle_bin_for(ADMIN_ID, ["jan"]) == {"status": "usage"}

        assert last_text(handler) == handler._t("bin_for_usage", ADMIN_ID)
        assert db.list_bin_rules() == []

    def test_a_rule_with_a_note_for_a_customer(self, db, handler, jan):
        args = ["jan", "3x", "kromme", "haring", "33cl", "note:", "PM", "<2026-11-30>"]
        result = handler.handle_bin_for(ADMIN_ID, args)

        assert result["status"] == "success"
        [rule] = db.list_bin_rules_by_customer(jan.customer_id)
        assert (rule.quantity, rule.words, rule.sizes) == (3, ["kromme", "haring"], ["33cl"])
        assert (rule.text, rule.note, rule.created_by) == ("3x kromme haring 33cl", "PM <2026-11-30>", "admin")
        text = last_text(handler)
        assert text.startswith(handler._t("bin_for_added", ADMIN_ID, name="Jan Jansen"))
        assert "📝 PM &lt;2026-11-30&gt;" in text
        assert handler._t("bin_preview_none", ADMIN_ID, count=0) in text

    def test_without_a_note(self, db, handler, jan):
        handler.handle_bin_for(ADMIN_ID, ["jan", "tommie"])

        [rule] = db.list_bin_rules()
        assert rule.note is None
        assert "📝" not in last_text(handler)

    def test_a_guest(self, db, handler):
        guest = add_customer(db, -1, "Gast", is_guest=True)

        assert handler.handle_bin_for(ADMIN_ID, ["gast", "tommie"])["status"] == "success"
        assert [r.customer_id for r in db.list_bin_rules()] == [guest.customer_id]

    def test_by_customer_id_prefix(self, db, handler, jan):
        add_customer(db, 102, "Janneke")

        assert handler.handle_bin_for(ADMIN_ID, [jan.customer_id[:8], "tommie"])["status"] == "success"
        assert [r.customer_id for r in db.list_bin_rules()] == [jan.customer_id]

    def test_more_than_one_match_offers_a_choice(self, db, handler, jan):
        janneke = add_customer(db, 102, "Janneke")

        args = ["jan", "2x", "tommie", "note:", "PM"]
        assert handler.handle_bin_for(ADMIN_ID, args) == {"status": "disambiguation_shown"}

        assert db.list_bin_rules() == []
        assert last_text(handler) == handler._t("bin_choose_customer", ADMIN_ID, identifier="jan")
        assert sorted(callbacks(handler)) == sorted(
            [f"bin_for_customer_{jan.customer_id}", f"bin_for_customer_{janneke.customer_id}", "cancel_action"]
        )

        result = handler.handle_bin_for_customer_select(ADMIN_ID, janneke.customer_id)

        assert result["status"] == "success"
        [rule] = db.list_bin_rules()
        assert (rule.customer_id, rule.quantity, rule.text, rule.note) == (janneke.customer_id, 2, "2x tommie", "PM")
        assert last_text(handler).startswith(handler._t("bin_for_added", ADMIN_ID, name="Janneke"))
        assert db.get_edit_context_by_chat_id(ADMIN_ID) is None

    def test_an_invalid_rule_is_refused_before_the_choice(self, db, handler, jan):
        add_customer(db, 102, "Janneke")

        assert handler.handle_bin_for(ADMIN_ID, ["jan", "4x", "tommie"]) == {"status": "invalid_rule"}
        assert db.get_edit_context_by_chat_id(ADMIN_ID) is None

    def test_a_choice_without_a_waiting_rule(self, db, handler, jan):
        assert handler.handle_bin_for_customer_select(ADMIN_ID, jan.customer_id) == {"status": "expired"}

        assert last_text(handler) == handler._t("bin_for_choice_expired", ADMIN_ID)
        assert db.list_bin_rules() == []

    def test_a_choice_of_a_customer_who_is_no_longer_approved(self, db, handler, jan):
        janneke = add_customer(db, 102, "Janneke")
        handler.handle_bin_for(ADMIN_ID, ["jan", "tommie"])
        db.update_customer(janneke.customer_id, {"authorization_status": "rejected"})
        UserCache.invalidate_cache()

        assert handler.handle_bin_for_customer_select(ADMIN_ID, janneke.customer_id) == {"status": "user_not_found"}
        assert db.list_bin_rules() == []

    def test_the_customer_is_told(self, db, handler, jan):
        handler.handle_bin_for(ADMIN_ID, ["jan", "2x", "<tommie>", "note:", "PM", "&", "co"])

        [notice, answer] = handler.sent.call_args_list
        assert notice.args == (
            101,
            handler._t("bin_customer_notice_added", 101, quantity=2, rule="&lt;tommie&gt;", note="\n📝 PM &amp; co"),
        )
        assert notice.kwargs["parse_mode"] == "HTML"
        assert answer.args[0] == ADMIN_ID

    def test_a_guest_is_not_told(self, db, handler):
        add_customer(db, -1, "Gast", is_guest=True)

        handler.handle_bin_for(ADMIN_ID, ["gast", "tommie"])

        assert [c.args[0] for c in handler.sent.call_args_list] == [ADMIN_ID]

    def test_the_admin_is_not_told_about_their_own_rule(self, db, handler):
        add_customer(db, ADMIN_ID, "Beheerder")

        handler.handle_bin_for(ADMIN_ID, ["beheerder", "tommie"])

        assert handler.sent.call_count == 1

    @pytest.mark.parametrize("status", ["unauthorized", "rejected"])
    def test_only_approved_customers(self, db, handler, status):
        add_customer(db, 103, "Kees", status=status)

        assert handler.handle_bin_for(ADMIN_ID, ["kees", "tommie"]) == {"status": "user_not_found"}
        assert last_text(handler) == handler._t("user_not_found", ADMIN_ID, identifier="kees")
        assert db.list_bin_rules() == []

    def test_an_invalid_rule(self, db, handler, jan):
        """The admin has the same cap as a customer: a BIN buy is at most 3"""
        assert handler.handle_bin_for(ADMIN_ID, ["jan", "4x", "tommie"]) == {"status": "invalid_rule"}

        assert last_text(handler) == (
            handler._t("bin_error_quantity", ADMIN_ID, max=3) + "\n\n" + handler._t("bin_for_usage_hint", ADMIN_ID)
        )
        assert db.list_bin_rules() == []

    def test_a_save_failure(self, db, handler, jan):
        with patch.object(db, "create_bin_rule", return_value=False):
            assert handler.handle_bin_for(ADMIN_ID, ["jan", "tommie"]) == {"status": "error"}

    def test_the_preview_and_the_hint(self, db, handler, jan):
        db.create_offer(Offer(offer_id=4, name="Folkingebrew Hop (IPA) 33cl", status=OfferStatus.ACTIVE.value))

        handler.handle_bin_for(ADMIN_ID, ["jan", "folkingebrew"])
        assert "• #4 Folkingebrew Hop (IPA) 33cl" in last_text(handler)

        handler.handle_bin_for(ADMIN_ID, ["jan", "folkingebrew", "ipa"])
        assert handler._t("bin_style_hint", ADMIN_ID, style="ipa") in last_text(handler)


class TestBins:
    def test_no_rules(self, handler):
        assert handler.handle_bins(ADMIN_ID, []) == {"status": "success", "rules": 0}
        assert last_text(handler) == handler._t("bins_empty", ADMIN_ID)

    def test_grouped_by_customer_with_notes_and_a_button_each(self, db, handler, jan):
        piet = add_customer(db, 102, "Piet")
        r1 = add_rule(db, piet.customer_id, "alvinne", age=1)
        r2 = add_rule(db, jan.customer_id, "kromme", age=3, created_by="admin", note="PM & co")
        r3 = add_rule(db, jan.customer_id, "tommie", age=2)

        assert handler.handle_bins(ADMIN_ID, []) == {"status": "success", "rules": 3, "page": 1}

        text = last_text(handler)
        assert text.index("<b>Jan Jansen</b>") < text.index("1. 1× <code>tommie</code>")
        assert text.index("2. 1× <code>kromme</code>") < text.index("<b>Piet</b>") < text.index("3. 1× <code>alvinne")
        assert "📝 PM &amp; co" in text
        assert f"({handler._t('bin_added_by_admin', ADMIN_ID)})" in text
        # Each 🗑 carries the list it is in (a: all rules) and the page
        assert callbacks(handler) == [f"bin_admin_remove_{r.rule_id}_a_1" for r in (r3, r2, r1)]

    def test_paginated(self, db, handler, jan):
        for age in range(12):
            add_rule(db, jan.customer_id, f"word{age}", age=age)

        handler.handle_bins_page(ADMIN_ID, 2)

        text = last_text(handler)
        assert "11. 1× <code>word10</code>" in text
        assert "12. 1× <code>word11</code>" in text
        assert "word9" not in text
        assert "page_bins_1" in callbacks(handler)
        assert handler.handle_bins_page(ADMIN_ID, 1)["rules"] == 12
        assert "page_bins_2" in callbacks(handler)

    def test_first_and_last_page_buttons(self, db, handler, jan):
        for age in range(31):
            add_rule(db, jan.customer_id, f"word{age}", age=age)

        handler.handle_bins_page(ADMIN_ID, 2)

        pages = [data for data in callbacks(handler) if data.startswith("page_")]
        # ⏮️ ◀️ 2/4 ▶️ ⏭️
        assert pages[:5] == ["page_bins_1", "page_bins_1", "page_info", "page_bins_3", "page_bins_4"]

    def test_a_page_past_the_end_is_the_last_page(self, db, handler, jan):
        for age in range(12):
            add_rule(db, jan.customer_id, f"word{age}", age=age)

        assert handler.handle_bins_page(ADMIN_ID, 9)["page"] == 2
        assert "12. 1× <code>word11</code>" in last_text(handler)

    def test_one_customer(self, db, handler, jan):
        add_rule(db, jan.customer_id, "tommie")
        add_rule(db, add_customer(db, 102, "Piet").customer_id, "alvinne")

        assert handler.handle_bins(ADMIN_ID, ["jansen"]) == {"status": "success", "rules": 1, "page": 1}

        text = last_text(handler)
        assert text.startswith(handler._t("bins_header_customer", ADMIN_ID, name="Jan Jansen", count=1))
        assert "alvinne" not in text
        assert "<b>Jan Jansen</b>" not in text  # no group heading for one customer

    def test_one_customer_paginates_with_its_id(self, db, handler, jan):
        for age in range(11):
            add_rule(db, jan.customer_id, f"word{age}", age=age)

        handler.handle_bins(ADMIN_ID, ["jansen"])

        assert f"page_bins_{jan.customer_id}_2" in callbacks(handler)

    def test_one_customer_without_rules(self, db, handler, jan):
        handler.handle_bins(ADMIN_ID, ["jansen"])

        assert last_text(handler) == handler._t("bins_empty_customer", ADMIN_ID, name="Jan Jansen")

    def test_a_customer_who_is_not_approved_is_listed_too(self, db, handler):
        kees = add_customer(db, 103, "Kees", status="rejected")
        add_rule(db, kees.customer_id, "tommie")

        assert handler.handle_bins(ADMIN_ID, ["kees"])["rules"] == 1

    def test_an_unknown_or_ambiguous_customer(self, db, handler, jan):
        assert handler.handle_bins(ADMIN_ID, ["nobody"]) == {"status": "user_not_found"}
        janneke = add_customer(db, 102, "Janneke")
        assert handler.handle_bins(ADMIN_ID, ["jan"]) == {"status": "disambiguation_shown"}
        assert last_text(handler) == handler._t("bin_choose_customer", ADMIN_ID, identifier="jan")
        assert sorted(callbacks(handler)) == sorted(
            [f"page_bins_{jan.customer_id}_1", f"page_bins_{janneke.customer_id}_1", "cancel_action"]
        )

    def test_a_deleted_customer(self, db, handler):
        add_rule(db, "deadbeef-0000-0000-0000-000000000000", "tommie")

        handler.handle_bins(ADMIN_ID, [])

        assert f"<b>{handler._t('bin_unknown_customer', ADMIN_ID, customer_id='deadbeef')}</b>" in last_text(handler)

    def test_a_read_failure(self, db, handler):
        with patch.object(db, "list_bin_rules", return_value=None):
            assert handler.handle_bins(ADMIN_ID, []) == {"status": "error"}


class TestAdminRemove:
    def test_any_rule_is_removed_and_the_list_sent_again(self, db, handler, jan):
        gone = add_rule(db, jan.customer_id, "tommie", quantity=2)
        kept = add_rule(db, jan.customer_id, "alvinne", age=1)

        assert handler.handle_admin_remove_rule(ADMIN_ID, gone.rule_id) == {"status": "success"}

        assert db.get_bin_rule(gone.rule_id) is None
        removed = handler._t("bin_admin_removed", ADMIN_ID, name="Jan Jansen", quantity=2, rule="tommie")
        assert last_text(handler).startswith(removed)
        assert callbacks(handler) == [f"bin_admin_remove_{kept.rule_id}_a_1"]

    def test_removed_from_one_customers_list_that_list_comes_back(self, db, handler, jan):
        gone = add_rule(db, jan.customer_id, "tommie")
        kept = add_rule(db, jan.customer_id, "alvinne", age=1)
        add_rule(db, add_customer(db, 102, "Piet").customer_id, "kriek")

        handler.handle_admin_remove_rule(ADMIN_ID, gone.rule_id, "c", 1)

        text = last_text(handler)
        assert handler._t("bins_header_customer", ADMIN_ID, name="Jan Jansen", count=1) in text
        assert "kriek" not in text  # not every customer's rules
        assert callbacks(handler) == [f"bin_admin_remove_{kept.rule_id}_c_1"]

    def test_the_last_rule_of_a_customer_removed(self, db, handler, jan):
        gone = add_rule(db, jan.customer_id, "tommie")
        add_rule(db, add_customer(db, 102, "Piet").customer_id, "kriek")

        handler.handle_admin_remove_rule(ADMIN_ID, gone.rule_id, "c", 1)

        assert last_text(handler).endswith(handler._t("bins_empty_customer", ADMIN_ID, name="Jan Jansen"))

    def test_the_same_page_comes_back_or_the_last_one(self, db, handler, jan):
        rules = [add_rule(db, jan.customer_id, f"word{age}", age=age) for age in range(21)]

        assert handler.handle_admin_remove_rule(ADMIN_ID, rules[12].rule_id, "a", 2) == {"status": "success"}
        assert "11. 1× <code>word10</code>" in last_text(handler)  # page 2

        handler.handle_admin_remove_rule(ADMIN_ID, rules[20].rule_id, "a", 3)  # page 3 is gone now
        assert "page_info" in callbacks(handler)
        assert "19. 1× <code>word19</code>" in last_text(handler)  # the last page: 2

    def test_the_customer_is_told(self, db, handler, jan):
        rule = add_rule(db, jan.customer_id, "tommie", quantity=2)

        handler.handle_admin_remove_rule(ADMIN_ID, rule.rule_id)

        notice = handler.sent.call_args_list[0]
        assert notice.args == (
            101,
            handler._t("bin_customer_notice_removed", 101, quantity=2, rule="tommie", note=""),
        )
        assert notice.kwargs["parse_mode"] == "HTML"

    def test_a_rule_of_a_deleted_customer_tells_nobody(self, db, handler):
        rule = add_rule(db, "deadbeef-0000-0000-0000-000000000000", "tommie")

        handler.handle_admin_remove_rule(ADMIN_ID, rule.rule_id)

        assert [c.args[0] for c in handler.sent.call_args_list] == [ADMIN_ID]

    def test_an_unknown_rule(self, handler):
        handler.handle_admin_remove_rule(ADMIN_ID, "0f1e2d3c-0000-0000-0000-000000000000")

        assert last_text(handler).startswith(handler._t("bin_rule_not_found", ADMIN_ID))

    def test_a_failed_delete(self, db, handler, jan):
        rule = add_rule(db, jan.customer_id)

        with patch.object(db, "delete_bin_rule", return_value=False):
            handler.handle_admin_remove_rule(ADMIN_ID, rule.rule_id)

        assert last_text(handler).startswith(handler._t("bin_remove_failed", ADMIN_ID))
        assert db.get_bin_rule(rule.rule_id) is not None


class TestBinTest:
    @pytest.fixture
    def offer(self, db):
        offer = Offer(offer_id=7, name="Tommie Sjef Kriek (WILD) 75cl", price_per_unit=Decimal("9"), status="completed")
        db.create_offer(offer)
        return offer

    def test_the_matches_oldest_rule_first_with_the_highest_quantity(self, db, handler, jan, offer):
        piet = add_customer(db, 102, "Piet")
        add_rule(db, piet.customer_id, "tommie", age=1, quantity=3)
        add_rule(db, jan.customer_id, "tommie sjef", age=2)
        add_rule(db, jan.customer_id, "kriek", age=3, quantity=2)
        add_rule(db, jan.customer_id, "alvinne", age=0)

        assert handler.handle_bin_test(ADMIN_ID, ["7"]) == {"status": "success", "matches": 2}

        assert last_text(handler).split("\n") == [
            handler._t("bin_test_header", ADMIN_ID, offer_id=7, name="Tommie Sjef Kriek (WILD) 75cl", count=2),
            "• Piet — 3× — <code>tommie</code>",
            "• Jan Jansen — 2× — <code>kriek</code>",
        ]
        assert db.get_orders_by_offer(7) == []  # nothing is ordered

    def test_a_customer_who_is_not_approved_is_marked(self, db, handler, offer):
        kees = add_customer(db, 103, "Kees", status="unauthorized")
        add_rule(db, kees.customer_id, "tommie")

        handler.handle_bin_test(ADMIN_ID, ["7"])

        assert f"• Kees — 1× — <code>tommie</code> ({handler._t('bin_not_approved', ADMIN_ID)})" in last_text(handler)

    def test_a_paused_customer_is_left_out(self, db, handler, jan, offer):
        piet = add_customer(db, 102, "Piet")
        for customer in (jan, piet):
            db.update_customer(customer.customer_id, {"paused_until": int(time.time()) + 3600})
        add_rule(db, jan.customer_id, "tommie", quantity=2)
        add_rule(db, piet.customer_id, "kriek", note="abo, elke maand")  # no (ABO) in the offer name

        assert handler.handle_bin_test(ADMIN_ID, ["7"]) == {"status": "success", "matches": 0}

    def test_a_paused_customer_keeps_a_subscription_for_an_abo_offer(self, db, handler, jan):
        db.create_offer(Offer(offer_id=8, name="Funky Fluid Gelato (ABO) 44cl", status="completed"))
        piet = add_customer(db, 102, "Piet")
        for customer in (jan, piet):
            db.update_customer(customer.customer_id, {"paused_until": int(time.time()) + 3600})
        add_rule(db, jan.customer_id, "funky", quantity=2)  # no subscription rule
        add_rule(db, piet.customer_id, "funky fluid style:abo", words=["funky", "fluid"], styles=["abo"])

        assert handler.handle_bin_test(ADMIN_ID, ["8"]) == {"status": "success", "matches": 1}
        assert last_text(handler).split("\n")[1:] == ["• Piet — 1× — <code>funky fluid style:abo</code>"]

    def test_a_deleted_customer_is_left_out(self, db, handler, offer):
        add_rule(db, "deadbeef-0000-0000-0000-000000000000", "tommie")

        assert handler.handle_bin_test(ADMIN_ID, ["7"]) == {"status": "success", "matches": 0}
        assert last_text(handler) == handler._t(
            "bin_test_none", ADMIN_ID, offer_id=7, name="Tommie Sjef Kriek (WILD) 75cl"
        )

    def test_names_are_escaped(self, db, handler):
        db.create_offer(Offer(offer_id=8, name="Tommie <X> (WILD) 75cl", status="draft"))
        add_rule(db, add_customer(db, 104, "<b>Evil</b>").customer_id, "tommie")

        handler.handle_bin_test(ADMIN_ID, ["8"])

        text = last_text(handler)
        assert "Tommie &lt;X&gt;" in text
        assert "&lt;b&gt;Evil&lt;/b&gt;" in text

    def test_usage_bad_id_and_unknown_offer(self, handler):
        assert handler.handle_bin_test(ADMIN_ID, [])["status"] != "success"
        assert handler.handle_bin_test(ADMIN_ID, ["x"])["status"] != "success"
        assert handler.handle_bin_test(ADMIN_ID, ["99"]) == {"status": "offer_not_found"}

    def test_a_read_failure(self, db, handler, offer):
        with patch.object(db, "list_bin_rules", return_value=None):
            assert handler.handle_bin_test(ADMIN_ID, ["7"]) == {"status": "error"}
