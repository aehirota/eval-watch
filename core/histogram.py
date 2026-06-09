"""
Histogram rendering — unicode-block sparklines + drift candidates.

For each sibling, walk back through the most-recent N runs. For each
per-dimension score series, compute the median per run and render a
unicode-block sparkline. Compare current median to baseline median;
flag drift candidates when |drift| > threshold_pct.

V1 limitation: only ARA reports per-dimension scores (fit_score,
icp_confidence, revops_maturity, gtm_maturity_confidence, critic_score).
SM and MPA emit pass/fail-only; their histograms show goldens_passed
over time only.
"""

from __future__ import annotations

import sqlite3
import statistics
from dataclasses import dataclass
from typing import Optional

from core import storage
from state import EvalResult, SiblingId


# Eight blocks for normalized value (0-7 index). Lowest → smallest block.
_BLOCKS = "▁▂▃▄▅▆▇█"


def sparkline(values: list[float]) -> str:
    """Render a list of values as an 8-level unicode sparkline.

    Normalized per-series — the sparkline shows shape, not absolute magnitude.
    Empty list returns empty string. Single-value series renders as one block.
    """
    if not values:
        return ""
    if len(values) == 1:
        return _BLOCKS[4]  # mid-block, can't show trend from one value

    vmin = min(values)
    vmax = max(values)
    span = vmax - vmin
    if span == 0:
        # Flat series — all-mid-block
        return _BLOCKS[4] * len(values)
    return "".join(_BLOCKS[int((v - vmin) / span * 7)] for v in values)


@dataclass
class DimensionTrend:
    """One dimension's trend across the window."""

    sibling: SiblingId
    dimension: str
    medians: list[float]              # per-run median, oldest-first
    sparkline: str
    current_median: float
    baseline_median: Optional[float]
    drift_pct: Optional[float]        # (current - baseline) / baseline * 100

    @property
    def is_drift_candidate(self) -> bool:
        return self.drift_pct is not None and abs(self.drift_pct) >= 5.0


def compute_trends(
    conn: sqlite3.Connection,
    window: int,
    drift_threshold_pct: float = 5.0,
) -> dict[SiblingId, list[DimensionTrend]]:
    """Return per-sibling list of per-dimension trends across the window."""
    out: dict[SiblingId, list[DimensionTrend]] = {}

    baseline_anchor = storage.get_baseline(conn)
    baseline_result_by_sibling: dict[SiblingId, EvalResult] = {}
    if baseline_anchor:
        baseline_run = storage.load_run(conn, baseline_anchor.run_id)
        if baseline_run:
            baseline_result_by_sibling = baseline_run.results

    for sibling in ("ara", "sm", "mpa"):
        results = storage.load_results_for_sibling(conn, sibling, limit=window)  # type: ignore[arg-type]
        if not results:
            out[sibling] = []  # type: ignore[index]
            continue

        # Most-recent-first from storage; render oldest-first for sparklines
        results = list(reversed(results))

        # Collect per-dimension series across the window.
        # Each result has per_dimension_scores: {dim_name: [scores from this run]}
        # We compute median per run per dimension.
        all_dims: set[str] = set()
        for r in results:
            all_dims.update(r.per_dimension_scores.keys())

        trends: list[DimensionTrend] = []
        for dim in sorted(all_dims):
            medians: list[float] = []
            for r in results:
                vals = r.per_dimension_scores.get(dim, [])
                if vals:
                    medians.append(round(statistics.median(vals), 2))

            if not medians:
                continue

            current_median = medians[-1]
            baseline_median: Optional[float] = None
            baseline_result = baseline_result_by_sibling.get(sibling)  # type: ignore[arg-type]
            if baseline_result:
                baseline_vals = baseline_result.per_dimension_scores.get(dim, [])
                if baseline_vals:
                    baseline_median = round(statistics.median(baseline_vals), 2)

            drift_pct = None
            if baseline_median is not None and baseline_median != 0:
                drift_pct = round(
                    (current_median - baseline_median) / baseline_median * 100,
                    1,
                )

            trends.append(DimensionTrend(
                sibling=sibling,  # type: ignore[arg-type]
                dimension=dim,
                medians=medians,
                sparkline=sparkline(medians),
                current_median=current_median,
                baseline_median=baseline_median,
                drift_pct=drift_pct,
            ))

        out[sibling] = trends  # type: ignore[index]
    return out


def render_histograms_section(
    conn: sqlite3.Connection,
    window: int = 6,
    drift_threshold_pct: float = 5.0,
) -> str:
    """Render the histograms + drift candidates section for STATUS.md."""
    trends_by_sibling = compute_trends(conn, window, drift_threshold_pct)

    has_any = any(trends_by_sibling.values())
    if not has_any:
        return (
            "## Score histograms\n\n"
            "_No per-dimension scores tracked yet — first run with full ARA "
            "telemetry will populate this section._"
        )

    lines = [
        f"## Score histograms (last {window} runs, oldest → newest)",
        "",
    ]

    drift_candidates: list[DimensionTrend] = []

    for sibling in ("ara", "sm", "mpa"):
        trends = trends_by_sibling.get(sibling, [])  # type: ignore[arg-type]
        if not trends:
            continue

        lines.append(f"### {sibling.upper()}")
        lines.append("")
        lines.append("| Dimension | Median trend | Current | Baseline | Drift |")
        lines.append("|---|---|---|---|---|")
        for t in trends:
            baseline_str = f"{t.baseline_median:.2f}" if t.baseline_median is not None else "—"
            if t.drift_pct is None:
                drift_str = "—"
            else:
                arrow = "↑" if t.drift_pct > 0 else "↓"
                drift_str = f"{arrow}{abs(t.drift_pct):.1f}%"
            lines.append(
                f"| `{t.dimension}` | `{t.sparkline}` "
                f"| {t.current_median:.2f} | {baseline_str} | {drift_str} |"
            )
            if t.is_drift_candidate:
                drift_candidates.append(t)
        lines.append("")

    if drift_candidates:
        lines.append("### Drift candidates")
        lines.append("")
        lines.append(
            f"_(Drift > ±{drift_threshold_pct}% from baseline. Not yet a "
            f"regression — flagged for watch.)_"
        )
        lines.append("")
        for t in drift_candidates:
            arrow = "↑" if (t.drift_pct or 0) > 0 else "↓"
            lines.append(
                f"- **{t.sibling.upper()}** `{t.dimension}` "
                f"— median {arrow} from {t.baseline_median:.2f} to "
                f"{t.current_median:.2f} ({arrow}{abs(t.drift_pct or 0):.1f}%)"
            )

    return "\n".join(lines)
