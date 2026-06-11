"""
Sibling adapters.

Each adapter owns the translation from one sibling's heterogeneous eval
output into the uniform EvalResult schema. eval-watch's core treats all
siblings identically once adapters have normalized.

Why adapters and not upstream `--eval-json` flags: same shape question MPA
faced with its `--json` flag. The adapter pattern keeps eval-watch
self-contained and avoids upstream PRs on the sibling repos. See
KNOWN_ISSUES.md for the trade-off.

V1.1 added occ (outbound-campaign-crew) — the first non-LangGraph sibling,
proving the adapter contract is framework-agnostic: anything with a
subprocess-runnable eval and a non-zero-on-failure exit code plugs in.
"""

from __future__ import annotations

from adapters import ara, mpa, occ, sm  # noqa: F401
