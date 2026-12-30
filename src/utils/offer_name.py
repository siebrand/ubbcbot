"""Cleaning of typed offer names, and what a name says about the packaging"""

import re

# Double quote marks of every kind: straight, curly (either direction, as Telegram clients mix them up) and low-9
QUOTE_CHARS = '"“”„‟'

# A bottle size in a name: 75cl or 37,5cl (also 37.5cl, with a space before cl, in any case); not part of a longer
# number such as 175cl
BOTTLE_SIZE = re.compile(r"(?<![\d.,])(?:75|37[.,]5)\s?cl\b", re.IGNORECASE)


def name_says_bottle(name: str | None) -> bool:
    """Whether the name has a bottle size (75cl or 37,5cl): such an offer is a bottle"""
    return bool(BOTTLE_SIZE.search(name or ""))


def clean_offer_name(name: str | None) -> str:
    """The name without spaces and without double quote marks at its start and end (quotes inside stay)"""
    return (name or "").strip().strip(QUOTE_CHARS).strip()
