"""
Regression gate.

Compares the current run's per-sibling goldens_failed_names against the
baseline run's. Any golden that was passing in the baseline but is failing
now = regression. Any golden that was failing in baseline and is still
failing now = pre-existing (not a regression).

The rule is **golden-level**, not run-level. A run can have new failures
AND newly-fixed previously-failing goldens at the same time. The report
distinguishes both.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Optional

from core import storage
from state import EvalResult, RunRecord, SiblingId


@dataclass
class Regression:
    sibling: SiblingId
    golden_name: str
    # Always "pass" in baseline, "fail" in current. Other transitions (fail→pass
    # = newly fixed, fail→fail = pre-existing) are tracked separately.


@dataclass
class RegressionDiff:
    """The full pass↔fail movement between baseline and current."""

    baseline_run_id: Optional[str]
    regressions: list[Regression]               # pass → fail (the bad case)
    newly_fixed: list[tuple[SiblingId, str]]    # fail → pass (the good case)
    still_failing: list[tuple[SiblingId, str]]  # fail → fail (pre-existing)

    @property
    def has_regressions(self) -> bool:
        return len(self.regressions) > 0

    @property
    def has_baseline(self) -> bool:
        return self.baseline_run_id is not None


def compute(
    current: RunRecord,
    conn: sqlite3.Connection,
) -> RegressionDiff:
    """Diff current run against the anchored baseline.

    Returns an empty regression list if no baseline anchored — first run
    bootstrap, regression gate is informational only until the user sets
    a baseline.
    """
    baseline_anchor = storage.get_baseline(conn)
    if baseline_anchor is None:
        return RegressionDiff(
            baseline_run_id=None,
            regressions=[],
            newly_fixed=[],
            still_failing=[],
        )

    baseline_run = storage.load_run(conn, baseline_anchor.run_id)
    if baseline_run is None:
        # Baseline anchor points to a run that no longer exists (pruned by
        # mistake or DB corrupted). Treat as no baseline.
        return RegressionDiff(
            baseline_run_id=baseline_anchor.run_id,
            regressions=[],
            newly_fixed=[],
            still_failing=[],
        )

    regressions: list[Regression] = []
    newly_fixed: list[tuple[SiblingId, str]] = []
    still_failing: list[tuple[SiblingId, str]] = []

    for sibling in ("ara", "sm", "mpa"):
        current_result: Optional[EvalResult] = current.results.get(sibling)
        baseline_result: Optional[EvalResult] = baseline_run.results.get(sibling)
        if current_result is None or baseline_result is None:
            # Sibling missing on either side — can't diff this sibling.
            continue

        baseline_failing = set(baseline_result.goldens_failed_names)
        current_failing = set(current_result.goldens_failed_names)

        # Regression: was NOT in baseline failing, IS in current failing
        for name in sorted(current_failing - baseline_failing):
            regressions.append(Regression(sibling=sibling, golden_name=name))  # type: ignore[arg-type]

        # Newly fixed: WAS in baseline failing, NOT in current failing
        for name in sorted(baseline_failing - current_failing):
            newly_fixed.append((sibling, name))  # type: ignore[arg-type]

        # Still failing: in both
        for name in sorted(baseline_failing & current_failing):
            still_failing.append((sibling, name))  # type: ignore[arg-type]

    return RegressionDiff(
        baseline_run_id=baseline_anchor.run_id,
        regressions=regressions,
        newly_fixed=newly_fixed,
        still_failing=still_failing,
    )
