import argparse
import csv
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import rotate_tiktok_catalog as catalog
import summarize_automation_run as summary


def workflow(name: str) -> str:
    return (ROOT / ".github" / "workflows" / f"tiktok-{name}.yml").read_text(encoding="utf-8")


class WorkflowHardening(unittest.TestCase):
    def test_libri_workflows_share_one_queued_session_group(self):
        for name in ("inventory-update", "weekly-catalog-rotation", "order-automation"):
            text = workflow(name)
            self.assertIn("group: libri-session\n  cancel-in-progress: false\n  queue: max", text, name)
            self.assertIn("timeout-minutes:", text, name)

    def test_workflows_do_not_override_libri_retry_defaults(self):
        for name in ("inventory-update", "weekly-catalog-rotation", "order-automation"):
            self.assertIsNone(re.search(r"--(libri-)?(retries|session-refresh-every)", workflow(name)), name)

    def test_rotation_cap_stays_at_three(self):
        text = workflow("weekly-catalog-rotation")
        self.assertIn('if [ "$REPLACE_COUNT" -gt 3 ]; then REPLACE_COUNT=3; fi', text)
        self.assertIn("len(creates) > 3", text)

    def test_empty_publisher_never_matches_an_alias(self):
        args = argparse.Namespace(manufacturer_map={"publisher": "123"},
                                  manufacturer_id="", allow_default_manufacturer=False)
        with self.assertRaises(ValueError):
            catalog.manufacturer_id_for(SimpleNamespace(publisher="", ean="test"), args)


class RunReport(unittest.TestCase):
    def write_log(self, root: Path, rows: list[dict[str, str]]) -> Path:
        log = root / "20260101_000000" / summary.LOG_NAMES["rotation"]
        log.parent.mkdir()
        with log.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0]), delimiter=";")
            writer.writeheader()
            writer.writerows(rows)
        return log

    def test_dry_run_lists_planned_changes_and_says_nothing_was_written(self):
        with tempfile.TemporaryDirectory() as temp:
            self.write_log(Path(temp), [
                {"phase": "retire", "status": "planned_zero_inventory", "ean": "978", "title": "A | B", "new_quantity": "0"},
            ])
            report = summary.render("rotation", summary.newest_log(Path(temp), "rotation"), live=False)
        self.assertIn("DRY RUN (nothing was written to TikTok)", report)
        self.assertIn("| planned_zero_inventory | 978 | A / B | 0 |", report)

    def test_missing_log_is_reported_as_unknown(self):
        self.assertIn("Result unknown", summary.render("inventory", None, live=False))


if __name__ == "__main__":
    unittest.main()
