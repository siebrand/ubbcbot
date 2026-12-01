"""BIN rule syntax: what each typed rule means, and what is refused"""

from decimal import Decimal

import pytest

from models.entities import BinRule
from services.bin_rule_parser import BinRuleError, parse

CUSTOMER_MAX = 5
ADMIN_MAX = 10


def ok(text: str, max_quantity: int = CUSTOMER_MAX) -> BinRule:
    rule = parse(text, max_quantity)
    assert isinstance(rule, BinRule), rule
    return rule


def refused(text: str, max_quantity: int = CUSTOMER_MAX) -> BinRuleError:
    error = parse(text, max_quantity)
    assert isinstance(error, BinRuleError), error
    return error


def summary(rule: BinRule) -> tuple:
    return rule.quantity, rule.words, rule.sizes, rule.styles, rule.exclude, rule.max_price


SYNTAX = [
    ("tommie sjef", (1, ["tommie", "sjef"], [], [], [], None)),
    ("kromme haring 33cl", (1, ["kromme", "haring"], ["33cl"], [], [], None)),
    ("2x folkingebrew style:ipa", (2, ["folkingebrew"], [], ["ipa"], [], None)),
    ("2x tommie sjef 75cl", (2, ["tommie", "sjef"], ["75cl"], [], [], None)),
    ("pohjala 2x33cl", (1, ["pohjala"], ["2x33cl"], [], [], None)),
    ("kromme haring not:75cl", (1, ["kromme", "haring"], [], [], ["75cl"], None)),
    ("style:tipa,qipa", (1, [], [], ["tipa", "qipa"], [], None)),
    ("track not:bipa", (1, ["track"], [], [], ["bipa"], None)),
    ("2x folkingebrew style:*ipa not:bipa", (2, ["folkingebrew"], [], ["*ipa"], ["bipa"], None)),
    ("pulfer smoothie*", (1, ["pulfer", "smoothie*"], [], [], [], None)),
    ("style:*stout* not:*pastry*", (1, [], [], ["*stout*"], ["*pastry*"], None)),
    ("alvinne price:12.50", (1, ["alvinne"], [], [], [], Decimal("12.50"))),
    ('"cellar series" pohjala', (1, ["cellar", "series", "pohjala"], [], [], [], None)),
]


@pytest.mark.parametrize(("text", "expected"), SYNTAX)
def test_syntax(text, expected):
    assert summary(ok(text)) == expected


class TestRule:
    def test_the_text_is_kept_as_typed(self):
        rule = ok("  2x  Põhjala   STYLE:Stout ")

        assert rule.text == "2x Põhjala STYLE:Stout"
        assert (rule.words, rule.styles) == (["pohjala"], ["stout"])

    def test_case_and_accents_are_normalized(self):
        assert ok("PÕHJALA Öö").words == ["pohjala", "oo"]

    def test_the_customer_is_left_to_the_caller(self):
        assert ok("tommie").customer_id == ""

    def test_a_word_is_split_like_a_name(self):
        assert ok("o'brien").words == ["o", "brien"]

    def test_a_wildcard_stays_at_the_ends_of_a_split_word(self):
        assert ok("*o'brien*").words == ["*o", "brien*"]

    def test_a_price_with_a_comma(self):
        assert ok("alvinne price:12,5").max_price == Decimal("12.5")

    def test_sizes_are_normalized_to_cl(self):
        assert ok("tommie 0,75l 1x50cl").sizes == ["75cl", "1x50cl"]

    def test_a_size_in_not(self):
        assert ok("kromme not:0.75l,2x33cl,bipa").exclude == ["75cl", "2x33cl", "bipa"]

    def test_punctuation_only_is_no_word(self):
        assert ok("tommie -").words == ["tommie"]


class TestQuantity:
    def test_a_leading_count_is_the_quantity(self):
        assert ok("3x tommie").quantity == 3

    def test_a_leading_size_is_a_size_not_the_quantity(self):
        rule = ok("2x33cl pohjala")

        assert (rule.quantity, rule.sizes) == (1, ["2x33cl"])

    def test_a_count_later_on_is_a_word(self):
        rule = ok("tommie 2x")

        assert (rule.quantity, rule.words) == (1, ["tommie", "2x"])

    @pytest.mark.parametrize("text", ["0x tommie", "6x tommie"])
    def test_out_of_range_for_a_customer(self, text):
        assert refused(text) == BinRuleError("bin_error_quantity", {"max": CUSTOMER_MAX})

    def test_the_admin_may_go_to_ten(self):
        assert ok("10x tommie", ADMIN_MAX).quantity == 10
        assert refused("11x tommie", ADMIN_MAX) == BinRuleError("bin_error_quantity", {"max": ADMIN_MAX})


ERRORS = [
    ("", "bin_error_no_words", {}),
    ("33cl", "bin_error_no_words", {}),
    ("2x", "bin_error_no_words", {}),
    ("not:bipa price:10", "bin_error_no_words", {}),
    ("alvinne price:abc", "bin_error_price", {"value": "abc"}),
    ("alvinne price:0", "bin_error_price", {"value": "0"}),
    ("alvinne price:-3", "bin_error_price", {"value": "-3"}),
    ("alvinne price:1.234", "bin_error_price", {"value": "1.234"}),
    ("alvinne price:", "bin_error_price", {"value": ""}),
    ("alvinne abv:8", "bin_error_unknown_key", {"key": "abv"}),
    ("alvinne note:hello", "bin_error_unknown_key", {"key": "note"}),
    ("alvinne style:", "bin_error_empty_value", {"key": "style"}),
    ("alvinne not:,", "bin_error_empty_value", {"key": "not"}),
    ("i*a", "bin_error_wildcard_middle", {"value": "i*a"}),
    ("style:i*a", "bin_error_wildcard_middle", {"value": "i*a"}),
    ("tommie not:o*d", "bin_error_wildcard_middle", {"value": "o*d"}),
    ("tommie *", "bin_error_wildcard_alone", {}),
    ("style:*", "bin_error_wildcard_alone", {}),
    ("tommie not:**", "bin_error_wildcard_alone", {}),
    ("tommie *33cl", "bin_error_wildcard_size", {"value": "*33cl"}),
    ("tommie 33cl*", "bin_error_wildcard_size", {"value": "33cl*"}),
    ("tommie not:*75cl", "bin_error_wildcard_size", {"value": "*75cl"}),
]


@pytest.mark.parametrize(("text", "key", "params"), ERRORS)
def test_errors(text, key, params):
    assert refused(text) == BinRuleError(key, params)
