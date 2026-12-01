#!/usr/bin/env python3
"""
One-off announcement of BIN to every customer who has BIN rules (after the hand-kept list was turned into rules).

Each approved customer with at least one rule gets one message from the bot, in Dutch: what BIN is, their own rules
(with the admin's notes) and the request to check them. The admin gets a copy of every message, headed with the
customer's name. Guests (no Telegram) and customers who are not approved get nothing; they are counted at the end.

Safety:
  - Dry run by default: prints how many messages would go out, and the message of the first customer with the names
    and rules replaced, so no personal data is printed.
  - --preview sends only the admin copies (check them in Telegram), --send sends to the customers too.
  - Run it once: a second --send sends everything again.

Usage:
    ADMIN_USER_ID=<id> python scripts/announce_bin.py <test|prod> --help-url <BinHelpUrl> [--preview | --send]

The help URL is the BinHelpUrl output of the stack. The bot token is read from SSM
(/ubbc-bot/<env>/telegram-bot-token), so the AWS credentials of the environment are needed.
"""

import argparse
import html
import os
import sys
import time
from datetime import datetime

import boto3
import requests

# Telegram: about 30 messages a second in total, and no more than about one a second to the same chat. Every customer
# message comes with a copy to the admin, so the admin's chat sets the pace: one pair per PAUSE_SECONDS.
PAUSE_SECONDS = 1.1
MAX_RETRIES = 3  # on 429 Too Many Requests, wait the retry_after that Telegram gives and try again

MESSAGE = "\n\n".join(
    [
        "🛒 <b>Nieuw: BIN (buy it now)</b>",
        "{greeting} De UBBC Bot kan nu automatisch voor je bestellen. Met BIN leg je vast welke bieren je altijd "
        "wilt hebben. Verschijnt er een aanbieding die past, dan bestelt de bot die direct voor je, nog voordat de "
        "aanbieding in de groep komt.",
        "Je stond op de lijst die de beheerder tot nu toe bijhield. Die lijst is omgezet naar BIN-regels. Dit zijn "
        "jouw regels:",
        "{rules}",
        "<b>Kijk ze even na.</b> Een match is een aankoop en BIN-bestellingen zijn definitief. Klopt er iets niet, "
        "verwijder de regel dan met /bin en voeg een betere toe met /bin_add. Een regel koopt hoogstens 3 per "
        "aanbieding.",
        "Vind je het lastig om je BIN-regels zelf bij te houden? @siebrand helpt je graag en stelt ze voor je in.",
        "Hoe BIN werkt, met voorbeelden: /bin_help of {help_url}",
    ]
)

ADMIN_COPY = "📋 <b>Kopie aan {name}</b>\n\n{message}"


def rule_lines(rules: list[dict]) -> str:
    """The customer's rules, oldest first, as in /bin"""
    lines = []
    for number, rule in enumerate(sorted(rules, key=lambda r: str(r.get("created_at", ""))), 1):
        line = f"{number}. {int(rule.get('quantity', 1))}× <code>{html.escape(rule.get('text', ''))}</code>"
        if rule.get("note"):
            line += f"\n    📝 {html.escape(rule['note'])}"
        lines.append(line)
    return "\n".join(lines)


def message_for(customer: dict, rules: list[dict], help_url: str) -> str:
    first_name = customer.get("first_name")
    greeting = f"Hoi {html.escape(first_name)}!" if first_name else "Hoi!"
    return MESSAGE.format(greeting=greeting, rules=rule_lines(rules), help_url=html.escape(help_url))


def full_name(customer: dict) -> str:
    name = " ".join(part for part in (customer.get("first_name"), customer.get("last_name")) if part)
    return html.escape(name or customer["customer_id"][:8])


def recipients(dynamodb, env: str) -> tuple[list[tuple[dict, list[dict]]], int, int]:
    """(customer, rules) for every approved customer with Telegram who has rules; and the numbers left out"""
    rules_table = dynamodb.Table(f"ubbc-bot-{env}-bin-rules")
    customers_table = dynamodb.Table(f"ubbc-bot-{env}-customers")

    by_customer: dict[str, list[dict]] = {}
    params: dict = {}
    while True:
        page = rules_table.scan(**params)
        for rule in page.get("Items", []):
            by_customer.setdefault(rule["customer_id"], []).append(rule)
        if "LastEvaluatedKey" not in page:
            break
        params["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    found, guests, not_approved = [], 0, 0
    for customer_id, rules in by_customer.items():
        customer = customers_table.get_item(Key={"customer_id": customer_id}).get("Item")
        if not customer:
            continue  # rules of a deleted customer buy nothing
        if customer.get("is_guest") or int(customer.get("telegram_user_id", 0)) <= 0:
            guests += 1
        elif customer.get("authorization_status") != "approved":
            not_approved += 1
        else:
            found.append((customer, rules))
    found.sort(key=lambda pair: full_name(pair[0]).casefold())
    return found, guests, not_approved


def send(token: str, chat_id: int, text: str) -> bool:
    """Send one message; on 429 wait as long as Telegram asks and try again"""
    for _ in range(MAX_RETRIES + 1):
        response = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True},
            timeout=10,
        )
        if response.status_code != 429:
            return response.ok
        retry_after = response.json().get("parameters", {}).get("retry_after", 5)
        print(f"Telegram asks to slow down: waiting {retry_after} s")
        time.sleep(retry_after + 1)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("env", choices=["test", "prod"])
    parser.add_argument("--help-url", required=True, help="the BinHelpUrl output of the stack")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preview", action="store_true", help="send only the copies to the admin")
    mode.add_argument("--send", action="store_true", help="send to the customers, with a copy to the admin")
    args = parser.parse_args()

    admin_id = int(os.environ.get("ADMIN_USER_ID", "0"))
    if not admin_id:
        print("Set ADMIN_USER_ID to the admin's Telegram ID.")
        return 2
    if not args.help_url.startswith("https://"):
        print("--help-url must be the https URL of the help page (the BinHelpUrl output).")
        return 2

    dynamodb = boto3.resource("dynamodb", region_name="eu-north-1")
    found, guests, not_approved = recipients(dynamodb, args.env)
    print(f"{len(found)} customers get the announcement; left out: {guests} guests, {not_approved} not approved.")

    if not (args.preview or args.send):
        if found:
            example = {"first_name": "Voornaam", "customer_id": "-"}
            rules = [{"quantity": 1, "text": "voorbeeldregel", "note": "notitie", "created_at": ""}]
            print("\nThe message (with a made-up name and rule):\n")
            print(message_for(example, rules, args.help_url))
        print("\nDry run: nothing was sent. Use --preview for the admin copies only, --send for everyone.")
        return 0

    ssm = boto3.client("ssm", region_name="eu-north-1")
    parameter = ssm.get_parameter(Name=f"/ubbc-bot/{args.env}/telegram-bot-token", WithDecryption=True)
    token = parameter["Parameter"]["Value"]

    failed: list[str] = []
    copies_failed: list[str] = []
    for customer, rules in found:
        message = message_for(customer, rules, args.help_url)
        if args.send and not send(token, int(customer["telegram_user_id"]), message):
            failed.append(customer["customer_id"][:8])  # blocked the bot, or never started it
            time.sleep(PAUSE_SECONDS)
            continue
        if not send(token, admin_id, ADMIN_COPY.format(name=full_name(customer), message=message)):
            copies_failed.append(customer["customer_id"][:8])
        time.sleep(PAUSE_SECONDS)

    sent = len(found) - len(failed)
    what = "messages sent (with a copy to the admin)" if args.send else "admin copies sent (preview)"
    print(f"{datetime.now():%Y-%m-%d %H:%M}: {sent} {what}.")
    if failed:
        print(f"Not delivered to {len(failed)} customers (customer ID prefixes): {', '.join(failed)}")
    if copies_failed:
        print(f"{len(copies_failed)} copies to the admin failed (customer ID prefixes): {', '.join(copies_failed)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
