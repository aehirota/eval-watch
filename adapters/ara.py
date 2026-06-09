"""
ARA adapter.

ARA's `evals/eval_runner.py` runs one golden at a time via `--domain X`.
For the 8-golden subset, this adapter invokes the runner 8 times (one
subprocess per golden), aggregates pass/fail + per-dimension scores into
a single EvalResult.

Per-golden state is dumped by ARA to `outputs/eval_<slug>.state.json`;
the adapter reads those for per-dimension scoring (fit_score, confidence,
revops_maturity, critic.score) used by the Day-2 histogram renderer.

Cost is approximated, not directly measured. ARA doesn't expose per-run
cost telemetry; we apply the average from ARA's published README
($0.25-$0.40 per account, midpoint $0.325) × number-of-goldens-run.
Documented in KNOWN_ISSUES.md.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from state import EvalResult, SCHEMA_VERSION


# Approximate per-account cost — see module docstring + KNOWN_ISSUES.md
ARA_COST_PER_ACCOUNT_USD = 0.325


def _slugify(domain: str) -> str:
    return (
        domain.replace("https://", "")
        .replace("http://", "")
        .rstrip("/")
        .replace("/", "_")
    )


def _git_sha(cwd: Path) -> Optional[str]:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout.strip() or None
    except Exception:
        return None


def _read_state_json(ara_path: Path, domain: str) -> Optional[dict]:
    slug = _slugify(domain)
    state_path = ara_path / "outputs" / f"eval_{slug}.state.json"
    if not state_path.exists():
        return None
    try:
        return json.loads(state_path.read_text())
    except (OSError, json.JSONDecodeError):
        return None


def _venv_python(cwd: Path) -> str:
    """Use the sibling's own venv if present; fall back to current interpreter."""
    candidate = cwd / ".venv" / "bin" / "python"
    return str(candidate) if candidate.exists() else sys.executable


def _parse_summary_passes(stdout: str) -> set[str]:
    """Pull the per-domain PASS lines from the Summary block.

    ARA's stdout ends with:
        === Summary
          PASS  retool.com
          FAIL  clay.com
          ...

    Returns the set of domains marked PASS. Used for the per-golden pass/fail
    aggregation — we can't rely on exit code alone because we invoke per-domain.
    """
    passes: set[str] = set()
    in_summary = False
    for line in stdout.splitlines():
        s = line.strip()
        if s.startswith("=== Summary"):
            in_summary = True
            continue
        if in_summary:
            m = re.match(r"^(PASS|FAIL)\s+(\S+)", s)
            if m and m.group(1) == "PASS":
                passes.add(m.group(2))
    return passes


def _extract_per_dim_score(state: dict) -> dict[str, float]:
    """Extract scoreable values from one account's state.json.

    For histogram rendering: each dimension accumulates one value per
    golden per run.
    """
    out: dict[str, float] = {}
    sig = state.get("signals") or {}
    icp = sig.get("icp_fit") or {}
    maturity = sig.get("gtm_maturity") or {}
    critique = state.get("critique") or {}

    def _put(key: str, value):
        if isinstance(value, (int, float)):
            out[key] = float(value)

    _put("fit_score", icp.get("fit_score"))
    _put("icp_confidence", icp.get("confidence"))
    _put("revops_maturity", maturity.get("revops_maturity"))
    _put("gtm_maturity_confidence", maturity.get("confidence"))
    _put("critic_score", critique.get("score"))
    return out


def run(*, run_id: str, sibling_config: dict, run_timeout_seconds: int) -> EvalResult:
    """Invoke ARA's eval_runner once per golden in the subset, aggregate."""
    ara_path_env = os.environ.get("ARA_REPO_PATH")
    if not ara_path_env:
        raise RuntimeError(
            "ARA_REPO_PATH not set. See .env.example."
        )
    ara_path = Path(ara_path_env)
    if not (ara_path / "evals" / "eval_runner.py").exists():
        raise RuntimeError(
            f"ARA_REPO_PATH={ara_path} doesn't contain evals/eval_runner.py"
        )

    goldens: list[str] = sibling_config["golden_subset"]
    python = _venv_python(ara_path)

    started_at = time.monotonic()
    timestamp = datetime.now(timezone.utc)

    aggregated_stdout: list[str] = []
    failed_names: list[str] = []
    per_dim_accum: dict[str, list[float]] = {}

    for golden in goldens:
        print(f"[adapter:ara] running {golden}", file=sys.stderr)
        cmd = [python, "evals/eval_runner.py", "--domain", golden]
        try:
            result = subprocess.run(
                cmd,
                cwd=str(ara_path),
                capture_output=True,
                text=True,
                timeout=run_timeout_seconds // len(goldens) + 60,
                check=False,
            )
        except subprocess.TimeoutExpired:
            failed_names.append(golden)
            aggregated_stdout.append(f"[adapter:ara] TIMEOUT on {golden}")
            continue

        aggregated_stdout.append(result.stdout)
        passes = _parse_summary_passes(result.stdout)
        if golden not in passes:
            failed_names.append(golden)

        state = _read_state_json(ara_path, golden)
        if state:
            scores = _extract_per_dim_score(state)
            for k, v in scores.items():
                per_dim_accum.setdefault(k, []).append(v)

    wall_clock = time.monotonic() - started_at
    passed_count = len(goldens) - len(failed_names)
    cost_usd = round(len(goldens) * ARA_COST_PER_ACCOUNT_USD, 4)

    # Truncate stdout for SQLite (full output kept in audit log)
    combined_stdout = "\n".join(aggregated_stdout)
    excerpt = combined_stdout[-2000:] if len(combined_stdout) > 2000 else combined_stdout

    return EvalResult(
        sibling="ara",
        schema_version=SCHEMA_VERSION,
        run_id=run_id,
        timestamp=timestamp,
        goldens_total=len(goldens),
        goldens_passed=passed_count,
        goldens_failed_names=failed_names,
        cost_usd=cost_usd,
        wall_clock_seconds=round(wall_clock, 2),
        per_dimension_scores=per_dim_accum,
        sibling_git_sha=_git_sha(ara_path),
        sibling_eval_entry="python evals/eval_runner.py --domain <golden> × N",
        raw_output_excerpt=excerpt,
    )
