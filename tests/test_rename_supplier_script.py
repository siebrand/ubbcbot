"""scripts/rename_supplier.py renames a supplier and the offers that point to it by name (mocked DynamoDB)."""

import os
import sys
from decimal import Decimal

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import rename_supplier  # noqa: E402

from models.entities import Offer, Supplier  # noqa: E402
from services.database import DynamoDBService  # noqa: E402


@pytest.fixture
def db(dynamodb):
    service = DynamoDBService()
    service.create_supplier(Supplier(supplier_id="hs", name="HS", full_name="Hop Shop", contact_email="old@hs.nl"))
    service.create_supplier(Supplier(supplier_id="ot", name="OT", full_name="Other"))
    for offer_id, supplier in [(1, "HS"), (2, "OT"), (3, "HS"), (4, "HS ")]:
        service.create_offer(
            Offer(offer_id=offer_id, supplier_name=supplier, name=f"Bier {offer_id}", price_per_unit=Decimal("2"))
        )
    return service


def run(*args: str) -> int:
    return rename_supplier.main(["test", *args, "--yes"])


def test_the_supplier_and_its_offers_are_renamed(db, capsys):
    assert run("HS", "BTC", "--full-name", "Beer Trading Company", "--contact", "info@beertradingcompany.nl") == 0

    supplier = db.get_supplier("hs")
    assert (supplier.name, supplier.full_name, supplier.contact_email) == (
        "BTC",
        "Beer Trading Company",
        "info@beertradingcompany.nl",
    )
    assert [db.get_offer(i).supplier_name for i in (1, 2, 3, 4)] == ["BTC", "OT", "BTC", "BTC"]
    assert db.get_supplier("ot").name == "OT"
    assert "Renamed 3/3 offers" in capsys.readouterr().out


def test_without_options_only_the_name_changes(db):
    run("HS", "BTC")

    supplier = db.get_supplier("hs")
    assert (supplier.name, supplier.full_name, supplier.contact_email) == ("BTC", "Hop Shop", "old@hs.nl")


def test_a_second_run_after_a_stop_halfway_finishes_the_job(db):
    db.update_offer(1, {"supplier_name": "BTC"})  # the first run renamed one offer, then stopped

    run("HS", "BTC")

    assert [db.get_offer(i).supplier_name for i in (1, 3, 4)] == ["BTC", "BTC", "BTC"]
    assert db.get_supplier("hs").name == "BTC"


@pytest.mark.parametrize(
    "args, error",
    [
        (("XX", "BTC"), "0 suppliers are named 'XX'"),
        (("HS", "OT"), "another supplier is already named 'OT'"),
        (("HS", "<b>"), "contains < or >"),
        (("HS", "BTC", "--contact", "nope"), "is not an email address"),
    ],
)
def test_nothing_changes_on_an_error(db, capsys, args, error):
    assert run(*args) == 1

    assert error in capsys.readouterr().out
    assert db.get_supplier("hs").name == "HS"
    assert db.get_offer(1).supplier_name == "HS"


def test_without_yes_it_asks_and_stops_on_no(db, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda prompt: "no")

    assert rename_supplier.main(["test", "HS", "BTC"]) == 0

    out = capsys.readouterr().out
    assert "1      draft" in out and "Aborted" in out
    assert db.get_supplier("hs").name == "HS"


def test_an_offer_changed_meanwhile_is_skipped(db):
    plan = rename_supplier.make_plan(db.supplier_repo.table, db.offer_repo.table, "HS", "BTC", None, None)
    db.update_offer(3, {"supplier_name": "OT"})

    renamed, skipped = rename_supplier.apply(plan, db.supplier_repo.table, db.offer_repo.table)

    assert (renamed, skipped) == (2, 1)
    assert db.get_offer(3).supplier_name == "OT"
