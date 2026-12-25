#!/usr/bin/env python3
"""Turn the newest audit log of a workflow run into a short Markdown report.

Reads only local audit CSVs. Never talks to TikTok or Libri.
"""
from __future__ import annotations

import argparse
import csv
import os
from collections import Counter
from pathlib import Path

LOG_NAMES = {"inventory": "inventory_update_log.csv", "rotation": "catalog_rotation_log.csv"}
PLANNED = {"dry_run_update", "planned_create", "planned_zero_inventory"}
WRITTEN = {"updated", "created", "retired_zero_inventory"}
MAX_DETAILS = 30


def newest_log(output_root: Path, kind: str) -> Path | None:
    logs = sorted(output_root.glob(f"*/{LOG_NAMES[kind]}"))
    return logs[-1] if logs else None


def cell(value: str | None) -> str:
    return " ".join((value or "").split()).replace("|", "/")[:80]


def render(kind: str, log: Path | None, live: bool) -> str:
    title = "Inventory update" if kind == "inventory" else "Catalog rotation"
    mode = "LIVE (writes to TikTok were attempted)" if live else "DRY RUN (nothing was written to TikTok)"
    lines = [f"### {title}: {mode}", ""]
    if log is None:
        return "\n".join(lines + ["No audit log was produced. Result unknown; check the step logs.", ""])

    with log.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter=";"))

    counts = Counter((row.get("phase") or "-", row.get("status") or "-") for row in rows)
    lines += [f"Rows in newest audit log: {len(rows)}", "", "| Phase | Status | Count |", "| --- | --- | ---: |"]
    lines += [f"| {phase} | {status} | {count} |" for (phase, status), count in sorted(counts.items())]

    publishers = sorted(
        {
            cell((row.get("message") or "").partition("publisher: ")[2])
            for row in rows
            if row.get("status") == "skipped_missing_manufacturer"
        },
        key=str.casefold,
    )
    if publishers:
        lines += ["", "Publishers without TikTok manufacturer ID (titles skipped):", ""]
        lines += [f"- {name}" for name in publishers]

    wanted = WRITTEN if live else PLANNED
    details = [
        row for row in rows
        if row.get("status") in wanted or "failed" in (row.get("status") or "") or "error" in (row.get("status") or "")
    ]
    if details:
        lines += ["", "| Status | EAN | Title | New quantity |", "| --- | --- | --- | ---: |"]
        for row in details[:MAX_DETAILS]:
            quantity = row.get("new_quantity") or row.get("quantity_sent") or ""
            lines.append(
                f"| {cell(row.get('status'))} | {cell(row.get('ean'))} | {cell(row.get('title'))} | {cell(quantity)} |"
            )
        if len(details) > MAX_DETAILS:
            lines.append(f"\n{len(details) - MAX_DETAILS} more rows are in the audit artifact.")
    else:
        lines += ["", "No written changes or failed rows in this log. Check the step results above." if live else "No planned changes and no failed rows in this log."]
    return "\n".join(lines + [""])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", choices=sorted(LOG_NAMES), required=True)
    parser.add_argument("--output-root", required=True)
    parser.add_argument("--live", action="store_true", help="The run reached its live write step.")
    args = parser.parse_args(argv)

    report = render(args.kind, newest_log(Path(args.output_root), args.kind), args.live)
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    if target:
        with open(target, "a", encoding="utf-8") as fh:
            fh.write(report + "\n")
    else:
        print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
