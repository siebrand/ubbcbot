"""What the group and the subscribers get when an offer is announced: images, text, buttons and the way it is sent.

Tracking of the sent messages (for later edits) is in test_notification_tracking.py.
"""

import json
from decimal import Decimal
from unittest.mock import Mock, create_autospec, patch

import pytest

from handlers.admin.offer.notifications import NotificationHandler
from models.entities import AuthorizationStatus, Box, Customer, Offer, OfferStatus, Order, OrderStatus
from services.database import DynamoDBService

S3_URL = "https://bucket.s3.eu-north-1.amazonaws.com/offers/1.jpg"
PRESIGNED = "https://signed.example/1.jpg"
OTHER_URL = "https://example.com/2.jpg"
GROUP_ID = -100


@pytest.fixture
def offer():
    return Offer(
        offer_id=42,
        name="Tripel",
        description="Strong golden ale",
        price_per_unit=Decimal("4.5"),
        status=OfferStatus.ACTIVE.value,
    )


@pytest.fixture
def db():
    db = create_autospec(DynamoDBService, instance=True)
    db.get_presigned_url.return_value = PRESIGNED
    return db


@pytest.fixture
def handler(db):
    handler = NotificationHandler(db, admin_user_id=1, environment="test", telegram_token="t")
    handler._get_bot_username = Mock(return_value="ubbc_test_bot")
    handler._send_photo = Mock()
    handler._send_media_group = Mock()
    handler._t = Mock(side_effect=lambda key, *args, **params: f"{key}:{params}" if params else key)
    handler._send_message = Mock(return_value={"success": True, "message_id": 555})
    return handler


def subscriber(telegram_id, subscribed=True):
    return Customer(
        telegram_user_id=telegram_id,
        customer_id=f"c-{telegram_id}",
        subscribed_to_offers=subscribed,
        authorization_status=AuthorizationStatus.APPROVED.value,
    )


def message_sent(handler) -> tuple[int, str, dict]:
    call = handler._send_message.call_args
    return call.args[0], call.args[1], call.kwargs


def callbacks(markup) -> list[str]:
    return [button["callback_data"] for row in markup["inline_keyboard"] for button in row]


class TestGroupAnnouncement:
    def test_the_text_links_to_the_offer_with_name_price_and_description(self, handler, offer):
        handler._send_rich_offer_message(GROUP_ID, offer, force_group=True)

        chat, message, options = message_sent(handler)
        assert chat == GROUP_ID
        assert message == (
            "<b><a href='https://t.me/ubbc_test_bot?start=view_offer_42'>42</a>. Tripel €4.50</b>\n\n"
            "Strong golden ale\n"
        )
        assert options["parse_mode"] == "HTML"
        assert options["force_group"] is True

    def test_the_order_buttons_are_for_this_offer(self, handler, offer):
        handler._send_rich_offer_message(GROUP_ID, offer)

        assert callbacks(message_sent(handler)[2]["reply_markup"]) == ["order_42_1", "order_42_2"]

    @pytest.mark.parametrize("options", [{"preview": True}, {"include_buttons": False}])
    def test_a_preview_or_an_announcement_without_buttons_has_none(self, handler, offer, options):
        handler._send_rich_offer_message(GROUP_ID, offer, **options)

        assert message_sent(handler)[2]["reply_markup"] is None

    def test_the_units_left_are_added_when_known(self, handler, offer):
        handler._send_rich_offer_message(GROUP_ID, offer, available=3)

        assert "announcement_units_left:{'force_group_lang': True, 'count': 3}" in message_sent(handler)[1]

    @pytest.mark.parametrize("available", [None, 0])
    def test_no_units_line_without_a_count(self, handler, offer, available):
        handler._send_rich_offer_message(GROUP_ID, offer, available=available)

        assert "announcement_units_left" not in message_sent(handler)[1]


class TestImages:
    def test_one_image_is_sent_as_a_photo(self, handler, offer):
        offer.images = [OTHER_URL]

        handler._send_rich_offer_message(GROUP_ID, offer, force_group=True)

        handler._send_photo.assert_called_once_with(GROUP_ID, OTHER_URL, force_group=True)
        handler._send_media_group.assert_not_called()

    def test_several_images_are_sent_as_one_media_group(self, handler, offer):
        offer.images = [OTHER_URL, "https://example.com/3.jpg"]

        handler._send_rich_offer_message(GROUP_ID, offer)

        handler._send_media_group.assert_called_once_with(
            GROUP_ID,
            [{"type": "photo", "media": OTHER_URL}, {"type": "photo", "media": "https://example.com/3.jpg"}],
            force_group=False,
        )
        handler._send_photo.assert_not_called()

    def test_an_s3_image_is_sent_with_its_presigned_url(self, handler, db, offer):
        offer.images = [S3_URL]

        handler._send_rich_offer_message(GROUP_ID, offer)

        db.get_presigned_url.assert_called_once_with(S3_URL)
        handler._send_photo.assert_called_once_with(GROUP_ID, PRESIGNED, force_group=False)

    def test_an_s3_image_that_cannot_be_signed_is_sent_as_it_is(self, handler, db, offer):
        db.get_presigned_url.return_value = None
        offer.images = [S3_URL]

        handler._send_rich_offer_message(GROUP_ID, offer)

        handler._send_photo.assert_called_once_with(GROUP_ID, S3_URL, force_group=False)

    def test_an_image_that_fails_is_skipped_and_the_text_is_still_sent(self, handler, db, offer):
        db.get_presigned_url.side_effect = RuntimeError("S3 down")
        offer.images = [S3_URL, OTHER_URL]

        handler._send_rich_offer_message(GROUP_ID, offer)

        handler._send_photo.assert_called_once_with(GROUP_ID, OTHER_URL, force_group=False)
        handler._send_message.assert_called_once()

    def test_at_most_ten_images_are_sent(self, handler, offer):
        offer.images = [f"https://example.com/{i}.jpg" for i in range(12)]

        handler._send_rich_offer_message(GROUP_ID, offer)

        assert len(handler._send_media_group.call_args.args[1]) == 10


class TestCapacityInfo:
    def test_only_pending_and_ordered_orders_count_against_the_capacity(self, handler, db):
        db.get_boxes_by_offer.return_value = [Box(max_capacity=12), Box(max_capacity=12)]
        db.get_orders_by_offer.return_value = [
            Order(quantity=2, status=OrderStatus.PENDING.value),
            Order(quantity=3, status=OrderStatus.ORDERED.value),
            Order(quantity=6, status=OrderStatus.CANCELLED.value),
            Order(quantity=4, status=OrderStatus.COMPLETED.value),
        ]

        assert handler._get_offer_capacity_info(42) == (5, 24)


class TestSubscribers:
    @pytest.fixture(autouse=True)
    def no_shuffle_cost(self):
        with patch("random.shuffle"):
            yield

    def approved(self, db, subscribers):
        db.get_customers_by_status.return_value = subscribers

    def test_nobody_is_messaged_without_subscribers(self, handler, db, offer):
        self.approved(db, [subscriber(1, subscribed=False)])

        with patch("boto3.client") as boto_client:
            handler._notify_subscribers_rich(offer)

        handler._send_message.assert_not_called()
        boto_client.assert_not_called()
        db.get_customers_by_status.assert_called_once_with(AuthorizationStatus.APPROVED.value)

    def test_a_small_list_is_messaged_directly_and_only_the_subscribed(self, handler, db, offer):
        db.get_boxes_by_offer.return_value = [Box(max_capacity=12)]
        db.get_orders_by_offer.return_value = [Order(quantity=5, status=OrderStatus.ORDERED.value)]
        self.approved(db, [subscriber(1), subscriber(2, subscribed=False), subscriber(3)])

        handler._notify_subscribers_rich(offer)

        assert [call.args[0] for call in handler._send_message.call_args_list] == [1, 3]
        message = handler._send_message.call_args.args[1]
        assert "Tripel €4.50  (7/12)" in message

    def test_one_failing_subscriber_does_not_stop_the_others(self, handler, db, offer):
        db.get_boxes_by_offer.return_value = []
        db.get_orders_by_offer.return_value = []
        self.approved(db, [subscriber(1), subscriber(2)])
        handler._send_message.side_effect = [RuntimeError("blocked"), {"success": True, "message_id": 1}]

        handler._notify_subscribers_rich(offer)

        assert handler._send_message.call_count == 2

    def test_a_large_list_goes_to_the_sender_lambda_in_one_async_call(self, handler, db, offer, monkeypatch):
        monkeypatch.setenv("ENVIRONMENT", "test")
        monkeypatch.delenv("NOTIFICATION_LAMBDA_NAME", raising=False)
        self.approved(db, [subscriber(i) for i in range(11)])

        with patch("boto3.client") as boto_client:
            handler._notify_subscribers_rich(offer)

        invoke = boto_client.return_value.invoke
        invoke.assert_called_once()
        assert invoke.call_args.kwargs["FunctionName"] == "ubbc-bot-test-notification-sender"
        assert invoke.call_args.kwargs["InvocationType"] == "Event"
        assert json.loads(invoke.call_args.kwargs["Payload"]) == {"offer_id": 42, "environment": "test"}
        handler._send_message.assert_not_called()

    def test_the_lambda_name_can_be_set(self, handler, db, offer, monkeypatch):
        monkeypatch.setenv("NOTIFICATION_LAMBDA_NAME", "my-sender")
        self.approved(db, [subscriber(i) for i in range(11)])

        with patch("boto3.client") as boto_client:
            handler._notify_subscribers_rich(offer)

        assert boto_client.return_value.invoke.call_args.kwargs["FunctionName"] == "my-sender"

    def test_when_the_lambda_fails_the_first_15_get_a_simple_message(self, handler, db, offer, caplog):
        self.approved(db, [subscriber(i) for i in range(20)])

        with patch("boto3.client", side_effect=RuntimeError("no lambda")):
            handler._notify_subscribers_rich(offer)

        assert [call.args[0] for call in handler._send_message.call_args_list] == list(range(15))
        assert "order_with_command" in handler._send_message.call_args.args[1]
        assert "5 subscribers not notified for offer 42" in caplog.text
        handler._send_photo.assert_not_called()


class TestSimpleNotification:
    def test_it_has_the_order_command_and_buttons(self, handler, offer):
        handler._send_simple_offer_notification(7, offer)

        chat, message, options = message_sent(handler)
        assert chat == 7
        assert message.startswith(
            "<b><a href='https://t.me/ubbc_test_bot?start=view_offer_42'>42</a>. Tripel €4.50 </b>"
        )
        assert "order_with_command:{'offer_id': 42}" in message
        assert callbacks(options["reply_markup"]) == ["order_42_1", "order_42_2"]


class TestTrackingFailure:
    def test_a_failing_tracking_write_does_not_break_the_announcement(self, handler, db, offer):
        db.create_notification_message.side_effect = RuntimeError("table gone")

        handler._send_rich_offer_message(GROUP_ID, offer)

        handler._send_message.assert_called_once()
