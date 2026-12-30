"""The split screen (offer-split-design.md, OS-10; D14): both offers with what each customer had and will have, six
edit buttons, prompts of its own that change only the offer (no announcement sync), and back to the screen after
every answer. Against the (moto) database."""

from decimal import Decimal
from unittest.mock import Mock

import pytest

from handlers.admin.offer_split_commands import OfferSplitCommands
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
        Offer(
            offer_id=12,
            name="Duo A+B",
            description="Twee bieren",
            price_per_unit=Decimal("10"),
            wholesale_box_size=6,
            status="sold_out",
        )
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
            telegram_user_id=telegram_id, first_name=first_name, authorization_status=AuthorizationStatus.APPROVED.value
        )
    )


def order(db, who, box_id, quantity):
    assert db.order_repo.create_order(
        Order(
            customer_id=who.customer_id,
            box_id=box_id,
            offer_id=12,
            quantity=quantity,
            unit_price=Decimal("10"),
            total_price=Decimal("10") * quantity,
            status="ordered",
        )
    )


@pytest.fixture
def split(db, handler):
    jan, piet = customer(db, 101, "Jan"), customer(db, 102, "<Piet>")
    for box_id, created in (("b1", "2026-11-01T10:00:00+00:00"), ("b2", "2026-11-01T11:00:00+00:00")):
        assert db.create_box(
            Box(box_id=box_id, offer_id=12, max_capacity=6, current_quantity=2, status="ordered", created_at=created)
        )
    order(db, jan, "b1", 2)
    order(db, piet, "b2", 2)
    assert handler.handle_confirm_split_offer(ADMIN_ID, 12)["status"] == "split"
    handler.sent.clear()
    return jan, piet


def buttons(markup) -> list[str]:
    return [b["callback_data"] for row in markup["inline_keyboard"] for b in row]


def screens(handler) -> list[tuple]:
    """The messages that are the split screen"""
    return [(text, markup) for _, text, markup in handler.sent if markup and "split_edit_name_12" in buttons(markup)]


class TestTheScreen:
    def test_confirming_a_split_opens_the_screen(self, db, handler):
        jan = customer(db, 101, "Jan")
        assert db.create_box(Box(box_id="b1", offer_id=12, max_capacity=6, current_quantity=2, status="ordered"))
        order(db, jan, "b1", 2)

        handler.handle_confirm_split_offer(ADMIN_ID, 12)

        assert len(screens(handler)) == 1

    def test_both_offers_six_edit_buttons_and_the_customers(self, handler, split):
        assert handler.show_split_screen(ADMIN_ID, 12) == {"status": "split_screen"}

        [(text, markup)] = screens(handler)
        assert "[12]" in text
        assert "[57]" in text
        assert handler._t("split_kind_copy", ADMIN_ID) in text
        assert "&lt;Piet&gt;" in text
        assert "<Piet>" not in text
        # Before any edit, the copy costs as much as the original: each customer would pay double
        assert handler._t("split_screen_line", ADMIN_ID, name="Jan", old=Decimal("20"), new=Decimal("40")) in text
        assert buttons(markup)[:6] == [
            "split_edit_name_12",
            "split_edit_price_12",
            "split_edit_desc_12",
            "split_edit_name_57",
            "split_edit_price_57",
            "split_edit_desc_57",
        ]

    def test_a_customer_without_a_change_is_marked(self, db, handler, split):
        db.update_offer(57, {"price_per_unit": Decimal("0")})

        handler.show_split_screen(ADMIN_ID, 12)

        [(text, _)] = screens(handler)
        assert handler._t("split_screen_line_same", ADMIN_ID, name="Jan", old=Decimal("20")) in text

    @pytest.mark.parametrize("offer_id", [12, 57])
    def test_the_command_opens_the_screen_again_from_either_offer(self, handler, split, offer_id):
        assert handler.handle_split_offer(ADMIN_ID, [str(offer_id)]) == {"status": "split_screen"}
        assert len(screens(handler)) == 1

    def test_move_boxes_opens_it_too_without_a_count(self, handler, split):
        assert handler.handle_move_boxes(ADMIN_ID, ["57"]) == {"status": "split_screen"}

    def test_without_a_pending_split(self, handler, db):
        assert handler.show_split_screen(ADMIN_ID, 12) == {"status": "not_pending"}
        assert handler.sent[-1][1] == handler._t("split_not_pending", ADMIN_ID, offer_id=12)

    def test_a_moved_split_says_so(self, db, handler):
        jan = customer(db, 101, "Jan")
        for box_id, created in (("b1", "2026-11-01T10:00:00+00:00"), ("b2", "2026-11-01T11:00:00+00:00")):
            assert db.create_box(
                Box(
                    box_id=box_id, offer_id=12, max_capacity=6, current_quantity=1, status="ordered", created_at=created
                )
            )
            order(db, jan, box_id, 1)
        handler.handle_confirm_move_boxes(ADMIN_ID, 12, 1)

        handler.show_split_screen(ADMIN_ID, 57)

        assert handler._t("split_kind_move", ADMIN_ID) in screens(handler)[-1][0]


class TestThePrompts:
    @pytest.mark.parametrize(
        ("field", "edit_type"), [("name", "split_name"), ("price", "split_price"), ("desc", "split_description")]
    )
    def test_a_button_asks_and_stores_the_prompt(self, db, handler, split, field, edit_type):
        assert handler.handle_split_edit_prompt(ADMIN_ID, field, 57) == {"status": "text_input_required"}

        context = db.get_edit_context_by_chat_id(ADMIN_ID)
        assert (context.edit_type, context.entity_id) == (edit_type, "57")
        assert handler.sent[-1][2]["force_reply"] is True

    def test_no_prompt_without_a_pending_split(self, db, handler):
        assert handler.handle_split_edit_prompt(ADMIN_ID, "name", 12) == {"status": "not_pending"}
        assert db.get_edit_context_by_chat_id(ADMIN_ID) is None


class TestTheAnswers:
    def test_a_name(self, db, handler, split):
        assert handler.handle_split_name_answer(ADMIN_ID, "57", "  Duo B  ")["status"] == "split_screen"

        assert db.get_offer(57).name == "Duo B"
        assert db.get_offer(12).name == "Duo A+B"
        assert len(screens(handler)) == 1

    @pytest.mark.parametrize(
        ("text", "price"), [("6,50", Decimal("6.50")), ("4", Decimal("4")), ("€ 3.25", Decimal("3.25"))]
    )
    def test_a_price(self, db, handler, split, text, price):
        handler.handle_split_price_answer(ADMIN_ID, "12", text)

        assert db.get_offer(12).price_per_unit == price
        # The orders keep their price until the split is finished (D2)
        assert {o.total_price for o in db.get_orders_by_offer(12)} == {Decimal("20")}

    def test_a_description_keeps_its_formatting(self, db, handler, split):
        entities = [{"type": "bold", "offset": 0, "length": 4}]

        handler.handle_split_description_answer(ADMIN_ID, "57", "Deel B", entities)

        assert db.get_offer(57).description == "<b>Deel</b> B"

    @pytest.mark.parametrize(
        ("method", "text", "error_key"),
        [
            ("handle_split_name_answer", "x" * 101, "product_name_too_long"),
            ("handle_split_name_answer", "A <ul>", "html_unsupported_tag"),
            ("handle_split_price_answer", "zes", "split_price_invalid"),
            ("handle_split_price_answer", "0", "split_price_invalid"),
            ("handle_split_price_answer", "-2", "split_price_invalid"),
            ("handle_split_price_answer", "1.234", "split_price_invalid"),
            ("handle_split_description_answer", "x" * 1001, "description_too_long"),
            ("handle_split_description_answer", "<b>open", "product_name_invalid_chars"),
        ],
    )
    def test_an_invalid_answer_changes_nothing(self, db, handler, split, method, text, error_key):
        before = db.get_offer(57)
        args = (ADMIN_ID, "57", text) + (([],) if "description" in method else ())

        assert getattr(handler, method)(*args)["status"] == "invalid"

        assert handler._t(error_key, ADMIN_ID) in [sent for _, sent, _ in handler.sent]
        assert db.get_offer(57) == before
        assert len(screens(handler)) == 1  # back to the screen

    def test_no_announcement_is_synced(self, handler, split):
        handler.handle_split_name_answer(ADMIN_ID, "12", "Duo A")
        handler.handle_split_price_answer(ADMIN_ID, "12", "6")
        handler.handle_split_description_answer(ADMIN_ID, "12", "Deel A", [])

        handler.sync_offer_messages.assert_not_called()
        handler._notify_customer.assert_not_called()

    @pytest.mark.parametrize(
        ("method", "text"),
        [
            ("handle_split_name_answer", "Nieuw"),
            ("handle_split_price_answer", "5"),
            ("handle_split_description_answer", "Nieuw"),
        ],
    )
    def test_after_the_split_was_finished_an_answer_does_nothing(self, db, handler, split, method, text):
        state = db.read_split(12)
        assert db.finish_split(state).outcome is SplitWrite.DONE
        before = db.get_offer(57)
        args = (ADMIN_ID, "57", text) + (([],) if "description" in method else ())

        assert getattr(handler, method)(*args) == {"status": "not_pending"}

        assert db.get_offer(57) == before
        assert handler.sent[-1][1] == handler._t("split_not_pending", ADMIN_ID, offer_id=57)

    def test_after_the_split_was_cancelled_an_answer_does_nothing(self, db, handler, split):
        assert db.cancel_split(12) is SplitWrite.DONE

        assert handler.handle_split_name_answer(ADMIN_ID, "12", "Nieuw") == {"status": "not_pending"}
        assert db.get_offer(12).name == "Duo A+B"

    def test_while_the_split_is_being_finished_an_answer_does_nothing(self, db, handler, split):
        state = db.read_split(12)
        db.offer_repo.claim_split_finish(state.original, 57)

        assert handler.handle_split_price_answer(ADMIN_ID, "57", "3") == {"status": "finishing"}
        assert db.get_offer(57).price_per_unit == Decimal("10")
