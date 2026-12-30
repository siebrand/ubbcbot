"""Finishing or cancelling a split from the split screen and telling the customers (offer-split-design.md, OS-11;
D10, D12, N1-N7), against the (moto) database"""

from decimal import Decimal
from unittest.mock import Mock

import pytest

from handlers.admin.offer_split_commands import OfferSplitCommands
from models.entities import AuthorizationStatus, Box, Customer, Offer, Order
from services.database import DynamoDBService
from services.offer_cache import OfferCache
from services.user_cache import UserCache
from tests.constants import ADMIN_ID


@pytest.fixture
def db(dynamodb):
    UserCache.invalidate_cache()
    OfferCache.invalidate_cache()
    service = DynamoDBService()
    service.create_offer(
        Offer(offer_id=12, name="Duo A+B", price_per_unit=Decimal("10"), wholesale_box_size=6, status="sold_out")
    )
    service.system_repo.table.put_item(Item={"counter_name": "offer_id", "value": 56})
    service.copy_split_images = Mock(return_value=True)
    yield service
    UserCache.invalidate_cache()
    OfferCache.invalidate_cache()


@pytest.fixture
def handler(db):
    """The admin's messages are recorded; a message to a customer goes through the real _notify_customer and is
    recorded by chat"""
    handler = OfferSplitCommands(db, ADMIN_ID, "prod", "token")
    handler.sent = []
    handler._send_message = Mock(
        side_effect=lambda chat, text, parse_mode=None, reply_markup=None, **kw: (
            handler.sent.append((chat, text, reply_markup)) or {"success": True}
        )
    )
    handler.sync_offer_messages = Mock()
    return handler


def customer(db, telegram_id, first_name, language="nl", guest=False):
    return db.create_customer(
        Customer(
            telegram_user_id=telegram_id,
            first_name=first_name,
            language=language,
            is_guest=guest,
            authorization_status=AuthorizationStatus.APPROVED.value,
        )
    )


def order(db, who, box_id, quantity, status="ordered"):
    assert db.order_repo.create_order(
        Order(
            customer_id=who.customer_id,
            box_id=box_id,
            offer_id=12,
            quantity=quantity,
            unit_price=Decimal("10"),
            total_price=Decimal("10") * quantity,
            status=status,
        )
    )


def box(db, box_id, quantity, created_at):
    assert db.create_box(
        Box(
            box_id=box_id,
            offer_id=12,
            max_capacity=6,
            current_quantity=quantity,
            status="ordered",
            created_at=created_at,
        )
    )


@pytest.fixture
def people(db):
    return {
        "jan": customer(db, 101, "Jan"),
        "kate": customer(db, 102, "Kate", language="en"),
        "gast": customer(db, -1, "Gast", guest=True),
    }


@pytest.fixture
def copied(db, handler, people):
    """/split_offer 12 with Jan (2), Kate (1) and a guest (1); then [12] Duo A €6 and [57] Duo B €4"""
    box(db, "b1", 4, "2026-11-01T10:00:00+00:00")
    order(db, people["jan"], "b1", 2)
    order(db, people["kate"], "b1", 1)
    order(db, people["gast"], "b1", 1)
    assert handler.handle_confirm_split_offer(ADMIN_ID, 12)["status"] == "split"
    db.update_offer(12, {"name": "Duo A", "price_per_unit": Decimal("6")})
    db.update_offer(57, {"name": "Duo B", "price_per_unit": Decimal("4")})
    handler.sent.clear()
    return people


def to(handler, telegram_id) -> list[str]:
    return [text for chat, text, _ in handler.sent if chat == telegram_id]


def screen_buttons(handler) -> list[str]:
    for _, _, markup in reversed(handler.sent):
        if markup and "inline_keyboard" in markup:
            return [b["callback_data"] for row in markup["inline_keyboard"] for b in row]
    return []


class TestTheButtons:
    def test_the_screen_has_finish_and_cancel(self, handler, copied):
        handler.show_split_screen(ADMIN_ID, 57)

        assert screen_buttons(handler)[6:] == ["split_fin_tell_12", "split_fin_quiet_12", "split_undo_12"]


class TestFinishingAndTelling:
    def test_one_message_per_customer_in_their_language(self, db, handler, copied):
        assert handler.handle_finish_split(ADMIN_ID, 12, tell=True)["status"] == "finished"

        [jan] = to(handler, 101)
        assert "Duo A+B" in jan
        assert "Duo A" in jan
        assert "Duo B" in jan
        assert "€20.00" in jan  # was: 2 × €10
        assert handler._t("split_reason_copy", 101) in jan
        [kate] = to(handler, 102)
        assert handler._t("split_reason_copy", 102) in kate
        assert handler._t("split_reason_copy", 102) != handler._t("split_reason_copy", 101)

    def test_the_orders_have_their_new_price(self, db, handler, copied):
        handler.handle_finish_split(ADMIN_ID, 12, tell=True)

        assert {o.total_price for o in db.get_orders_by_offer(12) if o.quantity == 2} == {Decimal("12")}
        assert {o.total_price for o in db.get_orders_by_offer(57) if o.quantity == 2} == {Decimal("8")}
        assert db.get_offer(12).split_pending is False

    def test_a_guest_gets_nothing_and_the_admin_hears_it(self, handler, copied):
        handler.handle_finish_split(ADMIN_ID, 12, tell=True)

        assert to(handler, -1) == []
        summary = to(handler, ADMIN_ID)[-1]
        assert handler._t("split_summary_guests", ADMIN_ID) in summary
        assert handler._t("split_summary_sent", ADMIN_ID, count=2) in summary

    def test_no_message_without_a_change(self, db, handler, copied):
        db.update_offer(12, {"name": "Duo A+B", "price_per_unit": Decimal("10")})
        db.update_offer(57, {"name": "Duo A+B", "price_per_unit": Decimal("0")})

        handler.handle_finish_split(ADMIN_ID, 12, tell=True)

        assert to(handler, 101) == []
        assert to(handler, 102) == []
        assert handler._t("split_summary_unchanged", ADMIN_ID) in to(handler, ADMIN_ID)[-1]

    def test_a_failed_message_does_not_stop_the_finish(self, db, handler, copied):
        real = handler._send_message.side_effect

        def failing(chat, text, parse_mode=None, reply_markup=None, **kw):
            if chat == 101:
                raise ConnectionError("down")
            return real(chat, text, parse_mode=parse_mode, reply_markup=reply_markup)

        handler._send_message.side_effect = failing

        assert handler.handle_finish_split(ADMIN_ID, 12, tell=True)["status"] == "finished"

        assert len(to(handler, 102)) == 1
        assert handler._t("split_summary_failed", ADMIN_ID) in to(handler, ADMIN_ID)[-1]
        assert db.get_offer(12).split_pending is False

    def test_a_message_telegram_refuses_counts_as_failed(self, handler, copied):
        real = handler._send_message.side_effect
        handler._send_message.side_effect = lambda chat, text, **kw: (
            {"success": False} if chat == 102 else real(chat, text, **kw)
        )

        handler.handle_finish_split(ADMIN_ID, 12, tell=True)

        assert handler._t("split_summary_failed", ADMIN_ID) in to(handler, ADMIN_ID)[-1]

    def test_tapping_finish_twice_sends_no_second_message(self, handler, copied):
        handler.handle_finish_split(ADMIN_ID, 12, tell=True)

        assert handler.handle_finish_split(ADMIN_ID, 12, tell=True) == {"status": "not_pending"}

        assert len(to(handler, 101)) == 1

    def test_finishing_again_after_a_half_finish_tells_nobody(self, db, handler, copied):
        state = db.read_split(12)
        db.offer_repo.claim_split_finish(state.original, 57)

        assert handler.handle_finish_split(ADMIN_ID, 57, tell=True)["status"] == "finished"

        assert to(handler, 101) == []
        assert to(handler, 102) == []
        assert to(handler, ADMIN_ID)[-1].startswith(
            handler._t("split_finished_again", ADMIN_ID, original_id=12, copy_id=57)[:20]
        )

    def test_names_are_escaped(self, db, handler, copied):
        db.update_offer(57, {"name": "B <extra>"})

        handler.handle_finish_split(ADMIN_ID, 12, tell=True)

        [jan] = to(handler, 101)
        assert "B &lt;extra&gt;" in jan
        assert "<extra>" not in jan


class TestFinishingQuietly:
    def test_no_customer_is_told(self, db, handler, copied):
        assert handler.handle_finish_split(ADMIN_ID, 12, tell=False)["status"] == "finished"

        assert to(handler, 101) == []
        assert to(handler, 102) == []
        assert db.get_offer(12).split_pending is False
        assert handler._t("split_summary_quiet", ADMIN_ID) in to(handler, ADMIN_ID)[-1]


class TestRefused:
    def test_once_a_payment_was_asked(self, db, handler, copied):
        asked = next(o for o in db.get_orders_by_offer(57) if o.quantity == 2)
        db.order_repo.update_order(asked.order_id, {"status": "awaiting_payment"})

        assert handler.handle_finish_split(ADMIN_ID, 12, tell=True) == {"status": "payment_requested"}

        assert asked.order_id[:8] in to(handler, ADMIN_ID)[-1]
        assert to(handler, 101) == []
        assert db.get_offer(12).split_pending is True

    def test_when_an_order_changed_while_finishing(self, db, handler, copied):
        from services.offer_split import FinishResult, SplitWrite

        db.finish_split = Mock(return_value=FinishResult(SplitWrite.CHANGED, first=True))

        assert handler.handle_finish_split(ADMIN_ID, 12, tell=True) == {"status": "changed"}
        assert to(handler, 101) == []

    def test_without_a_split(self, handler, db):
        assert handler.handle_finish_split(ADMIN_ID, 12, tell=True) == {"status": "not_pending"}


class TestCancelling:
    def test_the_copy_is_gone_and_nobody_is_told(self, db, handler, copied):
        assert handler.handle_cancel_split(ADMIN_ID, 57) == {"status": "cancelled"}

        assert db.get_offer(57) is None
        assert db.get_offer(12).split_pending is False
        assert to(handler, 101) == []
        assert to(handler, 102) == []
        assert to(handler, ADMIN_ID)[-1] == handler._t("split_cancelled_copy", ADMIN_ID, original_id=12, copy_id=57)

    def test_moved_boxes_go_back(self, db, handler, people):
        box(db, "b1", 2, "2026-11-01T10:00:00+00:00")
        box(db, "b2", 1, "2026-11-01T11:00:00+00:00")
        order(db, people["jan"], "b1", 2)
        order(db, people["kate"], "b2", 1)
        handler.handle_confirm_move_boxes(ADMIN_ID, 12, 1)

        assert handler.handle_cancel_split(ADMIN_ID, 12) == {"status": "cancelled"}

        assert sorted(b.box_id for b in db.get_boxes_by_offer(12)) == ["b1", "b2"]
        assert to(handler, ADMIN_ID)[-1] == handler._t("split_cancelled_move", ADMIN_ID, original_id=12, copy_id=57)

    def test_refused_once_something_was_delivered(self, db, handler, copied):
        delivered = next(o for o in db.get_orders_by_offer(57) if o.quantity == 2)
        db.order_repo.update_order(delivered.order_id, {"status": "ready_for_labeling"})

        assert handler.handle_cancel_split(ADMIN_ID, 12) == {"status": "not_ordered"}
        assert db.get_offer(57) is not None

    def test_refused_while_finishing(self, db, handler, copied):
        state = db.read_split(12)
        db.offer_repo.claim_split_finish(state.original, 57)

        assert handler.handle_cancel_split(ADMIN_ID, 12) == {"status": "finishing"}

    def test_without_a_split(self, handler, db):
        assert handler.handle_cancel_split(ADMIN_ID, 12) == {"status": "not_pending"}

    def test_a_write_that_fails(self, db, handler, copied):
        from services.offer_split import SplitWrite

        db.cancel_split_as_read = Mock(return_value=SplitWrite.CHANGED)

        assert handler.handle_cancel_split(ADMIN_ID, 12) == {"status": "changed"}
