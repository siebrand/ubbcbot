#!/usr/bin/env python3
"""Delivery labels (50x25 mm) from a pick list export: the bottles first, then the cans per customer and size.

The rules that decide the order and the grouping are in docs/picklist-labels.md; keep the two in step.

    test_env/bin/python scripts/picklist_labels.py PICKLIST.csv [-o LABELS.pdf] [--list-names] [--print]

The input is the pick list of the order export (columns Naam, Product, Prijs, Locatie, Verpakking; one row per unit
ordered). The output is a PDF with one 50x25 mm page per label, next to the pick list unless -o says otherwise.
Printing is switched off (PRINTING_ENABLED) until it is explicitly switched on.

It runs in test_env: the PDF needs reportlab, which tests/requirements.txt pins (scripts/sync-venv.sh installs it).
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

# Printing stays off until we switch it on explicitly; until then only the PDF is made
PRINTING_ENABLED = False
PRINTER = "Munbyn_Printer_0"

LABEL_WIDTH_MM = 50
LABEL_HEIGHT_MM = 25
MARGIN_MM = 1

# Can containers: a box of 12, holders of 4 and of 2. A remainder of BOX_FROM cans or more (that would take three
# holders) goes into a box that is not full.
BOX = 12
HOLDER_4 = 4
HOLDER_2 = 2
BOX_FROM = 9

# Offer lines on one can label; more continue on the next label
MAX_OFFER_LINES = 5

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


@dataclass
class Line:
    text: str
    style: str  # "name", "main" or "small"
    right: str = ""  # a counter at the right of the line (2/5)


@dataclass
class Block:
    """What one strip of a label says; a label torn in 2 or 3 has 2 or 3 blocks"""

    lines: list[Line]


@dataclass
class Label:
    kind: str  # "bottle" or "can"
    blocks: list[Block]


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
    for record in records:
        product = (record.get("Product") or "").strip()
        if not product:
            continue
        customer = (record.get("Naam") or "").strip() or "?"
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
        rows.append(Row(customer, product, bottle))
    warnings = [f"{reason}: {product}" for product, reason in sorted(guessed.items())]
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


def label_names(products) -> tuple[dict[str, str], list[str]]:
    """The shortest name per product that fits no other product of the pick list: the first words (at least two),
    maybe followed by … and the last words. Returns the names and a warning per product that has none."""
    words = {product: base_words(product) for product in products}
    folded = {product: [word.casefold() for word in ws] for product, ws in words.items()}
    names, warnings = {}, []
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
            # The whole name is also the start of another name: the sizes tell them apart
            sizes = " / ".join(
                f"{count}x{size_text(size)}" if count > 1 else size_text(size) for count, size in parse_sizes(product)
            )
            names[product] = f"{' '.join(ws)} {sizes}"
            warnings.append(f"Naam valt samen met een andere, maat toegevoegd: {names[product]}")
        else:
            names[product] = best[1]
    return names, warnings


# --- Customer names ------------------------------------------------------------------------------------------------


def _name_parts(full: str) -> tuple[str, list[str], str]:
    """(first name, particles, surname) of a pick list name: the first word is the first name, particles (van, de,
    der) are those words wherever they stand (the bot keeps them after the surname: "Bergen van"), a nickname in
    parentheses is left out, the rest is the surname"""
    words = [word for word in full.split() if not (word.startswith("(") or word.endswith(")"))]
    if not words:
        return full.strip() or "?", [], ""
    first, rest = words[0], words[1:]
    particles = [word for word in rest if word.casefold() in PARTICLES]
    surname = " ".join(word for word in rest if word.casefold() not in PARTICLES)
    return first, particles, surname


def _name_levels(full: str) -> list[tuple[str, int]]:
    """The names of a customer from short to long, each with the number of surname letters in it: first name and the
    initial of the surname (as the bot writes a customer in the group), then with the particles (Bram v B), then more
    letters of the surname"""
    first, particles, surname = _name_parts(full)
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


def customer_names(customers) -> dict[str, str]:
    """A short name per customer that no other customer of the pick list has. Everyone starts with the shortest form.
    Of the customers who share a name, those who only need their particles added (Bram v B) take that step first, so
    the other keeps the short name (Bram B); when there are none, they all take the next, longer form. This goes on
    until no two are the same, or there is no longer form (two customers with the same full name are one customer in
    the pick list anyway)."""
    levels = {customer: _name_levels(customer) for customer in customers}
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


# --- Planning ------------------------------------------------------------------------------------------------------


def split_bottles(bottles: int) -> list[int]:
    """Strips per label for the bottles of one order: labels of 3 strips, the rest in labels of 2, never a strip
    left over (4 = 2 + 2); one bottle is one whole label"""
    if bottles <= 1:
        return [1] if bottles == 1 else []
    threes, rest = divmod(bottles, 3)
    if rest == 0:
        return [3] * threes
    if rest == 2:
        return [3] * threes + [2]
    return [3] * (threes - 1) + [2, 2]


def pack_cans(cans: int) -> list[tuple[int, int]]:
    """The containers for the cans of one customer of one size: (capacity, cans in it), the largest first"""
    boxes, rest = divmod(cans, BOX)
    containers = [(BOX, BOX)] * boxes
    if rest >= BOX_FROM:
        return containers + [(BOX, rest)]
    fours, rest = divmod(rest, HOLDER_4)
    containers += [(HOLDER_4, HOLDER_4)] * fours
    if rest == 3:
        containers.append((HOLDER_4, 3))
    elif rest:
        containers.append((HOLDER_2, rest))
    return containers


def container_text(capacity: int, cans: int, size: float | None) -> str:
    kind = "Doos" if capacity == BOX else "Houder"
    return f"{kind} {capacity}: {cans} × {size_text(size)}"


def _bottle_labels(rows: list[Row], plan: Plan) -> None:
    """Per offer, then per customer: a strip per bottle, on labels of 3 or 2 strips"""
    units = Counter((row.product, row.customer) for row in rows if row.bottle)
    for (product, customer), count in sorted(units.items(), key=lambda kv: (kv[0][0].casefold(), kv[0][1].casefold())):
        bottles = count * sum(number for number, _ in parse_sizes(product))
        plan.bottles += bottles
        plan.bottle_orders += 1
        number = 0
        for strips in split_bottles(bottles):
            blocks = []
            for _ in range(strips):
                number += 1
                counter = f"{number}/{bottles}" if bottles > 1 else ""
                name = plan.customers[customer]
                blocks.append(Block([Line(name, "name", counter), Line(plan.names[product], "main")]))
            plan.labels.append(Label("bottle", blocks))


def _can_labels(rows: list[Row], plan: Plan) -> None:
    """Per customer, then per size: the cans of all offers together, in boxes and holders, a label per container"""
    per_group: dict[tuple[str, float | None], Counter] = defaultdict(Counter)
    for row in rows:
        if not row.bottle:
            for count, size in parse_sizes(row.product):
                per_group[(row.customer, size)][row.product] += count

    def group_order(item):
        (customer, size), _ = item
        return customer.casefold(), size is None, size or 0

    for (customer, size), offers in sorted(per_group.items(), key=group_order):
        # The offer with the most cans first, so an offer stays in as few containers as possible
        cans = [
            product
            for product, count in sorted(offers.items(), key=lambda kv: (-kv[1], plan.names[kv[0]].casefold()))
            for _ in range(count)
        ]
        plan.cans += len(cans)
        containers = pack_cans(len(cans))
        start = 0
        for index, (capacity, number) in enumerate(containers, start=1):
            plan.containers[capacity] += 1
            content = Counter(cans[start : start + number])
            start += number
            offer_lines = [Line(f"{count}× {plan.names[product]}", "main") for product, count in content.items()]
            for part in range(0, len(offer_lines), MAX_OFFER_LINES):
                header = container_text(capacity, number, size) + (" (vervolg)" if part else "")
                lines = [
                    Line(plan.customers[customer], "name", f"{index}/{len(containers)}"),
                    Line(header, "small"),
                    *offer_lines[part : part + MAX_OFFER_LINES],
                ]
                plan.labels.append(Label("can", [Block(lines)]))


def plan_labels(rows: list[Row]) -> Plan:
    """All labels in print order: the bottles, then the cans"""
    plan = Plan()
    plan.names, plan.warnings = label_names(dict.fromkeys(row.product for row in rows))
    plan.customers = customer_names(dict.fromkeys(row.customer for row in rows))
    _bottle_labels(rows, plan)
    _can_labels(rows, plan)
    return plan


# --- PDF -----------------------------------------------------------------------------------------------------------

FONT_SIZES = {"name": 10.0, "main": 8.0, "small": 7.0}
MIN_FONT_SIZE = 5.0
MAX_SCALE = 1.6  # a label with little text gets larger letters, up to this factor
LINE_SPACING = 1.15
FONT_FILES = {
    "bold": ["/System/Library/Fonts/Supplemental/Arial Narrow Bold.ttf", "/Library/Fonts/Arial Narrow Bold.ttf"],
    "regular": ["/System/Library/Fonts/Supplemental/Arial Narrow.ttf", "/Library/Fonts/Arial Narrow.ttf"],
}
STANDARD_FONTS = {"bold": "Helvetica-Bold", "regular": "Helvetica"}


def _register_fonts() -> dict[str, str]:
    """Arial Narrow (narrow, so more text fits) when the Mac has it, else Helvetica"""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    fonts = {}
    for role, paths in FONT_FILES.items():
        path = next((p for p in paths if Path(p).exists()), None)
        if path is None:
            return dict(STANDARD_FONTS)
        name = f"Label-{role}"
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, path))
        fonts[role] = name
    return fonts


def _printable(text: str, font: str) -> str:
    """The text without characters the font cannot print (an emoji in a name); accents fall back to the letter"""
    from reportlab.pdfbase import pdfmetrics

    face = getattr(pdfmetrics.getFont(font), "face", None)

    def supported(char: str) -> bool:
        # A TrueType font says which characters it has; Helvetica has those of Windows-1252
        if face is not None:
            return ord(char) in face.charToGlyph
        return char.encode("cp1252", errors="ignore") != b""

    out = []
    for ch in text:
        if supported(ch):
            out.append(ch)
        else:
            base = unicodedata.normalize("NFKD", ch)[:1]
            if base and base != ch and supported(base):
                out.append(base)
    return "".join(out)


def render_pdf(labels: list[Label], path: Path) -> None:
    from reportlab.lib.units import mm
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen import canvas

    fonts = _register_fonts()
    width, height = LABEL_WIDTH_MM * mm, LABEL_HEIGHT_MM * mm
    margin = MARGIN_MM * mm
    pdf = canvas.Canvas(str(path), pagesize=(width, height))
    pdf.setTitle("UBBC leveretiketten")

    for label in labels:
        strip_height = height / len(label.blocks)
        for number, block in enumerate(label.blocks):
            top = height - number * strip_height
            if number:
                pdf.setDash(1.5, 1.5)
                pdf.setLineWidth(0.4)
                pdf.line(0, top, width, top)
                pdf.setDash()
            available = strip_height - 2 * margin
            needed = sum(FONT_SIZES[line.style] * LINE_SPACING for line in block.lines)
            scale = min(MAX_SCALE, available / needed)
            y = top - margin - (available - needed * scale) / 2
            for line in block.lines:
                font = fonts["bold" if line.style == "name" else "regular"]
                size = max(MIN_FONT_SIZE, FONT_SIZES[line.style] * scale)
                text = _printable(line.text, font)
                right = _printable(line.right, fonts["regular"])
                right_size = min(size, FONT_SIZES["small"])
                room = width - 2 * margin - (stringWidth(right, fonts["regular"], right_size) + 2 if right else 0)
                text_width = stringWidth(text, font, size)
                if text_width > room:
                    size = max(MIN_FONT_SIZE, size * room / text_width)
                    while text and stringWidth(text, font, size) > room:
                        text = text[:-2] + "…"
                y -= FONT_SIZES[line.style] * scale * LINE_SPACING
                baseline = y + FONT_SIZES[line.style] * scale * (LINE_SPACING - 1) + 0.2 * size
                pdf.setFont(font, size)
                pdf.drawString(margin, baseline, text)
                if right:
                    pdf.setFont(fonts["regular"], right_size)
                    pdf.drawRightString(width - margin, baseline, right)
        pdf.showPage()
    pdf.save()


# --- Output --------------------------------------------------------------------------------------------------------


def send_to_printer(path: Path) -> None:
    if not PRINTING_ENABLED:
        raise SystemExit(
            "Afdrukken staat uit (PRINTING_ENABLED in scripts/picklist_labels.py); alleen de PDF is gemaakt"
        )
    page_size = f"PageSize=Custom.{LABEL_WIDTH_MM}x{LABEL_HEIGHT_MM}mm"
    subprocess.run(["lp", "-d", PRINTER, "-o", page_size, "-o", "fit-to-page=false", str(path)], check=True)


def summary(plan: Plan, rows: list[Row], path: Path, list_names: bool) -> str:
    bottle_labels = sum(1 for label in plan.labels if label.kind == "bottle")
    can_labels = len(plan.labels) - bottle_labels
    containers = ", ".join(
        f"{plan.containers[c]} × {'doos' if c == BOX else 'houder'} {c}" for c in sorted(plan.containers, reverse=True)
    )
    lines = [
        f"Picklijst: {len(rows)} regels, {len({r.customer for r in rows})} klanten, {len(plan.names)} aanbiedingen",
        f"Flessen: {plan.bottles} in {plan.bottle_orders} opdrachten: {bottle_labels} etiketten",
        f"Blikken: {plan.cans} in {containers or 'geen houders'}: {can_labels} etiketten",
        f"Totaal: {len(plan.labels)} etiketten in {path}",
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
    parser.add_argument("picklist", type=Path, help="de picklijst (CSV) uit de orderexport")
    parser.add_argument("-o", "--output", type=Path, help="de PDF (standaard: naast de picklijst)")
    parser.add_argument("--list-names", action="store_true", help="de naam per aanbieding op de etiketten weergeven")
    parser.add_argument("--print", action="store_true", help=f"naar {PRINTER} sturen (staat uit)")
    args = parser.parse_args(argv)

    if args.print and not PRINTING_ENABLED:
        print(
            "Afdrukken staat uit (PRINTING_ENABLED in scripts/picklist_labels.py); er is niets gemaakt", file=sys.stderr
        )
        return 2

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
    plan = plan_labels(rows)
    plan.warnings = warnings + plan.warnings
    output = args.output or args.picklist.with_name(f"{args.picklist.stem}_etiketten.pdf")
    render_pdf(plan.labels, output)
    print(summary(plan, rows, output, args.list_names))
    if args.print:
        send_to_printer(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
