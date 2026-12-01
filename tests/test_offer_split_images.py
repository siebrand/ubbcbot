"""Copying the images of an offer for the copy of a split (offer-split-design.md, OS-7; D9): the copy gets its own
objects under its own prefix, so removing the images of one offer leaves the other intact"""

from decimal import Decimal

import boto3
import pytest
from moto import mock_aws

from models.entities import Offer
from services.database import DynamoDBService
from services.image_store import ImageStore
from services.offer_cache import OfferCache

BUCKET = "ubbc-bot-test-images"
URL = f"https://{BUCKET}.s3.amazonaws.com"


@pytest.fixture
def store(aws_credentials):
    with mock_aws():
        s3 = boto3.client("s3", region_name="eu-west-1")
        s3.create_bucket(Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": "eu-west-1"})
        yield ImageStore(s3=s3, bucket=BUCKET)


def keys(store) -> list[str]:
    return sorted(o["Key"] for o in store.s3.list_objects_v2(Bucket=BUCKET).get("Contents", []))


def body(store, key) -> bytes:
    return store.s3.get_object(Bucket=BUCKET, Key=key)["Body"].read()


class TestTheStore:
    def test_each_image_is_copied_under_the_prefix_of_the_copy(self, store):
        first = store.upload(b"one", "a.jpg", 12)
        second = store.upload(b"two", "b.jpg", 12)

        assert store.copy_offer_images([first, second], 12, 57) == [f"{URL}/offers/57/a.jpg", f"{URL}/offers/57/b.jpg"]

        assert keys(store) == ["offers/12/a.jpg", "offers/12/b.jpg", "offers/57/a.jpg", "offers/57/b.jpg"]
        assert body(store, "offers/57/b.jpg") == b"two"

    def test_removing_the_images_of_the_original_leaves_the_copy_intact(self, store):
        urls = store.copy_offer_images([store.upload(b"one", "a.jpg", 12)], 12, 57)

        assert store.delete_offer_images(12) is True

        assert keys(store) == ["offers/57/a.jpg"]
        assert store.presigned_url(urls[0]) is not None

    def test_an_image_under_another_prefix_is_copied_by_its_name(self, store):
        other = store.upload(b"x", "c.jpg", 3)

        assert store.copy_offer_images([other], 12, 57) == [f"{URL}/offers/57/c.jpg"]

    def test_a_url_that_is_not_ours_is_left_out(self, store):
        assert store.copy_offer_images(["https://evil.example/offers/12/a.jpg"], 12, 57) == []

    def test_a_missing_object_fails_the_copy(self, store):
        assert store.copy_offer_images([f"{URL}/offers/12/gone.jpg"], 12, 57) is None

    def test_without_images_nothing_happens(self, store):
        assert store.copy_offer_images([], 12, 57) == []
        assert keys(store) == []


class TestTheDatabase:
    @pytest.fixture
    def db(self, dynamodb, store):
        OfferCache.invalidate_cache()
        service = DynamoDBService()
        service.images = store
        yield service
        OfferCache.invalidate_cache()

    def test_the_copy_points_at_its_own_images(self, db, store):
        url = store.upload(b"one", "a.jpg", 12)
        db.create_offer(Offer(offer_id=12, name="Duo", price_per_unit=Decimal("10"), images=[url]))
        db.create_offer(Offer(offer_id=57, name="Duo", price_per_unit=Decimal("10")))

        assert db.copy_split_images(db.get_offer(12), 57) is True

        assert db.get_offer(57).images == [f"{URL}/offers/57/a.jpg"]
        assert db.get_offer(12).images == [url]

    def test_a_failed_copy_leaves_the_copy_without_images(self, db):
        db.create_offer(Offer(offer_id=12, name="Duo", images=[f"{URL}/offers/12/gone.jpg"]))
        db.create_offer(Offer(offer_id=57, name="Duo"))

        assert db.copy_split_images(db.get_offer(12), 57) is False

        assert db.get_offer(57).images == []

    def test_an_original_without_images(self, db):
        db.create_offer(Offer(offer_id=12, name="Duo"))
        db.create_offer(Offer(offer_id=57, name="Duo"))

        assert db.copy_split_images(db.get_offer(12), 57) is True
        assert db.get_offer(57).images == []
