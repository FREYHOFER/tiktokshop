import csv
import json
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import generate as g

NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
FIELDS = ["title", "author", "subtitle", "publisher", "language", "binding", "price", "ean", "blurb"]


def ld_of(page: str) -> dict:
    return json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', page, re.S).group(1))


def snapshot(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
            for p in root.rglob("*") if p.is_file()}


class GeneratorTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def build(self, input_csv=g.DEFAULT_INPUT, out="out", **options):
        books, self.report = g.generate(input_csv, g.DEFAULT_CONFIG, self.tmp / out, **options)
        return books, self.tmp / out

    def csv_with(self, *rows) -> Path:
        path = self.tmp / "books.csv"
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        return path

    def test_pages_contain_title_isbn_jsonld_and_are_linked(self):
        books, out = self.build()
        self.assertEqual(len(books), 5)
        index = (out / "index.html").read_text(encoding="utf-8")
        for book in books:
            page = (out / g.book_path(book)).read_text(encoding="utf-8")
            self.assertIn(g.escape(book["title"]), page)
            self.assertIn(book["isbn"], page)
            self.assertIn(f'<link rel="canonical" href="https://example.invalid/{g.book_path(book)}">', page)
            self.assertIn(f'href="{g.book_path(book)}"', index)
            data = ld_of(page)
            self.assertEqual((data["@type"], data["name"], data["isbn"]), ("Book", book["title"], book["isbn"]))
            self.assertEqual(data["offers"], {"@type": "Offer", "price": book["price"], "priceCurrency": "EUR"})

    def test_sitemap_lists_every_page(self):
        _, out = self.build()
        locs = {e.text for e in ET.parse(out / "sitemap.xml").iter(NS + "loc")}
        pages = {p.relative_to(out).as_posix() for p in out.rglob("*.html")}
        self.assertEqual(locs, {"https://example.invalid/" + ("" if p == "index.html" else p) for p in pages})

    def test_no_noindex_and_robots_allows_crawling(self):
        _, out = self.build()
        for name, content in snapshot(out).items():
            self.assertNotIn("noindex", content.lower(), name)
            self.assertNotIn("nofollow", content.lower(), name)
        robots = (out / "robots.txt").read_text(encoding="utf-8")
        self.assertNotIn("Disallow", robots)
        self.assertIn("Sitemap: https://example.invalid/sitemap.xml", robots)

    def test_escaping(self):
        evil = '</script><script>alert("x")</script> & $title'
        path = self.csv_with({"title": evil, "author": '<b>A"', "ean": "9783492067317", "blurb": evil})
        books, out = self.build(path)
        page = (out / g.book_path(books[0])).read_text(encoding="utf-8")
        self.assertNotIn("<script>alert", page)
        self.assertNotIn("<b>", page)
        self.assertEqual(page.count("</script>"), 1)
        self.assertEqual(ld_of(page)["description"], evil)
        self.assertNotIn("<script>alert", (out / "index.html").read_text(encoding="utf-8"))

    def test_missing_data_is_not_invented(self):
        path = self.csv_with({"title": "T", "author": "A", "ean": "9783492067317", "price": "0"})
        books, out = self.build(path)
        page = (out / g.book_path(books[0])).read_text(encoding="utf-8")
        data = ld_of(page)
        for key in ("offers", "description", "publisher", "inLanguage"):
            self.assertNotIn(key, data)
        self.assertNotIn("Preis", page)
        self.assertNotIn("Beschreibung", page)

    def test_invalid_rows_are_skipped_and_reported(self):
        good = {"title": "T", "author": "A", "ean": "9783492067317"}
        books, _ = self.build(self.csv_with(good, {**good, "ean": "9783492067318"}, {**good, "ean": "../x"}))
        self.assertEqual([b["isbn"] for b in books], ["9783492067317"])
        self.assertEqual([e["reason"] for e in self.report if e["severity"] == "skipped"],
                         ["ISBN ungültig", "ISBN ungültig"])

    def test_removed_books_leave_no_stale_page(self):
        self.build()
        _, out = self.build(self.csv_with({"title": "T", "author": "A", "ean": "9783492067317"}))
        self.assertEqual([p.name for p in (out / "buecher").iterdir()], ["t-9783492067317.html"])

    def test_deterministic_and_committed_example_is_current(self):
        _, first = self.build(out="a")
        _, second = self.build(out="b")
        self.assertEqual(snapshot(first), snapshot(second))
        self.assertEqual(snapshot(first), snapshot(g.DEFAULT_OUT))

    def test_price_parsing_is_strict(self):
        for raw, expected in {"17": "17.00", "17,9": "17.90", "12,99 €": "12.99", "": None, "0": None,
                              "0.001": None, "1e3": None, "1.299,00": None, "-5": None, "NaN": None}.items():
            self.assertEqual(g.parse_price(raw), expected, raw)

    def test_slugs_and_names(self):
        self.assertEqual(g.slugify("Äpfel, Öl & Über-Maß: Café №1"), "aepfel-oel-ueber-mass-cafe-no1")
        self.assertEqual(g.slugify("A\u0308rger"), "aerger")  # zerlegter Umlaut
        self.assertEqual(g.slugify("三体 !!!"), "buch")
        self.assertEqual(g.slugify("../..\\x"), "x")
        self.assertLessEqual(len(g.slugify("Wort " * 100)), g.SLUG_MAX)
        self.assertLessEqual(len(g.slugify("x" * 500)), g.SLUG_MAX)
        self.assertEqual(g.natural_name("Davis, Jr."), "Davis, Jr.")

    def test_shifted_columns_and_conflicting_duplicates(self):
        path = self.tmp / "raw.csv"
        path.write_text("title,author,ean,price\n"
                        "Gut,\"Muster, Eva; Beispiel, Tom\",978-3-492-06731-7,10.00\n"
                        "Gut,\"Muster, Eva\",9783492067317,12.00\n"
                        "Verrutscht,Muster, Eva,9783328113669,10.00\n"
                        "Kurz,A\n", encoding="utf-8")
        books, out = self.build(path)
        self.assertEqual(len(books), 1)
        data = ld_of((out / g.book_path(books[0])).read_text(encoding="utf-8"))
        self.assertNotIn("offers", data)
        self.assertEqual([a["name"] for a in data["author"]], ["Eva Muster", "Tom Beispiel"])
        self.assertEqual(sorted(e["line"] for e in self.report if e["line"] > 3), [4, 5])
        self.assertIn("Preise widersprechen sich", self.report[0]["reason"])

    def test_broken_input_keeps_existing_output(self):
        _, out = self.build()
        before = snapshot(out)
        bad = self.tmp / "bad.csv"
        for content in (b"title;author;ean;price\n", b"title,author,ean,price\n\xfc,A,1,1\n",
                        b"title,author,ean,price\nT,A,x,1\n", b"title,author,ean,price\n\"T,A,1,1\n"):
            bad.write_bytes(content)
            with self.assertRaises(ValueError):
                self.build(bad)
            self.assertEqual(snapshot(out), before)

    def test_large_synthetic_catalog(self):
        rows = synthetic_rows(500)
        path = self.csv_with(*rows)
        books, out = self.build(path, sitemap_size=120, report_path=self.tmp / "report.csv")
        skipped = [e for e in self.report if e["severity"] == "skipped"]
        self.assertEqual(len(books) + len(skipped), 500)
        self.assertEqual((len(books), len(skipped)), (420, 80))
        self.assertEqual(sum(e["severity"] == "warning" for e in self.report), 40)
        with (self.tmp / "report.csv").open(encoding="utf-8", newline="") as handle:
            self.assertEqual(len(list(csv.DictReader(handle))), len(self.report))

        paths = [g.book_path(b) for b in books]
        self.assertEqual(len(set(paths)), len(paths))
        for p in paths:
            self.assertRegex(p, r"^buecher/[a-z0-9-]+-97[89]\d{10}\.html$")

        pages = {p.relative_to(out).as_posix() for p in out.rglob("*.html")}
        self.assertEqual(len(pages), 420 + 5)
        index = ET.parse(out / "sitemap.xml").getroot()
        self.assertEqual(index.tag, NS + "sitemapindex")
        locs = []
        for child in index.iter(NS + "loc"):
            part = [e.text for e in ET.parse(out / child.text.rsplit("/", 1)[1]).iter(NS + "loc")]
            self.assertLessEqual(len(part), 120)
            locs += part
        self.assertEqual(len(locs), len(set(locs)))
        self.assertEqual(set(locs), {"https://example.invalid/" + ("" if p == "index.html" else p) for p in pages})

        linked, tags = [], []
        for name in pages:
            text = (out / name).read_text(encoding="utf-8")
            tags.append(re.search(r"<title>(.*?)</title>", text).group(1))
            linked += re.findall(r'href="(buecher/[^"]+)"', text)
            if name.startswith("buecher/"):
                ld_of(text)
                meta = re.search(r'<meta name="description" content="(.*?)">', text).group(1)
                self.assertLessEqual(len(g.unescape(meta)), g.META_MAX)
        self.assertEqual(sorted(linked), sorted(paths))
        self.assertEqual(len(set(tags)), len(tags))

        # Zeilenreihenfolge ändert keine URL.
        reordered, _ = self.build(self.csv_with(*reversed(rows)), out="b")
        self.assertEqual({g.book_path(b) for b in reordered}, set(paths))

        # Kleinerer Lauf räumt Unterseiten und Teil-Sitemaps weg.
        self.build()
        self.assertEqual(list(out.glob("seite-*.html")) + list(out.glob("sitemap-*.xml")), [])
        self.assertEqual(len(list((out / "buecher").iterdir())), 5)


def isbn13(number: int) -> str:
    body = f"978{number:09d}"
    check = -sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(body)) % 10
    return body + str(check)


def synthetic_rows(count: int) -> list[dict]:
    """Deterministischer Testkatalog: je 25 Zeilen ein Satz Sonder- und Fehlerfälle."""
    titles = ["Über den Wölfen", "Straße & Süden", "Ärger? Öfter!", "Façade – L'été", "三体",
              "Sehr langer Titel " * 30, "Gleicher Titel", "Gleicher Titel", '<b>"Zitat"</b> $x', "=1+1"]
    rows = []
    for i in range(count):
        row = {"title": titles[i % 10] if i % 25 < 10 else f"Buch Nummer {i}",
               "author": "Müller-Lüdenscheidt, Jörg", "ean": isbn13(i), "price": "9,99"}
        case = i % 25
        if case == 10:
            row["ean"] = ""
        elif case == 11:
            row["ean"] = row["ean"][:-1] + str((int(row["ean"][-1]) + 1) % 10)
        elif case == 12:
            row["ean"] = isbn13(i - 12)  # Duplikat
        elif case == 13:
            row["price"] = ""
        elif case == 14:
            row["price"] = "auf Anfrage"
        elif case == 15:
            row["title"] = ""
        rows.append(row)
    rows[13]["blurb"] = "lang " * 40_000
    return rows


if __name__ == "__main__":
    unittest.main()
