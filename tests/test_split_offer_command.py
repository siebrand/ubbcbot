"""/split_offer (offer-split-design.md, OS-8; D5, D6, D9): the preview, the conditions, confirming and cancelling the
preview, against the (moto) database"""

from decimal import Decimal
from unittest.mock import Mock

import pytest

from handlers.admin.offer_split_commands import OfferSplitCommands
from handlers.customer.order_commands import CustomerOrderCommands
from models.entities import AuthorizationStatus, Box, Customer, Offer, Order
from services.database import DynamoDBService
from services.offer_cache import OfferCache
from services.offer_split import SplitWrite
from services.user_cache import UserCache
from tests.constants import ADMIN_ID


@pytest.fixture
def db(dynamodb):
    UserCache.invalidate_cache()
    OfferCache.invalidate_cache()
    service = DynamoDBService()
    service.create_offer(
        Offer(offer_id=12, name="Duo <A+B>", price_per_unit=Decimal("10"), wholesale_box_size=6, status="sold_out")
    )
    service.system_repo.table.put_item(Item={"counter_name": "offer_id", "value": 56})
    service.copy_split_images = Mock(return_value=True)
    yield service
    UserCache.invalidate_cache()
    OfferCache.invalidate_cache()


@pytest.fixture
def handler(db):
    handler = OfferSplitCommands(db, ADMIN_ID, "prod", "token")
    handler.sent = []
    handler._send_message = Mock(
        side_effect=lambda chat, text, parse_mode=None, reply_markup=None, **kw: (
            handler.sent.append((chat, text, reply_markup)) or {"success": True}
        )
    )
    handler._notify_customer = Mock()
    handler.sync_offer_messages = Mock()
    return handler


def customer(db, telegram_id, first_name):
    return db.create_customer(
        Customer(
            telegram_user_id=telegram_id,
            first_name=first_name,
            authorization_status=AuthorizationStatus.APPROVED.value,
        )
    )


def box(db, box_id, quantity, status="ordered", created_at="2026-11-01T10:00:00+00:00", capacity=6):
    assert db.create_box(
        Box(
            box_id=box_id,
            offer_id=12,
            max_capacity=capacity,
            current_quantity=quantity,
            status=status,
            created_at=created_at,
        )
    )


def order(db, who, box_id, quantity, status="ordered"):
    created = Order(
        customer_id=who.customer_id,
        box_id=box_id,
        offer_id=12,
        quantity=quantity,
        unit_price=Decimal("10"),
        total_price=Decimal("10") * quantity,
        status=status,
    )
    assert db.order_repo.create_order(created)
    return created


@pytest.fixture
def ordered(db):
    jan, piet = customer(db, 101, "Jan"), customer(db, 102, "<Piet>")
    box(db, "b1", 6)
    box(db, "b2", 2, created_at="2026-11-01T11:00:00+00:00")
    order(db, jan, "b1", 4)
    order(db, piet, "b1", 2)
    order(db, jan, "b2", 2)
    return jan, piet


def buttons(handler) -> list[str]:
    markup = handler.sent[-1][2]
    return [b["callback_data"] for row in markup["inline_keyboard"] for b in row]


def last_text(handler) -> str:
    return handler.sent[-1][1]


class TestThePreview:
    def test_it_says_what_is_copied_and_changes_nothing(self, db, handler, ordered):
        assert handler.handle_split_offer(ADMIN_ID, ["12"]) == {"status": "confirmation_required"}

        text = last_text(handler)
        assert "Duo &lt;A+B&gt;" in text
        assert "&lt;Piet&gt;" in text
        assert "<Piet>" not in text
        assert handler._t("split_preview_line", ADMIN_ID, name="Jan", units=6) in text
        assert buttons(handler) == ["split_go_12", "split_no_12"]
        assert db.get_offer(57) is None
        assert db.get_offer(12).split_pending is False

    def test_a_long_list_of_customers_is_cut_short(self, db, handler):
        box(db, "b1", 6)
        for n in range(30):
            order(db, customer(db, 200 + n, f"Klant{n:02}"), "b1", 1)

        handler.handle_split_offer(ADMIN_ID, ["12"])

        assert handler._t("split_preview_more", ADMIN_ID, count=10) in last_text(handler)

    @pytest.mark.parametrize("args", [[], ["twelve"]])
    def test_without_an_offer_number(self, handler, args):
        assert handler.handle_split_offer(ADMIN_ID, args)["status"] in ("invalid_args", "invalid_format")
        assert handler._t("usage_split_offer", ADMIN_ID) == last_text(handler)

    def test_an_unknown_offer(self, handler):
        assert handler.handle_split_offer(ADMIN_ID, ["99"]) == {"status": "offer_not_found"}


class TestTheConditions:
    """D5: refused with a message of its own, and nothing written"""

    @pytest.mark.parametrize("status", ["draft", "import", "inactive"])
    def test_only_an_active_or_sold_out_offer(self, db, handler, ordered, status):
        db.update_offer(12, {"status": status})

        assert handler.handle_split_offer(ADMIN_ID, ["12"]) == {"status": "refused_status"}

    @pytest.mark.parametrize("status", ["open", "full"])
    def test_no_box_that_is_still_being_filled(self, db, handler, ordered, status):
        box(db, "b3", 1, status=status)

        assert handler.handle_split_offer(ADMIN_ID, ["12"]) == {"status": "refused_open_boxes"}

    def test_at_least_one_ordered_box(self, db, handler):
        box(db, "b1", 6, status="delivered")

        assert handler.handle_split_offer(ADMIN_ID, ["12"]) == {"status": "nothing_ordered"}

    def test_every_order_in_the_ordered_boxes_is_ordered(self, db, handler, ordered):
        jan, _ = ordered
        late = order(db, jan, "b2", 1, status="ready_for_labeling")

        assert handler.handle_split_offer(ADMIN_ID, ["12"]) == {"status": "not_ordered"}
        assert late.order_id[:8] in last_text(handler)

    def test_a_cancelled_order_does_not_stand_in_the_way(self, db, handler, ordered):
        jan, _ = ordered
        order(db, jan, "b2", 1, status="cancelled")

        assert handler.handle_split_offer(ADMIN_ID, ["12"]) == {"status": "confirmation_required"}

    def test_more_than_one_transaction_holds(self, db, handler):
        box(db, "b1", 6)
        for n in range(49):
            order(db, customer(db, 300 + n, f"K{n}"), "b1", 1)

        assert handler.handle_split_offer(ADMIN_ID, ["12"]) == {"status": "too_large"}


class TestConfirming:
    def test_the_copy_is_made_with_its_images(self, db, handler, ordered):
        assert handler.handle_confirm_split_offer(ADMIN_ID, 12)["status"] == "split"

        copy = db.get_offer(57)
        assert (copy.split_partner, copy.split_pending) == (12, True)
        assert len(db.get_orders_by_offer(57)) == 3
        db.copy_split_images.assert_called_once()
        assert db.copy_split_images.call_args.args[1] == 57
        handler.sync_offer_messages.assert_not_called()
        handler._notify_customer.assert_not_called()

    def test_failing_images_are_reported_and_the_split_goes_on(self, db, handler, ordered):
        db.copy_split_images.return_value = False

        assert handler.handle_confirm_split_offer(ADMIN_ID, 12)["status"] == "split"

        assert any(
            text == handler._t("split_images_failed", ADMIN_ID, offer_id=12, copy_id=57) for _, text, _ in handler.sent
        )
        assert db.get_offer(57).split_pending is True

    def test_the_conditions_are_checked_again(self, db, handler, ordered):
        handler.handle_split_offer(ADMIN_ID, ["12"])
        box(db, "b3", 1, status="open")

        assert handler.handle_confirm_split_offer(ADMIN_ID, 12) == {"status": "refused_open_boxes"}
        assert db.get_offer(57) is None

    def test_a_second_tap_does_not_split_again(self, db, handler, ordered):
        handler.handle_confirm_split_offer(ADMIN_ID, 12)

        assert handler.handle_confirm_split_offer(ADMIN_ID, 12)["status"] == "split_pending"
        assert db.get_offer(58) is None

    def test_a_write_that_is_refused(self, db, handler, ordered):
        db.create_split_copy = Mock(return_value=(SplitWrite.CHANGED, None))

        assert handler.handle_confirm_split_offer(ADMIN_ID, 12) == {"status": "changed"}
        assert last_text(handler) == handler._t("split_write_changed", ADMIN_ID)

    def test_cancelling_the_preview_changes_nothing(self, db, handler, ordered):
        assert handler.handle_cancel_split_preview(ADMIN_ID, 12) == {"status": "cancelled"}

        assert last_text(handler) == handler._t("split_preview_cancelled", ADMIN_ID)
        assert db.get_offer(57) is None


class TestNoOrdersDuringASplit:
    """B8: an offer with a pending split takes no new orders, also not in an ordered box with room"""

    def test_an_order_is_refused_as_sold_out(self, db):
        jan = customer(db, 101, "Jan")
        db.update_offer(12, {"status": "active", "split_pending": True})
        box(db, "b1", 2, capacity=6)
        orders = CustomerOrderCommands(db, ADMIN_ID, "prod", "token")
        orders._send_message = Mock(return_value={"success": True})

        result = orders.execute_order(101, 101, 1, db.get_offer(12), jan)

        assert result == {"status": "sold_out"}
        assert db.get_orders_by_offer(12) == []

    def test_without_a_split_the_ordered_box_takes_the_order(self, db):
        jan = customer(db, 101, "Jan")
        db.update_offer(12, {"status": "active"})
        box(db, "b1", 2, capacity=6)
        orders = CustomerOrderCommands(db, ADMIN_ID, "prod", "token")
        orders._send_message = Mock(return_value={"success": True})
        orders._send_order_confirmation = Mock()
        orders._check_offer_status_after_change = Mock()

        assert orders.execute_order(101, 101, 1, db.get_offer(12), jan)["status"] == "success"
