"""
MPA adapter.

MPA's Tier 1 offline goldens are pytest under `evals/`. Same shape as the
SM adapter — single pytest invocation with `--junit-xml`, no live spend.

V1.1 could extend to invoke MPA's replay_runner.py separately for
per-fixture brief generation; V1 just runs the test suite.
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
    if not xml_path.exists():
        return 0, 0, [], []
    tree = ET.parse(str(xml_path))
    root = tree.getroot()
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
    mpa_path_env = os.environ.get("MPA_REPO_PATH")
    if not mpa_path_env:
        raise RuntimeError("MPA_REPO_PATH not set. See .env.example.")
    mpa_path = Path(mpa_path_env)
    if not (mpa_path / "evals").exists():
        raise RuntimeError(f"MPA_REPO_PATH={mpa_path} doesn't contain evals/")

    python = _venv_python(mpa_path)
    started_at = time.monotonic()
    timestamp = datetime.now(timezone.utc)

    with tempfile.NamedTemporaryFile(
        prefix="mpa-junit-", suffix=".xml", delete=False
    ) as junit_file:
        junit_path = Path(junit_file.name)

    cmd = [
        python, "-m", "pytest",
        "evals/",
        f"--junit-xml={junit_path}",
        "-q",
    ]

    # Set PYTHONPATH to sibling root so pytest can import sibling modules.
    # See sm.py adapter for the rationale. CI's main Python doesn't have MPA
    # installed as a package; belt-and-suspenders fix even when pyproject.toml
    # has pythonpath = ["."] set.
    env = os.environ.copy()
    env["PYTHONPATH"] = str(mpa_path)

    print(f"[adapter:mpa] running pytest evals/", file=sys.stderr)
    try:
        result = subprocess.run(
            cmd,
            cwd=str(mpa_path),
            capture_output=True,
            text=True,
            timeout=run_timeout_seconds,
            check=False,
            env=env,
        )
        stdout, stderr = result.stdout, result.stderr
    except subprocess.TimeoutExpired:
        stdout = stderr = "[adapter:mpa] TIMEOUT"

    wall_clock = time.monotonic() - started_at
    total, passed, failed, skipped = _parse_junit(junit_path)
    junit_path.unlink(missing_ok=True)

    combined = (stdout or "") + "\n" + (stderr or "")
    excerpt = combined[-2000:] if len(combined) > 2000 else combined

    return EvalResult(
        sibling="mpa",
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
        sibling_git_sha=_git_sha(mpa_path),
        sibling_eval_entry="pytest evals/",
        raw_output_excerpt=excerpt,
    )
