"""
Markdown report generator.

Produces STATUS.md committed at repo root + an archive copy under
reports/<run_id>.md. The latest STATUS.md is what hiring managers see
when they land on the eval-watch GitHub repo.

V1 sections:
  - Header: headline (overall pass/fail + cost) + run metadata
  - Per-sibling table
  - Regression gate (vs baseline)
  - Cost trend (last N runs)
  - Footer

Day 2 PM extends with:
  - Per-dimension histograms (unicode block sparklines)
  - Drift candidates section
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from core import histogram, regression
from state import RunRecord


def render(
    run: RunRecord,
    conn: sqlite3.Connection,
    *,
    cost_trend_window: int = 6,
    histogram_window: int = 6,
    drift_threshold_pct: float = 5.0,
) -> str:
    parts: list[str] = []
    parts.append(_render_header(run))
    parts.append(_render_per_sibling(run))
    parts.append(_render_regression(run, conn))
    parts.append(_render_cost_trend(conn, cost_trend_window, current_run_id=run.run_id))
    parts.append(histogram.render_histograms_section(
        conn, window=histogram_window, drift_threshold_pct=drift_threshold_pct
    ))
    parts.append(_render_footer())
    return "\n\n".join(parts)


def _render_header(run: RunRecord) -> str:
    when = run.timestamp.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    if run.all_passed:
        headline = "✓ All siblings green"
    else:
        n_failed = sum(
            1 for r in run.results.values() if not r.all_passed
        )
        n_total = len(run.results)
        headline = f"✗ {n_failed}/{n_total} siblings failing"

    return "\n".join([
        "# eval-watch status",
        "",
        f"> **{headline}** · **${run.total_cost_usd:.3f}** total · "
        f"**{run.total_wall_clock_seconds:.1f}s** wall-clock",
        f"> Last updated: {when} · Triggered by: `{run.triggered_by}` · "
        f"Run: `{run.run_id}`",
    ])


def _render_per_sibling(run: RunRecord) -> str:
    lines = [
        "## Per-sibling",
        "",
        "| Sibling | Goldens | Cost | Wall-clock | Notes |",
        "|---|---|---|---|---|",
    ]
    for sibling in ("ara", "sm", "mpa"):
        result = run.results.get(sibling)
        if result is None:
            lines.append(
                f"| **{sibling.upper()}** | _skipped_ | — | — | "
                f"(disabled in this run) |"
            )
            continue

        if result.error:
            marker = "✗"
            notes = f"**ADAPTER ERROR:** `{result.error[:80]}…`" if len(result.error) > 80 else f"**ADAPTER ERROR:** `{result.error}`"
        elif result.all_passed:
            marker = "✓"
            notes = result.sibling_eval_entry
        else:
            marker = "✗"
            failing_count = len(result.goldens_failed_names)
            preview = ", ".join(f"`{n}`" for n in result.goldens_failed_names[:3])
            if failing_count > 3:
                preview += f", _and {failing_count - 3} more_"
            notes = f"failing: {preview}"

        cost_str = f"${result.cost_usd:.3f}" if result.cost_usd > 0 else "$0"
        lines.append(
            f"| **{sibling.upper()}** "
            f"| {result.goldens_passed}/{result.goldens_total} {marker} "
            f"| {cost_str} "
            f"| {_format_wall_clock(result.wall_clock_seconds)} "
            f"| {notes} |"
        )
    return "\n".join(lines)


def _render_regression(run: RunRecord, conn: sqlite3.Connection) -> str:
    diff = regression.compute(run, conn)

    lines = ["## Regression gate"]

    if not diff.has_baseline:
        lines.extend([
            "",
            "_No baseline anchored. Set via `python run.py --set-baseline RUN_ID` "
            "after a clean reference run to enable the regression gate._",
        ])
        return "\n".join(lines)

    lines.extend([
        "",
        f"Baseline: `{diff.baseline_run_id}`",
        "",
    ])

    if not diff.has_regressions and not diff.newly_fixed:
        lines.append(f"✓ No regressions vs baseline.")
        if diff.still_failing:
            lines.append("")
            lines.append(
                f"_({len(diff.still_failing)} golden(s) failing in both "
                f"baseline and current — pre-existing, not regressions.)_"
            )
        return "\n".join(lines)

    if diff.has_regressions:
        lines.append(f"✗ **{len(diff.regressions)} regression(s):**")
        lines.append("")
        for r in diff.regressions:
            lines.append(
                f"- **{r.sibling.upper()}** `{r.golden_name}` "
                f"— was passing in baseline, now failing"
            )

    if diff.newly_fixed:
        lines.append("")
        lines.append(f"✓ **{len(diff.newly_fixed)} newly fixed:**")
        lines.append("")
        for sibling, golden_name in diff.newly_fixed:
            lines.append(
                f"- **{sibling.upper()}** `{golden_name}` "
                f"— was failing in baseline, now passing"
            )

    if diff.still_failing:
        lines.append("")
        lines.append(
            f"_({len(diff.still_failing)} golden(s) failing in both "
            f"baseline and current — pre-existing, not regressions.)_"
        )

    return "\n".join(lines)


def _render_cost_trend(
    conn: sqlite3.Connection,
    window: int,
    current_run_id: str,
) -> str:
    rows = conn.execute(
        """
        SELECT run_id, timestamp, total_cost_usd, all_passed
        FROM runs
        ORDER BY timestamp DESC
        LIMIT ?
        """,
        (window,),
    ).fetchall()

    lines = ["## Cost trend", ""]
    if not rows:
        lines.append("_(no runs yet)_")
        return "\n".join(lines)

    lines.append("| Run | Cost | Status |")
    lines.append("|---|---|---|")
    for run_id, _ts, cost, all_passed in rows:
        marker = "✓" if all_passed else "✗"
        current_tag = " ← current" if run_id == current_run_id else ""
        cost_str = f"${cost:.3f}" if cost > 0 else "$0"
        lines.append(f"| `{run_id}` | {cost_str} | {marker}{current_tag} |")
    return "\n".join(lines)


def _render_footer() -> str:
    return (
        "---\n"
        "\n"
        "_Generated by [eval-watch](https://github.com/aehirota/eval-watch). "
        "Schema 1.0. The discipline layer over the "
        "[pre-outbound stack](https://github.com/aehirota/account-research-agent)._"
    )


def _format_wall_clock(seconds: float) -> str:
    if seconds < 1:
        return f"{seconds * 1000:.0f}ms"
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes = seconds / 60
    return f"{minutes:.1f}m"


def write_status_md(status_text: str, output_path: Path) -> None:
    output_path.write_text(status_text)


def write_archive_copy(
    status_text: str, archive_dir: Path, run_id: str
) -> Path:
    archive_dir.mkdir(parents=True, exist_ok=True)
    archive_path = archive_dir / f"{run_id}.md"
    archive_path.write_text(status_text)
    return archive_path
