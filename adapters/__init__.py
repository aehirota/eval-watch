"""
Sibling adapters.

Each adapter owns the translation from one sibling's heterogeneous eval
output into the uniform EvalResult schema. eval-watch's core treats all
three identically once adapters have normalized.

Why adapters and not upstream `--eval-json` flags: same shape question MPA
faced with its `--json` flag. For V1 the adapter pattern keeps eval-watch
self-contained and avoids upstream PRs on three repos. See
KNOWN_ISSUES.md for the trade-off.
"""

from __future__ import annotations

from adapters import ara, mpa, sm  # noqa: F401
