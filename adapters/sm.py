"""
SM adapter.

SM's offline replay tests are pytest under `evals/replay/`. Invokes once
with `--junit-xml` for machine-readable per-test results. $0 spend
because the replay tests are fully fixtured (frozen HTML snapshots, no
live web).

Per-dimension scoring: SM's pytest tests are pass/fail only; no
numerical per-dim scores to track for histograms in V1. The
per_dimension_scores dict stays empty; histograms rendered for SM will
just show pass-rate over time.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from state import EvalResult, SCHEMA_VERSION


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


def _parse_junit(xml_path: Path) -> tuple[int, int, list[str], list[str]]:
    """Returns (total, passed, failed_names, skipped_names) from a JUnit XML report."""
    if not xml_path.exists():
        return 0, 0, [], []

    tree = ET.parse(str(xml_path))
    root = tree.getroot()
    # JUnit roots can be testsuites/testsuite/testcase
    cases = root.findall(".//testcase")
    total = len(cases)
    failed: list[str] = []
    skipped: list[str] = []
    for case in cases:
        name = case.attrib.get("name", "")
        classname = case.attrib.get("classname", "")
        full_name = f"{classname}::{name}" if classname else name
        if case.find("failure") is not None or case.find("error") is not None:
            failed.append(full_name)
        elif case.find("skipped") is not None:
            skipped.append(full_name)
    passed = total - len(failed) - len(skipped)
    return total, passed, failed, skipped


def run(*, run_id: str, sibling_config: dict, run_timeout_seconds: int) -> EvalResult:
    sm_path_env = os.environ.get("SM_REPO_PATH")
    if not sm_path_env:
        raise RuntimeError("SM_REPO_PATH not set. See .env.example.")
    sm_path = Path(sm_path_env)
    if not (sm_path / "evals" / "replay").exists():
        raise RuntimeError(
            f"SM_REPO_PATH={sm_path} doesn't contain evals/replay/"
        )

    python = _venv_python(sm_path)
    started_at = time.monotonic()
    timestamp = datetime.now(timezone.utc)

    with tempfile.NamedTemporaryFile(
        prefix="sm-junit-", suffix=".xml", delete=False
    ) as junit_file:
        junit_path = Path(junit_file.name)

    cmd = [
        python, "-m", "pytest",
        "evals/replay/",
        f"--junit-xml={junit_path}",
        "-q",
    ]

    # Set PYTHONPATH to sibling root so pytest can import sibling modules.
    # CI's main Python doesn't have SM installed as a package — relying on
    # SM's pyproject.toml.tool.pytest.pythonpath alone is fragile. Belt-and-
    # suspenders fix.
    env = os.environ.copy()
    env["PYTHONPATH"] = str(sm_path)

    print(f"[adapter:sm] running pytest evals/replay/", file=sys.stderr)
    try:
        result = subprocess.run(
            cmd,
            cwd=str(sm_path),
            capture_output=True,
            text=True,
            timeout=run_timeout_seconds,
            check=False,
            env=env,
        )
        stdout, stderr = result.stdout, result.stderr
    except subprocess.TimeoutExpired:
        stdout = stderr = "[adapter:sm] TIMEOUT"

    wall_clock = time.monotonic() - started_at
    total, passed, failed, skipped = _parse_junit(junit_path)
    junit_path.unlink(missing_ok=True)

    combined = (stdout or "") + "\n" + (stderr or "")
    excerpt = combined[-2000:] if len(combined) > 2000 else combined

    return EvalResult(
        sibling="sm",
        schema_version=SCHEMA_VERSION,
        run_id=run_id,
        timestamp=timestamp,
        goldens_total=total,
        goldens_passed=passed,
        goldens_failed_names=failed,
        goldens_skipped_names=skipped,
        cost_usd=0.0,
        wall_clock_seconds=round(wall_clock, 2),
        per_dimension_scores={},
        sibling_git_sha=_git_sha(sm_path),
        sibling_eval_entry="pytest evals/replay/",
        raw_output_excerpt=excerpt,
    )
