#!/usr/bin/env python3
"""Delivery labels (50x25 mm) from a pick list export: the bottles first, then the cans per size and customer.

The rules that decide the order and the grouping are in docs/picklist-labels.md; keep the two in step.

    test_env/bin/python scripts/picklist_labels.py PICKLIST.csv [-o LABELS.pdf] [--list-names] [--sample]
        [--print [usb|bluetooth]] [--from N]

The input is the pick list of the order export (columns Naam, Voornaam, Product, Prijs, Locatie, Verpakking; one row
per unit ordered). The output is a PDF with one 50x25 mm page per label, next to the pick list unless -o says otherwise.
--print sends the labels to the printer: the PDF over USB, or a TSPL bitmap per label over Bluetooth LE.

It runs in test_env: the PDF needs reportlab and Bluetooth bleak, which tests/requirements.txt pins
(scripts/sync-venv.sh installs them).
"""

import argparse
import csv
import re
import subprocess
import sys
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

# Printing (--print) is on; set this to False to make only the PDF
PRINTING_ENABLED = True
PRINTER = "Munbyn_Printer_0"

LABEL_WIDTH_MM = 50
LABEL_HEIGHT_MM = 25
MARGIN_MM = 1

# Can containers: a box of 12, holders of 4 (only full) and of 2. A remainder of BOX_FROM cans or more (10 = 4 + 4 + 2
# and 11 = 4 + 4 + 2 + 1 would take three holders or more) goes into a box that is not full; 9 stays 4 + 4 + 1.
BOX = 12
HOLDER_4 = 4
HOLDER_2 = 2
SINGLE = 1  # a can on its own, labelled by itself
BOX_FROM = 10

# All text is 7 pt bold: the smallest size that reads well on the printed label. A label is torn into at most
# MAX_COLUMNS parts, side by side (a short tear line); a part has at most as many lines as fit the label's height.
FONT_SIZE = 7.0
LINE_HEIGHT = FONT_SIZE * 1.15
MAX_COLUMNS = 3
POINTS_PER_MM = 72 / 25.4
MAX_LINES = int((LABEL_HEIGHT_MM - 2 * MARGIN_MM) * POINTS_PER_MM // LINE_HEIGHT)
# A label torn in parts has its text turned a quarter: the lines run along the height of the label (23 mm), so a part
# of 3 has longer lines than its width (14,7 mm), and every part reads the same way
ROTATE_FROM = 2
SAMPLE_SIZE = 10  # labels in a test print (--sample)
COUNTER_GAP = 2.0  # points between a line and its counter
HEAD_LINES = 2  # the lines of a block in text columns that run over the whole width

# The UBBC logo goes in the bottom right corner of every part where a square of at least LOGO_MIN_MM is free of text
# (smaller, it does not print recognisably); it takes the largest square that is free, LOGO_GAP_MM away from the text
LOGO_FILE = Path(__file__).resolve().parent / "assets" / "ubbc-logo.png"
LOGO_MIN_MM = 8.0
LOGO_GAP_MM = 0.5
LOGO_STEP_MM = 0.25

# A shortened offer name has at least this many characters; a name with … counts ELLIPSIS_COST more, so the first
# words alone win unless … saves more than that
MIN_NAME_CHARS = 12
ELLIPSIS_COST = 6
# Words a shortened name does not end on
FILLERS = {
    "a", "an", "and", "the", "of", "to", "in", "on", "for", "with", "is", "x", "y", "et", "en", "und",
    "de", "het", "een", "van", "der", "den", "des", "di", "du", "la", "le", "les", "el",
}  # fmt: skip

# Surname particles: written as their first letter (Bram v B) when two customers would otherwise share a name
PARTICLES = {
    "van", "de", "der", "den", "het", "'t", "te", "ter", "ten", "op", "in", "von", "zu", "di", "da", "del", "la",
    "le", "du", "des", "dos", "das", "d'", "l'",
}  # fmt: skip

BOTTLE_WORDS = {"fles", "bottle"}
CAN_WORDS = {"blik", "can"}

# A size in a product name: 44cl, 2x44cl, 6x37,5cl, ??cl (unknown); several in one name (35,5cl / 47,3cl)
SIZE = re.compile(r"(?:\b(\d+)\s*[x×]\s*)?(\d+(?:[.,]\d+)?|\?+)\s*cl\b", re.IGNORECASE)
# The bot's rule for a pick list without packaging: 75cl or 37,5cl in the name is a bottle
BOTTLE_SIZE = re.compile(r"(?<![\d.,])(?:75|37[.,]5)\s?cl\b", re.IGNORECASE)
# A parenthesized part, with at most one nested level: (WILD), ((BA)OATMEALSTOUT), (season 16|17)
PARENTHESIZED = re.compile(r"\((?:[^()]|\([^()]*\))*\)")


@dataclass(frozen=True)
class Row:
    """One unit of the pick list"""

    customer: str
    product: str
    bottle: bool
    first_name: str = ""  # the Voornaam column; empty in a pick list from before that column


@dataclass
class Line:
    text: str
    right: str = ""  # a counter at the right of the line (2/5)


@dataclass
class Block:
    """What one part of a label says; a label torn in 2 or 3 has 2 or 3 blocks, side by side"""

    lines: list[Line]
    # Text columns: a box with more offers than fit one column fills a whole label, its offers in 2 columns under the
    # first HEAD_LINES lines (customer and box)
    split: int = 1


@dataclass
class Label:
    kind: str  # "bottle" or "can"
    blocks: list[Block]  # side by side, each as wide as the label divided by their number


@dataclass
class Plan:
    labels: list[Label] = field(default_factory=list)
    names: dict[str, str] = field(default_factory=dict)  # product -> its name on the labels
    customers: dict[str, str] = field(default_factory=dict)  # pick list name -> the short name on the labels
    warnings: list[str] = field(default_factory=list)
    bottles: int = 0
    bottle_orders: int = 0
    cans: int = 0
    containers: Counter = field(default_factory=Counter)  # capacity -> number


# --- Reading -------------------------------------------------------------------------------------------------------


def read_picklist(path: Path) -> tuple[list[Row], list[str]]:
    """The units of the pick list, and a warning per product whose packaging was not in the list"""
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        missing = {"Naam", "Product"} - set(reader.fieldnames or [])
        if missing:
            raise SystemExit(f"Dit is geen picklijst: kolom(men) {', '.join(sorted(missing))} ontbreken")
        return rows_from_records(reader)


def rows_from_records(records) -> tuple[list[Row], list[str]]:
    rows, guessed = [], {}
    skipped = nameless = 0
    first_names: dict[str, set[str]] = defaultdict(set)
    for record in records:
        product = (record.get("Product") or "").strip()
        if not product:
            skipped += 1
            continue
        customer = (record.get("Naam") or "").strip()
        if not customer:
            nameless += 1
            customer = "?"
        if first := (record.get("Voornaam") or "").strip():
            first_names[customer].add(first)
        packaging = (record.get("Verpakking") or "").strip().casefold()
        says_bottle = bool(BOTTLE_SIZE.search(product))
        if packaging in BOTTLE_WORDS:
            bottle = True
        elif packaging in CAN_WORDS:
            # An offer stored before packaging existed is a can in the list, also with 75cl in its name
            bottle = says_bottle
            if says_bottle:
                guessed[product] = "Verpakking blik, maar de naam zegt fles (75cl/37,5cl): als fles behandeld"
        else:
            bottle = says_bottle
            guessed[product] = f"Verpakking onbekend: op basis van de naam als {'fles' if bottle else 'blik'} behandeld"
        if parse_sizes(product) == [(1, None)]:
            guessed.setdefault(product, "Geen maat in de naam: één stuk van onbekende maat (?cl)")
        rows.append(Row(customer, product, bottle, (record.get("Voornaam") or "").strip()))
    warnings = [f"{reason}: {product}" for product, reason in sorted(guessed.items())]
    if skipped:
        warnings.append(f"{skipped} regels zonder product overgeslagen: daar komt geen etiket voor")
    if nameless:
        warnings.append(f"{nameless} regels zonder naam: onder één klant '?' samengevoegd, de blikken delen houders")
    warnings += [
        f"Eén naam met verschillende voornamen ({', '.join(sorted(firsts))}): als één klant behandeld, {name}"
        for name, firsts in sorted(first_names.items())
        if len(firsts) > 1
    ]
    return rows, warnings


# --- Product names -------------------------------------------------------------------------------------------------


def parse_sizes(product: str) -> list[tuple[int, float | None]]:
    """What one unit of the offer holds: (number, size in cl) per size in the name; None for an unknown size. A name
    without a size is one item of unknown size."""
    items = []
    for count, size in SIZE.findall(product):
        items.append((int(count) if count else 1, None if size.startswith("?") else float(size.replace(",", "."))))
    return items or [(1, None)]


def size_text(size: float | None) -> str:
    if size is None:
        return "?cl"
    return f"{size:g}".replace(".", ",") + "cl"


def _is_style_tag(part: str) -> bool:
    """(WILD), (PALE / IPA), ((BA)OATMEALSTOUT): letters, all capitals"""
    letters = [ch for ch in part if ch.isalpha()]
    return bool(letters) and all(ch.isupper() for ch in letters)


def base_words(product: str) -> list[str]:
    """The words of the name without its style tag and its sizes: what the label name is made of"""
    text = PARENTHESIZED.sub(lambda match: "" if _is_style_tag(match.group(0)) else match.group(0), product)
    words = SIZE.sub("", text).split()
    while words and not any(ch.isalnum() for ch in words[-1]):
        words.pop()
    return words or product.split()


def _matches(words: list[str], prefix: list[str], suffix: list[str]) -> bool:
    """Whether a name (its words) starts with ``prefix`` and ends with ``suffix``, without the two overlapping"""
    if len(words) < len(prefix) + len(suffix) or words[: len(prefix)] != prefix:
        return False
    return not suffix or words[len(words) - len(suffix) :] == suffix


def _is_filler(word: str) -> bool:
    """A word a name should not end on: a filler (x, the, de) or one without two letters or digits (/, &, I)"""
    return word.casefold() in FILLERS or sum(ch.isalnum() for ch in word) < 2


def _balanced(text: str) -> bool:
    """No part of a name starts or ends inside parentheses or brackets: "… Chocolate)" is not a name"""
    depth = 0
    for ch in text:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def _readable(prefix: list[str], suffix: list[str], full: bool) -> bool:
    """The first part does not end on a filler and both parts have whole parentheses; the part after … starts with a
    letter or digit and has a word of two letters or more; a shortened name has at least MIN_NAME_CHARS characters"""
    if not full and _is_filler(prefix[-1]):
        return False
    if not all(_balanced(" ".join(part)) for part in (prefix, suffix)):
        return False
    if suffix and not (
        any(ch.isalnum() for ch in suffix[0]) and any(sum(ch.isalpha() for ch in word) >= 2 for word in suffix)
    ):
        return False
    return full or len(" ".join(prefix + suffix)) >= MIN_NAME_CHARS


def _fallback_names(product: str, ws: list[str]) -> tuple[str, str]:
    """The names of a product that is also the start of another: with its sizes, and with its style tag and sizes"""
    sizes = " / ".join(
        f"{count}x{size_text(size)}" if count > 1 else size_text(size) for count, size in parse_sizes(product)
    )
    base = " ".join(ws)
    tags = " ".join(
        match.group(0)
        for match in PARENTHESIZED.finditer(product)
        if _is_style_tag(match.group(0)) and not SIZE.search(match.group(0))
    )
    return f"{base} {sizes}", " ".join(part for part in (base, tags, sizes) if part)


def label_names(products) -> tuple[dict[str, str], list[str]]:
    """The shortest name per product that fits no other product of the pick list: the first words (at least two),
    maybe followed by … and the last words. Returns the names and a warning per product that has none."""
    words = {product: base_words(product) for product in products}
    folded = {product: [word.casefold() for word in ws] for product, ws in words.items()}
    names, warnings, fallback = {}, [], []
    for product, ws in words.items():
        own = folded[product]
        others = [f for other, f in folded.items() if other != product]
        n = len(ws)
        best = None
        for k in range(min(2, n), n + 1):
            for m in range(n - k if k < n else 1):
                if m and k + m >= n:
                    continue
                if not _readable(ws[:k], ws[n - m :] if m else [], full=k == n):
                    continue
                if any(_matches(other, own[:k], own[n - m :] if m else []) for other in others):
                    continue
                text = " ".join(ws[:k]) + (" … " + " ".join(ws[n - m :]) if m else "")
                cost = (len(text) + (ELLIPSIS_COST if m else 0), m, k)
                if best is None or cost < best[0]:
                    best = (cost, text)
        if best is None:
            fallback.append(product)
        else:
            names[product] = best[1]
    # The whole name is also the start of another name: the sizes tell them apart; when that is not enough, the style
    # tag too, and then a number, so that no two offers ever have the same name on the labels
    taken = {name.casefold() for name in names.values()}
    candidates = {product: _fallback_names(product, words[product]) for product in fallback}
    open_products = list(fallback)
    for level in range(2):
        counts = Counter(candidates[product][level].casefold() for product in open_products)
        for product in list(open_products):
            name = candidates[product][level]
            if counts[name.casefold()] == 1 and name.casefold() not in taken:
                names[product] = name
                taken.add(name.casefold())
                open_products.remove(product)
                warnings.append(
                    f"Naam valt samen met een andere, {'maat' if level == 0 else 'stijl en maat'} erbij: {name}"
                )
    for product in open_products:
        number = 2
        while f"{candidates[product][1]} #{number}".casefold() in taken:
            number += 1
        names[product] = f"{candidates[product][1]} #{number}"
        taken.add(names[product].casefold())
        warnings.append(f"Naam niet te onderscheiden van een andere aanbieding, nummer erbij: {names[product]}")
    return names, warnings


# --- Customer names ------------------------------------------------------------------------------------------------


def _name_parts(full: str, first_name: str = "") -> tuple[str, list[str], str]:
    """(first name, particles, surname) of a pick list name: the first name is the Voornaam column when the name
    starts with it (Henk Jan), otherwise the first word; particles (van, de, der) are those words wherever they stand
    (the bot keeps them after the surname: "Bergen van"), a nickname in parentheses is left out, the rest is the
    surname"""

    def without_nickname(text: str) -> list[str]:
        return [word for word in text.split() if not (word.startswith("(") or word.endswith(")"))]

    words = without_nickname(full)
    if not words:
        return full.strip() or "?", [], ""
    given = without_nickname(first_name)
    if given and words[: len(given)] == given:
        first, rest = " ".join(given), words[len(given) :]
    else:
        first, rest = words[0], words[1:]
    particles = [word for word in rest if word.casefold() in PARTICLES]
    surname = " ".join(word for word in rest if word.casefold() not in PARTICLES)
    return first, particles, surname


def _name_levels(full: str, first_name: str = "") -> list[tuple[str, int]]:
    """The names of a customer from short to long, each with the number of surname letters in it: first name and the
    initial of the surname (as the bot writes a customer in the group), then with the particles (Bram v B), then more
    letters of the surname"""
    first, particles, surname = _name_parts(full, first_name)
    if not surname:
        return [(" ".join([first, *particles]), 0)]
    infix = "".join(word[0] for word in particles)
    levels = [(f"{first} {surname[0]}", 1)]
    for length in range(1, len(surname) + 1):
        levels.append((" ".join(part for part in (first, infix, surname[:length]) if part), length))
    seen, unique = set(), []
    for name, length in levels:
        if name not in seen:
            seen.add(name)
            unique.append((name, length))
    return unique


def customer_names(customers, first_names: dict[str, str] | None = None) -> dict[str, str]:
    """A short name per customer that no other customer of the pick list has. Everyone starts with the shortest form.
    Of the customers who share a name, those who only need their particles added (Bram v B) take that step first, so
    the other keeps the short name (Bram B); when there are none, they all take the next, longer form. This goes on
    until no two are the same, or there is no longer form (two customers with the same full name are one customer in
    the pick list anyway). ``first_names`` has the first name of a customer (the Voornaam column) when known."""
    first_names = first_names or {}
    levels = {customer: _name_levels(customer, first_names.get(customer, "")) for customer in customers}
    level = dict.fromkeys(levels, 0)
    while True:
        names = {customer: levels[customer][level[customer]][0] for customer in levels}
        by_name = defaultdict(list)
        for customer, name in names.items():
            by_name[name.casefold()].append(customer)
        moved = False
        for sharing in by_name.values():
            if len(sharing) < 2:
                continue
            can_move = [customer for customer in sharing if level[customer] + 1 < len(levels[customer])]
            # Adding particles costs no surname letters: those customers move first
            particle_step = [
                customer
                for customer in can_move
                if levels[customer][level[customer] + 1][1] == levels[customer][level[customer]][1]
            ]
            for customer in particle_step or can_move:
                level[customer] += 1
                moved = True
        if not moved:
            return names


# --- Typesetting -------------------------------------------------------------------------------------------------

FONT_FILES = ["/System/Library/Fonts/Supplemental/Arial Narrow Bold.ttf", "/Library/Fonts/Arial Narrow Bold.ttf"]
STANDARD_FONT = "Helvetica-Bold"


def _font_path() -> str | None:
    """The Arial Narrow Bold file of this Mac, if it has one"""
    return next((p for p in FONT_FILES if Path(p).exists()), None)


def _register_font() -> str:
    """Arial Narrow Bold (narrow, so more text fits) when the Mac has it, else Helvetica Bold"""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    path = _font_path()
    if path is None:
        return STANDARD_FONT
    name = "Label-bold"
    if name not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(name, path))
    return name


def _printable(text: str, font: str) -> str:
    """The text without characters the font cannot print (an emoji in a name); accents fall back to the letter"""
    return _convert(text, font)[0]


def _convert(text: str, font: str) -> tuple[str, str]:
    """(the printable text, the characters that were left out because not even their letter without accent exists)"""
    from reportlab.pdfbase import pdfmetrics

    face = getattr(pdfmetrics.getFont(font), "face", None)

    def supported(char: str) -> bool:
        # A TrueType font says which characters it has; Helvetica has those of Windows-1252
        if face is not None:
            return ord(char) in face.charToGlyph
        return char.encode("cp1252", errors="ignore") != b""

    out, dropped = [], []
    for ch in text:
        if supported(ch):
            out.append(ch)
        else:
            base = unicodedata.normalize("NFKD", ch)[:1]
            if base and base != ch and supported(base):
                out.append(base)
            elif not ch.isspace():
                dropped.append(ch)
    return "".join(out), "".join(dropped)


def rotated(columns: int) -> bool:
    """Whether the text of a part is turned a quarter: then it runs along the height of the label"""
    return columns >= ROTATE_FROM


class Typesetter:
    """How the text of a block falls into rows at 7 pt bold in a part of 1/columns of the label width: words wrap to
    the next row, a word longer than the row is cut"""

    def __init__(self):
        from reportlab.pdfbase.pdfmetrics import stringWidth

        self.font = _register_font()
        self._string_width = stringWidth
        self.dropped: set[str] = set()  # characters left out of a text because the font has no glyph for them

    def width(self, text: str) -> float:
        return self._string_width(text, self.font, FONT_SIZE)

    def clean(self, text: str) -> str:
        printable, dropped = _convert(text, self.font)
        self.dropped.update(dropped)
        return printable

    @staticmethod
    def room(columns: int) -> float:
        """The length of a row in one of ``columns`` parts"""
        if rotated(columns):
            return (LABEL_HEIGHT_MM - 2 * MARGIN_MM) * POINTS_PER_MM
        return (LABEL_WIDTH_MM / columns - 2 * MARGIN_MM) * POINTS_PER_MM

    @staticmethod
    def max_lines(columns: int) -> int:
        """The number of rows in one of ``columns`` parts"""
        if rotated(columns):
            return int((LABEL_WIDTH_MM / columns - 2 * MARGIN_MM) * POINTS_PER_MM // LINE_HEIGHT)
        return MAX_LINES

    def wrap(self, text: str, first_room: float, room: float) -> list[str]:
        rows: list[str] = []
        current = ""
        for word in text.split():
            candidate = f"{current} {word}" if current else word
            if self.width(candidate) <= (room if rows else first_room):
                current = candidate
                continue
            if current:
                rows.append(current)
            while self.width(word) > (room if rows else first_room):
                cut = len(word) - 1
                while cut > 1 and self.width(word[:cut]) > (room if rows else first_room):
                    cut -= 1
                rows.append(word[:cut])
                word = word[cut:]
            current = word
        if current or not rows:
            rows.append(current)
        return rows

    def rows(self, block: Block, columns: int) -> list[tuple[str, str]]:
        """(text, counter) per row of the block"""
        room = self.room(columns)
        out = []
        for line in block.lines:
            right = self.clean(line.right)
            first_room = room - (self.width(right) + COUNTER_GAP if right else 0)
            for index, part in enumerate(self.wrap(self.clean(line.text), first_room, room)):
                out.append((part, right if index == 0 else ""))
        return out

    def column_room(self, block: Block, columns: int) -> float:
        """The length of a row in one text column of the block"""
        gutter = 2 * MARGIN_MM * POINTS_PER_MM
        return (self.room(columns) - (block.split - 1) * gutter) / block.split

    def place(self, block: Block, columns: int) -> tuple[list[tuple[int, int, str, str]], bool]:
        """(row, text column, text, counter) per row of the block, and whether it all fits the part. In text columns
        the rows of one offer stay together."""
        if block.split == 1:
            rows = self.rows(block, columns)
            return [(i, 0, text, right) for i, (text, right) in enumerate(rows)], len(rows) <= self.max_lines(columns)
        head = self.rows(Block(block.lines[:HEAD_LINES]), columns)
        placed = [(i, 0, text, right) for i, (text, right) in enumerate(head)]
        room, max_lines = self.column_room(block, columns), self.max_lines(columns)
        fits, column, row = columns == 1 and len(head) <= max_lines, 0, len(head)
        for line in block.lines[HEAD_LINES:]:
            parts = self.wrap(self.clean(line.text), room, room)
            if row + len(parts) > max_lines and row > len(head):
                column, row = column + 1, len(head)
            if column >= block.split or row + len(parts) > max_lines:
                fits = False
            placed += [(row + i, column, part, "") for i, part in enumerate(parts)]
            row += len(parts)
        return placed, fits

    def fits(self, block: Block, columns: int) -> bool:
        return self.place(block, columns)[1]


# --- Planning ------------------------------------------------------------------------------------------------------


def pack_cans(cans: int) -> list[tuple[int, int]]:
    """The containers for the cans of one customer of one size: (capacity, cans in it), the largest first"""
    boxes, rest = divmod(cans, BOX)
    containers = [(BOX, BOX)] * boxes
    if rest >= BOX_FROM:
        return containers + [(BOX, rest)]
    fours, rest = divmod(rest, HOLDER_4)
    containers += [(HOLDER_4, HOLDER_4)] * fours
    # Holders are only used full: the rest goes in a holder of 2, a last can is labelled on its own
    twos, rest = divmod(rest, HOLDER_2)
    containers += [(HOLDER_2, HOLDER_2)] * twos
    if rest:
        containers.append((SINGLE, SINGLE))
    return containers


def container_text(capacity: int, cans: int, size: float | None) -> str:
    if capacity == SINGLE:
        return f"Los blik: 1 × {size_text(size)}"
    kind = "Doos" if capacity == BOX else "Houder"
    return f"{kind} {capacity}: {cans} × {size_text(size)}"


def _side_by_side(blocks: list[Block], typesetter: Typesetter) -> list[list[Block]]:
    """The blocks in order on labels: a block joins the label before it when all its blocks still fit"""
    labels: list[list[Block]] = []
    for block in blocks:
        if labels:
            trial = labels[-1] + [block]
            if len(trial) <= MAX_COLUMNS and all(typesetter.fits(b, len(trial)) for b in trial):
                labels[-1] = trial
                continue
        labels.append([block])
    return labels


def _bottle_labels(rows: list[Row], plan: Plan, typesetter: Typesetter) -> None:
    """Per offer, then per customer: a part per bottle, side by side on as few labels as fit; one label may hold the
    bottles of different customers and offers"""
    units = Counter((row.product, row.customer) for row in rows if row.bottle)
    blocks = []
    for (product, customer), count in sorted(units.items(), key=lambda kv: (kv[0][0].casefold(), kv[0][1].casefold())):
        bottles = count * sum(number for number, _ in parse_sizes(product))
        plan.bottles += bottles
        plan.bottle_orders += 1
        name = plan.customers[customer]
        blocks += [
            Block([Line(name, f"{number}/{bottles}" if bottles > 1 else ""), Line(plan.names[product])])
            for number in range(1, bottles + 1)
        ]
    plan.labels += [Label("bottle", label) for label in _side_by_side(blocks, typesetter)]


def _container_blocks(name: str, counter: str, header: str, offers: list[str], typesetter: Typesetter) -> list[Block]:
    """The block of one container. When its offers do not fit one column of a whole label, the block fills a whole
    label with the offers in 2 text columns; the offers that do not fit that either continue in a next block."""
    blocks: list[Block] = []
    while True:
        head = [Line(name, counter), Line(header + (" (vervolg)" if blocks else ""))]
        block = Block([*head, *map(Line, offers)])
        if typesetter.fits(block, 1):
            blocks.append(block)
            return blocks
        taken = len(offers)
        while taken > 1 and not typesetter.fits(Block([*head, *map(Line, offers[:taken])], split=2), 1):
            taken -= 1
        blocks.append(Block([*head, *map(Line, offers[:taken])], split=2))
        offers = offers[taken:]
        if not offers:
            return blocks


def _can_labels(rows: list[Row], plan: Plan, typesetter: Typesetter) -> None:
    """Per size, then per customer (picking one size at a time keeps fewer boxes on the table): the cans of all offers
    of a customer and size together, in boxes and holders, a block per container; the blocks side by side in that
    order, also of different customers. The counter runs per customer and size: those containers come out together."""
    per_customer: dict[str, dict[float | None, Counter]] = defaultdict(lambda: defaultdict(Counter))
    for row in rows:
        if not row.bottle:
            for count, size in parse_sizes(row.product):
                per_customer[row.customer][size][row.product] += count

    placed = []  # (size order, customer order, blocks of one container)
    for customer in sorted(per_customer, key=str.casefold):
        sizes = per_customer[customer]
        for size in sorted(sizes, key=lambda s: (s is None, s or 0)):
            offers = sizes[size]
            containers = []
            # The offer with the most cans first, so an offer stays in as few containers as possible
            cans = [
                product
                for product, count in sorted(offers.items(), key=lambda kv: (-kv[1], plan.names[kv[0]].casefold()))
                for _ in range(count)
            ]
            plan.cans += len(cans)
            start = 0
            for capacity, number in pack_cans(len(cans)):
                plan.containers[capacity] += 1
                containers.append((capacity, number, Counter(cans[start : start + number])))
                start += number
            for index, (capacity, number, content) in enumerate(containers, start=1):
                container = _container_blocks(
                    plan.customers[customer],
                    f"{index}/{len(containers)}" if len(containers) > 1 else "",
                    container_text(capacity, number, size),
                    [f"{count}× {plan.names[product]}" for product, count in content.items()],
                    typesetter,
                )
                placed.append(((size is None, size or 0), customer.casefold(), container))
    # A stable sort: within a size and customer, the containers keep their order (largest first)
    placed.sort(key=lambda entry: entry[:2])
    blocks = [block for *_, container in placed for block in container]
    plan.labels += [Label("can", label) for label in _side_by_side(blocks, typesetter)]


def plan_labels(rows: list[Row], typesetter: Typesetter | None = None) -> Plan:
    """All labels in print order: the bottles, then the cans"""
    typesetter = typesetter or Typesetter()
    plan = Plan()
    plan.names, plan.warnings = label_names(dict.fromkeys(row.product for row in rows))
    plan.customers = customer_names(
        dict.fromkeys(row.customer for row in rows), {row.customer: row.first_name for row in rows if row.first_name}
    )
    _bottle_labels(rows, plan, typesetter)
    _can_labels(rows, plan, typesetter)
    plan.warnings += _clipped(plan.labels, typesetter)
    return plan


def _clipped(labels: list[Label], typesetter: Typesetter) -> list[str]:
    """A warning per part whose text does not fit: the drawing cuts it off (the last row ends on …, rows beyond are left
    out), so the operator has to check that label"""
    return [
        f"Tekst past niet op het etiket en is ingekort: {block.lines[0].text}, {block.lines[1].text}"
        for label in labels
        for block in label.blocks
        if len(block.lines) > 1 and not typesetter.fits(block, len(label.blocks))
    ]


# --- Drawing -------------------------------------------------------------------------------------------------------


@dataclass
class Part:
    """One part of a label as it is drawn: a frame (turned a quarter when ``rotated``) with text at points in it"""

    left: float  # points from the left edge of the label
    width: float  # the width of the part on the label
    rotated: bool
    frame: tuple[float, float]  # (width, height) of the frame the text is set in: turned, the label height is its width
    texts: list[tuple[float, float, str, str]]  # (x, baseline from the bottom of the frame, text, "left" or "right")
    logo: tuple[float, float, float] | None = None  # (x, y from the bottom of the frame, size) of the logo, if any


def logo_spot(
    frame: tuple[float, float], texts: list[tuple[float, float, str, str]], typesetter: Typesetter
) -> tuple[float, float, float] | None:
    """The largest square in the bottom right corner of the frame (inside the margin) that stays LOGO_GAP_MM away from
    every text; None when it is smaller than LOGO_MIN_MM"""
    frame_width, frame_height = frame
    margin, gap, step = (value * POINTS_PER_MM for value in (MARGIN_MM, LOGO_GAP_MM, LOGO_STEP_MM))
    boxes = []
    for x, baseline, text, align in texts:
        text_width = typesetter.width(text)
        left = x if align == "left" else x - text_width
        boxes.append((left + text_width, baseline - 0.25 * FONT_SIZE))  # (right edge, bottom of the descenders)
    size = min(frame_width, frame_height) - 2 * margin
    while size >= LOGO_MIN_MM * POINTS_PER_MM:
        left, top = frame_width - margin - size, margin + size
        if all(right + gap <= left or bottom - gap >= top for right, bottom in boxes):
            return left, margin, size
        size -= step
    return None


def _shorten(text: str, room: float, typesetter: Typesetter) -> str:
    """The last row of a block with more rows than fit: cut, with …"""
    while text and typesetter.width(text + "…") > room:
        text = text[:-1]
    return text + "…"


def label_parts(label: Label, typesetter: Typesetter) -> list[Part]:
    """Where the text of a label goes: the same for the PDF and for the printer"""
    width, height = LABEL_WIDTH_MM * POINTS_PER_MM, LABEL_HEIGHT_MM * POINTS_PER_MM
    margin = MARGIN_MM * POINTS_PER_MM
    columns = len(label.blocks)
    column_width = width / columns
    parts = []
    for number, block in enumerate(label.blocks):
        placed, _ = typesetter.place(block, columns)
        max_lines = typesetter.max_lines(columns)
        if block.split == 1 and len(placed) > max_lines:
            _, _, text, right = placed[max_lines - 1]
            room = typesetter.room(columns) - (typesetter.width(right) + COUNTER_GAP if right else 0)
            placed = placed[: max_lines - 1] + [(max_lines - 1, 0, _shorten(text, room, typesetter), right)]
        turned = rotated(columns)
        frame_width, frame_height = (height, column_width) if turned else (column_width, height)
        step = typesetter.column_room(block, columns) + 2 * margin
        texts = []
        for row, column, text, right in placed:
            if row >= max_lines or column >= block.split:
                continue
            baseline = frame_height - margin - 0.8 * FONT_SIZE - row * LINE_HEIGHT
            texts.append((margin + column * step, baseline, text, "left"))
            if right:
                texts.append((frame_width - margin, baseline, right, "right"))
        frame = (frame_width, frame_height)
        logo = logo_spot(frame, texts, typesetter)
        parts.append(Part(number * column_width, column_width, turned, frame, texts, logo))
    return parts


def render_pdf(labels: list[Label], path: Path, typesetter: Typesetter | None = None) -> None:
    from reportlab.pdfgen import canvas

    typesetter = typesetter or Typesetter()
    width, height = LABEL_WIDTH_MM * POINTS_PER_MM, LABEL_HEIGHT_MM * POINTS_PER_MM
    pdf = canvas.Canvas(str(path), pagesize=(width, height))
    pdf.setTitle("UBBC leveretiketten")

    for label in labels:
        for part in label_parts(label, typesetter):
            if part.left:
                # The tear line: short, because the parts are side by side
                pdf.setDash(1.5, 1.5)
                pdf.setLineWidth(0.4)
                pdf.line(part.left, 0, part.left, height)
                pdf.setDash()
            pdf.saveState()
            if part.rotated:
                # The text runs down the part; turn the part a quarter to the left to read it
                pdf.translate(part.left, height)
                pdf.rotate(-90)
            else:
                pdf.translate(part.left, 0)
            pdf.setFont(typesetter.font, FONT_SIZE)
            for x, baseline, text, align in part.texts:
                (pdf.drawRightString if align == "right" else pdf.drawString)(x, baseline, text)
            if part.logo:
                x, y, size = part.logo
                pdf.drawImage(str(LOGO_FILE), x, y, size, size)
            pdf.restoreState()
        pdf.showPage()
    pdf.save()


# --- Printer bitmap (Bluetooth) ------------------------------------------------------------------------------------

NO_BITMAP_FONT = "Arial Narrow Bold ontbreekt, nodig voor afdrukken via Bluetooth (de tekst moet passen zoals berekend)"

# The printer prints 203 dpi: 8 dots per mm, a label is 400 x 200 dots
DOTS_PER_MM = 8
DASH_DOTS = 4  # a dash of the tear line, and the gap after it


def label_bitmap(label: Label, typesetter: Typesetter):
    """The label as a black-and-white image of 400 x 200 dots (Pillow, mode "1": 0 is black)"""
    from PIL import Image, ImageDraw, ImageFont

    scale = DOTS_PER_MM / POINTS_PER_MM
    size = (LABEL_WIDTH_MM * DOTS_PER_MM, LABEL_HEIGHT_MM * DOTS_PER_MM)
    # The layout is measured with the same font (Typesetter); another font would overflow the parts
    font_path = _font_path()
    if font_path is None:
        raise SystemExit(f"{NO_BITMAP_FONT}: {', '.join(FONT_FILES)}")
    font = ImageFont.truetype(font_path, FONT_SIZE * scale)
    image = Image.new("L", size, 255)
    draw = ImageDraw.Draw(image)
    for part in label_parts(label, typesetter):
        left = round(part.left * scale)
        frame = Image.new("L", (round(part.frame[0] * scale), round(part.frame[1] * scale)), 255)
        frame_draw = ImageDraw.Draw(frame)
        for x, baseline, text, align in part.texts:
            anchor = "rs" if align == "right" else "ls"
            frame_draw.text((x * scale, (part.frame[1] - baseline) * scale), text, font=font, fill=0, anchor=anchor)
        if part.logo:
            x, y, side = part.logo
            dots = round(side * scale)
            logo = Image.open(LOGO_FILE).convert("L").resize((dots, dots), Image.Resampling.LANCZOS)
            frame.paste(logo, (round(x * scale), round((part.frame[1] - y - side) * scale)))
        if part.rotated:
            # Turned a quarter to the right: the text runs down, as in the PDF
            frame = frame.rotate(-90, expand=True)
        image.paste(frame, (left, 0))
        if left:
            # The tear line, over the edge of the part
            for y in range(0, size[1], 2 * DASH_DOTS):
                draw.line([(left, y), (left, y + DASH_DOTS - 1)], fill=0)
    return image.point(lambda value: 255 if value >= 128 else 0, "1")


TSPL_HEADER = f"SIZE {LABEL_WIDTH_MM} mm,{LABEL_HEIGHT_MM} mm\r\nDIRECTION 1\r\n".encode()


def tspl_label(label: Label, typesetter: Typesetter) -> bytes:
    """One label in TSPL, the printer's language: a BITMAP and a PRINT"""
    bitmap = label_bitmap(label, typesetter)
    width_bytes = bitmap.width // 8
    return b"".join(
        [f"CLS\r\nBITMAP 0,0,{width_bytes},{bitmap.height},0,".encode(), bitmap.tobytes(), b"\r\nPRINT 1,1\r\n"]
    )


def tspl_job(labels: list[Label], typesetter: Typesetter) -> bytes:
    """The labels in TSPL, the printer's language: one BITMAP per label"""
    return TSPL_HEADER + b"".join(tspl_label(label, typesetter) for label in labels)


# --- Output --------------------------------------------------------------------------------------------------------

# Bluetooth: the printer is a Bluetooth LE device (ITPP941BT-…-LE) with a serial service; macOS cannot add it as a
# printer, so the script sends TSPL itself
BLUETOOTH_NAME = "ITPP941"
BLUETOOTH_WRITE = "49535343-8841-43f4-a8d4-ecbe34729bb3"


def _printing_off() -> SystemExit:
    return SystemExit("Afdrukken staat uit (PRINTING_ENABLED in scripts/picklist_labels.py); alleen de PDF is gemaakt")


def send_to_printer(path: Path, first: int = 1) -> None:
    """The PDF to the printer queue over USB (CUPS), from label ``first``; success means queued, not printed"""
    if not PRINTING_ENABLED:
        raise _printing_off()
    command = [
        "lp",
        "-d",
        PRINTER,
        "-o",
        f"PageSize=Custom.{LABEL_WIDTH_MM}x{LABEL_HEIGHT_MM}mm",
        "-o",
        "fit-to-page=false",
    ]
    if first > 1:
        command += ["-o", f"page-ranges={first}-"]
    try:
        subprocess.run([*command, str(path)], check=True)
    except FileNotFoundError as error:
        raise SystemExit("Afdrukken via USB mislukt: het commando lp ontbreekt") from error
    except subprocess.CalledProcessError as error:
        raise SystemExit(
            f"Afdrukken via USB mislukt: lp gaf code {error.returncode} (printer {PRINTER} bekend?)"
        ) from error


def send_over_bluetooth(header: bytes, labels: list[bytes], first: int = 1) -> None:
    """The TSPL job to the printer over Bluetooth LE, a label at a time in pieces of what one write takes; every write
    waits for the printer, so its buffer never overflows. A label is only printed once it is sent whole, so after a
    failure the labels before ``first`` + the number sent are out and ``--from`` continues after them."""
    if not PRINTING_ENABLED:
        raise _printing_off()
    import asyncio

    try:
        from bleak import BleakClient, BleakScanner
        from bleak.exc import BleakError
    except ImportError as error:
        raise SystemExit(
            "bleak ontbreekt: start het script met test_env/bin/python (scripts/sync-venv.sh installeert het)"
        ) from error

    sent = 0

    async def send():
        nonlocal sent
        device = await BleakScanner.find_device_by_filter(
            lambda d, adv: (d.name or adv.local_name or "").startswith(BLUETOOTH_NAME), timeout=15
        )
        if device is None:
            raise SystemExit(
                "Printer niet gevonden via Bluetooth: staat hij aan, en is hij niet met een ander apparaat verbonden?"
            )
        async with BleakClient(device) as client:
            characteristic = client.services.get_characteristic(BLUETOOTH_WRITE)
            if characteristic is None:
                raise SystemExit(
                    "Dit Bluetooth-apparaat heeft de verwachte schrijfdienst niet: is het de etikettenprinter?"
                )
            piece = max(characteristic.max_write_without_response_size, 20)

            async def write(data: bytes) -> None:
                for start in range(0, len(data), piece):
                    await client.write_gatt_char(BLUETOOTH_WRITE, data[start : start + piece], response=True)

            await write(header)
            for label in labels:
                await write(label)
                sent += 1

    try:
        asyncio.run(send())
    except (BleakError, OSError, TimeoutError) as error:
        raise SystemExit(
            f"Bluetooth-verbinding mislukt na {sent} van {len(labels)} etiketten ({type(error).__name__}: {error}). "
            f"Controleer de printer en ga verder met --from {first + sent}"
        ) from error


def sample_labels(labels: list[Label]) -> list[Label]:
    """A test print: the first label of every layout (bottle or can, how many parts, text columns, holders, a
    continuation), at most SAMPLE_SIZE"""
    seen, sample = set(), []
    for label in labels:
        headers = tuple(block.lines[1].text.split(":")[0] if label.kind == "can" else "" for block in label.blocks)
        layout = (
            label.kind,
            len(label.blocks),
            max(block.split for block in label.blocks),
            any("(vervolg)" in block.lines[1].text for block in label.blocks if label.kind == "can"),
            tuple(sorted(set(headers))),
        )
        if layout not in seen:
            seen.add(layout)
            sample.append(label)
    return sample[:SAMPLE_SIZE]


def summary(plan: Plan, rows: list[Row], path: Path, list_names: bool, sample: int | None = None) -> str:
    bottle_labels = sum(1 for label in plan.labels if label.kind == "bottle")
    can_labels = len(plan.labels) - bottle_labels
    containers = ", ".join(
        f"{plan.containers[c]} × " + ("los blik" if c == SINGLE else f"{'doos' if c == BOX else 'houder'} {c}")
        for c in sorted(plan.containers, reverse=True)
    )
    lines = [
        f"Picklijst: {len(rows)} regels, {len({r.customer for r in rows})} klanten, {len(plan.names)} aanbiedingen",
        f"Flessen: {plan.bottles} in {plan.bottle_orders} bestellingen: {bottle_labels} etiketten",
        f"Blikken: {plan.cans} in {containers or 'geen houders'}: {can_labels} etiketten",
        f"Totaal: {len(plan.labels)} etiketten",
        f"PDF: {path}" + (f" (proefdruk: {sample} etiketten, één per opmaak)" if sample is not None else ""),
    ]
    if list_names:
        lines.append("Namen op de etiketten:")
        lines += [f"  {name}  =  {product}" for product, name in sorted(plan.names.items(), key=lambda kv: kv[1])]
    if plan.warnings:
        lines.append("Let op:")
        lines += [f"  {warning}" for warning in plan.warnings]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Leveretiketten (50x25 mm) uit een picklijst")
    parser.add_argument("picklist", type=Path, help="de picklijst (CSV) uit de orderexport (/erl)")
    parser.add_argument("-o", "--output", type=Path, help="de PDF (standaard: naast de picklijst)")
    parser.add_argument("--list-names", action="store_true", help="de naam per aanbieding op de etiketten weergeven")
    parser.add_argument(
        "--print",
        nargs="?",
        const="usb",
        choices=["usb", "bluetooth"],
        help=f"afdrukken op {PRINTER}: via usb (standaard) of bluetooth",
    )
    parser.add_argument(
        "--sample",
        action="store_true",
        help=f"proefdruk: van elke opmaak alleen het eerste etiket (hoogstens {SAMPLE_SIZE})",
    )
    parser.add_argument(
        "--from",
        dest="first",
        type=int,
        default=1,
        metavar="N",
        help="afdrukken vanaf etiket N (verder na een mislukte afdruk; de PDF heeft altijd alle etiketten)",
    )
    args = parser.parse_args(argv)

    if args.print and not PRINTING_ENABLED:
        print(
            "Afdrukken staat uit (PRINTING_ENABLED in scripts/picklist_labels.py); er is niets gemaakt", file=sys.stderr
        )
        return 2

    if args.print == "bluetooth" and _font_path() is None:
        print(f"{NO_BITMAP_FONT}: {', '.join(FONT_FILES)}", file=sys.stderr)
        return 1

    try:
        import reportlab  # noqa: F401
    except ImportError:
        print(
            "reportlab ontbreekt: start het script met test_env/bin/python (scripts/sync-venv.sh installeert het)",
            file=sys.stderr,
        )
        return 1

    rows, warnings = read_picklist(args.picklist)
    if not rows:
        print("De picklijst is leeg", file=sys.stderr)
        return 1
    typesetter = Typesetter()
    plan = plan_labels(rows, typesetter)
    plan.warnings = warnings + plan.warnings
    labels = sample_labels(plan.labels) if args.sample else plan.labels
    if not 1 <= args.first <= len(labels):
        print(f"--from {args.first}: er zijn {len(labels)} etiketten", file=sys.stderr)
        return 1
    suffix = "_proefdruk" if args.sample else ""
    output = args.output or args.picklist.with_name(f"{args.picklist.stem}_etiketten{suffix}.pdf")
    render_pdf(labels, output, typesetter)
    if typesetter.dropped:
        plan.warnings.append(
            f"Tekens zonder glyph in het lettertype weggelaten: {' '.join(sorted(typesetter.dropped))}"
        )
    print(summary(plan, rows, output, args.list_names, len(labels) if args.sample else None))
    if args.print == "usb":
        send_to_printer(output, args.first)
        print(f"In de printerwachtrij (USB): {len(labels) - args.first + 1} etiketten, vanaf etiket {args.first}")
    elif args.print == "bluetooth":
        send_over_bluetooth(
            TSPL_HEADER, [tspl_label(label, typesetter) for label in labels[args.first - 1 :]], args.first
        )
        print(f"Afgedrukt via bluetooth: {len(labels) - args.first + 1} etiketten, vanaf etiket {args.first}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
