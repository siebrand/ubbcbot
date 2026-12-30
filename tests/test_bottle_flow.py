"""/bottle and the packaging of an offer against the (mocked) database: can by default, bottle when set."""

from decimal import Decimal
from unittest.mock import Mock, patch

import pytest

from handlers.admin.offer.packaging import OfferPackagingHandler
from handlers.admin.order.order_viewing import OrderViewing
from models.entities import Customer, Offer, Order
from services.database import DynamoDBService
from services.offer_split import build_split_copy
from services.user_cache import UserCache
from tests.constants import ADMIN_ID


@pytest.fixture
def db(dynamodb):
    UserCache.invalidate_cache()
    service = DynamoDBService()
    for offer_id in range(1, 13):  # 12 offers: the list holds the newest 10 (12 down to 3)
        service.create_offer(
            Offer(offer_id=offer_id, name=f"Bier {offer_id}", price_per_unit=Decimal("2.50"), status="active")
        )
    yield service
    UserCache.invalidate_cache()


@pytest.fixture
def handler(db):
    handler = OfferPackagingHandler(db, ADMIN_ID, "prod", "token")
    handler.sent = []

    def send(chat, text, **kwargs):
        handler.sent.append((chat, text, kwargs))
        return {"success": True}

    handler._send_message = Mock(side_effect=send)
    return handler


def packaging(db, offer_id):
    return db.get_offer(offer_id).packaging


def callbacks(handler):
    """The button data of the last message"""
    rows = handler.sent[-1][2]["reply_markup"]["inline_keyboard"]
    return [button["callback_data"] for row in rows for button in row]


class TestDefault:
    def test_a_new_offer_is_a_can(self, db):
        assert packaging(db, 1) == "can"

    def test_an_offer_stored_before_packaging_existed_is_a_can(self, db):
        db.offer_repo.table.update_item(Key={"offer_id": 1}, UpdateExpression="REMOVE packaging")
        assert "packaging" not in db.offer_repo.table.get_item(Key={"offer_id": 1})["Item"]

        assert packaging(db, 1) == "can"

    @pytest.mark.parametrize("stored", ["", "crate"])
    def test_an_unknown_packaging_is_a_can(self, db, stored):
        db.update_offer(1, {"packaging": stored})

        assert packaging(db, 1) == "can"

    @pytest.mark.parametrize(
        "name",
        ["Rochefort 10 75cl", "Gueuze 37,5cl", "Gueuze 37.5cl", "Tripel 75 cl", "Tripel (75CL)", "75cl Saison"],
    )
    def test_a_name_with_a_bottle_size_is_a_bottle(self, db, name):
        offer = Offer(name=name, price_per_unit=Decimal("2.50"))
        db.create_offer(offer)

        assert packaging(db, offer.offer_id) == "bottle"

    @pytest.mark.parametrize("name", ["Tripel 33cl", "Magnum 175cl", "Stout 0,75cl", "Lager 750ml", "IPA 75"])
    def test_a_name_without_a_bottle_size_is_a_can(self, db, name):
        offer = Offer(name=name, price_per_unit=Decimal("2.50"))
        db.create_offer(offer)

        assert packaging(db, offer.offer_id) == "can"

    def test_a_new_name_with_a_bottle_size_makes_it_a_bottle(self, db):
        db.update_offer(1, {"name": "Bier 1 75cl"})

        assert packaging(db, 1) == "bottle"

    def test_a_new_name_without_a_bottle_size_changes_nothing(self, db):
        db.update_offer(1, {"name": "Bier 1 33cl"})
        db.update_offer(2, {"packaging": "bottle"})
        db.update_offer(2, {"name": "Bier 2 33cl"})

        assert (packaging(db, 1), packaging(db, 2)) == ("can", "bottle")

    def test_rename_by_command_makes_it_a_bottle(self, db):
        from handlers.admin.offer.editing import OfferEditingHandler

        editing = OfferEditingHandler(db, ADMIN_ID, "test", "token")
        editing._send_message = Mock(return_value={"success": True})
        editing.sync_offer_messages = Mock()
        editing.handle_edit_offer_interface = Mock(return_value={"status": "success"})

        editing.handle_update_offer_name(ADMIN_ID, ["1", "Bier", "1", "37,5cl"])

        assert packaging(db, 1) == "bottle"

    def test_a_split_copy_keeps_the_packaging(self, db):
        db.update_offer(1, {"packaging": "bottle"})

        copy, _, _ = build_split_copy(db.get_offer(1), 99, [], [])

        assert copy.packaging == "bottle"


class TestList:
    def test_the_newest_ten_with_a_button_each_and_one_for_all(self, handler, db):
        db.update_offer(12, {"packaging": "bottle"})

        result = handler.handle_bottle(ADMIN_ID, [])

        assert result == {"status": "list_shown", "offers": list(range(12, 2, -1))}
        text = handler.sent[-1][1]
        assert "🍾 12 Bier 12" in text
        assert "🥫 11 Bier 11" in text
        assert "Bier 2" not in text
        assert callbacks(handler) == [
            "offer_pack_can_12",
            *(f"offer_pack_bottle_{offer_id}" for offer_id in range(11, 2, -1)),
            "offer_pack_all_12",
        ]

    def test_no_offers(self, handler, db):
        with patch.object(db, "list_offers", return_value=[]):
            assert handler.handle_bottle(ADMIN_ID, []) == {"status": "no_offers"}

    def test_a_button_sets_one_offer_to_bottle_and_lists_again(self, handler, db):
        result = handler.handle_set_packaging(ADMIN_ID, 5, "bottle")

        assert result == {"status": "done", "offer_id": 5, "packaging": "bottle"}
        assert packaging(db, 5) == "bottle"
        assert packaging(db, 6) == "can"
        assert handler.sent[-2][1] == "✅ Op fles gezet: 5 Bier 5"  # stays in the chat; the list is replaced
        assert "offer_pack_can_5" in callbacks(handler)

    def test_a_button_sets_it_back_to_can(self, handler, db):
        db.update_offer(5, {"packaging": "bottle"})

        handler.handle_set_packaging(ADMIN_ID, 5, "can")

        assert packaging(db, 5) == "can"
        assert handler.sent[-2][1] == "✅ Op blik gezet: 5 Bier 5"

    def test_a_button_for_a_deleted_offer(self, handler, db):
        result = handler.handle_set_packaging(ADMIN_ID, 99, "bottle")

        assert result["status"] == "not_done"
        assert any("99" in text for _, text, _ in handler.sent)

    def test_an_unknown_packaging_changes_nothing(self, handler, db):
        assert handler.handle_set_packaging(ADMIN_ID, 5, "crate") == {"status": "invalid_args"}
        assert packaging(db, 5) == "can"

    def test_all_sets_the_offers_of_the_list_to_bottle(self, handler, db):
        db.create_offer(Offer(offer_id=13, name="Nieuwer", price_per_unit=Decimal("2.50")))

        result = handler.handle_bottle_all(ADMIN_ID, 12)  # the list was sent before offer 13 was made

        assert result["done"] == list(range(12, 2, -1))
        assert [packaging(db, offer_id) for offer_id in (1, 2, 13)] == ["can", "can", "can"]
        assert all(packaging(db, offer_id) == "bottle" for offer_id in range(3, 13))
        report = handler.sent[-2][1].split("\n")
        assert report == ["✅ Op fles gezet:", *(f"{offer_id} Bier {offer_id}" for offer_id in range(12, 2, -1))]


class TestIds:
    def test_these_offers_to_bottle(self, handler, db):
        result = handler.handle_bottle(ADMIN_ID, ["1,", "2", "1", "7"])

        assert result == {"status": "done", "done": [1, 2, 7], "not_found": [], "failed": []}
        assert [packaging(db, offer_id) for offer_id in (1, 2, 3, 7)] == ["bottle", "bottle", "can", "bottle"]
        assert handler.sent[-1][1] == "✅ Op fles gezet:\n1 Bier 1\n2 Bier 2\n7 Bier 7"

    def test_unknown_and_failed_offers_are_reported(self, handler, db):
        real_update = db.update_offer
        with patch.object(db, "update_offer", side_effect=lambda i, u: False if i == 2 else real_update(i, u)):
            result = handler.handle_bottle(ADMIN_ID, ["1", "2", "99"])

        assert result == {"status": "done", "done": [1], "not_found": [99], "failed": [2]}
        assert packaging(db, 2) == "can"

    def test_an_offer_that_is_already_bottle_counts_as_done(self, handler, db):
        db.update_offer(1, {"packaging": "bottle"})

        with patch.object(db, "update_offer") as update:
            assert handler.handle_bottle(ADMIN_ID, ["1"])["done"] == [1]
        update.assert_not_called()
        assert handler.sent[-1][1] == "✅ Op fles gezet: 1 Bier 1"

    @pytest.mark.parametrize("args", [["abc"], ["1", "x"], [","], ["-3"]])
    def test_usage(self, handler, db, args):
        assert handler.handle_bottle(ADMIN_ID, args) == {"status": "invalid_args"}
        assert "/bottle" in handler.sent[-1][1]
        assert packaging(db, 1) == "can"


class TestExport:
    @pytest.fixture
    def viewing(self, db):
        viewing = OrderViewing(db, ADMIN_ID, "test", "token")
        db.update_offer(2, {"packaging": "bottle"})
        return viewing

    @staticmethod
    def orders():
        jan = Customer(first_name="Jan", location="Venster")
        return [
            (jan, Order(offer_id=1, quantity=1, unit_price=Decimal("2.50"))),
            (jan, Order(offer_id=2, quantity=1, unit_price=Decimal("2.50"))),
            (jan, Order(offer_id=99, quantity=1, unit_price=Decimal("2.50"))),  # the offer is gone
        ]

    def test_the_pick_list_has_the_packaging(self, viewing):
        lines = viewing._generate_pick_list_csv(self.orders()).strip().split("\n")

        assert lines[0] == "Naam,Voornaam,Product,Prijs,Locatie,Verpakking"
        assert [line.rsplit(",", 1)[1] for line in lines[1:]] == ['"blik"', '"fles"', '""']

    def test_the_pick_list_has_the_first_name_on_its_own(self, viewing):
        henk_jan = Customer(first_name="Henk Jan", last_name="Ensing", location="Venster")
        orders = [(henk_jan, Order(offer_id=1, quantity=1, unit_price=Decimal("2.50")))]

        lines = viewing._generate_pick_list_csv(orders).strip().split("\n")

        assert lines[1].startswith('"Henk Jan Ensing","Henk Jan",')

    def test_the_full_export_has_the_packaging(self, viewing):
        lines = viewing._generate_full_export_csv(self.orders()).strip().split("\n")

        assert lines[0].endswith(",packaging")
        assert [line.rsplit(",", 1)[1] for line in lines[1:]] == ['"can"', '"bottle"', '""']
