#!/usr/bin/env python3
"""
Rename a supplier, and every offer that points to it.

Offers point to their supplier by its short name (offer.supplier_name), not by supplier_id, so /update_supplier_name
alone would leave the offers of the old name without a supplier. This script changes both.

Usage:
    python scripts/rename_supplier.py <test|prod> <old_name> <new_name> [--full-name TEXT] [--contact EMAIL] [--yes]

Example:
    python scripts/rename_supplier.py prod HS BTC --full-name "Beer Trading Company" \\
        --contact info@beertradingcompany.nl

It lists what it will change and asks for "yes" (skip with --yes). The offers are renamed first and the supplier
last, each offer only while it still has the old name: a run that stopped halfway can be run again.
"""

import argparse
import sys
from dataclasses import dataclass, field

import boto3
from boto3.dynamodb.conditions import Attr

MAX_NAME_LENGTH = 100


def scan_all(table, **kwargs) -> list[dict]:
    response = table.scan(**kwargs)
    items = response.get("Items", [])
    while "LastEvaluatedKey" in response:
        response = table.scan(**kwargs, ExclusiveStartKey=response["LastEvaluatedKey"])
        items.extend(response.get("Items", []))
    return items


@dataclass
class Plan:
    supplier: dict
    offers: list[dict] = field(default_factory=list)
    supplier_updates: dict = field(default_factory=dict)


class RenameError(Exception):
    pass


def check_text(label: str, value: str) -> str:
    value = value.strip()
    if not value:
        raise RenameError(f"{label} is empty")
    if len(value) > MAX_NAME_LENGTH or "<" in value or ">" in value:
        raise RenameError(f"{label} is longer than {MAX_NAME_LENGTH} characters or contains < or >")
    return value


def make_plan(
    suppliers_table, offers_table, old_name: str, new_name: str, full_name: str | None, contact: str | None
) -> Plan:
    old_name = old_name.strip()
    new_name = check_text("The new name", new_name)
    suppliers = scan_all(suppliers_table)

    matches = [s for s in suppliers if s.get("name", "").strip() == old_name]
    if len(matches) != 1:
        raise RenameError(f"{len(matches)} suppliers are named {old_name!r}; expected exactly one")
    supplier = matches[0]
    if new_name != old_name and any(s.get("name", "").strip() == new_name for s in suppliers):
        raise RenameError(f"another supplier is already named {new_name!r}")

    updates: dict = {"name": new_name}
    if full_name is not None:
        updates["full_name"] = check_text("The full name", full_name)
    if contact is not None:
        contact = contact.strip()
        if "@" not in contact or "." not in contact:
            raise RenameError(f"{contact!r} is not an email address")
        updates["contact_email"] = contact
    updates = {key: value for key, value in updates.items() if supplier.get(key) != value}

    offers = [o for o in scan_all(offers_table) if o.get("supplier_name", "").strip() == old_name]
    if new_name == old_name:
        offers = []
    return Plan(supplier=supplier, offers=sorted(offers, key=lambda o: int(o["offer_id"])), supplier_updates=updates)


def describe(plan: Plan, old_name: str) -> str:
    lines = [f"Supplier {plan.supplier['supplier_id']} ({old_name}):"]
    if not plan.supplier_updates:
        lines.append("  nothing to change")
    for key, value in plan.supplier_updates.items():
        lines.append(f"  {key}: {plan.supplier.get(key)!r} -> {value!r}")
    lines.append(f"Offers with supplier {old_name!r}: {len(plan.offers)}")
    for offer in plan.offers:
        lines.append(f"  {int(offer['offer_id']):<6} {offer.get('status', '?'):<12} {offer.get('name', '?')}")
    return "\n".join(lines)


def apply(plan: Plan, suppliers_table, offers_table) -> tuple[int, int]:
    """Rename the offers, then the supplier. Returns (offers renamed, offers skipped because they changed)."""
    new_name = plan.supplier_updates.get("name", plan.supplier.get("name"))
    renamed = skipped = 0
    for offer in plan.offers:
        try:
            offers_table.update_item(
                Key={"offer_id": offer["offer_id"]},
                UpdateExpression="SET supplier_name = :new",
                ConditionExpression=Attr("supplier_name").eq(offer["supplier_name"]),
                ExpressionAttributeValues={":new": new_name},
            )
            renamed += 1
        except offers_table.meta.client.exceptions.ConditionalCheckFailedException:
            skipped += 1

    if plan.supplier_updates:
        # Own placeholders, not boto3's Attr(): its #n0 and :v0 would clash with these
        names = {"#old": "name"} | {f"#field{i}": key for i, key in enumerate(plan.supplier_updates)}
        values = {":old": plan.supplier["name"]} | {
            f":value{i}": value for i, value in enumerate(plan.supplier_updates.values())
        }
        suppliers_table.update_item(
            Key={"supplier_id": plan.supplier["supplier_id"]},
            UpdateExpression="SET " + ", ".join(f"#field{i} = :value{i}" for i in range(len(plan.supplier_updates))),
            ConditionExpression="#old = :old",
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=values,
        )
    return renamed, skipped


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Rename a supplier and the offers that point to it.")
    parser.add_argument("environment", choices=["test", "prod"])
    parser.add_argument("old_name")
    parser.add_argument("new_name")
    parser.add_argument("--full-name")
    parser.add_argument("--contact")
    parser.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    args = parser.parse_args(argv)

    dynamodb = boto3.resource("dynamodb")
    prefix = f"ubbc-bot-{args.environment}"
    suppliers_table = dynamodb.Table(f"{prefix}-suppliers")
    offers_table = dynamodb.Table(f"{prefix}-offers")

    try:
        plan = make_plan(suppliers_table, offers_table, args.old_name, args.new_name, args.full_name, args.contact)
    except RenameError as error:
        print(f"Error: {error}")
        return 1

    print(f"Environment: {args.environment}")
    print(describe(plan, args.old_name))
    if not plan.supplier_updates and not plan.offers:
        print("Nothing to do")
        return 0
    if not args.yes and input("Continue? (yes/no): ").strip().lower() != "yes":
        print("Aborted")
        return 0

    renamed, skipped = apply(plan, suppliers_table, offers_table)
    print(
        f"Renamed {renamed}/{len(plan.offers)} offers" + (f" ({skipped} changed meanwhile, skipped)" if skipped else "")
    )
    if plan.supplier_updates:
        print("Supplier updated")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
