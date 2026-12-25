import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import collect_libri_candidates as collector
import rotate_tiktok_catalog as catalog
import tiktok_libri_pipeline as pipeline

WORKFLOW = (ROOT / ".github/workflows/tiktok-weekly-catalog-rotation.yml").read_text(encoding="utf-8")


def collect_args(*argv):
    args = collector.build_parser().parse_args(list(argv))
    collector.apply_preset(args)
    return args


def rotate_args(*argv):
    args = catalog.build_parser().parse_args(list(argv))
    catalog.apply_preset(args)
    return args


class Collect(unittest.TestCase):
    def test_preset_is_off_by_default(self):
        args = collect_args()
        self.assertEqual((args.preset, args.limit, args.limit_per_source), ("", 1000, 0))

    def test_preset_raises_workflow_limits(self):
        args = collect_args("--preset", "tiktok-daily")
        self.assertEqual((args.limit, args.limit_per_source), (300, 50))

    def test_explicit_limits_win(self):
        args = collect_args("--preset", "tiktok-daily", "--limit", "10", "--limit-per-source", "0")
        self.assertEqual((args.limit, args.limit_per_source), (10, 0))

    def test_preset_searches_booktok_sources(self):
        urls = []

        def fake_fetch(_opener, url):
            urls.append(url)
            return 200, ""

        args = collector.build_parser().parse_args(["--preset", "tiktok-daily"])
        with mock.patch.object(collector, "login"), mock.patch.object(collector, "fetch", fake_fetch):
            collector.collect(args)
        for code in ("BOOKT", "BOOKN", "BOOKY", "BOOKE", "NOVBH"):
            self.assertTrue(any(f"krz={code}" in url for url in urls), code)


class Rotate(unittest.TestCase):
    def test_default_is_untouched(self):
        args = rotate_args()
        self.assertEqual((args.preset, args.replace_count), ("", 10))

    def test_cap_cannot_be_exceeded(self):
        for requested, expected in (("10", 3), ("0", 3), ("-1", 3), ("2", 2)):
            args = rotate_args("--preset", "tiktok-daily", "--replace-count", requested)
            self.assertEqual(args.replace_count, expected, requested)

    def test_cap_limits_planned_creates(self):
        args = rotate_args("--preset", "tiktok-daily", "--allow-create-without-retire")
        new_rows, _ = catalog.pair_rotation(list(range(20)), [], args)
        self.assertEqual(len(new_rows), 3)

    def test_never_sold_age_cannot_be_lowered(self):
        args = rotate_args("--preset", "tiktok-daily", "--retire-never-sold-min-age-days", "1")
        self.assertEqual(args.retire_never_sold_min_age_days, 90)
        self.assertFalse(args.retire_never_sold)


class Safety(unittest.TestCase):
    def test_booktok_dark_romance_stays_review(self):
        product = pipeline.ProductRecord(
            ean="9783000000000", title="Dark Romance", blurb="Ein Roman.", price=14.0, stock=5,
            weight_g=300, image_urls=["https://example.invalid/cover.jpg"],
            source_names=["thalia_proxy_booktok_libri_booktok"],
        )
        pipeline.assess_product(product, check_images=False)
        self.assertEqual(product.status, "review", product.reasons)


class Workflow(unittest.TestCase):
    def test_preset_is_manual_and_off_by_default(self):
        block = WORKFLOW.split("      preset:", 1)[1].split("concurrency:", 1)[0]
        self.assertIn("default: none", block)
        self.assertIn("github.event_name == 'workflow_dispatch' && inputs.preset || 'none'", WORKFLOW)

    def test_schedule_and_default_search_unchanged(self):
        self.assertIn('- cron: "30 4 * * 1"', WORKFLOW)
        for text in ("--limit 100\n", "--limit-per-source 20", "limit=100\n", "limit=30\n"):
            self.assertIn(text, WORKFLOW)
        self.assertNotIn("--prerelease-days", WORKFLOW)


if __name__ == "__main__":
    unittest.main()
