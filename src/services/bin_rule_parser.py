"""BIN rule syntax: one line, English keywords only.

    [<n>x] <word> … [style:<style>[,<style>…]] [not:<word or style>[,…]] [price:<max>]

``<n>x`` is the quantity, and only as the first word. A size (``33cl``, ``2x33cl``, ``0,75l``) is recognized by its
form and goes to the sizes, not the words. A word, a style and a ``not:`` entry may start and/or end with ``*``.
"""

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from models.entities import BinRule
from services.bin_matching import WILDCARD, normalize, parse_package

_QUANTITY = re.compile(r"^(\d+)x$")
_KEY = re.compile(r"^([a-z]+):(.*)$")
_PRICE = re.compile(r"^\d+(?:[.,]\d{1,2})?$")
# A word of a rule is split the way offer names are, keeping a "*" at either end
_WORD = re.compile(r"\d+(?:[.,]\d+)+|[^\W_]+")

KEYS = ("style", "not", "price")
# A BIN buy is at most this many units, for every rule, whoever added it. There is no cap on the total that BIN buys
# of an offer across customers: the offer gets the boxes it needs, oldest rule first.
BIN_MAX_QUANTITY = 3


@dataclass
class BinRuleError:
    """Why a rule was refused: a translation key and its parameters (never one named ``key``: that is the first
    argument of the translation call)"""

    key: str
    params: dict = field(default_factory=dict)


class _Refused(Exception):
    def __init__(self, error_key: str, /, **params):
        super().__init__(error_key)
        self.error = BinRuleError(error_key, params)


def _check_wildcards(value: str) -> str:
    """``value`` with ``*`` only at the start and/or end, and something besides it"""
    core = value.strip(WILDCARD)
    if not core:
        raise _Refused("bin_error_wildcard_alone")
    if WILDCARD in core:
        raise _Refused("bin_error_wildcard_middle", value=value)
    if parse_package(core) and core != value:
        raise _Refused("bin_error_wildcard_size", value=value)
    return core


def _words(token: str) -> list[str]:
    """The name words of a typed word: ``o'brien`` → ``o``, ``brien``; a ``*`` stays at the start or end"""
    core = _check_wildcards(token)
    words = _WORD.findall(core)
    if not words:
        return []
    if token.startswith(WILDCARD):
        words[0] = WILDCARD + words[0]
    if token.endswith(WILDCARD):
        words[-1] += WILDCARD
    return words


def _list(key: str, value: str) -> list[str]:
    entries = [entry.strip() for entry in value.split(",") if entry.strip()]
    if not entries:
        raise _Refused("bin_error_empty_value", keyword=key)
    return entries


def _price(value: str) -> Decimal:
    if not _PRICE.match(value):
        raise _Refused("bin_error_price", value=value)
    try:
        price = Decimal(value.replace(",", "."))
    except InvalidOperation:  # pragma: no cover - the pattern only lets numbers through
        raise _Refused("bin_error_price", value=value) from None
    if price <= 0:
        raise _Refused("bin_error_price", value=value)
    return price


def _exclusion(entry: str) -> str:
    core = _check_wildcards(entry)
    size = parse_package(core)
    return str(size) if size else entry


def _parse(text: str, max_quantity: int) -> BinRule:
    tokens = normalize(text).split()
    quantity = 1
    if tokens and (found := _QUANTITY.match(tokens[0])):
        quantity = int(found.group(1))
        tokens = tokens[1:]
        if not 1 <= quantity <= max_quantity:
            raise _Refused("bin_error_quantity", max=max_quantity)

    rule = BinRule(quantity=quantity, text=" ".join(text.split()))
    for token in tokens:
        keyed = _KEY.match(token)
        if keyed:
            key, value = keyed.groups()
            if key not in KEYS:
                raise _Refused("bin_error_unknown_key", keyword=key)
            if key == "price":
                rule.max_price = _price(value)
            elif key == "style":
                for style in _list(key, value):
                    _check_wildcards(style)
                    rule.styles.append(style)
            else:
                rule.exclude += [_exclusion(entry) for entry in _list(key, value)]
            continue

        size = parse_package(token)
        if size:
            rule.sizes.append(str(size))
        else:
            rule.words += _words(token)

    if not rule.words and not rule.styles:
        raise _Refused("bin_error_no_words")
    return rule


def parse(text: str, max_quantity: int = BIN_MAX_QUANTITY) -> BinRule | BinRuleError:
    """The rule typed as ``text`` (without a customer: the caller sets it), or why it was refused"""
    try:
        return _parse(text, max_quantity)
    except _Refused as refused:
        return refused.error
