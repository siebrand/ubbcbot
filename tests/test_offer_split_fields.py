"""The split fields on an offer (offer-split-design.md, OS-1): written and read by the repository, with defaults for
offers stored before the fields existed"""

from decimal import Decimal

import pytest

from models.entities import Offer
from services.database import DynamoDBService
from services.offer_cache import OfferCache


@pytest.fixture
def db(dynamodb):
    OfferCache.invalidate_cache()
    yield DynamoDBService()
    OfferCache.invalidate_cache()


def test_a_new_offer_is_not_split():
    offer = Offer()

    assert offer.split_kind is None
    assert offer.split_partner is None
    assert offer.split_role is None
    assert offer.split_pending is False
    assert offer.split_box_ids == []


def test_the_split_fields_make_a_round_trip(db):
    db.create_offer(
        Offer(
            offer_id=12,
            name="Duo A+B",
            price_per_unit=Decimal("10"),
            split_kind="copy",
            split_partner=57,
            split_role="original",
            split_pending=True,
            split_box_ids=["b1", "b2"],
        )
    )

    for offer in (db.get_offer(12), next(o for o in db.list_offers() if o.offer_id == 12)):
        assert offer.split_kind == "copy"
        assert offer.split_partner == 57
        assert type(offer.split_partner) is int
        assert offer.split_role == "original"
        assert offer.split_pending is True
        assert offer.split_box_ids == ["b1", "b2"]


def test_an_offer_stored_without_the_fields_reads_as_not_split(db, dynamodb):
    dynamodb.Table("ubbc-bot-test-offers").put_item(
        Item={"offer_id": 3, "name": "Oud", "price_per_unit": Decimal("2"), "status": "active"}
    )

    for offer in (db.get_offer(3), next(o for o in db.list_offers() if o.offer_id == 3)):
        assert offer.split_kind is None
        assert offer.split_partner is None
        assert offer.split_role is None
        assert offer.split_pending is False
        assert offer.split_box_ids == []


def test_the_fields_can_be_updated_and_cleared(db):
    db.create_offer(Offer(offer_id=12, name="Duo", split_pending=True, split_box_ids=["b1"]))

    assert db.update_offer(12, {"split_pending": False, "split_box_ids": []})

    offer = db.get_offer(12)
    assert offer.split_pending is False
    assert offer.split_box_ids == []
