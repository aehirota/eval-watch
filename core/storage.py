"""
SQLite storage layer.

Three tables: runs (one row per eval-watch run), results (one row per
sibling per run), baselines (single-row table pointing at the active
baseline run).

Schema is intentionally simple — eval-watch is a thin pipeline, not a data
warehouse. Anything more complex (deep analytics, time-series query) is
out of V1 scope.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional

from state import Baseline, EvalResult, RunRecord, SCHEMA_VERSION, SiblingId


SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    timestamp TEXT NOT NULL,
    triggered_by TEXT NOT NULL,
    total_cost_usd REAL NOT NULL,
    total_wall_clock_seconds REAL NOT NULL,
    all_passed INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS results (
    run_id TEXT NOT NULL,
    sibling TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    goldens_total INTEGER NOT NULL,
    goldens_passed INTEGER NOT NULL,
    goldens_failed_names_json TEXT NOT NULL,
    goldens_skipped_names_json TEXT NOT NULL,
    cost_usd REAL NOT NULL,
    wall_clock_seconds REAL NOT NULL,
    per_dimension_scores_json TEXT NOT NULL,
    adapter_version TEXT NOT NULL,
    sibling_git_sha TEXT,
    sibling_eval_entry TEXT NOT NULL,
    raw_output_excerpt TEXT NOT NULL,
    error TEXT,
    PRIMARY KEY (run_id, sibling),
    FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_results_sibling_timestamp
    ON results(sibling, timestamp DESC);

CREATE TABLE IF NOT EXISTS baseline (
    -- Single-row table. Enforced via id=1 check on insert.
    id INTEGER PRIMARY KEY CHECK (id = 1),
    run_id TEXT NOT NULL,
    set_at TEXT NOT NULL,
    note TEXT,
    FOREIGN KEY (run_id) REFERENCES runs(run_id)
);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    """Open the SQLite DB, initializing the schema if needed."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.executescript(SCHEMA)
    # Stamp schema version on first use
    conn.execute(
        "INSERT OR IGNORE INTO schema_meta (key, value) VALUES (?, ?)",
        ("schema_version", SCHEMA_VERSION),
    )
    conn.commit()
    return conn


def save_run(conn: sqlite3.Connection, run: RunRecord) -> None:
    """Persist a complete RunRecord (run header + per-sibling results)."""
    conn.execute(
        """
        INSERT OR REPLACE INTO runs
            (run_id, timestamp, triggered_by, total_cost_usd,
             total_wall_clock_seconds, all_passed)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            run.run_id,
            run.timestamp.isoformat(),
            run.triggered_by,
            run.total_cost_usd,
            run.total_wall_clock_seconds,
            1 if run.all_passed else 0,
        ),
    )
    for sibling, result in run.results.items():
        conn.execute(
            """
            INSERT OR REPLACE INTO results
                (run_id, sibling, timestamp, goldens_total, goldens_passed,
                 goldens_failed_names_json, goldens_skipped_names_json,
                 cost_usd, wall_clock_seconds, per_dimension_scores_json,
                 adapter_version, sibling_git_sha, sibling_eval_entry,
                 raw_output_excerpt, error)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run.run_id,
                sibling,
                result.timestamp.isoformat(),
                result.goldens_total,
                result.goldens_passed,
                json.dumps(result.goldens_failed_names),
                json.dumps(result.goldens_skipped_names),
                result.cost_usd,
                result.wall_clock_seconds,
                json.dumps(result.per_dimension_scores),
                result.adapter_version,
                result.sibling_git_sha,
                result.sibling_eval_entry,
                result.raw_output_excerpt,
                result.error,
            ),
        )
    conn.commit()


def load_result(
    conn: sqlite3.Connection, run_id: str, sibling: SiblingId
) -> Optional[EvalResult]:
    row = conn.execute(
        "SELECT * FROM results WHERE run_id = ? AND sibling = ?",
        (run_id, sibling),
    ).fetchone()
    if row is None:
        return None
    return _row_to_eval_result(row)


def load_results_for_sibling(
    conn: sqlite3.Connection, sibling: SiblingId, limit: int = 24
) -> list[EvalResult]:
    """Load most-recent-first results for a sibling, for histogram rendering."""
    rows = conn.execute(
        """
        SELECT * FROM results
        WHERE sibling = ?
        ORDER BY timestamp DESC
        LIMIT ?
        """,
        (sibling, limit),
    ).fetchall()
    return [_row_to_eval_result(r) for r in rows]


def load_run(conn: sqlite3.Connection, run_id: str) -> Optional[RunRecord]:
    run_row = conn.execute(
        "SELECT * FROM runs WHERE run_id = ?", (run_id,)
    ).fetchone()
    if run_row is None:
        return None
    (
        rid,
        timestamp,
        triggered_by,
        total_cost_usd,
        total_wall_clock_seconds,
        all_passed,
    ) = run_row
    record = RunRecord(
        run_id=rid,
        timestamp=datetime.fromisoformat(timestamp),
        triggered_by=triggered_by,
        total_cost_usd=total_cost_usd,
        total_wall_clock_seconds=total_wall_clock_seconds,
        all_passed=bool(all_passed),
    )
    for sibling in ("ara", "sm", "mpa"):
        result = load_result(conn, rid, sibling)  # type: ignore[arg-type]
        if result is not None:
            record.results[sibling] = result  # type: ignore[index]
    return record


def set_baseline(
    conn: sqlite3.Connection, run_id: str, note: Optional[str] = None
) -> None:
    """Set the active baseline. Replaces any prior baseline."""
    # Verify run exists
    if conn.execute("SELECT 1 FROM runs WHERE run_id = ?", (run_id,)).fetchone() is None:
        raise ValueError(f"Cannot set baseline to {run_id!r} — no such run in DB")
    conn.execute("DELETE FROM baseline")
    conn.execute(
        "INSERT INTO baseline (id, run_id, set_at, note) VALUES (1, ?, ?, ?)",
        (run_id, datetime.now().isoformat(), note),
    )
    conn.commit()


def get_baseline(conn: sqlite3.Connection) -> Optional[Baseline]:
    row = conn.execute("SELECT run_id, set_at, note FROM baseline WHERE id = 1").fetchone()
    if row is None:
        return None
    return Baseline(run_id=row[0], set_at=datetime.fromisoformat(row[1]), note=row[2])


def prune_old_runs(conn: sqlite3.Connection, retain: int) -> int:
    """Delete runs beyond the retention window (oldest first). Returns deleted count.

    Baseline run is protected — never deleted by pruning.
    """
    baseline = get_baseline(conn)
    baseline_id = baseline.run_id if baseline else None

    # Find run_ids to delete: anything older than the Nth-most-recent run,
    # excluding the baseline.
    keep_rows = conn.execute(
        "SELECT run_id FROM runs ORDER BY timestamp DESC LIMIT ?",
        (retain,),
    ).fetchall()
    keep_ids = {r[0] for r in keep_rows}
    if baseline_id:
        keep_ids.add(baseline_id)

    if not keep_ids:
        return 0

    placeholders = ",".join("?" for _ in keep_ids)
    cursor = conn.execute(
        f"DELETE FROM runs WHERE run_id NOT IN ({placeholders})",
        tuple(keep_ids),
    )
    conn.commit()
    return cursor.rowcount


def _row_to_eval_result(row) -> EvalResult:
    (
        run_id,
        sibling,
        timestamp,
        goldens_total,
        goldens_passed,
        goldens_failed_names_json,
        goldens_skipped_names_json,
        cost_usd,
        wall_clock_seconds,
        per_dimension_scores_json,
        adapter_version,
        sibling_git_sha,
        sibling_eval_entry,
        raw_output_excerpt,
        error,
    ) = row
    return EvalResult(
        sibling=sibling,
        run_id=run_id,
        timestamp=datetime.fromisoformat(timestamp),
        goldens_total=goldens_total,
        goldens_passed=goldens_passed,
        goldens_failed_names=json.loads(goldens_failed_names_json),
        goldens_skipped_names=json.loads(goldens_skipped_names_json),
        cost_usd=cost_usd,
        wall_clock_seconds=wall_clock_seconds,
        per_dimension_scores=json.loads(per_dimension_scores_json),
        adapter_version=adapter_version,
        sibling_git_sha=sibling_git_sha,
        sibling_eval_entry=sibling_eval_entry,
        raw_output_excerpt=raw_output_excerpt,
        error=error,
    )
