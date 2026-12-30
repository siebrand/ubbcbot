"""Publishing an offer buys its BIN matches: before the offer is announced, oldest rule first, at most 3 per buy and
without a cap on the total; the group reads about the buys after the offer itself"""

import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from handlers.admin.offer_commands import OfferCommands
from handlers.customer.order_commands import CustomerOrderCommands
from models.entities import BinRule, Customer, Offer, OfferStatus
from services.database import DynamoDBService
from services.offer_cache import OfferCache
from services.user_cache import UserCache
from tests.constants import ADMIN_ID

GROUP_ID = -100777


class FakeTelegram:
    """Records every message, in one list with the offer announcement"""

    events: list = []

    def __init__(self, token):
        pass

    def call(self, method, data=None, get=False):
        if method == "sendMessage":
            FakeTelegram.events.append(("message", data["chat_id"], data["text"], data.get("reply_markup")))
        return SimpleNamespace(ok=True, message_id=1, result={"username": "ubbc_bot"}, status_code=200, body="")


@pytest.fixture
def db(dynamodb, monkeypatch):
    monkeypatch.setenv("DEFAULT_GROUP_ID", str(GROUP_ID))
    UserCache.invalidate_cache()
    OfferCache.invalidate_cache()
    FakeTelegram.events = []
    with (
        patch("handlers.base_handler.TelegramClient", FakeTelegram),
        patch.object(CustomerOrderCommands, "sync_offer_messages", lambda *a, **k: None),
    ):
        yield DynamoDBService()
    UserCache.invalidate_cache()
    OfferCache.invalidate_cache()


@pytest.fixture
def offers(db):
    handler = OfferCommands(db, ADMIN_ID, "test", "token")
    handler.sync_offer_messages = lambda *a, **k: None

    def announce(offer):
        FakeTelegram.events.append(("announce", offer.offer_id, len(db.get_orders_by_offer(offer.offer_id))))

    handler._announce_offer = announce
    return handler


def add_customer(db, telegram_id, first_name, status="approved", is_guest=False) -> Customer:
    customer = Customer(
        telegram_user_id=telegram_id, first_name=first_name, authorization_status=status, is_guest=is_guest
    )
    db.create_customer(customer)
    return customer


def add_rule(db, customer, text="folkingebrew", age=0, quantity=1, note=None) -> BinRule:
    rule = BinRule(
        customer_id=customer.customer_id,
        words=text.split(),
        text=text,
        quantity=quantity,
        note=note,
        created_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(days=age),
    )
    db.create_bin_rule(rule)
    return rule


def add_draft(db, box_size=6, name="Folkingebrew Hop & Co (IPA) 33cl", **fields) -> Offer:
    offer = Offer(
        supplier_name="Wholesaler",
        name=name,
        price_per_unit=Decimal("4.00"),
        wholesale_box_size=box_size,
        status=OfferStatus.DRAFT.value,
        **fields,
    )
    db.create_offer(offer)
    return offer


def publish(offers, offer):
    return offers.handle_publish_offer(ADMIN_ID, [str(offer.offer_id)])


def messages_to(chat_id) -> list[str]:
    """The texts sent to a chat, without the "TEST - " the test environment puts in front"""
    return [
        event[2].removeprefix("TEST - ")
        for event in FakeTelegram.events
        if event[0] == "message" and event[1] == chat_id
    ]


def units(db, offer, customer) -> int:
    return sum(o.quantity for o in db.get_orders_by_offer(offer.offer_id) if o.customer_id == customer.customer_id)


class TestBuying:
    def test_bought_before_the_offer_announcement_and_announced_in_the_group_after_it(self, db, offers):
        anna = add_customer(db, 101, "Anna")
        rule = add_rule(db, anna, quantity=2)
        offer = add_draft(db)

        assert publish(offers, offer) == {"status": "success"}

        [order] = db.get_orders_by_offer(offer.offer_id)
        assert (order.customer_id, order.quantity, order.bin_rule_id) == (anna.customer_id, 2, rule.rule_id)
        assert order.placed_by_admin is True
        announced = [i for i, e in enumerate(FakeTelegram.events) if e[0] == "announce"]
        to_group = [i for i, e in enumerate(FakeTelegram.events) if e[0] == "message" and e[1] == GROUP_ID]
        assert FakeTelegram.events[announced[0]] == ("announce", offer.offer_id, 1)  # the order exists already
        assert len(to_group) == 1
        assert to_group[0] > announced[0]
        assert "Anna" in FakeTelegram.events[to_group[0]][2]

    def test_the_customer_is_told_with_the_rule_and_that_it_is_final(self, db, offers):
        anna = add_customer(db, 101, "Anna")
        rule = BinRule(customer_id=anna.customer_id, words=["folkingebrew"], text="folkingebrew <hop>", quantity=2)
        db.create_bin_rule(rule)
        offer = add_draft(db)
        offer_name = offer.name

        publish(offers, offer)

        [message] = messages_to(101)
        assert message == offers._t(
            "bin_bought",
            101,
            rule="folkingebrew &lt;hop&gt;",
            quantity=2,
            offer_id=offer.offer_id,
            name=offer_name.replace("&", "&amp;"),
            total=8.0,
        )

    def test_the_admin_gets_one_summary(self, db, offers):
        add_rule(db, add_customer(db, 101, "Anna"), quantity=2)
        add_rule(db, add_customer(db, 102, "Bert"), age=1)
        offer = add_draft(db)

        publish(offers, offer)

        summaries = [m for m in messages_to(ADMIN_ID) if m.startswith("🛒")]
        assert len(summaries) == 1
        assert "• Anna — 2×" in summaries[0]
        assert "• Bert — 1×" in summaries[0]
        assert offers._t("bin_summary_short", ADMIN_ID) not in summaries[0]

    def test_a_paused_customer_buys_nothing_and_is_not_named(self, db, offers):
        anna = add_customer(db, 101, "Anna")
        db.update_customer(anna.customer_id, {"paused_until": int(time.time()) + 3600})
        add_rule(db, anna, quantity=2)
        add_rule(db, add_customer(db, 102, "Bert"), age=1)
        offer = add_draft(db)

        publish(offers, offer)

        assert units(db, offer, anna) == 0
        assert messages_to(101) == []
        [summary] = [m for m in messages_to(ADMIN_ID) if m.startswith("🛒")]
        assert "Anna" not in summary
        assert "• Bert — 1×" in summary

    def test_a_subscription_rule_buys_an_abo_offer_also_while_paused(self, db, offers):
        anna = add_customer(db, 101, "Anna")
        db.update_customer(anna.customer_id, {"paused_until": int(time.time()) + 3600})
        add_rule(db, anna, "hop", quantity=3)  # not a subscription: left out while paused
        rule = add_rule(db, anna, age=1, quantity=2, note="ABO")
        offer = add_draft(db, name="Folkingebrew Hop & Co (ABO) 33cl")

        publish(offers, offer)

        [order] = db.get_orders_by_offer(offer.offer_id)
        assert (order.quantity, order.bin_rule_id) == (2, rule.rule_id)

    def test_a_style_abo_rule_buys_an_abo_offer_while_paused(self, db, offers):
        anna = add_customer(db, 101, "Anna")
        db.update_customer(anna.customer_id, {"paused_until": int(time.time()) + 3600})
        rule = BinRule(customer_id=anna.customer_id, words=["folkingebrew"], styles=["abo"], text="x style:abo")
        db.create_bin_rule(rule)
        offer = add_draft(db, name="Folkingebrew Hop & Co (ABO) 33cl")

        publish(offers, offer)

        assert units(db, offer, anna) == 1

    def test_a_subscription_rule_buys_nothing_without_abo_in_the_offer_name_while_paused(self, db, offers):
        anna = add_customer(db, 101, "Anna")
        db.update_customer(anna.customer_id, {"paused_until": int(time.time()) + 3600})
        add_rule(db, anna, note="ABO")
        offer = add_draft(db)

        publish(offers, offer)

        assert units(db, offer, anna) == 0
        assert messages_to(101) == []

    def test_a_paused_subscriber_left_out_gets_no_order_button(self, db, offers):
        anna = add_customer(db, 101, "Anna")
        db.update_customer(anna.customer_id, {"paused_until": int(time.time()) + 3600})
        add_rule(db, anna, note="ABO")
        offer = add_draft(db, name="Folkingebrew Hop & Co (ABO) 33cl", bin_skip=[anna.customer_id])

        publish(offers, offer)

        assert units(db, offer, anna) == 0
        assert messages_to(101) == []

    def test_a_pause_that_ended_does_not_stop_a_buy(self, db, offers):
        anna = add_customer(db, 101, "Anna")
        db.update_customer(anna.customer_id, {"paused_until": int(time.time()) - 1})
        add_rule(db, anna)
        offer = add_draft(db)

        publish(offers, offer)

        assert units(db, offer, anna) == 1

    def test_one_buy_per_customer_with_the_highest_quantity(self, db, offers):
        anna = add_customer(db, 101, "Anna")
        add_rule(db, anna, "folkingebrew", age=0, quantity=1)
        high = add_rule(db, anna, "hop", age=1, quantity=3)
        add_rule(db, anna, "ipa", age=2, quantity=2)  # a word, not the style: no match
        offer = add_draft(db)

        publish(offers, offer)

        orders = db.get_orders_by_offer(offer.offer_id)
        assert sum(o.quantity for o in orders) == 3
        assert {o.bin_rule_id for o in orders} == {high.rule_id}

    def test_no_cap_on_the_total_across_customers(self, db, offers):
        people = [add_customer(db, 101 + i, f"Klant{i}") for i in range(5)]
        for i, person in enumerate(people):
            add_rule(db, person, age=i, quantity=3)
        offer = add_draft(db, box_size=6)

        publish(offers, offer)

        assert [units(db, offer, person) for person in people] == [3, 3, 3, 3, 3]
        assert sum(box.current_quantity for box in db.get_boxes_by_offer(offer.offer_id)) == 15
        assert len(db.get_boxes_by_offer(offer.offer_id)) == 3

    def test_older_rules_first_when_the_room_runs_out(self, db, offers):
        """No box can be opened (as for an offer whose box is ordered): the first box of 4 is shared by age"""
        late = add_customer(db, 101, "Late")
        early = add_customer(db, 102, "Early")
        middle = add_customer(db, 103, "Middle")
        add_rule(db, late, age=9, quantity=3)
        add_rule(db, early, age=1, quantity=3)
        add_rule(db, middle, age=5, quantity=3)
        offer = add_draft(db, box_size=4)

        with patch("handlers.customer.order_commands.may_create_boxes", return_value=False):
            publish(offers, offer)

        assert (units(db, offer, early), units(db, offer, middle), units(db, offer, late)) == (3, 1, 0)
        summary = next(m for m in messages_to(ADMIN_ID) if m.startswith("🛒"))
        assert offers._t("bin_summary_short_line", ADMIN_ID, name="Middle", requested=3, placed=1) in summary
        assert offers._t("bin_summary_short_line", ADMIN_ID, name="Late", requested=3, placed=0) in summary
        [to_middle] = messages_to(103)
        assert (
            offers._t(
                "bin_bought_partly",
                103,
                rule="folkingebrew",
                quantity=1,
                offer_id=offer.offer_id,
                name="Folkingebrew Hop &amp; Co (IPA) 33cl",
                total=4.0,
                requested=3,
            )
            == to_middle
        )
        assert messages_to(101) == []  # nothing bought, nothing to tell


class TestWhoBuysNothing:
    def test_a_customer_left_out_for_the_offer(self, db, offers):
        anna = add_customer(db, 101, "Anna")
        bert = add_customer(db, 102, "Bert")
        add_rule(db, anna)
        add_rule(db, bert)
        offer = add_draft(db, bin_skip=[anna.customer_id])

        publish(offers, offer)

        assert (units(db, offer, anna), units(db, offer, bert)) == (0, 1)

    def test_no_bin_for_the_offer(self, db, offers):
        add_rule(db, add_customer(db, 101, "Anna"))
        offer = add_draft(db, bin_skip=["*"])

        assert publish(offers, offer) == {"status": "success"}

        assert db.get_orders_by_offer(offer.offer_id) == []
        assert messages_to(GROUP_ID) == []  # no order announced


class TestLeftOut:
    """Customers left out for an offer are told, so they can still order it; the admin's summary says so"""

    def events_to(self, chat_id) -> list:
        return [e for e in FakeTelegram.events if e[0] == "message" and e[1] == chat_id]

    def test_a_customer_left_out_is_told_after_the_announcement_with_an_order_button(self, db, offers):
        anna = add_customer(db, 101, "Anna")
        add_rule(db, anna, "folkingebrew", quantity=2)
        offer = add_draft(db, bin_skip=[anna.customer_id])

        publish(offers, offer)

        [(_, _, text, markup)] = self.events_to(101)
        assert text.removeprefix("TEST - ") == offers._t(
            "bin_skipped",
            101,
            rule="folkingebrew",
            offer_id=offer.offer_id,
            name="Folkingebrew Hop &amp; Co (IPA) 33cl",
        )
        label = offers._t("bin_skipped_order_btn", 101, quantity=2)
        button = {"text": label, "callback_data": f"order_{offer.offer_id}_2"}
        assert markup == {"inline_keyboard": [[button]]}
        announced = next(i for i, e in enumerate(FakeTelegram.events) if e[0] == "announce")
        told = next(i for i, e in enumerate(FakeTelegram.events) if e[0] == "message" and e[1] == 101)
        assert told > announced

    def test_the_summary_names_who_was_left_out(self, db, offers):
        anna = add_customer(db, 101, "Anna")
        add_rule(db, anna, quantity=2)
        add_rule(db, add_customer(db, 102, "Bert"))
        offer = add_draft(db, bin_skip=[anna.customer_id])

        publish(offers, offer)

        summary = next(m for m in messages_to(ADMIN_ID) if m.startswith("🛒"))
        assert offers._t("bin_summary_left_out", ADMIN_ID) + "\n• Anna — 2×" in summary
        assert "• Bert — 1×" in summary  # Bert bought

    def test_all_left_out_tells_everyone_and_says_so(self, db, offers):
        for age, (telegram_id, name) in enumerate(((101, "Anna"), (102, "Bert"))):
            add_rule(db, add_customer(db, telegram_id, name), age=age)  # oldest rule first: Anna before Bert
        offer = add_draft(db, bin_skip=["*"])

        publish(offers, offer)

        assert db.get_orders_by_offer(offer.offer_id) == []
        assert len(messages_to(101)) == len(messages_to(102)) == 1
        summary = next(m for m in messages_to(ADMIN_ID) if m.startswith("🛒"))
        assert offers._t("bin_summary_all_left_out", ADMIN_ID) + "\n• Anna — 1×\n• Bert — 1×" in summary
        assert offers._t("bin_summary_left_out", ADMIN_ID) not in summary

    def test_no_message_to_a_guest_the_admin_or_a_customer_who_is_not_approved(self, db, offers):
        add_rule(db, add_customer(db, -1, "Gast", is_guest=True))
        add_rule(db, add_customer(db, ADMIN_ID, "Admin"))
        add_rule(db, add_customer(db, 104, "Kees", status="unauthorized"))
        offer = add_draft(db, bin_skip=["*"])

        publish(offers, offer)

        assert messages_to(-1) == []
        assert messages_to(104) == []
        summary = next(m for m in messages_to(ADMIN_ID) if m.startswith("🛒"))
        assert "Gast" in summary
        assert "Admin" in summary
        assert "Kees" not in summary  # not approved: would not have bought anyway
        assert all(markup is None for *_, markup in self.events_to(ADMIN_ID))  # no order button for the admin

    def test_nothing_left_out_without_matches(self, db, offers):
        add_rule(db, add_customer(db, 101, "Anna"), "alvinne")
        offer = add_draft(db, bin_skip=["*"])

        publish(offers, offer)

        assert messages_to(101) == []
        assert not any(m.startswith("🛒") for m in messages_to(ADMIN_ID))

    @pytest.mark.parametrize("status", ["unauthorized", "rejected"])
    def test_a_customer_who_is_not_approved_is_named_in_a_warning(self, db, offers, status):
        kees = add_customer(db, 104, "Kees", status=status)
        rule = add_rule(db, kees)
        offer = add_draft(db)

        publish(offers, offer)

        assert db.get_orders_by_offer(offer.offer_id) == []
        summary = next(m for m in messages_to(ADMIN_ID) if m.startswith("🛒"))
        assert offers._t("bin_summary_not_approved", ADMIN_ID) + "\n• Kees" in summary
        assert messages_to(104) == []
        assert db.get_bin_rule(rule.rule_id) is not None  # the rule stays

    def test_a_deleted_customer(self, db, offers):
        db.create_bin_rule(BinRule(customer_id="deadbeef-0000-0000-0000-000000000000", words=["hop"], text="hop"))
        offer = add_draft(db)

        publish(offers, offer)

        assert db.get_orders_by_offer(offer.offer_id) == []
        assert not any(m.startswith("🛒") for m in messages_to(ADMIN_ID))

    def test_no_match_no_summary(self, db, offers):
        add_rule(db, add_customer(db, 101, "Anna"), "alvinne")
        offer = add_draft(db)

        publish(offers, offer)

        assert db.get_orders_by_offer(offer.offer_id) == []
        assert not any(m.startswith("🛒") for m in messages_to(ADMIN_ID))


class TestWhoIsNotTold:
    def test_a_guest_buys_without_a_message_or_an_announcement(self, db, offers):
        guest = add_customer(db, -1, "Gast", is_guest=True)
        add_rule(db, guest, quantity=2)
        offer = add_draft(db)

        publish(offers, offer)

        assert units(db, offer, guest) == 2
        assert messages_to(GROUP_ID) == []
        assert messages_to(-1) == []

    def test_the_admins_own_rule_buys_without_an_announcement(self, db, offers):
        admin = add_customer(db, ADMIN_ID, "Admin")
        add_rule(db, admin, quantity=3)
        offer = add_draft(db)

        publish(offers, offer)

        assert units(db, offer, admin) == 3
        assert messages_to(GROUP_ID) == []
        to_admin = messages_to(ADMIN_ID)
        assert not any(
            m.startswith(offers._t("bin_bought", ADMIN_ID, rule="x", quantity=1, offer_id=1, name="x", total=1.0)[:20])
            for m in to_admin
        )
        assert any("• Admin — 3×" in m for m in to_admin)  # in the summary


class TestFailures:
    def test_rules_that_cannot_be_read_buy_nothing_and_the_offer_is_still_published(self, db, offers):
        offer = add_draft(db)

        with patch.object(db, "list_bin_rules", return_value=None):
            assert publish(offers, offer) == {"status": "success"}

        assert db.get_offer(offer.offer_id).status == OfferStatus.ACTIVE.value
        assert offers._t("bin_publish_read_failed", ADMIN_ID, offer_id=offer.offer_id) in messages_to(ADMIN_ID)
        assert [e[0] for e in FakeTelegram.events].count("announce") == 1

    def test_a_failed_order_is_in_the_summary(self, db, offers):
        add_rule(db, add_customer(db, 101, "Anna"))
        offer = add_draft(db)

        with patch.object(CustomerOrderCommands, "_place_request", return_value=None):
            publish(offers, offer)

        summary = next(m for m in messages_to(ADMIN_ID) if m.startswith("🛒"))
        assert offers._t("bin_summary_failed", ADMIN_ID) + "\n• Anna" in summary
        assert messages_to(GROUP_ID) == []

    def test_a_second_publish_buys_nothing_again(self, db, offers):
        add_rule(db, add_customer(db, 101, "Anna"))
        offer = add_draft(db)

        publish(offers, offer)
        publish(offers, offer)

        assert len(db.get_orders_by_offer(offer.offer_id)) == 1


class TestOnlyPublishTriggersBin:
    def test_not_the_order_paths_that_publish_does_not_use(self, db):
        """BIN is read on /publish_offer only: /finalize_import, /instant_order and reactivation never read rules"""
        from pathlib import Path

        src = Path(__file__).resolve().parent.parent / "src"
        readers = sorted(
            str(path.relative_to(src))
            for path in src.rglob("*.py")
            if "list_bin_rules()" in path.read_text() and "repositories" not in path.parts
        )

        assert readers == [
            "handlers/admin/bin_commands.py",  # /bins and /bin_test: nothing is ordered
            "handlers/admin/offer/creation.py",  # /publish_offer
            "handlers/bin_messages.py",  # the draft view: nothing is ordered
            "handlers/customer/pause_commands.py",  # /list_pause counts the rules: nothing is ordered
        ]
