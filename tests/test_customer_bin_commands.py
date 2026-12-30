"""/bin, /bin_add and 🗑 for customers, against the (mocked) database"""

import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest

from handlers.customer.bin_commands import CustomerBinCommands
from models.entities import BinRule, Customer, Offer, OfferStatus
from services.database import DynamoDBService
from services.offer_cache import OfferCache
from services.user_cache import UserCache
from tests.constants import ADMIN_ID
from tests.test_bin_rule_parser import ERRORS

JAN = 101
PIET = 102


@pytest.fixture
def db(dynamodb):
    UserCache.invalidate_cache()
    OfferCache.invalidate_cache()
    yield DynamoDBService()
    UserCache.invalidate_cache()
    OfferCache.invalidate_cache()


@pytest.fixture
def customers(db):
    made = {}
    for telegram_id, name in ((JAN, "Jan"), (PIET, "Piet"), (ADMIN_ID, "Admin")):
        customer = Customer(telegram_user_id=telegram_id, first_name=name, authorization_status="approved")
        db.create_customer(customer)
        made[telegram_id] = customer
    return made


@pytest.fixture
def handler(db):
    handler = CustomerBinCommands(db, ADMIN_ID, "test", "token")
    with patch.object(handler, "_send_message", return_value={"success": True}) as send:
        handler.sent = send
        yield handler


def last_text(handler) -> str:
    return handler.sent.call_args.args[1]


def last_keyboard(handler) -> list:
    return [b["callback_data"] for row in handler.sent.call_args.kwargs["reply_markup"]["inline_keyboard"] for b in row]


def add_rule(db, customer, text="tommie", age=0, **fields) -> BinRule:
    rule = BinRule(
        customer_id=customer.customer_id,
        words=text.split(),
        text=text,
        created_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(days=age),
        **fields,
    )
    db.create_bin_rule(rule)
    return rule


def add_offer(db, offer_id, name, status=OfferStatus.ACTIVE.value):
    db.create_offer(Offer(offer_id=offer_id, name=name, price_per_unit=Decimal("5"), status=status))


class TestList:
    def test_no_rules_gives_the_examples(self, handler, customers):
        result = handler.handle_bin(JAN, JAN, [])

        assert result == {"status": "success", "rules": 0}
        assert handler._t("bin_list_empty", JAN) in last_text(handler)
        assert handler._t("bin_usage", JAN) in last_text(handler)

    def test_own_rules_oldest_first_with_a_button_each(self, db, handler, customers):
        newer = add_rule(db, customers[JAN], "kromme haring", age=5, quantity=2)
        older = add_rule(db, customers[JAN], "tommie sjef", age=1)
        add_rule(db, customers[PIET], "alvinne")

        result = handler.handle_bin(JAN, JAN, [])

        assert result == {"status": "success", "rules": 2, "page": 1}
        text = last_text(handler)
        assert "1. 1× <code>tommie sjef</code>" in text
        assert "2. 2× <code>kromme haring</code>" in text
        assert "alvinne" not in text
        assert last_keyboard(handler) == [f"bin_remove_{older.rule_id}_1", f"bin_remove_{newer.rule_id}_1"]
        assert handler.sent.call_args.kwargs["parse_mode"] == "HTML"

    def test_added_by_the_admin_and_the_note_are_displayed_escaped(self, db, handler, customers):
        add_rule(db, customers[JAN], "tommie", created_by="admin", note="PM <2026-11-30> & t.me/x")

        handler.handle_bin(JAN, JAN, [])

        text = last_text(handler)
        assert f"({handler._t('bin_added_by_admin', JAN)})" in text
        assert "📝 PM &lt;2026-11-30&gt; &amp; t.me/x" in text

    def test_the_rule_text_is_escaped(self, db, handler, customers):
        add_rule(db, customers[JAN], "<b>tommie</b>")

        handler.handle_bin(JAN, JAN, [])

        assert "<code>&lt;b&gt;tommie&lt;/b&gt;</code>" in last_text(handler)

    def test_the_buttons_come_five_to_a_row(self, db, handler, customers):
        for age in range(7):
            add_rule(db, customers[JAN], f"word{age}", age=age)

        handler.handle_bin(JAN, JAN, [])

        rows = handler.sent.call_args.kwargs["reply_markup"]["inline_keyboard"]
        assert [len(row) for row in rows] == [5, 2]
        assert [b["text"] for b in rows[1]] == ["🗑 6", "🗑 7"]

    def test_ten_to_a_page_numbered_over_all_pages(self, db, handler, customers):
        for age in range(23):
            add_rule(db, customers[JAN], f"word{age}", age=age)

        assert handler.handle_bin(JAN, JAN, []) == {"status": "success", "rules": 23, "page": 1}
        text = last_text(handler)
        assert handler._t("bin_list_header", JAN, count=23) in text
        assert "1. 1× <code>word0</code>" in text
        assert "10. 1× <code>word9</code>" in text
        assert "word10" not in text
        assert [d for d in last_keyboard(handler) if d.startswith("page_")] == ["page_info", "page_bin_2"]

        assert handler.handle_bin_page(JAN, JAN, 3)["page"] == 3
        text = last_text(handler)
        assert "21. 1× <code>word20</code>" in text
        assert "23. 1× <code>word22</code>" in text
        assert "word19" not in text
        removes = [d for d in last_keyboard(handler) if d.startswith("bin_remove_")]
        assert len(removes) == 3
        assert all(d.endswith("_3") for d in removes)
        assert [d for d in last_keyboard(handler) if d.startswith("page_")] == ["page_bin_2", "page_info"]
        assert last_text(handler).endswith(handler._t("bin_list_footer", JAN))

    def test_one_page_has_no_page_buttons(self, db, handler, customers):
        add_rule(db, customers[JAN], "tommie")

        handler.handle_bin(JAN, JAN, [])

        assert not any(d.startswith("page_") for d in last_keyboard(handler))

    @pytest.mark.parametrize(("asked", "shown"), [(9, 2), (0, 1)])
    def test_a_page_out_of_range_is_the_nearest(self, db, handler, customers, asked, shown):
        for age in range(12):
            add_rule(db, customers[JAN], f"word{age}", age=age)

        assert handler.handle_bin_page(JAN, JAN, asked)["page"] == shown

    def test_a_page_shows_only_the_own_rules(self, db, handler, customers):
        for age in range(12):
            add_rule(db, customers[PIET], f"secret{age}", age=age)
        add_rule(db, customers[JAN], "tommie")

        assert handler.handle_bin_page(JAN, JAN, 2)["rules"] == 1
        assert "secret" not in last_text(handler)

    def test_a_long_list_fits_in_a_message(self, db, handler, customers):
        """Telegram refuses messages over 4096 characters: a page of the longest rules with notes stays well under"""
        for age in range(59):
            add_rule(db, customers[JAN], "x" * 60, age=age, created_by="admin", note="https://t.me/c/1662432692/12345")

        handler.handle_bin(JAN, JAN, [])

        assert len(re.sub(r"<[^>]+>", "", last_text(handler))) < 4096

    def test_a_read_failure_is_reported(self, db, handler, customers):
        with patch.object(db, "list_bin_rules_by_customer", return_value=None):
            assert handler.handle_bin(JAN, JAN, []) == {"status": "error"}

        assert last_text(handler) == handler._t("bin_read_failed", JAN)

    def test_an_unknown_user(self, handler, customers):
        assert handler.handle_bin(999, 999, []) == {"status": "not_found"}


class TestAdd:
    def test_without_a_rule_the_examples(self, db, handler, customers):
        assert handler.handle_bin_add(JAN, JAN, []) == {"status": "usage"}

        assert last_text(handler) == handler._t("bin_usage", JAN)
        assert db.list_bin_rules() == []

    def test_a_rule_is_saved_for_the_customer(self, db, handler, customers):
        result = handler.handle_bin_add(JAN, JAN, ["2x", "Folkingebrew", "style:*IPA", "not:bipa", "price:12,50"])

        assert result["status"] == "success"
        [rule] = db.list_bin_rules_by_customer(customers[JAN].customer_id)
        assert rule.rule_id == result["rule_id"]
        assert (rule.quantity, rule.words, rule.styles, rule.exclude, rule.max_price) == (
            2,
            ["folkingebrew"],
            ["*ipa"],
            ["bipa"],
            Decimal("12.50"),
        )
        assert rule.text == "2x Folkingebrew style:*IPA not:bipa price:12,50"
        assert (rule.created_by, rule.note) == ("customer", None)

    def test_the_answer_is_the_rule_as_understood(self, handler, customers):
        handler.handle_bin_add(JAN, JAN, ["2x", "kromme", "haring", "33cl", "style:neipa", "not:75cl", "price:9"])

        text = last_text(handler)
        assert handler._t("bin_added", JAN) in text
        assert f"{handler._t('bin_part_words', JAN)}: <code>kromme</code>, <code>haring</code>" in text
        assert f"{handler._t('bin_part_sizes', JAN)}: <code>33cl</code>" in text
        assert f"{handler._t('bin_part_styles', JAN)}: <code>neipa</code>" in text
        assert f"{handler._t('bin_part_exclude', JAN)}: <code>75cl</code>" in text
        assert f"{handler._t('bin_part_price', JAN)}: €9.00" in text
        assert f"{handler._t('bin_part_quantity', JAN)}: 2" in text

    def test_the_last_twenty_published_offers_it_would_have_bought(self, db, handler, customers):
        add_offer(db, 1, "Tommie Sjef Old (WILD) 75cl")  # 21st newest: out of range
        for offer_id in range(2, 22):
            add_offer(db, offer_id, f"Other Brewery Beer{offer_id} (IPA) 33cl", status=OfferStatus.COMPLETED.value)
        add_offer(db, 10, "Tommie Sjef Kriek (WILD) 75cl", status=OfferStatus.SOLD_OUT.value)
        add_offer(db, 30, "Tommie Sjef Draft (WILD) 75cl", status=OfferStatus.DRAFT.value)
        add_offer(db, 31, "Tommie Sjef Import (WILD) 75cl", status=OfferStatus.IMPORT.value)

        handler.handle_bin_add(JAN, JAN, ["tommie", "sjef"])

        text = last_text(handler)
        assert handler._t("bin_preview_header", JAN, count=20) in text
        assert "• #10 Tommie Sjef Kriek (WILD) 75cl" in text
        assert "#1 " not in text
        assert "#30" not in text
        assert "#31" not in text

    def test_no_match_says_so(self, db, handler, customers):
        add_offer(db, 1, "Kromme Haring X (NEIPA) 33cl")

        handler.handle_bin_add(JAN, JAN, ["alvinne"])

        assert handler._t("bin_preview_none", JAN, count=1) in last_text(handler)

    def test_a_word_that_is_a_style_gives_a_hint(self, db, handler, customers):
        add_offer(db, 1, "Folkingebrew Hop (IPA) 33cl")

        handler.handle_bin_add(JAN, JAN, ["folkingebrew", "ipa"])

        assert handler._t("bin_style_hint", JAN, style="ipa") in last_text(handler)
        assert len(db.list_bin_rules()) == 1  # the rule is saved as typed

    def test_no_hint_when_no_word_is_a_style(self, db, handler, customers):
        add_offer(db, 1, "Folkingebrew Hop (IPA) 33cl")

        handler.handle_bin_add(JAN, JAN, ["folkingebrew", "style:ipa"])

        assert "💡" not in last_text(handler)

    def test_offer_names_are_escaped(self, db, handler, customers):
        add_offer(db, 1, "Tommie <b>X</b> (WILD) 75cl")

        handler.handle_bin_add(JAN, JAN, ["tommie"])

        assert "Tommie &lt;b&gt;X&lt;/b&gt; (WILD) 75cl" in last_text(handler)

    def test_an_invalid_rule_is_refused_with_how_to_write_one(self, db, handler, customers):
        assert handler.handle_bin_add(JAN, JAN, ["4x", "tommie"]) == {"status": "invalid_rule"}

        assert last_text(handler) == (
            handler._t("bin_error_quantity", JAN, max=3) + "\n\n" + handler._t("bin_usage_hint", JAN)
        )
        assert db.list_bin_rules() == []

    @pytest.mark.parametrize("language", ["nl", "en"])
    @pytest.mark.parametrize(("text", "key"), [(t, k) for t, k, _ in ERRORS])
    def test_every_parser_error_can_be_said(self, db, handler, customers, text, key, language):
        """Each refusal reaches the customer as its own text, in both languages (no error while translating)"""
        db.update_customer(customers[JAN].customer_id, {"language": language})
        UserCache.invalidate_cache()

        assert handler.handle_bin_add(JAN, JAN, text.split() or ["-"]) == {"status": "invalid_rule"}

        message = last_text(handler)
        assert message.startswith("❌")
        assert "{" not in message

    def test_the_error_parameters_are_escaped(self, handler, customers):
        handler.handle_bin_add(JAN, JAN, ["tommie", "price:<b>"])

        assert "&lt;b&gt;" in last_text(handler)
        assert "<b>" not in last_text(handler).replace("<b>BIN", "")

    def test_a_save_failure_is_reported(self, db, handler, customers):
        with patch.object(db, "create_bin_rule", return_value=False):
            assert handler.handle_bin_add(JAN, JAN, ["tommie"]) == {"status": "error"}

        assert last_text(handler) == handler._t("bin_save_failed", JAN)

    def test_an_unknown_user(self, db, handler, customers):
        assert handler.handle_bin_add(999, 999, ["tommie"]) == {"status": "not_found"}
        assert db.list_bin_rules() == []


def to_admin(handler) -> list[str]:
    return [c.args[1] for c in handler.sent.call_args_list if c.args[0] == ADMIN_ID]


class TestAdminNotices:
    """The admin is told when a customer adds or removes a rule themselves, not about the admin's own changes"""

    def test_a_customer_adds_a_rule(self, handler, customers):
        handler.handle_bin_add(JAN, JAN, ["2x", "<tommie>"])

        assert to_admin(handler) == [
            handler._t("bin_admin_notice_added", ADMIN_ID, name="Jan", quantity=2, rule="&lt;tommie&gt;")
        ]
        assert handler.sent.call_args.args[0] == JAN  # the customer's answer comes last

    def test_a_customer_removes_a_rule_with_its_note(self, db, handler, customers):
        rule = add_rule(db, customers[JAN], "tommie", created_by="admin", note="PM <1>")

        handler.handle_remove_rule(JAN, JAN, rule.rule_id)

        notice = handler._t("bin_admin_notice_removed", ADMIN_ID, name="Jan", quantity=1, rule="tommie")
        assert to_admin(handler) == [notice + "\n📝 PM &lt;1&gt;"]

    def test_not_for_the_admins_own_changes(self, db, handler, customers):
        handler.handle_bin_add(ADMIN_ID, ADMIN_ID, ["tommie"])
        [own] = db.list_bin_rules_by_customer(customers[ADMIN_ID].customer_id)
        handler.handle_remove_rule(ADMIN_ID, ADMIN_ID, own.rule_id)
        handler.handle_remove_rule(ADMIN_ID, ADMIN_ID, add_rule(db, customers[JAN], "alvinne").rule_id)

        assert not any(text.startswith(("🛒 BIN: ", "🗑 BIN: ")) for text in to_admin(handler))
        assert to_admin(handler)  # the admin did get the own answers

    def test_not_when_nothing_changed(self, db, handler, customers):
        rule = add_rule(db, customers[PIET], "zwanze")
        handler.handle_bin_add(JAN, JAN, ["4x", "tommie"])  # refused
        handler.handle_remove_rule(JAN, JAN, rule.rule_id)  # someone else's
        with patch.object(db, "delete_bin_rule", return_value=False):
            handler.handle_remove_rule(PIET, PIET, rule.rule_id)  # failed
        with patch.object(db, "create_bin_rule", return_value=False):
            handler.handle_bin_add(JAN, JAN, ["tommie"])  # not saved

        assert to_admin(handler) == []

    def test_in_the_admins_language(self, db, handler, customers):
        db.update_customer(customers[ADMIN_ID].customer_id, {"language": "en"})
        UserCache.invalidate_cache()

        handler.handle_bin_add(JAN, JAN, ["tommie"])

        assert to_admin(handler) == ["🛒 BIN: Jan added 1× <code>tommie</code>."]


class TestRemove:
    def test_the_own_rule_is_removed_and_the_list_sent_again(self, db, handler, customers):
        gone = add_rule(db, customers[JAN], "tommie", age=1, quantity=2)
        kept = add_rule(db, customers[JAN], "alvinne", age=2)

        result = handler.handle_remove_rule(JAN, JAN, gone.rule_id)

        assert result == {"status": "success"}
        assert db.get_bin_rule(gone.rule_id) is None
        text = last_text(handler)
        assert text.startswith(handler._t("bin_rule_removed", JAN, quantity=2, rule="tommie"))
        assert last_keyboard(handler) == [f"bin_remove_{kept.rule_id}_1"]

    def test_the_list_comes_back_on_the_same_page(self, db, handler, customers):
        rules = [add_rule(db, customers[JAN], f"word{age}", age=age) for age in range(25)]

        handler.handle_remove_rule(JAN, JAN, rules[12].rule_id, 2)

        text = last_text(handler)
        assert "11. 1× <code>word10</code>" in text
        assert "13. 1× <code>word12</code>" not in text  # removed (it is named once, in the line on top)
        assert "13. 1× <code>word13</code>" in text
        assert "20. 1× <code>word20</code>" in text

    def test_removing_the_last_rule_of_the_last_page_shows_the_page_before(self, db, handler, customers):
        rules = [add_rule(db, customers[JAN], f"word{age}", age=age) for age in range(11)]

        handler.handle_remove_rule(JAN, JAN, rules[10].rule_id, 2)

        assert "1. 1× <code>word0</code>" in last_text(handler)
        assert not any(d.startswith("page_bin_") for d in last_keyboard(handler))

    def test_someone_elses_rule_is_not_found_and_stays(self, db, handler, customers):
        other = add_rule(db, customers[PIET], "zwanze")

        result = handler.handle_remove_rule(JAN, JAN, other.rule_id)

        assert result == {"status": "rule_not_found"}
        assert db.get_bin_rule(other.rule_id) is not None
        assert last_text(handler).startswith(handler._t("bin_rule_not_found", JAN))
        assert "zwanze" not in last_text(handler)  # the list is Jan's own

    def test_an_unknown_rule_is_not_found(self, db, handler, customers):
        assert handler.handle_remove_rule(JAN, JAN, "0f1e2d3c-0000-0000-0000-000000000000") == {
            "status": "rule_not_found"
        }

    def test_the_admin_may_remove_any_rule(self, db, handler, customers):
        other = add_rule(db, customers[PIET], "alvinne")

        assert handler.handle_remove_rule(ADMIN_ID, ADMIN_ID, other.rule_id) == {"status": "success"}
        assert db.get_bin_rule(other.rule_id) is None

    def test_a_failed_delete_is_reported(self, db, handler, customers):
        rule = add_rule(db, customers[JAN], "tommie")

        with patch.object(db, "delete_bin_rule", return_value=False):
            assert handler.handle_remove_rule(JAN, JAN, rule.rule_id) == {"status": "error"}

        assert last_text(handler).startswith(handler._t("bin_remove_failed", JAN))
        assert db.get_bin_rule(rule.rule_id) is not None

    def test_an_unknown_user(self, db, handler, customers):
        rule = add_rule(db, customers[JAN], "tommie")

        assert handler.handle_remove_rule(999, 999, rule.rule_id) == {"status": "not_found"}
        assert db.get_bin_rule(rule.rule_id) is not None
