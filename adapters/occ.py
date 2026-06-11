"""
OCC adapter (outbound-campaign-crew — the CrewAI sibling).

OCC's `evals/eval_runner.py` runs all 4 goldens in one invocation and
exits non-zero on any mandatory failure. Its stdout interleaves per-golden
status:

    == anthropic.com (expect refusal)
       ok
    == brightlane.example (expect sequence)
       2 failure(s)
    ...
    FAIL brightlane.example/opener: ...
    3/4 goldens clean

The adapter parses the `== <domain> (expect <type>)` / `ok` pairs for
per-golden pass/fail.

Cost: refusal goldens are $0 (OCC's input gate fires before any LLM
call); generation goldens are approximated from OCC's published README
range ($0.10–0.20/sequence, midpoint $0.15) × generation-goldens-run.
Same approximation approach as the ARA adapter.

Per-dimension scoring: `revisions_used` from each generation golden's
run.json — a rising median means the copywriter is failing critique more
often, the closest thing OCC exposes to a copy-quality drift signal.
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


OCC_COST_PER_SEQUENCE_USD = 0.15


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


def _venv_python(cwd: Path) -> str:
    candidate = cwd / ".venv" / "bin" / "python"
    return str(candidate) if candidate.exists() else sys.executable


def _parse_goldens(stdout: str) -> tuple[dict[str, bool], dict[str, str]]:
    """Returns ({domain: passed}, {domain: expect_type}) from OCC eval stdout."""
    passed: dict[str, bool] = {}
    expect: dict[str, str] = {}
    current: Optional[str] = None
    for line in stdout.splitlines():
        m = re.match(r"^== (\S+) \(expect (\w+)\)", line.strip())
        if m:
            current = m.group(1)
            expect[current] = m.group(2)
            continue
        if current and line.strip():
            passed[current] = line.strip() == "ok"
            current = None
    return passed, expect


def _revisions_used(occ_path: Path, domain: str) -> Optional[float]:
    run_json = occ_path / "evals" / ".out" / domain / f"{domain}.run.json"
    if not run_json.exists():
        return None
    try:
        value = json.loads(run_json.read_text()).get("revisions_used")
        return float(value) if isinstance(value, (int, float)) else None
    except (OSError, json.JSONDecodeError):
        return None


def run(*, run_id: str, sibling_config: dict, run_timeout_seconds: int) -> EvalResult:
    occ_path_env = os.environ.get("OCC_REPO_PATH")
    if not occ_path_env:
        raise RuntimeError("OCC_REPO_PATH not set. See .env.example.")
    occ_path = Path(occ_path_env)
    if not (occ_path / "evals" / "eval_runner.py").exists():
        raise RuntimeError(
            f"OCC_REPO_PATH={occ_path} doesn't contain evals/eval_runner.py"
        )

    python = _venv_python(occ_path)
    started_at = time.monotonic()
    timestamp = datetime.now(timezone.utc)

    print("[adapter:occ] running evals/eval_runner.py", file=sys.stderr)
    try:
        result = subprocess.run(
            [python, "evals/eval_runner.py"],
            cwd=str(occ_path),
            capture_output=True,
            text=True,
            timeout=run_timeout_seconds,
            check=False,
        )
        stdout, stderr = result.stdout, result.stderr
    except subprocess.TimeoutExpired:
        stdout = stderr = "[adapter:occ] TIMEOUT"

    wall_clock = time.monotonic() - started_at
    passed_by_domain, expect_by_domain = _parse_goldens(stdout)

    total = len(passed_by_domain)
    failed = sorted(d for d, ok in passed_by_domain.items() if not ok)
    generation_domains = [d for d, e in expect_by_domain.items() if e == "sequence"]
    cost_usd = round(len(generation_domains) * OCC_COST_PER_SEQUENCE_USD, 4)

    revisions: list[float] = []
    for domain in generation_domains:
        value = _revisions_used(occ_path, domain)
        if value is not None:
            revisions.append(value)
    per_dim = {"revisions_used": revisions} if revisions else {}

    combined = (stdout or "") + "\n" + (stderr or "")
    excerpt = combined[-2000:] if len(combined) > 2000 else combined

    return EvalResult(
        sibling="occ",
        schema_version=SCHEMA_VERSION,
        run_id=run_id,
        timestamp=timestamp,
        goldens_total=total,
        goldens_passed=total - len(failed),
        goldens_failed_names=failed,
        cost_usd=cost_usd,
        wall_clock_seconds=round(wall_clock, 2),
        per_dimension_scores=per_dim,
        sibling_git_sha=_git_sha(occ_path),
        sibling_eval_entry="python evals/eval_runner.py",
        raw_output_excerpt=excerpt,
    )
