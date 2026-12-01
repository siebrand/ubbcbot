"""BIN matching on the offer name: name words, styles, contents, exclusions, price and wildcards"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from models.entities import BinRule, Offer
from services.bin_matching import (
    Package,
    matches,
    matches_for_offer,
    normalize,
    parse_name,
    parse_package,
    style_hints,
)

VLAGGENSCHIP = "Kromme Haring Vlaggenschip (NEIPA) 33cl"
KRIEK = "Tommie Sjef Oude Kriek (WILD / LAMBIC) 75cl"
OO = "Põhjala Cellar Series Öö ((BA)STOUT / IMPERIAL STOUT) 1x50cl 2x33cl"


def rule(*words, styles=(), sizes=(), exclude=(), max_price=None, quantity=1, customer="c1", age=0) -> BinRule:
    return BinRule(
        customer_id=customer,
        words=list(words),
        styles=list(styles),
        sizes=list(sizes),
        exclude=list(exclude),
        max_price=Decimal(max_price) if max_price is not None else None,
        quantity=quantity,
        created_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(days=age),
    )


def offer(name, price="10.00") -> Offer:
    return Offer(offer_id=1, name=name, price_per_unit=Decimal(price))


class TestNormalize:
    def test_case_and_accents_are_ignored(self):
        assert normalize("Põhjala ÖÖ") == "pohjala oo"

    def test_casefold(self):
        assert normalize("Weißbier") == "weissbier"


class TestParseName:
    def test_name_words_styles_and_contents(self):
        parsed = parse_name(KRIEK)

        assert parsed.words == ["tommie", "sjef", "oude", "kriek"]
        assert parsed.styles == ["wild", "lambic"]
        assert parsed.packages == [Package(1, Decimal("75"))]

    def test_nested_parentheses_and_optional_prefix(self):
        parsed = parse_name(OO)

        assert parsed.words == ["pohjala", "cellar", "series", "oo"]
        assert parsed.styles == ["bastout", "stout", "imperial stout"]
        assert parsed.packages == [Package(1, Decimal("50")), Package(2, Decimal("33"))]

    def test_prefix_with_a_space_keeps_the_space(self):
        assert parse_name("X (( BA )  IMPERIAL   STOUT) 33cl").styles == ["ba imperial stout", "imperial stout"]

    def test_empty_prefix_is_no_extra_form(self):
        assert parse_name("X (()IPA) 33cl").styles == ["ipa"]

    def test_only_the_last_top_level_group_holds_the_styles(self):
        parsed = parse_name("Brewery (Collab) Beer (IPA) 33cl")

        assert parsed.words == ["brewery", "collab", "beer"]
        assert parsed.styles == ["ipa"]

    def test_a_name_without_styles_takes_trailing_packages_as_contents(self):
        parsed = parse_name("Alvinne Undressed 2x33cl 75cl")

        assert parsed.words == ["alvinne", "undressed"]
        assert parsed.styles == []
        assert parsed.packages == [Package(2, Decimal("33")), Package(1, Decimal("75"))]

    def test_a_number_with_a_decimal_point_or_comma_is_one_word(self):
        assert parse_name("Brewery Barleywine 12.5 Edition 2,0 (BARLEYWINE) 75cl").words == [
            "brewery",
            "barleywine",
            "12.5",
            "edition",
            "2,0",
        ]

    def test_text_after_the_styles_that_is_not_a_package_is_ignored(self):
        parsed = parse_name("Brewery Beer (IPA) 33cl promo")

        assert parsed.styles == ["ipa"]
        assert parsed.packages == [Package(1, Decimal("33"))]

    def test_missing_contents(self):
        assert parse_name("Brewery Beer (IPA)").packages == []

    def test_unbalanced_parenthesis_is_ignored(self):
        parsed = parse_name("Brewery Beer) (IPA 33cl")

        assert parsed.styles == []
        assert parsed.packages == [Package(1, Decimal("33"))]


class TestParsePackage:
    @pytest.mark.parametrize(
        ("token", "expected"),
        [
            ("75cl", Package(None, Decimal("75"))),
            ("2x33cl", Package(2, Decimal("33"))),
            ("0,75l", Package(None, Decimal("75"))),
            ("1.5L", Package(None, Decimal("150"))),
            ("37.5cl", Package(None, Decimal("37.5"))),
            ("33", None),
            ("x33cl", None),
            ("cl", None),
        ],
    )
    def test_tokens(self, token, expected):
        assert parse_package(token) == expected

    def test_text(self):
        assert str(Package(None, Decimal("75.00"))) == "75cl"
        assert str(Package(2, Decimal("33"))) == "2x33cl"
        assert str(Package(None, Decimal("37.5"))) == "37.5cl"
        assert str(Package(None, Decimal("100"))) == "100cl"


MATCH_TABLE = [
    # words: all, as whole words, any order
    (VLAGGENSCHIP, rule("kromme", "haring"), True),
    (VLAGGENSCHIP, rule("haring", "kromme"), True),
    (VLAGGENSCHIP, rule("kromme", "vis"), False),
    (VLAGGENSCHIP, rule("krom"), False),
    (OO, rule("pohjala"), True),  # accents
    (OO, rule("cellar", "pohjala"), True),  # words need not be adjacent
    ("Track Trackside (IPA) 44cl", rule("track"), True),
    ("Trackside Beer (IPA) 44cl", rule("track"), False),
    # a plain word never matches a style
    ("Folkingebrew Hop (IPA) 33cl", rule("folkingebrew", "ipa"), False),
    # styles: every style of the offer is one of the rule's, exact
    ("Folkingebrew Hop (IPA) 33cl", rule("folkingebrew", styles=["ipa"]), True),
    ("Folkingebrew Hop (DIPA) 33cl", rule("folkingebrew", styles=["ipa"]), False),
    ("Folkingebrew Hop (BIPA) 33cl", rule("folkingebrew", styles=["ipa"]), False),
    ("Folkingebrew Hop (NEIPA) 33cl", rule("folkingebrew", styles=["ipa"]), False),
    ("X Y (TIPA) 33cl", rule(styles=["tipa", "qipa"]), True),
    ("X Y (QIPA) 33cl", rule(styles=["tipa", "qipa"]), True),
    ("X Y (DIPA) 33cl", rule(styles=["tipa", "qipa"]), False),
    # several styles are several beers: the rule covers them all
    (KRIEK, rule(styles=["lambic"]), False),  # WILD is not covered
    (KRIEK, rule(styles=["wild", "lambic"]), True),
    ("Sparkle Kerstdiner (IPA / DIPA / TIPA) 5x44cl", rule(styles=["tipa", "qipa"]), False),  # a pack is no TIPA
    ("Sparkle Kerstdiner (IPA / DIPA / TIPA) 5x44cl", rule(styles=["ipa", "dipa", "tipa"]), True),
    ("Sparkle Kerstdiner (IPA / DIPA / TIPA) 5x44cl", rule(styles=["*ipa"]), True),
    # (BA)STOUT is a stout and a barrel-aged stout
    ("X Y ((BA)STOUT) 2x33cl", rule(styles=["stout"]), False),
    ("X Y ((BA)STOUT) 2x33cl", rule(styles=["bastout"]), False),
    ("X Y ((BA)STOUT) 2x33cl", rule(styles=["stout", "bastout"]), True),
    ("X Y ((BA)STOUT) 2x33cl", rule(styles=["*stout"]), True),
    (OO, rule(styles=["stout", "imperial stout"]), False),  # BASTOUT is not covered
    (OO, rule(styles=["bastout", "stout", "imperial stout"]), True),
    (OO, rule(styles=["*stout"]), True),
    ("Brewery Beer 33cl", rule("brewery", styles=["ipa"]), False),  # no styles
    # wildcards in words
    ("Pulfer Smoothie (SOUR) 33cl", rule("pulfer", "smoothie*"), True),
    ("Pulfer Smoothies (SOUR) 33cl", rule("pulfer", "smoothie*"), True),
    ("Pulfer Fruitsmoothie (SOUR) 33cl", rule("pulfer", "smoothie*"), False),
    ("Pulfer Fruitsmoothie (SOUR) 33cl", rule("pulfer", "*smoothie"), True),
    ("Pulfer Fruitsmoothies (SOUR) 33cl", rule("pulfer", "*smoothie*"), True),
    ("Pulfer Fruit Smoothie (SOUR) 33cl", rule("*fruit smoothie*"), False),  # a word has no spaces
    # wildcards in styles, spaces and prefixes included
    ("X Y (IPA) 33cl", rule(styles=["*ipa"]), True),
    ("X Y (DIPA) 33cl", rule(styles=["*ipa"]), True),
    ("X Y (WEST COAST IPA) 33cl", rule(styles=["*ipa"]), True),
    ("X Y ((BA)IPA) 33cl", rule(styles=["*ipa"]), True),
    ("X Y (IPL) 33cl", rule(styles=["*ipa"]), False),
    ("X Y (IPA LAGER) 33cl", rule(styles=["*ipa"]), False),
    ("X Y (IPA LAGER) 33cl", rule(styles=["ipa*"]), True),
    ("X Y (STOUT PORTER) 33cl", rule(styles=["*stout*"]), True),
    ("X Y (PORTER) 33cl", rule(styles=["*stout*"]), False),
    ("X Y ((BA)IMPERIAL STOUT) 2x33cl", rule(styles=["ba*"]), False),  # IMPERIAL STOUT is not covered
    ("X Y ((BA)IMPERIAL STOUT) 2x33cl", rule(styles=["ba*", "imperial stout"]), True),
    # exclusions
    ("Track Hop (IPA) 44cl", rule("track", exclude=["bipa"]), True),
    ("Track Hop (BIPA) 44cl", rule("track", exclude=["bipa"]), False),
    ("Track Bipa Hop (IPA) 44cl", rule("track", exclude=["bipa"]), False),  # a name word too
    ("Folkingebrew X (DIPA) 33cl", rule("folkingebrew", styles=["*ipa"], exclude=["bipa"]), True),
    ("Folkingebrew X (IPA / BIPA) 33cl", rule("folkingebrew", styles=["*ipa"], exclude=["bipa"]), False),  # not wins
    ("X Y (PASTRY STOUT) 33cl", rule(styles=["*stout*"], exclude=["*pastry*"]), False),
    ("X Y (IMPERIAL STOUT) 33cl", rule(styles=["*stout*"], exclude=["*pastry*"]), True),
    ("X Pastryland (STOUT) 33cl", rule(styles=["*stout*"], exclude=["*pastry*"]), False),  # per name word
    (VLAGGENSCHIP, rule("kromme", "haring", exclude=["75cl"]), True),
    ("Kromme Haring X (SOUR) 75cl", rule("kromme", "haring", exclude=["75cl"]), False),
    ("Kromme Haring X (SOUR) 2x75cl", rule("kromme", "haring", exclude=["75cl"]), False),
    ("Kromme Haring X (SOUR) 75cl", rule("kromme", "haring", exclude=["2x75cl"]), True),
    # sizes
    (VLAGGENSCHIP, rule("kromme", sizes=["33cl"]), True),
    ("Kromme Haring X (SOUR) 2x33cl", rule("kromme", sizes=["33cl"]), True),
    (OO, rule("pohjala", sizes=["33cl"]), True),
    (OO, rule("pohjala", sizes=["2x33cl"]), True),
    (OO, rule("pohjala", sizes=["50cl", "2x33cl"]), True),  # all sizes
    (OO, rule("pohjala", sizes=["75cl"]), False),
    ("Pohjala X (STOUT) 1x33cl", rule("pohjala", sizes=["2x33cl"]), False),
    ("Pohjala X (STOUT) 33cl", rule("pohjala", sizes=["1x33cl"]), True),  # no count is one
    ("Tommie Sjef X (WILD) 0,75l", rule("tommie", sizes=["75cl"]), True),
    ("Tommie Sjef X (WILD)", rule("tommie", sizes=["75cl"]), False),  # no contents
    ("Tommie Sjef X (WILD) bottle", rule("tommie", sizes=["75cl"]), False),  # unrecognizable contents
    ("Tommie Sjef X (WILD) bottle", rule("tommie"), True),  # still matches on the name
]


@pytest.mark.parametrize(("name", "bin_rule", "expected"), MATCH_TABLE)
def test_match_table(name, bin_rule, expected):
    assert matches(bin_rule, offer(name)) is expected


class TestPrice:
    @pytest.mark.parametrize(("price", "expected"), [("12.49", True), ("12.50", True), ("12.51", False)])
    def test_the_maximum_is_inclusive(self, price, expected):
        assert matches(rule("alvinne", max_price="12.50"), offer("Alvinne X (SOUR) 75cl", price)) is expected

    def test_no_maximum(self):
        assert matches(rule("alvinne"), offer("Alvinne X (SOUR) 75cl", "999")) is True


def test_a_rule_without_words_or_styles_matches_nothing():
    assert matches(rule(sizes=["33cl"]), offer(VLAGGENSCHIP)) is False


def test_an_unreadable_size_in_a_rule_matches_nothing():
    assert matches(rule("kromme", sizes=["big"]), offer(VLAGGENSCHIP)) is False


class TestStyleHints:
    OFFERS = [offer("Folkingebrew Hop (IPA / NEIPA) 33cl"), offer("Track X ((BA)STOUT) 44cl")]

    def test_plain_words_that_are_a_style(self):
        assert style_hints(rule("folkingebrew", "ipa", "neipa", "ipa"), self.OFFERS) == ["ipa", "neipa"]

    def test_both_forms_of_a_prefixed_style(self):
        assert style_hints(rule("stout", "bastout"), self.OFFERS) == ["stout", "bastout"]

    def test_wildcards_and_other_words_give_no_hint(self):
        assert style_hints(rule("*ipa", "folkingebrew"), self.OFFERS) == []


class TestMatchesForOffer:
    def test_one_buy_per_customer_with_the_highest_quantity(self):
        rules = [
            rule("kromme", quantity=1, customer="a", age=0),
            rule(styles=["neipa"], quantity=3, customer="a", age=1),
            rule("haring", quantity=2, customer="a", age=2),
        ]

        [match] = matches_for_offer(offer(VLAGGENSCHIP), rules)

        assert (match.customer_id, match.quantity) == ("a", 3)
        assert match.rule is rules[1]
        assert match.rules == rules
        assert match.priority == rules[0].created_at

    def test_of_equal_quantities_the_oldest_rule_is_named(self):
        rules = [rule("haring", quantity=2, customer="a", age=5), rule("kromme", quantity=2, customer="a", age=1)]

        [match] = matches_for_offer(offer(VLAGGENSCHIP), rules)

        assert match.rule is rules[1]

    def test_ordered_by_the_oldest_matching_rule(self):
        rules = [
            rule("kromme", customer="late", age=9),
            rule("kromme", customer="early", age=1),
            rule("kromme", customer="middle", age=4),
            rule("tommie", customer="none", age=0),
        ]

        result = matches_for_offer(offer(VLAGGENSCHIP), rules)

        assert [m.customer_id for m in result] == ["early", "middle", "late"]

    def test_a_non_matching_older_rule_does_not_give_priority(self):
        rules = [
            rule("tommie", customer="a", age=0),
            rule("kromme", customer="a", age=5),
            rule("kromme", customer="b", age=3),
        ]

        result = matches_for_offer(offer(VLAGGENSCHIP), rules)

        assert [m.customer_id for m in result] == ["b", "a"]

    def test_no_rules(self):
        assert matches_for_offer(offer(VLAGGENSCHIP), []) == []
