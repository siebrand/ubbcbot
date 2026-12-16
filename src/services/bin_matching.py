"""BIN ("buy it now"): which rules match an offer. Pure functions, no I/O.

Only the offer name is matched. Names follow ``Brewery Beer Name (STYLE [/ OTHERSTYLE ...]) <contents>``, where the
contents are what one unit holds: packages ``[<count>x]<volume>``, separated by spaces (``75cl``, ``2x33cl``,
``1x50cl 2x33cl``). Matching ignores case and accents (``Põhjala`` = ``pohjala``).

A rule matches when all its words are whole name words, all its sizes are in the contents, every style of the offer is
one of its styles (several styles are several beers: the rule covers them all), none of its exclusions is a name
word, a style or in the contents, and the price is at most its maximum. A word, a style and an exclusion may start
and/or end with ``*``: any characters, including none.
"""

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation

from models.entities import BinRule

WILDCARD = "*"

# A package: an optional count ("2x"), a volume with a decimal point or comma, and a unit (cl or l)
_PACKAGE = re.compile(r"^(?:(\d+)x)?(\d+(?:[.,]\d+)?)(cl|l)$")
# A name word: a number with a decimal point or comma, or a run of letters and digits
_NAME_WORD = re.compile(r"\d+(?:[.,]\d+)+|[^\W_]+")
# A style with an optional prefix: "(ba)stout", "(ba) imperial stout"
_PREFIXED_STYLE = re.compile(r"^\(([^()]*)\)(\s*)(.+)$")


@dataclass(frozen=True)
class Package:
    """One package of the contents: ``count`` of ``volume`` cl. A size in a rule may leave the count out (None)."""

    count: int | None
    volume: Decimal

    def __str__(self) -> str:
        volume = format(self.volume.normalize(), "f")
        return f"{volume}cl" if self.count is None else f"{self.count}x{volume}cl"


@dataclass
class ParsedName:
    words: list[str] = field(default_factory=list)
    styles: list[str] = field(default_factory=list)  # a style with an optional prefix is two: "(ba)stout" is both
    packages: list[Package] = field(default_factory=list)  # the count is always set


@dataclass
class BinMatch:
    """The buy of one customer: the highest quantity among their matching rules"""

    customer_id: str
    quantity: int
    rule: BinRule  # the rule with the highest quantity (the oldest of those)
    rules: list[BinRule]  # every matching rule of the customer, oldest first
    priority: datetime  # when the oldest matching rule was made: older is placed first


def normalize(text: str) -> str:
    """Unicode NFKD without combining marks, casefolded"""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(char for char in decomposed if not unicodedata.combining(char)).casefold()


def _collapse(text: str) -> str:
    return " ".join(text.split())


def parse_package(token: str) -> Package | None:
    """A package or a size (``33cl``, ``2x33cl``, ``0,75l``) in cl; None when the token is not one"""
    found = _PACKAGE.match(normalize(token))
    if not found:
        return None
    count, number, unit = found.groups()
    try:
        volume = Decimal(number.replace(",", "."))
    except InvalidOperation:  # pragma: no cover - the pattern only lets numbers through
        return None
    if unit == "l":
        volume *= 100
    return Package(int(count) if count else None, volume)


def is_size(token: str) -> bool:
    return parse_package(token) is not None


def _last_group(name: str) -> tuple[int, int] | None:
    """Start and end of the last top-level balanced ``( … )`` group"""
    last = None
    depth = 0
    start = 0
    for index, char in enumerate(name):
        if char == "(":
            if depth == 0:
                start = index
            depth += 1
        elif char == ")" and depth > 0:
            depth -= 1
            if depth == 0:
                last = (start, index)
    return last


def _style_forms(style: str) -> list[str]:
    """A style and, with an optional prefix, its form without it: ``(ba)stout`` → ``bastout`` and ``stout``"""
    style = _collapse(style)
    if not style:
        return []
    prefixed = _PREFIXED_STYLE.match(style)
    if not prefixed:
        return [style]
    prefix, gap, rest = prefixed.groups()
    full = _collapse(f"{prefix}{' ' if gap else ''}{rest}")
    return [full, rest] if prefix.strip() else [rest]


def _packages(tokens: list[str]) -> list[Package]:
    packages = []
    for token in tokens:
        package = parse_package(token)
        if package:
            packages.append(Package(package.count or 1, package.volume))
    return packages


def parse_name(name: str) -> ParsedName:
    """Name words, styles and contents of an offer name"""
    text = normalize(name)
    group = _last_group(text)
    if group:
        start, end = group
        name_part = text[:start]
        styles = [form for piece in text[start + 1 : end].split("/") for form in _style_forms(piece)]
        packages = _packages(text[end + 1 :].split())
    else:
        tokens = text.split()
        trailing = len(tokens)
        while trailing > 0 and is_size(tokens[trailing - 1]):
            trailing -= 1
        name_part = " ".join(tokens[:trailing])
        styles = []
        packages = _packages(tokens[trailing:])
    return ParsedName(words=_NAME_WORD.findall(name_part), styles=styles, packages=packages)


def matches_pattern(pattern: str, value: str) -> bool:
    """``pattern`` equals ``value``, or with ``*`` at the start and/or end: ends with, starts with, contains"""
    starts, ends = pattern.startswith(WILDCARD), pattern.endswith(WILDCARD)
    core = pattern.strip(WILDCARD)
    if starts and ends:
        return core in value
    if starts:
        return value.endswith(core)
    if ends:
        return value.startswith(core)
    return pattern == value


def _size_in(size: Package, packages: list[Package]) -> bool:
    return any(
        package.volume == size.volume and (size.count is None or package.count == size.count) for package in packages
    )


def _excluded(entry: str, parsed: ParsedName) -> bool:
    size = parse_package(entry)
    if size:
        return _size_in(size, parsed.packages)
    return any(matches_pattern(entry, word) for word in parsed.words) or any(
        matches_pattern(entry, style) for style in parsed.styles
    )


def _styles_covered(rule_styles: list[str], offer_styles: list[str]) -> bool:
    """Every style of the offer is one of the rule's styles; an offer without a style is not. Several styles are
    several beers: a pack (IPA / DIPA / TIPA) is no TIPA, so ``style:tipa`` does not buy it and ``style:*ipa`` does;
    ``(BA)STOUT`` is a stout and a barrel-aged stout, which ``style:stout,bastout`` or ``style:*stout`` covers."""
    return bool(offer_styles) and all(any(matches_pattern(style, own) for style in rule_styles) for own in offer_styles)


def matches(rule: BinRule, offer, parsed: ParsedName | None = None) -> bool:
    """Whether ``rule`` buys ``offer``. ``parsed`` is ``parse_name(offer.name)``, when already at hand."""
    if not rule.words and not rule.styles:
        return False
    parsed = parsed or parse_name(offer.name or "")
    if not all(any(matches_pattern(word, name_word) for name_word in parsed.words) for word in rule.words):
        return False
    if rule.styles and not _styles_covered(rule.styles, parsed.styles):
        return False
    for size_text in rule.sizes:
        size = parse_package(size_text)
        if size is None or not _size_in(size, parsed.packages):
            return False
    if any(_excluded(entry, parsed) for entry in rule.exclude):
        return False
    if rule.max_price is not None:
        price = Decimal(str(offer.price_per_unit or 0))
        if price > Decimal(str(rule.max_price)):
            return False
    return True


# While its customer paused their orders (/pause), a subscription rule still buys a subscription offer
SUBSCRIPTION = "abo"
_SUBSCRIPTION_NOTE = re.compile(r"\bABO\b", re.IGNORECASE)
_SUBSCRIPTION_OFFER = re.compile(r"\(\s*abo\s*\)")


def is_subscription(rule: BinRule) -> bool:
    """Whether the rule is a subscription: ABO in the rule itself (``style:abo`` or the word ``abo``) or as a word in
    its note. ``not:abo`` is no subscription: it leaves them out."""
    in_rule = SUBSCRIPTION in (rule.styles or []) or SUBSCRIPTION in (rule.words or [])
    return in_rule or bool(rule.note and _SUBSCRIPTION_NOTE.search(rule.note))


def is_subscription_offer(offer) -> bool:
    """Whether the offer is a subscription: only with ``(ABO)`` explicitly in its name (``(IPA / ABO)`` is not)"""
    return bool(_SUBSCRIPTION_OFFER.search(normalize(offer.name or "")))


def style_hints(rule: BinRule, offers) -> list[str]:
    """The plain words of ``rule`` that are a style of one of ``offers``: the rule probably meant ``style:<word>``
    (a plain word only matches the name part)"""
    styles = {style for offer in offers for style in parse_name(offer.name or "").styles}
    hints: list[str] = []
    for word in rule.words:
        if WILDCARD not in word and word in styles and word not in hints:
            hints.append(word)
    return hints


def matches_for_offer(offer, rules: list[BinRule]) -> list[BinMatch]:
    """One buy per customer with a matching rule, with the highest quantity of their matching rules, ordered by the
    oldest matching rule"""
    parsed = parse_name(offer.name or "")
    per_customer: dict[str, list[BinRule]] = {}
    for rule in sorted(rules, key=lambda r: r.created_at):
        if matches(rule, offer, parsed):
            per_customer.setdefault(rule.customer_id, []).append(rule)

    result = []
    for customer_id, matching in per_customer.items():
        # max() keeps the first of equals: the oldest rule with the highest quantity
        rule = max(matching, key=lambda r: r.quantity)
        result.append(
            BinMatch(
                customer_id=customer_id,
                quantity=rule.quantity,
                rule=rule,
                rules=matching,
                priority=matching[0].created_at,
            )
        )
    return sorted(result, key=lambda match: match.priority)
