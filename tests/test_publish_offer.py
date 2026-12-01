"""/publish_offer: a draft is published once, also when two publishes race (a double tap)"""

from decimal import Decimal
from unittest.mock import patch

import pytest
from conftest import FAKE_TOKEN

from handlers.admin.offer_commands import OfferCommands
from models.entities import Customer, Offer, OfferStatus
from services.database import DynamoDBService
from services.offer_cache import OfferCache

ADMIN_ID = 1000


@pytest.fixture
def db(dynamodb):
    OfferCache.invalidate_cache()
    yield DynamoDBService()
    OfferCache.invalidate_cache()


@pytest.fixture
def handler(db):
    handler = OfferCommands(db, ADMIN_ID, "test", FAKE_TOKEN)
    with (
        patch.object(handler, "_send_message", return_value={"success": True, "message_id": 1}),
        patch.object(handler, "_announce_offer") as announce,
    ):
        handler.announce = announce
        yield handler


@pytest.fixture
def draft(db):
    db.create_customer(Customer(telegram_user_id=ADMIN_ID, first_name="Admin", authorization_status="approved"))
    offer = Offer(
        supplier_name="Wholesaler",
        name="Brewery Beer (IPA) 33cl",
        price_per_unit=Decimal("4.00"),
        wholesale_box_size=24,
        status=OfferStatus.DRAFT.value,
    )
    db.create_offer(offer)
    return offer


def test_a_draft_is_published(db, handler, draft):
    result = handler.handle_publish_offer(ADMIN_ID, [str(draft.offer_id)])

    assert result == {"status": "success"}
    assert db.get_offer(draft.offer_id).status == OfferStatus.ACTIVE.value
    assert len(db.get_boxes_by_offer(draft.offer_id)) == 1
    handler.announce.assert_called_once()


def test_a_published_offer_has_one_empty_box_and_no_orders(db, handler, draft):
    """The admin has a customer record, but publishing orders nothing for them"""
    handler.handle_publish_offer(ADMIN_ID, [str(draft.offer_id)])

    [box] = db.get_boxes_by_offer(draft.offer_id)
    assert (box.current_quantity, box.status) == (0, "open")
    assert db.get_orders_by_offer(draft.offer_id) == []


def test_a_second_publish_does_nothing(db, handler, draft):
    handler.handle_publish_offer(ADMIN_ID, [str(draft.offer_id)])
    handler.announce.reset_mock()

    result = handler.handle_publish_offer(ADMIN_ID, [str(draft.offer_id)])

    assert result == {"status": "already_published"}
    assert len(db.get_boxes_by_offer(draft.offer_id)) == 1
    handler.announce.assert_not_called()


def test_a_second_publish_that_already_read_the_draft_does_nothing(db, handler, draft):
    """Both taps read the draft before either writes: only the first write wins"""
    stale_draft = db.get_offer(draft.offer_id)
    handler.handle_publish_offer(ADMIN_ID, [str(draft.offer_id)])
    handler.announce.reset_mock()
    handler._send_message.reset_mock()

    with patch.object(db, "get_offer", return_value=stale_draft):
        result = handler.handle_publish_offer(ADMIN_ID, [str(draft.offer_id)])

    assert result == {"status": "already_published"}
    assert len(db.get_boxes_by_offer(draft.offer_id)) == 1
    handler.announce.assert_not_called()
    handler._send_message.assert_not_called()


def test_the_conditional_write_only_publishes_a_draft(db, draft):
    assert db.publish_draft_offer(draft.offer_id) is True
    assert db.publish_draft_offer(draft.offer_id) is False
    assert db.get_offer(draft.offer_id).status == OfferStatus.ACTIVE.value


def test_a_failed_write_is_reported(db, handler, draft):
    with patch.object(db, "publish_draft_offer", return_value=None):
        result = handler.handle_publish_offer(ADMIN_ID, [str(draft.offer_id)])

    assert result == {"status": "error"}
    assert db.get_boxes_by_offer(draft.offer_id) == []
    handler.announce.assert_not_called()


def test_a_write_error_other_than_the_condition_returns_none(db, draft):
    from botocore.exceptions import ClientError

    error = ClientError({"Error": {"Code": "InternalServerError", "Message": "boom"}}, "UpdateItem")
    with patch.object(db.offer_repo.table, "update_item", side_effect=error):
        assert db.publish_draft_offer(draft.offer_id) is None
    with patch.object(db.offer_repo.table, "update_item", side_effect=RuntimeError):
        assert db.publish_draft_offer(draft.offer_id) is None
