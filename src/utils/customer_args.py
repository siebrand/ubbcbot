"""The customer at the start of an admin command's arguments: several words, or quoted.

Telegram gives the arguments split at spaces, so ``"richa d" 1150`` arrives as three words. A quoted name (straight
or curly quotes, as Telegram clients insert them) is one name; unquoted, the name runs up to the first word that is
the value after it (an amount, an offer number).
"""

import re
from collections.abc import Callable

# A quoted name or a bare word
_TOKEN = re.compile(r"(?<!\S)[\"“”„‟]([^\"“”„‟]*)[\"“”„‟](?!\S)|(\S+)")


def split_customer(args: list[str], is_value: Callable[[str], object]) -> tuple[str, list[str]] | None:
    """(customer, the words after it), or None when there is no customer. The customer is the quoted first word, or
    the words before the first word (after the first) that ``is_value``; a leading @ is dropped."""
    tokens = [
        (m.group(1), True) if m.group(2) is None else (m.group(2), False) for m in _TOKEN.finditer(" ".join(args))
    ]
    if not tokens:
        return None
    if tokens[0][1]:
        name_end = 1
    else:
        name_end = next((i for i, (text, _) in enumerate(tokens) if i > 0 and is_value(text)), len(tokens))
    name = " ".join(text for text, _ in tokens[:name_end]).strip().lstrip("@")
    if not name:
        return None
    return name, [text for text, _ in tokens[name_end:]]
