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

    def build(self, input_csv=g.DEFAULT_INPUT, out="out"):
        books = g.generate(input_csv, g.DEFAULT_CONFIG, self.tmp / out)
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

    def test_invalid_rows_are_skipped_and_duplicates_fail(self):
        good = {"title": "T", "author": "A", "ean": "9783492067317"}
        books, _ = self.build(self.csv_with(good, {**good, "ean": "9783492067318"}, {**good, "ean": "../x"}))
        self.assertEqual([b["isbn"] for b in books], ["9783492067317"])
        with self.assertRaises(ValueError):
            self.build(self.csv_with(good, good))

    def test_removed_books_leave_no_stale_page(self):
        self.build()
        _, out = self.build(self.csv_with({"title": "T", "author": "A", "ean": "9783492067317"}))
        self.assertEqual([p.name for p in (out / "buecher").iterdir()], ["9783492067317.html"])

    def test_deterministic_and_committed_example_is_current(self):
        _, first = self.build(out="a")
        _, second = self.build(out="b")
        self.assertEqual(snapshot(first), snapshot(second))
        self.assertEqual(snapshot(first), snapshot(g.DEFAULT_OUT))


if __name__ == "__main__":
    unittest.main()
