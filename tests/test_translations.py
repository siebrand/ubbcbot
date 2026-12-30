"""Translation files: valid JSON, no duplicate keys, the same keys and placeholders in both languages."""

import json
import re
from collections import Counter
from pathlib import Path

import pytest

from utils.language import detect_user_language

TRANSLATIONS = Path(__file__).parent.parent / "src" / "translations"
LANGUAGES = ["en", "nl"]
PLACEHOLDER = re.compile(r"\{[^}]+\}")


def load(lang: str) -> dict[str, str]:
    return json.loads((TRANSLATIONS / f"{lang}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("lang", LANGUAGES)
def test_no_key_appears_twice(lang):
    """json.load keeps the last of two equal keys, so a duplicate silently hides a translation"""
    pairs_seen: list[str] = []

    def collect(pairs):
        pairs_seen.extend(key for key, _ in pairs)
        return dict(pairs)

    json.loads((TRANSLATIONS / f"{lang}.json").read_text(encoding="utf-8"), object_pairs_hook=collect)

    assert {key: n for key, n in Counter(pairs_seen).items() if n > 1} == {}


@pytest.mark.parametrize("lang", LANGUAGES)
def test_every_value_is_a_non_empty_string(lang):
    bad = {key: value for key, value in load(lang).items() if not isinstance(value, str) or not value.strip()}

    assert bad == {}


def test_both_languages_have_the_same_keys():
    en, nl = load("en"), load("nl")

    assert {
        "only in en.json": sorted(en.keys() - nl.keys()),
        "only in nl.json": sorted(nl.keys() - en.keys()),
    } == {"only in en.json": [], "only in nl.json": []}


def test_both_languages_have_the_same_placeholders():
    en, nl = load("en"), load("nl")

    mismatched = {
        key: {"en": sorted(PLACEHOLDER.findall(en[key])), "nl": sorted(PLACEHOLDER.findall(nl[key]))}
        for key in en.keys() & nl.keys()
        if set(PLACEHOLDER.findall(en[key])) != set(PLACEHOLDER.findall(nl[key]))
    }

    assert mismatched == {}


@pytest.mark.parametrize(
    ("user_data", "expected"),
    [
        ({"language_code": "nl"}, "nl"),
        ({"language_code": "nl-NL"}, "nl"),
        ({"language_code": "en"}, "en"),
        ({"language_code": "en-US"}, "en"),
        ({"language_code": "fr"}, "nl"),
        ({}, "nl"),
    ],
)
def test_language_detection_defaults_to_dutch(user_data, expected):
    assert detect_user_language(user_data) == expected
