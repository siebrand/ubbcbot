"""The offer checklist of /process_delivery and /process_labeling: tick offers, complete them all with one confirmation.

The ticks live in the keyboard of the message (Telegram sends it with every tap), so each test passes the keyboard of
the last screen back in, as Telegram does. Against the (moto) database."""

from decimal import Decimal
from unittest.mock import Mock

import pytest

from handlers.admin.labeling_completion_handler import LabelingCompletionHandler
from handlers.admin.wholesale_delivery_handler import WholesaleDeliveryHandler
from models.entities import AuthorizationStatus, Box, Customer, DeliveryAction, Offer, Order, Supplier
from services.callback_handler import CallbackHandler
from services.database import DynamoDBService
from services.offer_cache import OfferCache
from services.user_cache import UserCache
from tests.constants import ADMIN_ID

SUP = "sup12345"
MESSAGE = 77


@pytest.fixture
def db(dynamodb):
    UserCache.invalidate_cache()
    OfferCache.invalidate_cache()
    service = DynamoDBService()
    service.create_supplier(Supplier(supplier_id=f"{SUP}-0000", name="DeMolen"))
    yield service
    UserCache.invalidate_cache()
    OfferCache.invalidate_cache()


@pytest.fixture
def jan(db):
    return db.create_customer(
        Customer(telegram_user_id=101, first_name="Jan", authorization_status=AuthorizationStatus.APPROVED.value)
    )


def offer(db, customer, offer_id, name, box_status, order_status, quantities=(2, 4)):
    db.create_offer(
        Offer(offer_id=offer_id, supplier_name="DeMolen", name=name, price_per_unit=Decimal("3"), status="sold_out")
    )
    box = db.create_box(Box(offer_id=offer_id, max_capacity=6, current_quantity=sum(quantities), status=box_status))
    for quantity in quantities:
        assert db.order_repo.create_order(
            Order(
                customer_id=customer.customer_id,
                box_id=box.box_id,
                offer_id=offer_id,
                quantity=quantity,
                received_quantity=quantity if order_status == "ready_for_labeling" else 0,
                unit_price=Decimal("3"),
                total_price=Decimal("3") * quantity,
                status=order_status,
            )
        )
    return box


class Screen:
    """What the handler showed last: its text and keyboard, and whether it edited the message in place"""

    def __init__(self, handler):
        self.shown: list[tuple] = []

        def edit(chat_id, message_id, text, parse_mode=None, reply_markup=None):
            self.shown.append(("edit", text, reply_markup))
            return {"success": True}

        def send(chat_id, text, reply_markup=None, **_):
            self.shown.append(("send", text, reply_markup))
            return {"success": True, "message_id": MESSAGE}

        handler._edit_message_text = edit
        handler._send_message = send
        handler._notify_customer = Mock(return_value={"success": True})
        handler.sync_offer_messages = Mock()

    @property
    def last(self):
        return self.shown[-1]

    @property
    def markup(self):
        return self.last[2]

    def buttons(self):
        return [(b["text"], b["callback_data"]) for row in self.markup["inline_keyboard"] for b in row]

    def data(self):
        return [data for _, data in self.buttons()]


@pytest.fixture
def delivery(db):
    handler = WholesaleDeliveryHandler(db, ADMIN_ID, "prod", "token")
    return handler, Screen(handler)


@pytest.fixture
def two_ordered(db, jan):
    return offer(db, jan, 7, "Tripel", "ordered", "ordered"), offer(db, jan, 8, "Bock", "ordered", "ordered", (6,))


class TestTheChecklist:
    def test_picking_the_supplier_shows_every_offer_unticked_with_a_detail_button(self, delivery, two_ordered):
        handler, screen = delivery

        handler.handle_supplier_selection(ADMIN_ID, SUP)

        rows = screen.buttons()
        assert ("⏹️ Bock (1)", f"wd_tg:8:{SUP}") in rows
        assert ("⏹️ Tripel (1)", f"wd_tg:7:{SUP}") in rows
        assert ("›", f"wd_off:7:{SUP}") in rows
        assert ("✅ Aangetikte afronden (0)", f"wd_bulk:{SUP}") in rows

    def test_ticking_an_offer_edits_the_message_in_place(self, delivery, two_ordered):
        handler, screen = delivery
        handler.handle_supplier_selection(ADMIN_ID, SUP)

        handler.handle_checklist_toggle(ADMIN_ID, MESSAGE, screen.markup, 7, SUP)

        assert screen.last[0] == "edit"
        assert handler._selected(screen.markup) == {7}
        assert ("✅ Aangetikte afronden (1)", f"wd_bulk:{SUP}") in screen.buttons()

        handler.handle_checklist_toggle(ADMIN_ID, MESSAGE, screen.markup, 7, SUP)  # and off again
        assert handler._selected(screen.markup) == set()

    def test_all_and_none(self, delivery, two_ordered):
        handler, screen = delivery

        handler.handle_checklist_select(ADMIN_ID, MESSAGE, SUP, True)
        assert handler._selected(screen.markup) == {7, 8}
        handler.handle_checklist_select(ADMIN_ID, MESSAGE, SUP, False)
        assert handler._selected(screen.markup) == set()

    def test_the_detail_screen_still_works(self, delivery, two_ordered):
        handler, screen = delivery

        handler.handle_offer_selection(ADMIN_ID, 7, SUP)

        assert any(data.startswith("wd_box:") for data in screen.data())


def cancel_an_order_of(db, customer, box, quantity):
    """A cancelled order stays in its box (its units are given back): as offer 830"""
    assert db.order_repo.create_order(
        Order(
            customer_id=customer.customer_id,
            box_id=box.box_id,
            offer_id=box.offer_id,
            quantity=quantity,
            unit_price=Decimal("3"),
            total_price=Decimal("3") * quantity,
            status="cancelled",
        )
    )


class TestTheBoxCountsLeaveCancelledOrdersOut:
    def test_the_box_button_of_the_delivery(self, db, delivery, jan):
        handler, screen = delivery
        box = offer(db, jan, 7, "Tripel", "ordered", "ordered")  # 2 + 4 ordered
        cancel_an_order_of(db, jan, box, 5)

        handler.handle_offer_selection(ADMIN_ID, 7, SUP)

        assert (f"Box {box.box_id[:8]}... (6 units)", f"wd_box:{box.box_id[:8]}:7:{SUP}") in screen.buttons()

    def test_the_box_screen_of_the_delivery(self, db, delivery, jan):
        handler, screen = delivery
        box = offer(db, jan, 7, "Tripel", "ordered", "ordered")
        cancel_an_order_of(db, jan, box, 5)

        handler.handle_box_selection(ADMIN_ID, box.box_id[:8], 7, SUP)

        assert screen.last[1] == handler._t("box_delivery_triage", box_id=box.box_id[:8], total_units=6, order_count=2)

    def test_the_box_button_of_the_labeling(self, db, jan):
        handler = LabelingCompletionHandler(db, ADMIN_ID, "prod", "token")
        screen = Screen(handler)
        box = offer(db, jan, 7, "Tripel", "delivered", "ready_for_labeling")
        cancel_an_order_of(db, jan, box, 5)

        handler.handle_offer_selection(ADMIN_ID, 7, SUP)

        assert (f"Box {box.box_id[:8]}... (6 units)", f"lc_box:{box.box_id[:8]}:7:{SUP}") in screen.buttons()


class TestAnOrderedBoxWithoutOrderedOrders:
    """As offer 830 after /refill_boxes force: an ordered box that holds only cancelled orders"""

    @pytest.fixture
    def empty(self, db, jan):
        full = offer(db, jan, 7, "Tripel", "ordered", "ordered", (6,))
        empty = db.create_box(Box(offer_id=7, max_capacity=6, current_quantity=0, status="ordered"))
        cancel_an_order_of(db, jan, empty, 2)
        return full, empty

    def act(self, handler, box, action):
        return handler.handle_delivery_action(ADMIN_ID, action, box.box_id[:8], 7, SUP)

    def test_cancel_removes_the_box_and_goes_on_with_the_other_boxes(self, db, delivery, empty):
        handler, screen = delivery
        full, box = empty

        self.act(handler, box, DeliveryAction.CANCEL.value)

        assert db.get_box(box.box_id) is None
        assert db.get_box(full.box_id).status == "ordered"
        texts = [text for _, text, _ in screen.shown]
        assert handler._t("empty_box_cancelled", ADMIN_ID, box_id=box.box_id[:8]) in texts
        assert handler._t("delivery_processing_failed", ADMIN_ID) not in texts
        assert any(data.startswith(f"wd_box:{full.box_id[:8]}") for data in screen.data())  # the box left

    def test_full_delivery_delivers_the_box(self, db, delivery, empty):
        handler, screen = delivery
        _full, box = empty

        self.act(handler, box, DeliveryAction.FULL.value)

        assert db.get_box(box.box_id).status == "delivered"

    def test_delayed_keeps_it_ordered(self, db, delivery, empty):
        handler, screen = delivery
        _full, box = empty

        self.act(handler, box, DeliveryAction.DELAYED.value)

        assert db.get_box(box.box_id).status == "ordered"
        assert handler._t("empty_box_delayed", ADMIN_ID, box_id=box.box_id[:8]) in [t for _, t, _ in screen.shown]

    def test_incomplete_asks_for_another_choice(self, db, delivery, empty):
        handler, screen = delivery
        _full, box = empty

        self.act(handler, box, DeliveryAction.INCOMPLETE.value)

        assert db.get_box(box.box_id).status == "ordered"
        assert screen.last[1] == handler._t("empty_box_incomplete", ADMIN_ID, box_id=box.box_id[:8])

    def test_the_complete_delivery_of_the_offer_does_not_fail_on_it(self, db, delivery, empty):
        handler, _screen = delivery
        full, box = empty

        result = handler.complete_offer(7)

        assert (result.boxes, result.units, result.failed_boxes) == (2, 6, 0)
        assert {db.get_box(b.box_id).status for b in (full, box)} == {"delivered"}


class TestPages:
    """A supplier with more offers than fit in one message gets pages of 25; the ticks are those of the page"""

    @pytest.fixture
    def thirty(self, db, jan):
        # Names sort the offers: Beer 00 .. Beer 24 on page 1, Beer 25 .. Beer 29 on page 2
        for number in range(30):
            offer(db, jan, 100 + number, f"Beer {number:02}", "ordered", "ordered", (1,))

    @staticmethod
    def offers_on(handler, screen):
        return sorted(handler._listed(screen.markup))

    def test_the_first_page_has_25_offers_and_a_next_button(self, delivery, thirty):
        handler, screen = delivery

        handler.handle_supplier_selection(ADMIN_ID, SUP)

        assert self.offers_on(handler, screen) == list(range(100, 125))
        assert ("Volgende ▶️", f"wd_pg:1:{SUP}") in screen.buttons()
        assert not any(data.startswith("wd_pg:0") for data in screen.data())
        assert "Pagina 1/2" in screen.last[1]
        assert len(screen.buttons()) <= 100  # Telegram's limit for one keyboard

    def test_the_last_page_has_the_rest_and_a_previous_button(self, delivery, thirty):
        handler, screen = delivery

        handler.handle_checklist_page(ADMIN_ID, MESSAGE, 1, SUP)

        assert screen.last[0] == "edit"
        assert self.offers_on(handler, screen) == list(range(125, 130))
        assert ("◀️ Vorige", f"wd_pg:0:{SUP}") in screen.buttons()
        assert not any(data.startswith("wd_pg:2") for data in screen.data())
        assert "Pagina 2/2" in screen.last[1]

    def test_a_page_beyond_the_last_shows_the_last(self, delivery, thirty):
        handler, screen = delivery

        handler.handle_checklist_page(ADMIN_ID, MESSAGE, 5, SUP)

        assert self.offers_on(handler, screen) == list(range(125, 130))

    def test_ticking_and_all_stay_on_the_page(self, delivery, thirty):
        handler, screen = delivery
        handler.handle_checklist_page(ADMIN_ID, MESSAGE, 1, SUP)

        handler.handle_checklist_toggle(ADMIN_ID, MESSAGE, screen.markup, 127, SUP)
        assert handler._selected(screen.markup) == {127}
        assert "Pagina 2/2" in screen.last[1]

        handler.handle_checklist_select(ADMIN_ID, MESSAGE, SUP, True, screen.markup)
        assert handler._selected(screen.markup) == set(range(125, 130))
        assert "Pagina 2/2" in screen.last[1]

        handler.handle_checklist_select(ADMIN_ID, MESSAGE, SUP, False, screen.markup)
        assert handler._selected(screen.markup) == set()
        assert "Pagina 2/2" in screen.last[1]

    def test_another_page_starts_unticked(self, delivery, thirty):
        handler, screen = delivery
        handler.handle_checklist_select(ADMIN_ID, MESSAGE, SUP, True)
        assert len(handler._selected(screen.markup)) == 25

        handler.handle_checklist_page(ADMIN_ID, MESSAGE, 1, SUP)

        assert handler._selected(screen.markup) == set()

    def test_back_from_the_confirmation_returns_to_the_page(self, delivery, thirty):
        handler, screen = delivery
        handler.handle_checklist_page(ADMIN_ID, MESSAGE, 1, SUP)
        handler.handle_checklist_toggle(ADMIN_ID, MESSAGE, screen.markup, 128, SUP)
        handler.handle_checklist_bulk(ADMIN_ID, MESSAGE, screen.markup, SUP)

        handler.handle_checklist_back(ADMIN_ID, MESSAGE, screen.markup, SUP)

        assert "Pagina 2/2" in screen.last[1]
        assert handler._selected(screen.markup) == {128}

    def test_completing_a_page_moves_the_next_offers_up(self, delivery, thirty):
        handler, screen = delivery
        handler.handle_checklist_select(ADMIN_ID, MESSAGE, SUP, True)
        handler.handle_checklist_bulk(ADMIN_ID, MESSAGE, screen.markup, SUP)
        handler.handle_checklist_confirm(ADMIN_ID, MESSAGE, screen.markup, SUP)

        handler.handle_back_navigation(ADMIN_ID, "offers", SUP)

        assert self.offers_on(handler, screen) == list(range(125, 130))
        assert "Pagina" not in screen.last[1]  # one page left: no pages
        assert not any(data.startswith("wd_pg:") for data in screen.data())


class TestTheConfirmation:
    def test_nothing_ticked_says_so(self, delivery, two_ordered):
        handler, screen = delivery
        handler.handle_supplier_selection(ADMIN_ID, SUP)

        assert handler.handle_checklist_bulk(ADMIN_ID, MESSAGE, screen.markup, SUP) == {"status": "nothing_selected"}

    def test_it_totals_the_ticked_offers_and_carries_them(self, delivery, two_ordered):
        handler, screen = delivery
        handler.handle_checklist_select(ADMIN_ID, MESSAGE, SUP, True)

        handler.handle_checklist_bulk(ADMIN_ID, MESSAGE, screen.markup, SUP)

        text = screen.last[1]
        assert "Tripel" in text
        assert "Bock" in text
        assert "2 aanbieding(en), 2 doos/dozen, 12 stuks" in text
        assert handler._selected(screen.markup) == {7, 8}
        assert f"wd_bulkok:{SUP}" in screen.data()

    def test_back_keeps_the_ticks(self, delivery, two_ordered):
        handler, screen = delivery
        handler.handle_checklist_toggle(ADMIN_ID, MESSAGE, None, 8, SUP)
        handler.handle_checklist_bulk(ADMIN_ID, MESSAGE, screen.markup, SUP)

        handler.handle_checklist_back(ADMIN_ID, MESSAGE, screen.markup, SUP)

        assert handler._selected(screen.markup) == {8}
        assert f"wd_bulk:{SUP}" in screen.data()


class TestCompletingTheTickedOffers:
    def test_delivery_delivers_only_the_ticked_offers_in_full(self, db, delivery, two_ordered):
        handler, screen = delivery
        handler.handle_checklist_toggle(ADMIN_ID, MESSAGE, None, 7, SUP)
        handler.handle_checklist_bulk(ADMIN_ID, MESSAGE, screen.markup, SUP)

        result = handler.handle_checklist_confirm(ADMIN_ID, MESSAGE, screen.markup, SUP)

        assert result == {"status": "completed", "offers": 1, "skipped": 0, "failed": 0}
        assert db.get_box(two_ordered[0].box_id).status == "delivered"
        assert {o.status for o in db.get_orders_by_offer(7)} == {"ready_for_labeling"}
        assert db.get_box(two_ordered[1].box_id).status == "ordered"  # not ticked
        assert "1 aanbieding(en), 1 doos/dozen, 6 stuks" in screen.last[1]

    def test_a_second_confirmation_changes_nothing(self, db, delivery, two_ordered):
        handler, screen = delivery
        handler.handle_checklist_select(ADMIN_ID, MESSAGE, SUP, True)
        handler.handle_checklist_bulk(ADMIN_ID, MESSAGE, screen.markup, SUP)
        confirmation = screen.markup
        handler.handle_checklist_confirm(ADMIN_ID, MESSAGE, confirmation, SUP)

        again = handler.handle_checklist_confirm(ADMIN_ID, MESSAGE, confirmation, SUP)

        assert again["offers"] == 0
        assert again["skipped"] == 2
        assert "overgeslagen" in screen.last[1]

    def test_cancelled_and_delivered_orders_in_the_box_are_not_expected_from_the_wholesaler(self, db, jan, delivery):
        handler, screen = delivery
        box = offer(db, jan, 9, "Stout", "ordered", "ordered", (2, 3))
        for status, quantity in (("cancelled", 4), ("ready_for_labeling", 1)):
            assert db.order_repo.create_order(
                Order(
                    customer_id=jan.customer_id,
                    box_id=box.box_id,
                    offer_id=9,
                    quantity=quantity,
                    unit_price=Decimal("3"),
                    total_price=Decimal("3") * quantity,
                    status=status,
                )
            )

        assert handler._open_work(9) == (1, 5)
        assert handler._ordered_units(box.box_id) == 5

        handler.handle_checklist_toggle(ADMIN_ID, MESSAGE, None, 9, SUP)
        handler.handle_checklist_bulk(ADMIN_ID, MESSAGE, screen.markup, SUP)
        result = handler.handle_checklist_confirm(ADMIN_ID, MESSAGE, screen.markup, SUP)

        assert result["failed"] == 0
        assert db.get_box(box.box_id).status == "delivered"
        assert sorted((o.status, o.quantity) for o in db.get_orders_by_box(box.box_id)) == [
            ("cancelled", 4),
            ("ready_for_labeling", 1),
            ("ready_for_labeling", 2),
            ("ready_for_labeling", 3),
        ]
        assert "1 aanbieding(en), 1 doos/dozen, 5 stuks" in screen.last[1]

    def test_an_offer_handled_box_by_box_meanwhile_completes_only_what_is_left(self, db, jan, delivery):
        handler, screen = delivery
        first = offer(db, jan, 9, "Stout", "ordered", "ordered", (3,))
        second = offer(db, jan, 9, "Stout", "ordered", "ordered", (5,))
        handler.handle_checklist_toggle(ADMIN_ID, MESSAGE, None, 9, SUP)
        handler.handle_checklist_bulk(ADMIN_ID, MESSAGE, screen.markup, SUP)
        confirmation = screen.markup
        # Meanwhile the first box is handled through ›: incomplete, 1 of 3 units arrived, the rest is cancelled
        handler._process_box_delivery(first.box_id, 1, False)

        handler.handle_checklist_confirm(ADMIN_ID, MESSAGE, confirmation, SUP)

        assert db.get_box(second.box_id).status == "delivered"
        first_orders = db.get_orders_by_box(first.box_id)
        assert sorted((o.status, o.quantity) for o in first_orders) == [("cancelled", 2), ("ready_for_labeling", 1)]

    def test_labeling_labels_the_ticked_offers_and_completes_them(self, db, jan):
        offer(db, jan, 7, "Tripel", "delivered", "ready_for_labeling")
        offer(db, jan, 8, "Bock", "delivered", "ready_for_labeling", (6,))
        handler = LabelingCompletionHandler(db, ADMIN_ID, "prod", "token")
        screen = Screen(handler)
        handler.handle_checklist_select(ADMIN_ID, MESSAGE, SUP, True)
        handler.handle_checklist_bulk(ADMIN_ID, MESSAGE, screen.markup, SUP)

        handler.handle_checklist_confirm(ADMIN_ID, MESSAGE, screen.markup, SUP)

        assert {o.status for o in db.get_orders_by_offer(7) + db.get_orders_by_offer(8)} == {"labeling_completed"}
        assert {db.get_offer(7).status, db.get_offer(8).status} == {"completed"}


class TestWhenASupplierHasNothingLeft:
    """Once every ticked offer of the supplier is done, the supplier is no longer in the workflow: no button leads to
    its offers, and an old one goes back to the suppliers that still have work"""

    @pytest.fixture
    def labeling(self, db, jan):
        offer(db, jan, 7, "Tripel", "delivered", "ready_for_labeling")
        handler = LabelingCompletionHandler(db, ADMIN_ID, "prod", "token")
        return handler, Screen(handler)

    def test_no_button_to_the_offers_of_a_supplier_without_work(self, labeling):
        handler, screen = labeling
        handler.handle_checklist_select(ADMIN_ID, MESSAGE, SUP, True)
        handler.handle_checklist_bulk(ADMIN_ID, MESSAGE, screen.markup, SUP)

        handler.handle_checklist_confirm(ADMIN_ID, MESSAGE, screen.markup, SUP)

        assert screen.data() == ["admin:main"]

    def test_with_another_supplier_left_the_button_goes_to_the_suppliers(self, db, jan, labeling):
        handler, screen = labeling
        db.create_supplier(Supplier(supplier_id="other123-0000", name="Kees"))
        db.create_offer(
            Offer(offer_id=9, supplier_name="Kees", name="Stout", price_per_unit=Decimal("3"), status="sold_out")
        )
        box = db.create_box(Box(offer_id=9, max_capacity=6, current_quantity=1, status="delivered"))
        assert db.order_repo.create_order(
            Order(
                customer_id=jan.customer_id,
                box_id=box.box_id,
                offer_id=9,
                quantity=1,
                received_quantity=1,
                unit_price=Decimal("3"),
                total_price=Decimal("3"),
                status="ready_for_labeling",
            )
        )
        handler.handle_checklist_select(ADMIN_ID, MESSAGE, SUP, True)
        handler.handle_checklist_bulk(ADMIN_ID, MESSAGE, screen.markup, SUP)

        handler.handle_checklist_confirm(ADMIN_ID, MESSAGE, screen.markup, SUP)

        assert screen.data() == ["lc_back:suppliers", "admin:main"]

    def test_with_work_left_for_the_supplier_the_button_goes_to_its_offers(self, db, jan, labeling):
        handler, screen = labeling
        offer(db, jan, 8, "Bock", "delivered", "ready_for_labeling")
        handler.handle_checklist_toggle(ADMIN_ID, MESSAGE, None, 7, SUP)
        handler.handle_checklist_bulk(ADMIN_ID, MESSAGE, screen.markup, SUP)

        handler.handle_checklist_confirm(ADMIN_ID, MESSAGE, screen.markup, SUP)

        assert screen.data() == [f"lc_back:offers:{SUP}", "admin:main"]

    @pytest.mark.parametrize("workflow", ["labeling", "delivery"])
    def test_an_old_button_to_a_supplier_without_work_says_so(self, db, jan, workflow):
        handler = (LabelingCompletionHandler if workflow == "labeling" else WholesaleDeliveryHandler)(
            db, ADMIN_ID, "prod", "token"
        )
        screen = Screen(handler)

        handler.handle_back_navigation(ADMIN_ID, "offers", SUP)

        text = screen.last[1]
        assert "niet gevonden" not in text
        assert "{name}" not in text
        assert screen.data() == ["admin:main"]


class TestTheButtonsKeepTheirMessage:
    """The checklist edits the tapped message: the router must not take its keyboard away (labeling's other
    buttons do lose it)"""

    @pytest.mark.parametrize(("prefix", "key"), [("wd", "wholesale_delivery"), ("lc", "labeling")])
    @pytest.mark.parametrize(
        "verb", ["tg:7:sup12345", "all:sup12345", "none:sup12345", "pg:1:sup12345", "bulk:sup12345"]
    )
    def test_tap(self, prefix, key, verb):
        workflow = Mock()
        callbacks = CallbackHandler(Mock(), ADMIN_ID, "test", "token", {key: workflow}, Mock())
        callbacks._answer_callback_query = Mock()
        callbacks._edit_message_remove_keyboard = Mock()
        markup = {"inline_keyboard": [[{"text": "☑ Tripel", "callback_data": f"{prefix}_tg:7:sup12345"}]]}
        message = {"chat": {"id": ADMIN_ID}, "message_id": MESSAGE, "reply_markup": markup}

        callbacks.handle_callback_query(
            {"id": "q", "from": {"id": ADMIN_ID}, "message": message, "data": f"{prefix}_{verb}"}
        )

        callbacks._edit_message_remove_keyboard.assert_not_called()
        assert workflow.method_calls  # the workflow got the tap
        if verb.startswith(("tg", "all", "none", "bulk")):
            assert markup in workflow.method_calls[0].args  # with the keyboard of the message
