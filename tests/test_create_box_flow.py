"""/create_box against the (mocked) database: a box is added to the offer, and a sold out offer becomes active."""

from decimal import Decimal
from unittest.mock import Mock

import pytest

from handlers.admin.offer.boxes import BoxManagementHandler
from models.entities import Offer, OfferStatus
from services.database import DynamoDBService
from services.user_cache import UserCache
from tests.constants import ADMIN_ID

OFFER_ID = 7


@pytest.fixture
def db(dynamodb):
    UserCache.invalidate_cache()
    yield DynamoDBService()
    UserCache.invalidate_cache()


@pytest.fixture
def handler(db):
    handler = BoxManagementHandler(db, ADMIN_ID, "prod", "token")
    handler._send_message = Mock(return_value={"success": True})
    handler.sync_offer_messages = Mock()
    return handler


def offer(db, status):
    assert db.create_offer(
        Offer(
            offer_id=OFFER_ID,
            name="Pils",
            price_per_unit=Decimal("2.50"),
            wholesale_box_size=12,
            status=status.value,
        )
    )


@pytest.mark.parametrize("status", [OfferStatus.ACTIVE, OfferStatus.DRAFT])
def test_a_box_is_added_and_the_status_stays(db, handler, status):
    offer(db, status)

    result = handler.handle_create_box(ADMIN_ID, [str(OFFER_ID)])

    assert result == {"status": "success"}
    boxes = db.get_boxes_by_offer(OFFER_ID)
    assert [(box.max_capacity, box.current_quantity) for box in boxes] == [(12, 0)]
    assert db.get_offer(OFFER_ID).status == status.value
    handler.sync_offer_messages.assert_not_called()


def test_a_sold_out_offer_becomes_active_and_its_announcements_are_synced(db, handler):
    offer(db, OfferStatus.SOLD_OUT)

    result = handler.handle_create_box(ADMIN_ID, [str(OFFER_ID)])

    assert result == {"status": "success"}
    assert len(db.get_boxes_by_offer(OFFER_ID)) == 1
    assert db.get_offer(OFFER_ID).status == OfferStatus.ACTIVE.value
    handler.sync_offer_messages.assert_called_once_with(OFFER_ID)


def test_an_unknown_offer_gets_no_box(db, handler):
    result = handler.handle_create_box(ADMIN_ID, ["99"])

    assert result == {"status": "offer_not_found"}
    assert db.get_boxes_by_offer(99) == []


def test_an_offer_id_that_is_not_a_number_is_refused(db, handler):
    result = handler.handle_create_box(ADMIN_ID, ["pils"])

    assert result == {"status": "invalid_format"}
