"""scripts/picklist_labels.py: the order and grouping of delivery labels from a pick list (made-up customers)."""

import csv

import picklist_labels as pl
import pytest


def bottle(customer, product):
    return pl.Row(customer, product, True)


def can(customer, product):
    return pl.Row(customer, product, False)


def texts(label):
    return [[line.text for line in block.lines] for block in label.blocks]


class TestSizes:
    @pytest.mark.parametrize(
        ("product", "sizes"),
        [
            ("Azvex Lolling (CUSTARDALE) 44cl", [(1, 44.0)]),
            ("Verdant Putty 2027 / Nova Putty (NEDIPA) 2x44cl", [(2, 44.0)]),
            ("Cloudwater Limited Barrel-Aged Set (BAIMPSTOUT) 6x37,5cl", [(6, 37.5)]),
            ("Sierra Nevada Ruthless Rye / West Ghost (RYEIPA / WCIPA) 35,5cl / 47,3cl", [(1, 35.5), (1, 47.3)]),
            ("Alvinne-Hopfengrund TBD (WILD) ??cl", [(1, None)]),
            ("Nieuwjaarsborrel 2027", [(1, None)]),
        ],
    )
    def test_what_one_unit_holds(self, product, sizes):
        assert pl.parse_sizes(product) == sizes

    def test_size_text(self):
        assert [pl.size_text(s) for s in (44.0, 37.5, None)] == ["44cl", "37,5cl", "?cl"]


class TestOfferNames:
    def test_the_style_tag_and_size_are_left_out(self):
        assert pl.base_words("Stadsbrouwerij Wageningen Grand Tsaar ((BA)OATMEALSTOUT) 3x33cl") == [
            "Stadsbrouwerij",
            "Wageningen",
            "Grand",
            "Tsaar",
        ]

    def test_a_parenthesized_part_in_lower_case_stays(self):
        assert "(season" in pl.base_words("3 Fonteinen Pruim (season 22|23) Blend No. 18 (WILD) 75cl")

    PRODUCTS = [
        "Azvex Lolling (CUSTARDALE) 44cl",
        "Azvex Leaf Sheep / Radiotrophic Fungus (PALE / IPA) 2x44cl",
        "Azvex Seagull Queen (TIPA) 44cl",
        "Funky Fluid BA Day 2026: Cuvee #1 (ABO) 37,5cl",
        "Funky Fluid BA Day 2026: Cuvee #2 (ABO) 37,5cl",
        "Zichovec x Moersleutel Winter Affair Gossip (IMPSTOUT) 44cl",
        "Take Your Time Dolcita Citra / Double Flip (DIV) 4x33cl",
        "Verdant Don't Fear the Ferryman (+ Cherry & Chocolate) (IMPSTOUT) 2x44cl",
        "Verdant Don't Fear The Ferryman Coconut & Vanilla (IMPSTOUT) 44cl",
    ]

    def test_names(self):
        names, warnings = pl.label_names(self.PRODUCTS)

        assert names[self.PRODUCTS[0]] == "Azvex Lolling"
        assert names[self.PRODUCTS[1]] == "Azvex Leaf Sheep"  # at least 12 characters
        assert names[self.PRODUCTS[3]] == "Funky Fluid … Cuvee #1"  # the end tells them apart
        assert names[self.PRODUCTS[5]] == "Zichovec x Moersleutel"  # not ending on a filler
        assert names[self.PRODUCTS[6]] == "Take Your Time"
        assert ")" not in names[self.PRODUCTS[7]].split("…")[-1][:2]  # never starting inside parentheses
        assert warnings == []

    def test_no_name_fits_another_offer(self):
        names, _ = pl.label_names(self.PRODUCTS)

        for product, name in names.items():
            head, _, tail = name.partition(" … ")
            for other in self.PRODUCTS:
                if other == product:
                    continue
                words = " ".join(pl.base_words(other)).casefold()
                assert not (words.startswith(head.casefold()) and words.endswith(tail.casefold())), (name, other)

    def test_a_name_that_starts_another_gets_its_size(self):
        names, warnings = pl.label_names(["Track Beamer (IPA) 44cl", "Track Beamer Frames (IPA) 2x44cl"])

        assert names["Track Beamer (IPA) 44cl"] == "Track Beamer 44cl"
        assert len(warnings) == 1


class TestCustomerNames:
    def test_the_short_form_of_the_bot(self):
        assert pl.customer_names(["Anna Smit", "Kees", "Piet Jansen (pj)"]) == {
            "Anna Smit": "Anna S",
            "Kees": "Kees",
            "Piet Jansen (pj)": "Piet J",
        }

    def test_a_first_name_of_several_words_from_the_voornaam_column(self):
        names = pl.customer_names(["Henk Jan Ensing", "Anna Smit"], {"Henk Jan Ensing": "Henk Jan"})

        assert names == {"Henk Jan Ensing": "Henk Jan E", "Anna Smit": "Anna S"}

    def test_without_the_voornaam_column_the_first_word_is_the_first_name(self):
        assert pl.customer_names(["Henk Jan Ensing"]) == {"Henk Jan Ensing": "Henk J"}

    def test_a_voornaam_the_name_does_not_start_with_is_not_used(self):
        assert pl.customer_names(["Henk Jan Ensing"], {"Henk Jan Ensing": "Piet"}) == {"Henk Jan Ensing": "Henk J"}

    def test_the_voornaam_column_is_read(self, tmp_path):
        path = tmp_path / "picklijst.csv"
        path.write_text(
            "Naam,Voornaam,Product,Prijs,Locatie,Verpakking\n"
            '"Henk Jan Ensing","Henk Jan","Azvex Lolling 44cl",€2.50,"","blik"\n',
            encoding="utf-8",
        )
        rows, _ = pl.read_picklist(path)

        assert pl.plan_labels(rows).customers == {"Henk Jan Ensing": "Henk Jan E"}

    def test_a_particle_tells_two_apart_and_the_other_keeps_the_short_form(self):
        names = pl.customer_names(["Bram Bergen", "Bram Bergen van"])

        assert names == {"Bram Bergen": "Bram B", "Bram Bergen van": "Bram v B"}

    def test_more_letters_when_particles_do_not_help(self):
        assert pl.customer_names(["Anna Smit", "Anna Smeets", "Jan Vos van der", "Jan Vries de"]) == {
            "Anna Smit": "Anna Smi",
            "Anna Smeets": "Anna Sme",
            "Jan Vos van der": "Jan vd V",
            "Jan Vries de": "Jan d V",
        }

    def test_never_the_full_name_when_a_short_one_is_unique(self):
        names = pl.customer_names(["Maximiliaan Berg-Jansen der van"])

        assert names == {"Maximiliaan Berg-Jansen der van": "Maximiliaan B"}


class TestTypesetting:
    def test_a_long_word_is_cut_and_every_row_fits(self):
        typesetter = pl.Typesetter()
        room = typesetter.room(3)

        rows = typesetter.wrap("Brouwerij Stadsbrouwerijwageningenzuid Grand Tsaar", room, room)

        assert "".join(rows).replace(" ", "") == "BrouwerijStadsbrouwerijwageningenzuidGrandTsaar"
        assert all(typesetter.width(row) <= room for row in rows)
        assert len(rows) > 2

    def test_the_counter_stays_on_the_first_row(self):
        block = pl.Block([pl.Line("Anna S", "2/6"), pl.Line("Funky Fluid … Cuvee #1")])

        rows = pl.Typesetter().rows(block, 3)

        assert rows[0] == ("Anna S", "2/6")
        assert all(right == "" for _, right in rows[1:])

    def test_eight_lines_of_7_pt_on_a_label(self):
        assert pl.MAX_LINES == 8

    def test_parts_have_their_text_turned_for_longer_lines(self):
        typesetter = pl.Typesetter()

        assert not pl.rotated(1)
        assert pl.rotated(2)
        assert pl.rotated(3)
        assert typesetter.room(3) == typesetter.room(2) > (pl.LABEL_WIDTH_MM / 3) * pl.POINTS_PER_MM
        assert typesetter.max_lines(3) == 5
        assert typesetter.max_lines(2) == pl.MAX_LINES


class TestSplits:
    @pytest.mark.parametrize(
        ("cans", "containers"),
        [
            (1, [(1, 1)]),
            (2, [(2, 2)]),
            (3, [(2, 2), (1, 1)]),
            (4, [(4, 4)]),
            (6, [(4, 4), (2, 2)]),
            (7, [(4, 4), (2, 2), (1, 1)]),
            (8, [(4, 4), (4, 4)]),
            (9, [(4, 4), (4, 4), (1, 1)]),
            (10, [(12, 10)]),
            (12, [(12, 12)]),
            (14, [(12, 12), (2, 2)]),
            (23, [(12, 12), (12, 11)]),
        ],
    )
    def test_cans_in_boxes_and_holders(self, cans, containers):
        assert pl.pack_cans(cans) == containers
        assert sum(n for _, n in containers) == cans


class TestPlan:
    def test_bottles_first_per_offer_then_customer_and_cans_per_size_then_customer(self):
        rows = [
            can("Kees Bakker", "Azvex Lolling (CUSTARDALE) 44cl"),
            bottle("Kees Bakker", "Mogwaï Never Again (2023) (WILD) 33cl"),
            bottle("Anna Smit", "Mogwaï Never Again (2023) (WILD) 33cl"),
            bottle("Anna Smit", "Funky Fluid BA Day 2026: Cuvee #1 (ABO) 37,5cl"),
            can("Anna Smit", "Birbant Whisper (DBIPA) 50cl"),
        ]

        plan = pl.plan_labels(rows)

        assert [label.kind for label in plan.labels] == ["bottle", "can"]
        assert [block[:2] for label in plan.labels for block in texts(label)] == [
            ["Anna S", "Funky Fluid BA"],
            ["Anna S", "Mogwaï Never"],
            ["Kees B", "Mogwaï Never"],
            ["Kees B", "Los blik: 1 × 44cl"],
            ["Anna S", "Los blik: 1 × 50cl"],
        ]

    def test_cans_per_size_and_the_counter_runs_per_customer_and_size(self):
        rows = [can("Anna Smit", "Birbant Whisper (DBIPA) 50cl")] * 3 + [
            can("Kees Bakker", "Azvex Lolling (CUSTARDALE) 44cl"),
            can("Anna Smit", "Azvex Lolling (CUSTARDALE) 44cl"),
            can("Anna Smit", "Brouwerij Onbekend Mysterie"),
        ]

        plan = pl.plan_labels(rows)

        parts = [
            (block.lines[0].text, block.lines[0].right, block.lines[1].text)
            for label in plan.labels
            for block in label.blocks
        ]
        assert parts == [
            ("Anna S", "", "Los blik: 1 × 44cl"),
            ("Kees B", "", "Los blik: 1 × 44cl"),
            ("Anna S", "1/2", "Houder 2: 2 × 50cl"),
            ("Anna S", "2/2", "Los blik: 1 × 50cl"),
            ("Anna S", "", "Los blik: 1 × ?cl"),
        ]

    def test_the_bottles_of_one_order_share_labels_with_a_counter(self):
        rows = [bottle("Anna Smit", "De Meester BA Series (BABARLEYWINE) 3x33cl")] * 2

        plan = pl.plan_labels(rows)

        assert [len(label.blocks) for label in plan.labels] == [3, 3]  # side by side
        counters = [block.lines[0].right for label in plan.labels for block in label.blocks]
        assert counters == [f"{n}/6" for n in range(1, 7)]

    def test_bottles_of_different_customers_share_a_label(self):
        rows = [bottle("Anna Smit", "Mogwaï Never Again (WILD) 33cl")] * 2 + [
            bottle("Kees Bakker", "Mogwaï Never Again (WILD) 33cl"),
            bottle("Piet Jansen", "Mogwaï Never Again (WILD) 33cl"),
        ]

        plan = pl.plan_labels(rows)

        assert [[block[0] for block in texts(label)] for label in plan.labels] == [
            ["Anna S", "Anna S", "Kees B"],
            ["Piet J"],
        ]

    def test_cans_of_one_size_are_counted_together_over_offers(self):
        rows = [
            can("Anna Smit", "Verdant Putty 2027 (NEDIPA) 2x44cl"),
            can("Anna Smit", "Verdant Putty 2027 (NEDIPA) 2x44cl"),
            can("Anna Smit", "Azvex Lolling (CUSTARDALE) 44cl"),
            can("Anna Smit", "Sierra Nevada Ruthless Rye / West Ghost (RYEIPA) 35,5cl / 47,3cl"),
        ]

        plan = pl.plan_labels(rows)

        blocks = [block for label in plan.labels for block in texts(label)]
        assert [block[1:] for block in blocks] == [
            ["Los blik: 1 × 35,5cl", "1× Sierra Nevada"],
            ["Houder 4: 4 × 44cl", "4× Verdant Putty"],
            ["Los blik: 1 × 44cl", "1× Azvex Lolling"],
            ["Los blik: 1 × 47,3cl", "1× Sierra Nevada"],
        ]
        assert plan.cans == 7

    def test_the_containers_of_different_customers_are_side_by_side(self):
        rows = [can("Anna Smit", "Azvex Lolling (CUSTARDALE) 44cl")] * 6 + [can("Kees Bakker", "Azvex Lolling 44cl")]

        plan = pl.plan_labels(rows)

        assert len(plan.labels) == 1
        assert [(block.lines[0].text, block.lines[0].right) for block in plan.labels[0].blocks] == [
            ("Anna S", "1/2"),
            ("Anna S", "2/2"),
            ("Kees B", ""),
        ]

    def test_a_box_with_many_offers_fills_a_label_in_two_columns(self):
        products = [f"Brouwerij Nummer{n} (IPA) 44cl" for n in range(7)] + ["Brouwerij Nummer7 (IPA) 5x44cl"]
        plan = pl.plan_labels([can("Anna Smit", product) for product in products])

        assert len(plan.labels) == 1
        (block,) = plan.labels[0].blocks
        assert block.split == 2
        assert block.lines[1].text == "Doos 12: 12 × 44cl"
        assert len(block.lines) == 2 + 8
        placed, fits = pl.Typesetter().place(block, 1)
        assert fits
        assert {column for _, column, _, _ in placed} == {0, 1}

    def test_a_box_that_does_not_fit_two_columns_continues_on_the_next_label(self):
        products = [f"Brouwerij Met Een Heel Erg Lange Naam Nummer{n} (IPA) 44cl" for n in range(12)]
        plan = pl.plan_labels([can("Anna Smit", product) for product in products])
        typesetter = pl.Typesetter()
        blocks = [block for label in plan.labels for block in label.blocks]

        assert blocks[0].lines[1].text == "Doos 12: 12 × 44cl"
        assert all(block.lines[1].text == "Doos 12: 12 × 44cl (vervolg)" for block in blocks[1:])
        assert sum(len(block.lines) - 2 for block in blocks) == 12
        for label in plan.labels:
            assert all(typesetter.fits(block, len(label.blocks)) for block in label.blocks)

    def test_a_box_in_two_columns_is_never_torn(self):
        block = pl.Block([pl.Line("Anna S"), pl.Line("Doos 12: 12 × 44cl"), pl.Line("1× Azvex Lolling")], split=2)

        assert pl.Typesetter().fits(block, 1)
        assert not pl.Typesetter().fits(block, 2)


class TestReading:
    @staticmethod
    def write(tmp_path, rows, header=("Naam", "Product", "Prijs", "Locatie", "Verpakking")):
        path = tmp_path / "picklist.csv"
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(header)
            writer.writerows(rows)
        return path

    def test_the_packaging_column_decides(self, tmp_path):
        path = self.write(
            tmp_path,
            [
                ["Anna Smit", "Azvex Lolling (CUSTARDALE) 44cl", "€5.00", "Weers", "blik"],
                ["Anna Smit", "Mogwaï Never Again (WILD) 33cl", "€9.00", "Weers", "fles"],
            ],
        )

        rows, warnings = pl.read_picklist(path)

        assert [row.bottle for row in rows] == [False, True]
        assert warnings == []

    def test_a_can_with_a_bottle_size_is_a_bottle(self, tmp_path):
        path = self.write(tmp_path, [["Anna Smit", "La Calavera BRETTernity (MIXEDFERM) 37,5cl", "€9", "W", "blik"]])

        rows, warnings = pl.read_picklist(path)

        assert rows[0].bottle is True
        assert len(warnings) == 1

    def test_without_the_packaging_column_the_name_decides(self, tmp_path):
        path = self.write(
            tmp_path,
            [["Anna Smit", "Hopfengrund Winegrowers Wit (WIT) 75cl", "€9", "W"]],
            header=("Naam", "Product", "Prijs", "Locatie"),
        )

        rows, warnings = pl.read_picklist(path)

        assert rows[0].bottle is True
        assert len(warnings) == 1

    def test_not_a_pick_list(self, tmp_path):
        path = self.write(tmp_path, [["x"]], header=("order_id",))

        with pytest.raises(SystemExit, match="geen picklijst"):
            pl.read_picklist(path)


class TestMain:
    def test_printing_can_be_switched_off(self, tmp_path, capsys, monkeypatch):
        monkeypatch.setattr(pl, "PRINTING_ENABLED", False)
        path = tmp_path / "picklist.csv"
        path.write_text("Naam,Product,Verpakking\nAnna Smit,Azvex Lolling 44cl,blik\n", encoding="utf-8")

        assert pl.main([str(path), "--print"]) == 2
        assert "staat uit" in capsys.readouterr().err
        assert not (tmp_path / "picklist_etiketten.pdf").exists()

    def test_the_pdf_has_a_50x25_page_per_label(self, tmp_path, capsys):
        path = tmp_path / "picklist.csv"
        path.write_text(
            "Naam,Product,Verpakking\nAnna Smit,De Meester BA Series 3x33cl,fles\nAnna Smit,Azvex Lolling 44cl,blik\n",
            encoding="utf-8",
        )

        assert pl.main([str(path)]) == 0

        pdf = (tmp_path / "picklist_etiketten.pdf").read_bytes()
        assert pdf.count(b"/Type /Page\n") + pdf.count(b"/Type /Page ") == 2
        assert b"/MediaBox [ 0 0 141.7323 70.86614 ]" in pdf
        assert "Totaal: 2 etiketten" in capsys.readouterr().out

    def test_a_sample_over_bluetooth(self, tmp_path, capsys, monkeypatch):
        sent = []
        monkeypatch.setattr(
            pl, "send_over_bluetooth", lambda header, labels, first: sent.append((header, labels, first))
        )
        path = tmp_path / "picklist.csv"
        path.write_text(
            "Naam,Product,Verpakking\nAnna Smit,De Meester BA Series 3x33cl,fles\nAnna Smit,Azvex Lolling 44cl,blik\n",
            encoding="utf-8",
        )

        assert pl.main([str(path), "--sample", "--print", "bluetooth"]) == 0

        assert (tmp_path / "picklist_etiketten_proefdruk.pdf").exists()
        assert len(sent) == 1
        header, labels, first = sent[0]
        assert header == pl.TSPL_HEADER
        assert [label.count(b"PRINT 1,1") for label in labels] == [1, 1]
        assert first == 1
        assert "Afgedrukt via bluetooth: 2 etiketten" in capsys.readouterr().out

    def test_print_without_a_choice_is_usb(self, tmp_path, monkeypatch):
        printed = []
        monkeypatch.setattr(pl, "send_to_printer", lambda path, first: printed.append(path))
        path = tmp_path / "picklist.csv"
        path.write_text("Naam,Product,Verpakking\nAnna Smit,Azvex Lolling 44cl,blik\n", encoding="utf-8")

        assert pl.main([str(path), "--print"]) == 0

        assert printed == [tmp_path / "picklist_etiketten.pdf"]


class TestLogo:
    @staticmethod
    def parts(rows):
        typesetter = pl.Typesetter()
        return [part for label in pl.plan_labels(rows, typesetter).labels for part in pl.label_parts(label, typesetter)]

    def test_the_logo_file_is_there(self):
        assert pl.LOGO_FILE.is_file()

    def test_a_whole_label_with_little_text_gets_a_large_logo_in_the_bottom_right_corner(self):
        (part,) = self.parts([can("Piet Jansen", "Birbant Whisper (DBIPA) 50cl")] * 4)

        x, y, size = part.logo
        margin = pl.MARGIN_MM * pl.POINTS_PER_MM
        assert size >= 15 * pl.POINTS_PER_MM
        assert y == margin
        assert x + size == pytest.approx(part.frame[0] - margin)

    def test_the_logo_stays_clear_of_the_text(self):
        typesetter = pl.Typesetter()
        for part in self.parts([can("Piet Jansen", "Birbant Whisper (DBIPA) 50cl")] * 4):
            x, y, size = part.logo
            for left, baseline, text, align in part.texts:
                right = left + typesetter.width(text) if align == "left" else left
                assert right <= x or baseline - 0.25 * pl.FONT_SIZE >= y + size

    def test_no_logo_where_the_text_leaves_no_room(self):
        rows = [can("Lisa Vos", "Brouwerij Onbekend Mysterie 44cl")] * 2 + [
            can("Lisa Vos", "Track Beamer 44cl"),
            can("Henk Jan Ensing", "Azvex Lolling (CUSTARDALE) 44cl"),
        ]

        assert [part.logo for part in self.parts(rows)] == [None, None, None]

    def test_the_logo_is_printed(self):
        typesetter = pl.Typesetter()
        plan = pl.plan_labels([can("Piet Jansen", "Birbant Whisper (DBIPA) 50cl")] * 4, typesetter)

        image = pl.label_bitmap(plan.labels[0], typesetter)

        corner = image.crop((240, 40, 392, 192))  # the bottom right, below the text
        colors = {color: count for count, color in corner.getcolors()}
        assert colors[0] > 1000  # black dots of the logo

    def test_the_pdf_has_the_logo(self, tmp_path):
        typesetter = pl.Typesetter()
        plan = pl.plan_labels([can("Piet Jansen", "Birbant Whisper (DBIPA) 50cl")] * 4, typesetter)
        path = tmp_path / "logo.pdf"

        pl.render_pdf(plan.labels, path, typesetter)

        assert b"/Subtype /Image" in path.read_bytes()


class TestPrinterBitmap:
    def test_a_label_is_400_by_200_dots_black_on_white(self):
        typesetter = pl.Typesetter()
        plan = pl.plan_labels([bottle("Anna Smit", "De Meester BA Series 3x33cl")], typesetter)

        image = pl.label_bitmap(plan.labels[0], typesetter)

        assert image.size == (400, 200)
        assert image.mode == "1"
        colors = {color: count for count, color in image.getcolors()}
        assert 0 < colors[0] < colors[255]  # some text, mostly white

    def test_the_tear_lines_are_printed(self):
        typesetter = pl.Typesetter()
        plan = pl.plan_labels([bottle("Anna Smit", "De Meester BA Series 3x33cl")], typesetter)

        image = pl.label_bitmap(plan.labels[0], typesetter)

        for x in (133, 267):
            assert sum(image.getpixel((x, y)) == 0 for y in range(200)) >= 90

    def test_the_tspl_job_has_a_bitmap_per_label(self):
        typesetter = pl.Typesetter()
        plan = pl.plan_labels([bottle("Anna Smit", "De Meester BA Series 3x33cl")] * 2, typesetter)

        job = pl.tspl_job(plan.labels, typesetter)

        assert job.startswith(b"SIZE 50 mm,25 mm\r\n")
        assert job.count(b"BITMAP 0,0,50,200,0,") == len(plan.labels) == 2
        assert job.count(b"PRINT 1,1\r\n") == 2

    def test_the_sample_has_one_label_per_layout(self):
        rows = (
            [bottle("Anna Smit", "De Meester BA Series 3x33cl")] * 3
            + [bottle("Kees Bakker", "Mogwaï Never Again (WILD) 33cl")]
            + [can("Anna Smit", f"Brouwerij Nummer{n} (IPA) 44cl") for n in range(12)]
            + [can("Kees Bakker", "Azvex Lolling 44cl")] * 7
        )
        labels = pl.plan_labels(rows).labels

        sample = pl.sample_labels(labels)

        assert sample[0] is labels[0]
        assert len(sample) < len(labels)
        assert len(sample) <= pl.SAMPLE_SIZE
        assert {label.kind for label in sample} == {"bottle", "can"}
        assert any(block.split == 2 for label in sample for block in label.blocks)


class TestUniqueOfferNames:
    def test_offers_that_differ_only_in_style_tag_get_the_tag(self):
        products = ["Azvex Lolling (IPA) 44cl", "Azvex Lolling (STOUT) 44cl"]

        names, warnings = pl.label_names(products)

        assert len(set(names.values())) == 2
        assert names[products[0]] == "Azvex Lolling (IPA) 44cl"
        assert len(warnings) == 2

    def test_offers_that_cannot_be_told_apart_are_numbered(self):
        products = ["Azvex Lolling (IPA) 44cl", "Azvex  Lolling (IPA)  44cl"]

        names, warnings = pl.label_names(products)

        assert len(set(names.values())) == 2
        assert any("nummer" in warning for warning in warnings)

    def test_a_fallback_name_never_equals_another_name(self):
        products = ["Track Beamer (IPA) 44cl", "Track Beamer Frames (IPA) 2x44cl", "Track Beamer 44cl Special"]

        names, _ = pl.label_names(products)

        assert len({name.casefold() for name in names.values()}) == 3


class TestReadingWarnings:
    HEADER = "Naam,Voornaam,Product,Prijs,Locatie,Verpakking\n"

    def read(self, tmp_path, body):
        path = tmp_path / "picklist.csv"
        path.write_text(self.HEADER + body, encoding="utf-8")
        return pl.read_picklist(path)

    def test_rows_without_product_are_reported(self, tmp_path):
        rows, warnings = self.read(tmp_path, 'Anna Smit,Anna,"",€1,,blik\nAnna Smit,Anna,Azvex Lolling 44cl,€1,,blik\n')

        assert len(rows) == 1
        assert warnings == ["1 regels zonder product overgeslagen: daar komt geen etiket voor"]

    def test_rows_without_name_are_reported(self, tmp_path):
        rows, warnings = self.read(tmp_path, ",,Azvex Lolling 44cl,€1,,blik\n,,Azvex Lolling 44cl,€1,,blik\n")

        assert {row.customer for row in rows} == {"?"}
        assert any(warning.startswith("2 regels zonder naam") for warning in warnings)

    def test_one_name_with_different_first_names_is_reported(self, tmp_path):
        _, warnings = self.read(
            tmp_path,
            "Jan Jansen,Jan,Azvex Lolling 44cl,€1,,blik\nJan Jansen,Johan,Azvex Lolling 44cl,€1,,blik\n",
        )

        assert len(warnings) == 1
        assert "Jan, Johan" in warnings[0]


class TestCharacters:
    def test_dropped_characters_are_recorded_and_reported(self, tmp_path, capsys):
        typesetter = pl.Typesetter()

        assert typesetter.clean("Anna 🍺 S") == "Anna  S"
        assert typesetter.dropped == {"🍺"}

        path = tmp_path / "picklist.csv"
        path.write_text("Naam,Product,Verpakking\nAnna 🍺 Smit,Azvex Lolling 44cl,blik\n", encoding="utf-8")
        assert pl.main([str(path)]) == 0
        assert "🍺" in capsys.readouterr().out

    def test_an_accent_the_font_lacks_is_not_a_dropped_character(self):
        typesetter = pl.Typesetter()

        assert typesetter.clean("Mogwaï") == "Mogwaï"
        assert typesetter.dropped == set()


class TestClipping:
    def test_a_part_that_does_not_fit_is_reported(self):
        long_offer = " ".join(f"Heel{'x' * 30}{n}" for n in range(14))
        label = pl.Label(
            "can", [pl.Block([pl.Line("Anna S"), pl.Line("Doos 12: 12 × 44cl"), pl.Line(long_offer)], split=2)]
        )

        warnings = pl._clipped([label], pl.Typesetter())

        assert warnings == ["Tekst past niet op het etiket en is ingekort: Anna S, Doos 12: 12 × 44cl"]

    def test_a_normal_plan_has_no_such_warning(self):
        plan = pl.plan_labels([can("Anna Smit", "Azvex Lolling (CUSTARDALE) 44cl")])

        assert plan.warnings == []


class TestPrinting:
    def test_bluetooth_needs_the_font_of_the_layout(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setattr(pl, "FONT_FILES", [])
        path = tmp_path / "picklist.csv"
        path.write_text("Naam,Product,Verpakking\nAnna Smit,Azvex Lolling 44cl,blik\n", encoding="utf-8")

        assert pl.main([str(path), "--print", "bluetooth"]) == 1
        assert "Arial Narrow Bold ontbreekt" in capsys.readouterr().err
        assert not (tmp_path / "picklist_etiketten.pdf").exists()

    def test_from_must_be_a_label_of_the_job(self, tmp_path, capsys):
        path = tmp_path / "picklist.csv"
        path.write_text("Naam,Product,Verpakking\nAnna Smit,Azvex Lolling 44cl,blik\n", encoding="utf-8")

        assert pl.main([str(path), "--from", "2"]) == 1
        assert "--from 2: er zijn 1 etiketten" in capsys.readouterr().err

    def test_usb_failure_is_a_message_not_a_traceback(self, tmp_path, monkeypatch):
        def fail(command, check):
            raise pl.subprocess.CalledProcessError(1, command)

        monkeypatch.setattr(pl.subprocess, "run", fail)

        with pytest.raises(SystemExit, match="Afdrukken via USB mislukt"):
            pl.send_to_printer(tmp_path / "x.pdf")

    def test_usb_continues_from_a_label(self, tmp_path, monkeypatch):
        calls = []
        monkeypatch.setattr(pl.subprocess, "run", lambda command, check: calls.append(command))

        pl.send_to_printer(tmp_path / "x.pdf", first=3)

        assert "page-ranges=3-" in calls[0]

    @staticmethod
    def fake_bleak(monkeypatch, *, fail_at=None, characteristic=True):
        import bleak

        written: list[bytes] = []

        class Characteristic:
            max_write_without_response_size = 100

        class Services:
            def get_characteristic(self, uuid):
                return Characteristic() if characteristic else None

        class Client:
            def __init__(self, device):
                self.services = Services()

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def write_gatt_char(self, uuid, data, response):
                if fail_at is not None and len(written) == fail_at:
                    raise OSError("verbinding weg")
                written.append(data)

        class Scanner:
            @staticmethod
            async def find_device_by_filter(match, timeout):
                return object()

        monkeypatch.setattr(bleak, "BleakClient", Client)
        monkeypatch.setattr(bleak, "BleakScanner", Scanner)
        return written

    def test_bluetooth_sends_the_header_then_every_label(self, monkeypatch):
        written = self.fake_bleak(monkeypatch)

        pl.send_over_bluetooth(b"H" * 10, [b"a" * 250, b"b" * 50])

        assert [len(piece) for piece in written] == [10, 100, 100, 50, 50]

    def test_bluetooth_failure_says_where_to_continue(self, monkeypatch):
        self.fake_bleak(monkeypatch, fail_at=3)  # header, label 1 (one piece), label 2 fails on its second piece

        with pytest.raises(SystemExit, match=r"na 1 van 3 etiketten.*--from 5"):
            pl.send_over_bluetooth(b"H", [b"a" * 50, b"b" * 150, b"c" * 50], first=4)

    def test_bluetooth_without_the_write_service_is_a_message(self, monkeypatch):
        self.fake_bleak(monkeypatch, characteristic=False)

        with pytest.raises(SystemExit, match="schrijfdienst"):
            pl.send_over_bluetooth(b"H", [b"a"])
