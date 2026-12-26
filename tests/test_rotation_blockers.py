import csv
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

import openpyxl

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import rotate_tiktok_catalog as catalog
import summarize_automation_run as summary
import tiktok_libri_pipeline as pipeline

HEADERS = ["product_name", "product_description", "main_image", "gtin_code", "price", "quantity", "seller_sku"]


class MissingManufacturer(unittest.TestCase):
    def plan(self, publishers, *argv):
        """Dry-run run() against a temporary workbook without any TikTok access."""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workbook = openpyxl.Workbook()
            sheet = workbook.active
            sheet.title = "Template"
            for col, name in enumerate(HEADERS, start=1):
                sheet.cell(row=1, column=col, value=name)
            eans = [f"97830000000{index:02d}" for index in range(len(publishers))]
            for offset, ean in enumerate(eans):
                values = [f"Titel {offset}", "Text", "https://example.invalid/c.jpg", ean, "14", "1", f"LIBRI-{ean}"]
                for col, value in enumerate(values, start=1):
                    sheet.cell(row=catalog.DATA_START_ROW + offset, column=col, value=value)
            path = root / "upload.xlsx"
            workbook.save(path)
            with (root / "candidate_report.csv").open("w", encoding="utf-8", newline="") as fh:
                writer = csv.writer(fh)
                writer.writerow(["ean", "publisher"])
                writer.writerows(zip(eans, publishers))

            args = catalog.build_parser().parse_args([
                "--env", str(root / "none.env"), "--new-workbook", str(path), "--output-root", str(root / "out"),
                "--manufacturer-ids-json", '{"Mit ID": "id-1"}', "--allow-create-without-retire",
                "--stop-on-error", *argv,
            ])
            out = StringIO()
            with mock.patch.object(catalog, "load_env_file", return_value={}), \
                    mock.patch.object(catalog, "CatalogRotationClient"), \
                    mock.patch.object(catalog, "existing_seller_skus", return_value=set()), \
                    mock.patch.object(catalog, "collect_retire_candidates", return_value=[]), \
                    redirect_stdout(out):
                code = catalog.run(args)
            log = summary.newest_log(root / "out", "rotation")
            with log.open(encoding="utf-8-sig", newline="") as fh:
                rows = list(csv.DictReader(fh, delimiter=";"))
            return (code, rows, out.getvalue(), summary.render("rotation", log, live=False),
                    (log.parent / "summary.md").read_text(encoding="utf-8"), eans)

    def test_missing_id_is_skipped_backfilled_and_reported(self):
        publishers = ["cbj", "Mit ID", "Ohne Verlag", "Mit ID", "Mit ID", "Mit ID"]
        for argv in (["--preset", "tiktok-daily"], ["--replace-count", "3"]):
            code, rows, out, report, markdown, eans = self.plan(publishers, *argv)
            self.assertEqual(code, 0, argv)
            planned = [row["ean"] for row in rows if row["status"] == "planned_create"]
            self.assertEqual(planned, [eans[1], eans[3], eans[4]], argv)
            skipped = [row["ean"] for row in rows if row["status"] == "skipped_missing_manufacturer"]
            self.assertEqual(skipped, [eans[0], eans[2]], argv)
            for text in (out, report, markdown):
                self.assertIn("cbj", text)
                self.assertIn("Ohne Verlag", text)
                self.assertNotIn("id-1", text)

    def test_no_usable_title_plans_nothing_without_failing(self):
        code, rows, *_ = self.plan(["cbj", ""], "--preset", "tiktok-daily")
        self.assertEqual(code, 0)
        self.assertEqual([row for row in rows if row["status"] == "planned_create"], [])
        self.assertIn("nothing_to_create", [row["status"] for row in rows])


class KnownDarkRomance(unittest.TestCase):
    def assess(self, **fields):
        product = pipeline.ProductRecord(
            ean="9783000000000", blurb="Ein Roman.", price=14.0, stock=5, weight_g=300,
            image_urls=["https://example.invalid/cover.jpg"], **fields,
        )
        return pipeline.assess_product(product, check_images=False)

    def test_abby_titles_go_to_review(self):
        for author in ("Abby, S. T.", "S.T. Abby"):
            product = self.assess(title="Revenge - Du sollst flehen", author=author)
            self.assertEqual(product.status, "review", product.reasons)

    def test_spicy_romantasy_goes_to_review(self):
        cases = (
            ("Das Reich der sieben Höfe - Dornen und Rosen", "Maas, Sarah J."),
            ("A Court of Thorns and Roses", ""),
            ("Crescent City", "Sarah Maas"),
            ("Flammengeküsst", "Yarros, Rebecca"),
            ("Blood and Ash - Liebe kennt keine Grenzen", "Armentrout, Jennifer L."),
            ("Alchemised", "Senlinyu"),
            ("Where Good Girls go to Die (Good Girls 1)", "Renee, Holly"),
            ("Royal Clair Club 2: His Last Bite", "Dade, Ayla"),
            ("Culpa Vuestra - Eure Schuld", "Ron, Mercedes"),
            ("Fake Wifey", "Omah, Anya"),
        )
        for title, author in cases:
            product = self.assess(title=title, author=author)
            self.assertEqual(product.status, "review", (title, product.reasons))

    def test_ordinary_romance_and_youth_books_stay_green(self):
        cases = (
            ("Obsidian - Schattendunkel", "Armentrout, Jennifer L."),
            ("Nur noch ein einziges Mal", "Hoover, Colleen"),
            ("Das Schicksal ist ein mieser Verräter", "Green, John"),
            ("Die sieben Schwestern", "Riley, Lucinda"),
            ("Gregs Tagebuch", "Kinney, Jeff"),
        )
        for title, author in cases:
            product = self.assess(title=title, author=author)
            self.assertEqual(product.status, "green", (title, product.reasons))

    def test_publisher_age_group_18_goes_to_review(self):
        product = self.assess(title="Ein Titel", author="Unbekannt", release_date="27.11.2026 Altersgruppe 18 - 99")
        self.assertEqual(product.status, "review", product.reasons)
        self.assertIn("review_adult_or_explicit:altersgruppe_18", product.reasons)

    def test_youth_age_groups_and_checked_titles_stay_green(self):
        cases = (
            ("Darkhill Academy 2: Verzaubertes Erbe", "Kuhn, Julia", "27.11.2026 Altersgruppe 14 - 99"),
            ("Hell to Pay", "Johnson, Lora Beth", "01.12.2026"),
            ("Ein Titel", "Unbekannt", "26.08.2026 Altersgruppe 16 - 99"),
        )
        for title, author, release_date in cases:
            product = self.assess(title=title, author=author, release_date=release_date)
            self.assertEqual(product.status, "green", (title, product.reasons))

    def test_series_in_title_goes_to_review(self):
        product = self.assess(title="Mindf*ck 1", author="Unbekannt")
        self.assertEqual(product.status, "review", product.reasons)

    def test_similar_names_and_plain_thrillers_stay_green(self):
        for author in ("Abby, Lynn", "Kent, Katrina", "McFadden, Freida"):
            product = self.assess(title="Der Lehrer", author=author)
            self.assertEqual(product.status, "green", (author, product.reasons))


if __name__ == "__main__":
    unittest.main()
