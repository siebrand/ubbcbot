"""BIN rules are stored per rule and found per customer"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest

from models.entities import BinRule
from services.database import DynamoDBService


@pytest.fixture
def db(dynamodb):
    return DynamoDBService()


def make_rule(customer_id="c1", age=0, **fields) -> BinRule:
    return BinRule(
        customer_id=customer_id,
        words=["kromme", "haring"],
        created_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(days=age),
        **fields,
    )


def test_a_rule_is_stored_with_every_field(db):
    rule = BinRule(
        customer_id="c1",
        words=["folkingebrew"],
        sizes=["2x33cl"],
        styles=["*ipa"],
        exclude=["bipa", "75cl"],
        max_price=Decimal("12.50"),
        quantity=2,
        text="2x folkingebrew 2x33cl style:*ipa not:bipa,75cl price:12.50",
        note="PM 2026-11-30",
        created_by="admin",
    )

    assert db.create_bin_rule(rule) is True

    assert db.get_bin_rule(rule.rule_id) == rule


def test_empty_parts_and_no_price_or_note(db):
    rule = BinRule(customer_id="c1", styles=["ipa"], text="style:ipa")
    db.create_bin_rule(rule)

    stored = db.get_bin_rule(rule.rule_id)

    assert stored == rule
    assert (stored.words, stored.max_price, stored.note, stored.quantity) == ([], None, None, 1)


def test_an_unknown_rule(db):
    assert db.get_bin_rule("nope") is None


def test_list_by_customer_oldest_first(db):
    newer, older, other = make_rule("c1", age=5), make_rule("c1", age=1), make_rule("c2", age=0)
    for rule in (newer, older, other):
        db.create_bin_rule(rule)

    assert [r.rule_id for r in db.list_bin_rules_by_customer("c1")] == [older.rule_id, newer.rule_id]
    assert db.list_bin_rules_by_customer("c3") == []


def test_list_all_oldest_first(db):
    rules = [make_rule("c1", age=3), make_rule("c2", age=1), make_rule("c3", age=2)]
    for rule in rules:
        db.create_bin_rule(rule)

    assert [r.customer_id for r in db.list_bin_rules()] == ["c2", "c3", "c1"]


def test_delete(db):
    keep, remove = make_rule(age=1), make_rule(age=2)
    db.create_bin_rule(keep)
    db.create_bin_rule(remove)

    assert db.delete_bin_rule(remove.rule_id) is True

    assert db.get_bin_rule(remove.rule_id) is None
    assert [r.rule_id for r in db.list_bin_rules()] == [keep.rule_id]


def test_delete_all_of_a_customer(db):
    mine = [make_rule("c1", age=1), make_rule("c1", age=2)]
    theirs = make_rule("c2")
    for rule in (*mine, theirs):
        db.create_bin_rule(rule)

    assert db.delete_bin_rules_by_customer("c1") is True

    assert db.list_bin_rules_by_customer("c1") == []
    assert [r.rule_id for r in db.list_bin_rules()] == [theirs.rule_id]
    assert db.delete_bin_rules_by_customer("nobody") is True


class TestFailures:
    """A failed read is None, not an empty list: publishing must not mistake it for no rules"""

    def fail(self, db, method):
        return patch.object(db.bin_rule_repo.table, method, side_effect=RuntimeError("boom"))

    def test_list_all(self, db):
        with self.fail(db, "scan"):
            assert db.list_bin_rules() is None

    def test_list_by_customer(self, db):
        with self.fail(db, "query"):
            assert db.list_bin_rules_by_customer("c1") is None

    def test_get(self, db):
        with self.fail(db, "get_item"):
            assert db.get_bin_rule("r") is None

    def test_create(self, db):
        with self.fail(db, "put_item"):
            assert db.create_bin_rule(make_rule()) is False

    def test_delete(self, db):
        with self.fail(db, "delete_item"):
            assert db.delete_bin_rule("r") is False

    def test_delete_all_of_a_customer(self, db):
        db.create_bin_rule(make_rule("c1"))
        with self.fail(db, "delete_item"):
            assert db.delete_bin_rules_by_customer("c1") is False
        with self.fail(db, "query"):
            assert db.delete_bin_rules_by_customer("c1") is False
