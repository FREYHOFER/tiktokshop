import argparse
import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import rotate_tiktok_catalog as catalog
import tiktok_libri_pipeline as pipeline


def ago(days: int) -> str:
    return (dt.date.today() - dt.timedelta(days=days)).isoformat()


class SalesRetire(unittest.TestCase):
    args = argparse.Namespace(retire_never_sold=True, retire_never_sold_min_age_days=90,
                              retire_stale_sale_days=180)

    def reason(self, **row):
        return catalog.sales_retire_reason(row, self.args)

    def test_never_sold_needs_a_known_old_listing(self):
        self.assertEqual(self.reason(sold_units="0"), "")
        self.assertEqual(self.reason(sold_units="0", first_listed_date=ago(10)), "")
        self.assertEqual(self.reason(sold_units="0", first_listed_date=ago(91)), "never_sold")

    def test_stale_sale_and_missing_data(self):
        self.assertEqual(self.reason(sold_units="2", last_sale_date=ago(181)), "stale_sale")
        self.assertEqual(self.reason(sold_units="2", last_sale_date=ago(5)), "")
        self.assertEqual(self.reason(), "")

    def test_sales_criteria_are_off_by_default(self):
        args = catalog.build_parser().parse_args([])
        row = {"sold_units": "0", "first_listed_date": ago(999), "last_sale_date": ago(999)}
        self.assertEqual(catalog.sales_retire_reason(row, args), "")


class PipelineDefaults(unittest.TestCase):
    def test_prerelease_is_opt_in(self):
        self.assertEqual(pipeline.build_parser().parse_args([]).prerelease_days, 0)


if __name__ == "__main__":
    unittest.main()
