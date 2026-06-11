# eval-watch — project context for Claude Code

## What this is

The **discipline layer** over the agent stack (originally the pre-outbound trilogy; V1.1 added a fourth sibling). A standalone Python package that wraps each sibling's existing eval entry via subprocess, tracks regression and drift over time in SQLite, and commits a `STATUS.md` report back to the repo on a monthly GitHub Actions cron.

Repo #12 in Anderson's portfolio. Answers the "how do you know your agent is right?" interview question that ~85% of GTM Engineer JDs ask and almost no candidate has a concrete answer to.

## Architectural through-line (do not deviate without documenting why)

This is the **sixth** instance of code-over-prompt rule pattern in the portfolio:

| # | Where | What |
|---|---|---|
| 1 | [account-research-agent](https://github.com/aehirota/account-research-agent) | Disqualifier clamp |
| 2 | sister project (blog autopilot) | Length compliance |
| 3 | [signal-monitor](https://github.com/aehirota/signal-monitor) | Three clamps (evidence, spend, dedup) |
| 4 | signal-monitor runtime | Concurrency clamp |
| 5 | [meeting-prep-agent](https://github.com/aehirota/meeting-prep-agent) | Four clamps + sequential composition |
| 6 | **eval-watch** (this repo) | **Eval discipline enforced in CI** (monthly cron + regression gate + drift detection committed to repo) |

The pattern: rules that matter live in code (or in CI), not in operator vigilance.

## V1 scope (locked via grill-me 2026-06-10)

- **Trilogy-specific** (not a general framework — eval-watch is the discipline layer over ARA + SM + MPA; reuse for other agents is V1.1+)
- **Rubric:** A pass/fail + B operational metrics (cost + wall-clock) + C regression gate + D histograms over time. **Skip E (LLM judge).**
- **Composition via adapters layer** (`adapters/{ara,sm,mpa}.py`) — subprocess invocation of each sibling's existing eval entry, no upstream PRs needed
- **Offline eval scope:** wraps each sibling's existing eval entry as-is — SM + MPA pytest are $0; ARA's eval_runner is ~$2-3 per run at the 8-golden subset
- **Cadence:** monthly via GitHub Actions cron + `workflow_dispatch` manual trigger
- **Distribution:** `STATUS.md` at repo root, badged from README. **No email digest** (audience is the hiring manager, not Anderson).
- **Operational cost:** ~$30/year

## Eight-golden ARA subset

Subset that preserves diagnostic coverage of the ICP-handling range at ~60% cost reduction vs. the full 20 goldens. Corrected 2026-06-11: `anthropic.com` was in the subset but was never an ARA golden (`eval_runner.py --domain anthropic.com` exits 2, which the adapter read as a permanent failure) — swapped for `gymshark.com`, the actual "non-buyer sector disqualifier" golden. Class labels below now match the goldens' real expectations (stripe was mislabeled "clean buyer-fit at scale"; it's a stage-disqualifier golden).

| Golden | Class | Drift to catch |
|---|---|---|
| retool.com | Buyer-class mid fit (only validated buyer-class pass) | Regression on the genuine buyer case |
| stripe.com | Stage disqualifier honored (Series D+ at scale) | Stage discipline on well-known companies |
| vercel.com | Disqualifier override | The architectural differentiator (Series F overridden) |
| gymshark.com | Sector disqualifier honored (D2C non-buyer) | False fits creeping in |
| clay.com | Peer-gtm-vendor disqualified (re-curated 2026-06-11) | Vendor/buyer confusion |
| apollo.io | Peer-gtm-vendor disqualified (re-curated 2026-06-11) | Same |
| deloitte.com | Hard disqualifier (consultancy) | Baseline for "honored cleanly" |
| mckinsey.com | Hard disqualifier (consultancy) | Redundancy with Deloitte (catches if just one drifts) |

## File layout

```
config.yaml            sibling paths + golden subset + thresholds + storage config
state.py               Pydantic models (EvalResult, RunRecord, Baseline, HistogramBucket)
run.py                 CLI entrypoint
core/
  storage.py           SQLite schema + access layer
  runner.py            orchestrates adapters sequentially, persists to SQLite
  report.py            markdown report generator (STATUS.md)
  regression.py        regression-gate logic (golden-level pass→fail detection)
  histogram.py         unicode-block sparkline rendering
adapters/
  ara.py               invokes ARA's evals/eval_runner.py with --domain subset
  sm.py                invokes pytest evals/replay/ --junit-xml
  mpa.py               invokes pytest evals/ --junit-xml
  occ.py               invokes OCC's evals/eval_runner.py (4 governance goldens)
.github/
  workflows/
    eval-watch.yml     monthly cron + workflow_dispatch; commits STATUS.md back
docs/
  architecture.md      state diagram + adapter pattern + cadence reasoning
reports/               historical STATUS.md snapshots (gitignored except in CI commits)
data/
  eval-watch.sqlite    run history + baseline anchor — COMMITTED so CI inherits
                       it across runs (regression gate + histograms need it)
.tmp/                  per-run audit dumps (gitignored)
STATUS.md              latest report, committed back by CI
```

## V1.1 (2026-06-11) — fourth sibling: OCC

[outbound-campaign-crew](https://github.com/aehirota/outbound-campaign-crew) (CrewAI) joined as the fourth sibling — the "fourth sibling emerges" trigger from the V1 scope note below. Changes:

- `adapters/occ.py` — single invocation of OCC's `evals/eval_runner.py` (4 governance goldens: 2 refusals $0, 2 live sequences ~$0.15 each); parses `== <domain> (expect <type>)` stdout blocks for per-golden pass/fail; tracks `revisions_used` as the drift dimension (rising median = copywriter failing critique more often)
- Sibling iteration centralized into `state.SIBLINGS` — previously hardcoded `("ara", "sm", "mpa")` tuples in 8 call sites; a fifth sibling is now: extend `SiblingId` + `SIBLINGS`, add adapter, add config block, register in `SEQUENCE`, add workflow checkout/install/env
- First non-LangGraph sibling — confirms the adapter contract (subprocess-runnable eval, non-zero exit on failure) is framework-agnostic
- Per-run cost ~$2.50 → ~$2.80; sequence order: ara, occ, sm, mpa (cost-descending)

## What this is NOT

- Not a general eval framework. The adapters are hardcoded for ARA/SM/MPA/OCC, though `state.SIBLINGS` centralization (V1.1) made adding a sibling mechanical.
- Not coupled to ARA/SM/MPA via Python imports. The three repos stay independent; eval-watch invokes their CLIs.
- Not multi-tenant. V1 is single-user, runs against Anderson's trilogy.
- Not a dashboard UI. V1 ships markdown; a web dashboard is V1.2+ if portfolio narrative needs it.
- Not pinned on Anderson's GitHub profile. The trilogy stays at 3 pins; eval-watch is reached via trilogy READMEs and standalone URL.

## V1 ship gates (all five pass at v1.0)

1. Day 1 end-to-end smoke succeeded
2. Day 2 checkpoint criteria all green (or compressed V1 shipped if not)
3. First live STATUS.md generated and committed
4. README + KNOWN_ISSUES + docs/architecture.md + tool page live
5. GH Actions workflow runs successfully on `workflow_dispatch` from the web UI

## See also

- [account-research-agent](https://github.com/aehirota/account-research-agent) — `evals/eval_runner.py` is what eval-watch's ARA adapter invokes
- [signal-monitor](https://github.com/aehirota/signal-monitor) — `evals/replay/` is what eval-watch's SM adapter invokes via pytest
- [meeting-prep-agent](https://github.com/aehirota/meeting-prep-agent) — `evals/` is what eval-watch's MPA adapter invokes via pytest
- [outbound-campaign-crew](https://github.com/aehirota/outbound-campaign-crew) — `evals/eval_runner.py` is what eval-watch's OCC adapter invokes (V1.1)
- [docs/architecture.md](docs/architecture.md) — full state machine walkthrough
- [KNOWN_ISSUES.md](KNOWN_ISSUES.md) — honest curation disclosure (V1 limits, deferred features)
