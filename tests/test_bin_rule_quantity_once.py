"""A BIN rule shows its quantity once. The rule is stored as typed ("2x tommie sjef 75cl") and the lists put the
quantity in front ("2×"), so "2× 2x tommie sjef 75cl" was shown in /bins (prod, 2026-12-02)."""

from unittest.mock import Mock

import pytest

from handlers.bin_messages import BinMessages
from models.entities import BinRule
from services.bin_rule_parser import parse
from tests.constants import ADMIN_ID


@pytest.mark.parametrize(
    ("typed", "condition"),
    [
        ("2x tommie sjef 75cl", "tommie sjef 75cl"),
        ("3X Folkingebrew", "Folkingebrew"),
        ("folkingebrew", "folkingebrew"),
        ("2x33cl tommie", "2x33cl tommie"),  # a size, not a quantity
        ("tommie 2x", "tommie 2x"),  # a quantity only counts as the first word
    ],
)
def test_the_condition_is_the_rule_without_its_quantity(typed, condition):
    assert BinRule(text=typed).condition == condition


def test_a_parsed_rule_keeps_what_was_typed_and_its_quantity():
    rule = parse("2x  tommie sjef 75cl")

    assert (rule.text, rule.quantity, rule.condition) == ("2x tommie sjef 75cl", 2, "tommie sjef 75cl")


def test_a_rule_in_a_list_has_its_quantity_once():
    messages = BinMessages(Mock(), ADMIN_ID, "prod", "token")
    rule = BinRule(quantity=2, text="2x tommie sjef 75cl", created_by="admin")

    line = messages.rule_line(4, rule, ADMIN_ID)

    assert line.startswith("4. 2× <code>tommie sjef 75cl</code>")
    assert "2x" not in line
