from decimal import Decimal
from unittest.mock import patch

import pytest

from models.entities import Offer
from repositories.offer_repository import OfferRepository
from repositories.system_repository import SystemRepository


@pytest.fixture
def system_repo(dynamodb):
    # Ensure table exists (now handled by conftest.py)
    return SystemRepository()


@pytest.fixture
def offer_repo(dynamodb, system_repo):
    # Ensure table exists (now handled by conftest.py)
    return OfferRepository(system_repo)


class TestCreateWithBoxAndOrder:
    def test_the_offer_gets_an_id_and_the_box_and_order_point_at_it(self, offer_repo):
        from models.entities import Box, Order

        offer, box, order = Offer(name="Tripel"), Box(current_quantity=1, status="delivered"), Order(quantity=1)

        assert offer_repo.create_with_box_and_order(offer, box, order) is True

        assert offer.offer_id == 1
        assert (box.offer_id, order.offer_id, order.box_id) == (1, 1, box.box_id)
        assert offer_repo.get_offer(1).name == "Tripel"

    def test_a_name_with_a_bottle_size_is_a_bottle(self, offer_repo):
        from models.entities import Box, Order

        offer = Offer(name="Oude Geuze 37,5cl")

        assert offer_repo.create_with_box_and_order(offer, Box(current_quantity=1), Order(quantity=1)) is True

        assert offer_repo.get_offer(offer.offer_id).packaging == "bottle"


class TestOfferRepository:
    def test_create_offer_generates_id(self, offer_repo):
        offer = Offer(name="Test IPA", price_per_unit=Decimal("2.50"))
        assert offer.offer_id == 0  # Default

        assert offer_repo.create_offer(offer) is True

        # ID should have been generated (retrieved from object passed by reference?
        # Python passes object references, so modification in create_offer is visible)
        assert offer.offer_id == 1

        # Verify persistence
        saved = offer_repo.get_offer(1)
        assert saved is not None
        assert saved.name == "Test IPA"
        assert saved.offer_id == 1

    def test_get_offer(self, offer_repo):
        offer = Offer(offer_id=10, name="Stout")
        offer_repo.create_offer(offer)

        saved = offer_repo.get_offer(10)
        assert saved is not None
        assert saved.name == "Stout"

    def test_list_offers(self, offer_repo):
        offer1 = Offer(name="Offer 1")
        offer2 = Offer(name="Offer 2")
        offer_repo.create_offer(offer1)
        offer_repo.create_offer(offer2)

        offers = offer_repo.list_offers()
        assert len(offers) == 2
        ids = [o.offer_id for o in offers]
        assert 1 in ids
        assert 2 in ids

    def test_update_offer(self, offer_repo):
        offer = Offer(name="Old Name")
        offer_repo.create_offer(offer)

        updates = {"name": "New Name", "status": "active"}
        assert offer_repo.update_offer(offer.offer_id, updates) is True

        updated = offer_repo.get_offer(offer.offer_id)
        assert updated.name == "New Name"
        assert updated.status == "active"

    def test_append_offer_image(self, offer_repo):
        offer = Offer(name="Image Offer")
        offer_repo.create_offer(offer)

        assert offer_repo.append_offer_image(offer.offer_id, "http://example.com/img.jpg") is True

        updated = offer_repo.get_offer(offer.offer_id)
        assert len(updated.images) == 1
        assert updated.images[0] == "http://example.com/img.jpg"

    def test_delete_offer_removes_it_from_the_cached_list(self, offer_repo):
        offer_repo.create_offer(Offer(name="Kriek"))
        offer_repo.create_offer(Offer(name="Pils"))
        assert len(offer_repo.list_offers()) == 2  # now cached

        assert offer_repo.delete_offer(1) is True

        assert offer_repo.get_offer(1) is None
        assert [o.name for o in offer_repo.list_offers()] == ["Pils"]

    def test_delete_offer_on_error(self, offer_repo):
        with patch.object(offer_repo.table, "delete_item", side_effect=RuntimeError("boom")):
            assert offer_repo.delete_offer(1) is False
