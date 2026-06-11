"""
CLI entrypoint for eval-watch.

Usage:
    python run.py                            # run all enabled siblings
    python run.py --sibling sm               # run a single sibling
    python run.py --triggered-by ci          # mark as a CI run (default: manual)
    python run.py --set-baseline <run_id>    # anchor regression-gate baseline
    python run.py --get-baseline             # print active baseline
    python run.py --list-runs                # list recent runs

Day 1: runs adapters + persists to SQLite + prints summary.
Day 2 adds: STATUS.md generation, regression gate, histograms (called
from this same entrypoint after the run finishes).
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml
from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).parent
load_dotenv(PROJECT_DIR / ".env")

from core import report, runner, storage  # noqa: E402
from state import SIBLINGS  # noqa: E402


def load_config() -> dict:
    return yaml.safe_load((PROJECT_DIR / "config.yaml").read_text())


def main() -> int:
    parser = argparse.ArgumentParser(description="eval-watch CLI")
    parser.add_argument(
        "--sibling",
        choices=list(SIBLINGS),
        help="Run only this one sibling (default: all enabled)",
    )
    parser.add_argument(
        "--triggered-by",
        choices=["manual", "ci", "cron"],
        default="manual",
        help="Marker stored on the run record (default: manual)",
    )
    parser.add_argument(
        "--set-baseline",
        metavar="RUN_ID",
        help="Anchor the regression-gate baseline to this run_id",
    )
    parser.add_argument(
        "--get-baseline",
        action="store_true",
        help="Print the currently-anchored baseline",
    )
    parser.add_argument(
        "--list-runs",
        action="store_true",
        help="List recent runs from SQLite",
    )
    args = parser.parse_args()

    config = load_config()
    db_path = PROJECT_DIR / config["storage"]["sqlite_path"]

    # ── Management commands (don't run the pipeline) ──────────
    if args.set_baseline:
        conn = storage.connect(db_path)
        try:
            storage.set_baseline(conn, args.set_baseline, note="set via CLI")
            print(f"[eval-watch] baseline set to {args.set_baseline}")
        except ValueError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        finally:
            conn.close()
        return 0

    if args.get_baseline:
        conn = storage.connect(db_path)
        try:
            baseline = storage.get_baseline(conn)
            if baseline is None:
                print("(no baseline anchored)")
            else:
                print(f"baseline: {baseline.run_id}")
                print(f"set_at:   {baseline.set_at.isoformat()}")
                if baseline.note:
                    print(f"note:     {baseline.note}")
        finally:
            conn.close()
        return 0

    if args.list_runs:
        conn = storage.connect(db_path)
        try:
            rows = conn.execute(
                "SELECT run_id, timestamp, triggered_by, total_cost_usd, all_passed "
                "FROM runs ORDER BY timestamp DESC LIMIT 20"
            ).fetchall()
            if not rows:
                print("(no runs yet)")
            else:
                for run_id, ts, triggered_by, cost, all_passed in rows:
                    marker = "✓" if all_passed else "✗"
                    print(
                        f"  {marker} {run_id}  ${cost:.3f}  ({triggered_by})"
                    )
        finally:
            conn.close()
        return 0

    # ── Default: run the pipeline ─────────────────────────────
    if args.sibling:
        # Disable all siblings except the target
        for sib in SIBLINGS:
            config["siblings"][sib]["enabled"] = (sib == args.sibling)
        print(f"[eval-watch] single-sibling mode: {args.sibling}", file=sys.stderr)

    record = runner.run_all(
        config=config,
        db_path=db_path,
        triggered_by=args.triggered_by,  # type: ignore[arg-type]
    )

    runner.print_summary(record)

    # Generate STATUS.md + archive snapshot
    conn = storage.connect(db_path)
    try:
        status_text = report.render(
            record, conn,
            cost_trend_window=config.get("histograms", {}).get("window", 6),
        )
        status_path = PROJECT_DIR / config["report"]["output_path"]
        report.write_status_md(status_text, status_path)
        archive_dir = PROJECT_DIR / config["report"]["archive_dir"]
        archive_path = report.write_archive_copy(status_text, archive_dir, record.run_id)
        print(
            f"[eval-watch] wrote {status_path.name} + {archive_path.relative_to(PROJECT_DIR)}",
            file=sys.stderr,
        )

        # Auto-prune old runs (baseline protected)
        retain = config["storage"]["retain_runs"]
        deleted = storage.prune_old_runs(conn, retain)
        if deleted:
            print(f"[eval-watch] pruned {deleted} old runs (retained {retain})", file=sys.stderr)
    finally:
        conn.close()

    return 0 if record.all_passed else 1


if __name__ == "__main__":
    sys.exit(main())
