"""
Pydantic state models for eval-watch.

Every adapter normalizes its sibling's heterogeneous eval output into the
EvalResult schema. The runner persists one EvalResult per sibling per run.
The report generator reads EvalResults across runs to render histograms +
regression diffs.

V1 schema. Bump SCHEMA_VERSION on any breaking change to the SQLite layout.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


SCHEMA_VERSION = "1.0"


# ─── Sibling identification ─────────────────────────────────


SiblingId = Literal["ara", "sm", "mpa", "occ"]

# Single source of truth for iteration order (display + storage + diffs).
# Adding a sibling: extend the Literal above, append here, add an adapter,
# add a config block, and register in core/runner.py SEQUENCE.
SIBLINGS: tuple[SiblingId, ...] = ("ara", "sm", "mpa", "occ")


# ─── Per-sibling eval result (one record per sibling per run) ──


class EvalResult(BaseModel):
    """The normalized eval output for one sibling on one run.

    Each adapter (adapters/ara.py, sm.py, mpa.py) is responsible for
    invoking its sibling's eval entry via subprocess and producing this
    structure. Adapters own the heterogeneity; eval-watch's core treats
    all three identically.
    """

    sibling: SiblingId
    schema_version: str = SCHEMA_VERSION
    run_id: str = Field(description="Run identifier this result belongs to")
    timestamp: datetime

    # ─── Pass/fail aggregation (rubric level A) ──────────────
    goldens_total: int = Field(ge=0)
    goldens_passed: int = Field(ge=0)
    goldens_failed_names: list[str] = Field(
        default_factory=list,
        description="Names/IDs of failed goldens for regression detection",
    )
    goldens_skipped_names: list[str] = Field(default_factory=list)

    # ─── Operational metrics (rubric level B) ───────────────
    cost_usd: float = Field(ge=0.0)
    wall_clock_seconds: float = Field(ge=0.0)

    # ─── Per-dimension scores (rubric level D — histograms over time) ─
    # Maps a dimension name (e.g. "fit_score", "recency_genuine",
    # "actionability") to the list of per-golden scores observed in this run.
    # The histogram renderer aggregates these across runs into sparklines.
    per_dimension_scores: dict[str, list[float]] = Field(default_factory=dict)

    # ─── Adapter metadata ───────────────────────────────────
    adapter_version: str = Field(default="1.0", description="Adapter schema version")
    sibling_git_sha: Optional[str] = Field(
        default=None,
        description="HEAD SHA of the sibling repo at eval time (for reproducibility)",
    )
    sibling_eval_entry: str = Field(description="Command that was invoked, e.g. 'pytest evals/'")
    raw_output_excerpt: str = Field(
        default="",
        description="Last ~2KB of stdout/stderr from the sibling subprocess "
        "(truncated for SQLite). Full output kept in .tmp/runs/<run_id>/.",
    )
    error: Optional[str] = Field(
        default=None,
        description="Non-fatal error message if the adapter encountered an issue "
        "but still produced a result (e.g. partial test failure with parsable output)",
    )

    @property
    def pass_rate(self) -> float:
        if self.goldens_total == 0:
            return 0.0
        return self.goldens_passed / self.goldens_total

    @property
    def all_passed(self) -> bool:
        return self.goldens_failed_names == [] and self.goldens_total > 0


# ─── Run record (one record per eval-watch invocation) ──────


class RunRecord(BaseModel):
    """Meta-record for one eval-watch run across all enabled siblings."""

    run_id: str
    schema_version: str = SCHEMA_VERSION
    timestamp: datetime
    triggered_by: Literal["cron", "manual", "ci"] = "manual"

    # Aggregate metrics across all siblings
    total_cost_usd: float = 0.0
    total_wall_clock_seconds: float = 0.0
    all_passed: bool = False

    # Per-sibling results — one EvalResult per enabled sibling
    results: dict[SiblingId, EvalResult] = Field(default_factory=dict)


# ─── Baseline pointer (one global record) ───────────────────


class Baseline(BaseModel):
    """The currently-anchored baseline. Used by the regression gate.

    Set via `python run.py --set-baseline <run_id>`. The regression gate
    compares each new run's per-sibling goldens_failed_names against the
    baseline's; any golden newly-failing is flagged.
    """

    run_id: str
    set_at: datetime
    note: Optional[str] = None


# ─── Histogram bucket (Day 2 use; defined here for schema consistency) ─


class HistogramBucket(BaseModel):
    """One bucket in a unicode-block sparkline rendering."""

    label: str = Field(description="e.g. 'ARA.fit_score' or 'MPA.actionability'")
    values: list[float] = Field(
        description="One value per run in the histogram window (most recent last)"
    )
    median_current: float
    median_baseline: Optional[float] = None
    drift_pct: Optional[float] = Field(
        default=None,
        description="(median_current - median_baseline) / median_baseline * 100",
    )
