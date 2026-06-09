# Architecture

## What it is

eval-watch is a meta-runner that wraps the trilogy's heterogeneous eval entries via subprocess adapters, persists results to SQLite, and renders a `STATUS.md` report with a regression gate against an anchored baseline + unicode-block histograms over time.

The portfolio thesis: eval discipline enforced **in CI** — not in operator vigilance — is the sixth instance of the code-over-prompt rule pattern across this portfolio.

## State machine

```
START
  v
[load config + .env]
  v
runner.run_all(sequential)
  ├── adapter ara — invoke ARA's evals/eval_runner.py 8 times, parse outputs/eval_*.state.json
  │     v
  │   save_run(partial)   ← saves after each sibling to survive mid-run crashes
  ├── adapter sm  — invoke pytest evals/replay/ --junit-xml, parse XML
  │     v
  │   save_run(partial)
  └── adapter mpa — invoke pytest evals/ --junit-xml, parse XML
        v
      save_run(partial)
  v
report.render(run, conn)
  ├── header (overall pass/fail + cost + wall-clock)
  ├── per-sibling table
  ├── regression gate (compute regression.compute vs anchored baseline)
  ├── cost trend (last N runs)
  └── histograms + drift candidates (sparklines per dimension; flag if median moved >5%)
  v
write STATUS.md at repo root
write reports/<run_id>.md archive snapshot
storage.prune_old_runs(retain=24)   ← baseline protected
  v
END (exit 0 if all passed, 1 if any failed)
```

## Why sequential composition (ARA → SM → MPA)

The same Anthropic Tier 1 rate-limit lesson MPA learned. ARA's internal parallel super-step + SM's six parallel producers + MPA's pipeline, if all fired concurrently, burst past 50k Haiku tokens/min.

Eval-watch runs each sibling's adapter sequentially. ARA goes first because:
- It's the most expensive and the most fragile (real LLM calls, web scrapes, ~10 min wall-clock)
- If ARA blows the budget or hits a fatal error, the partial RunRecord still includes ARA's failure marker + a complete SM + MPA pass
- Sibling-level partial-run preservation is implemented at `save_run(conn, record)` after each adapter completes

## Adapter pattern (and why not upstream `--eval-json` PRs)

The trilogy's eval entries are heterogeneous:

| Sibling | Entry | Output shape |
|---|---|---|
| ARA | `python evals/eval_runner.py --domain <X>` | Stdout per-check `PASS [mand] check_name detail` + `outputs/eval_<slug>.state.json` per-account dump |
| SM | `pytest evals/replay/` | Pytest stdout; JUnit XML via `--junit-xml` |
| MPA | `pytest evals/` | Same as SM |

Three real composition options were considered:

| | Adapter pattern (this repo) | Upstream `--eval-json` PRs | Parse heterogeneous stdout |
|---|---|---|---|
| Upstream PRs needed | 0 | 3 (one per sibling) | 0 |
| Brittleness if sibling eval format drifts | Low — one adapter to fix | None — schema is stable | High |
| Adoption surface for a fourth sibling | Write a new adapter (~100 lines) | Sibling adds `--eval-json` flag | Add a new parser per format |

Adapter pattern won for V1 because it preserves the 3-day budget (no upstream PR work) and eval-watch owns the heterogeneity in three small modules. Trade-off documented in [KNOWN_ISSUES.md](../KNOWN_ISSUES.md).

## Storage schema

Three tables in SQLite, intentionally simple — eval-watch is a thin pipeline, not a data warehouse.

| Table | Purpose |
|---|---|
| `runs` | One row per eval-watch invocation; aggregate metrics + `triggered_by` (manual / ci / cron) |
| `results` | One row per (run, sibling); per-dimension scores stored as JSON; raw output excerpt truncated to last ~2KB |
| `baseline` | Single-row pointer table; the anchored baseline run_id used for regression-gate comparisons |

The baseline run is protected from auto-pruning. `storage.prune_old_runs(retain=24)` keeps the most recent 24 runs + the baseline.

## Regression gate semantics

The gate is **golden-level**, not run-level. For each sibling, computes three sets:

| Set | Movement | Surfaced as |
|---|---|---|
| `regressions` | Baseline: passing → Current: failing | **✗ Regression** (red in report) |
| `newly_fixed` | Baseline: failing → Current: passing | ✓ Newly fixed (informational) |
| `still_failing` | Baseline: failing → Current: failing | Pre-existing (not counted as regression) |

A run with newly-failing-and-newly-fixed goldens shows both in the report. Pre-existing failures don't trigger the gate.

## Cadence — monthly GH Actions cron

Monthly cron (1st of month, 9am UTC) + `workflow_dispatch` for manual triggers. The GH Actions workflow:

1. Checks out eval-watch + all three sibling repos via `actions/checkout`
2. Installs eval-watch + each sibling's `requirements.txt`
3. Runs `python run.py --triggered-by ci` with `ANTHROPIC_API_KEY` + `FIRECRAWL_API_KEY` from repo secrets
4. Commits the updated `STATUS.md` + `reports/<run_id>.md` back to the repo via the `eval-watch-bot` identity

Hiring managers landing on the repo see the latest `STATUS.md` at the front door. The GH Actions runs are visible at `/actions` — the discipline is auditable from outside.

## Why monthly, not weekly

Per-run ops cost is ~$2-3 from ARA's 8-golden eval (SM + MPA pytest are $0). Monthly cadence = ~$30/year operational. Weekly would be ~$100-150/year for marginal additional drift detection given Anthropic model bumps happen every ~2 months.

Manual trigger is always available — for a model bump, the `workflow_dispatch` button on the GH Actions UI runs eval-watch on demand against the new baseline.

## What this is NOT

- Not a general eval framework. Adapters are hardcoded for ARA/SM/MPA. A fourth sibling would mean a fourth adapter, not a registration of a new agent type.
- Not coupled to ARA/SM/MPA via Python imports. The three repos stay independent; eval-watch invokes their CLIs.
- Not a web dashboard. Markdown only. V1.2 may add an Astro/Cloudflare Pages dashboard if portfolio narrative needs it.
- Not LLM-as-judge meta-evaluation. The existing critic dimensions in ARA/SM/MPA already do LLM-judged evaluation at the leaf level. Adding another judge layer is architectural over-engineering.
- Not eval'd by itself. There's no "meta-meta" layer above eval-watch. Trust has to land somewhere deterministic; eval-watch is that landing point. Its correctness is verified by code review + smoke tests + the synthetic regression test (any previously-passing golden marked failing surfaces red).
