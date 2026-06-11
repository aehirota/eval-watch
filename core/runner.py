"""
Core runner.

Orchestrates the three adapters sequentially (same Tier-1-rate-limit
lesson MPA learned — parallel sibling subprocesses burst past the
per-minute Anthropic budget). Persists per-sibling results to SQLite as
they arrive, so a mid-run crash on sibling N still records siblings 1..N-1.

Sequential order is fixed: ARA first (most expensive), then SM, then MPA.
Reasoning: if ARA blows the budget or hits a fatal error, eval-watch
should still produce a partial RunRecord reflecting what completed.
"""

from __future__ import annotations

import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from adapters import ara, mpa, occ, sm
from core import storage
from state import SIBLINGS, EvalResult, RunRecord, SiblingId


# Sequential order — ARA first (most expensive), OCC second (~$0.30/run,
# the only other sibling making live LLM calls), then the $0 pytest pair.
SEQUENCE: list[tuple[SiblingId, object]] = [
    ("ara", ara),
    ("occ", occ),
    ("sm", sm),
    ("mpa", mpa),
]


def run_all(
    *,
    config: dict,
    db_path: Path,
    triggered_by: Literal["cron", "manual", "ci"] = "manual",
) -> RunRecord:
    """Run each enabled sibling's adapter; persist as each finishes."""
    timestamp = datetime.now(timezone.utc)
    run_id = timestamp.strftime("%Y-%m-%dT%H-%M-%SZ")

    record = RunRecord(
        run_id=run_id,
        timestamp=timestamp,
        triggered_by=triggered_by,
    )

    conn = storage.connect(db_path)
    try:
        # Save the run shell first so we have a row to attach results to.
        storage.save_run(conn, record)

        for sibling, adapter_module in SEQUENCE:
            sibling_cfg = config["siblings"][sibling]
            if not sibling_cfg.get("enabled", True):
                print(f"[runner] skipping {sibling} (disabled)", file=sys.stderr)
                continue

            print(f"[runner] starting {sibling}", file=sys.stderr)
            try:
                result: EvalResult = adapter_module.run(
                    run_id=run_id,
                    sibling_config=sibling_cfg,
                    run_timeout_seconds=sibling_cfg["timeout_seconds"],
                )
            except Exception as e:  # noqa: BLE001 — partial run preservation
                print(
                    f"[runner] {sibling} adapter raised {type(e).__name__}: {e}",
                    file=sys.stderr,
                )
                # Record a failure shell so the run summary reflects what happened
                result = EvalResult(
                    sibling=sibling,
                    run_id=run_id,
                    timestamp=datetime.now(timezone.utc),
                    goldens_total=0,
                    goldens_passed=0,
                    cost_usd=0.0,
                    wall_clock_seconds=0.0,
                    sibling_eval_entry=f"(adapter raised: {type(e).__name__})",
                    error=f"{type(e).__name__}: {e}",
                )

            record.results[sibling] = result
            # Re-save the run with the new result attached
            record.total_cost_usd = round(
                sum(r.cost_usd for r in record.results.values()), 4
            )
            record.total_wall_clock_seconds = round(
                sum(r.wall_clock_seconds for r in record.results.values()), 2
            )
            record.all_passed = all(
                r.all_passed for r in record.results.values()
            ) and len(record.results) > 0
            storage.save_run(conn, record)

            print(
                f"[runner] {sibling} done — "
                f"{result.goldens_passed}/{result.goldens_total} passed, "
                f"${result.cost_usd:.3f}, {result.wall_clock_seconds:.1f}s",
                file=sys.stderr,
            )
    finally:
        conn.close()

    return record


def print_summary(record: RunRecord) -> None:
    print(f"\n=== Run {record.run_id} ({record.triggered_by})")
    for sibling in SIBLINGS:
        r = record.results.get(sibling)
        if r is None:
            print(f"  {sibling.upper():4s}: skipped")
            continue
        marker = "✓" if r.all_passed else "✗"
        err = f" [ERROR: {r.error}]" if r.error else ""
        print(
            f"  {marker} {sibling.upper():4s}: "
            f"{r.goldens_passed}/{r.goldens_total} passed, "
            f"${r.cost_usd:.3f}, {r.wall_clock_seconds:.1f}s{err}"
        )
    overall = "✓" if record.all_passed else "✗"
    print(
        f"  {overall} TOTAL: ${record.total_cost_usd:.3f}, "
        f"{record.total_wall_clock_seconds:.1f}s"
    )
