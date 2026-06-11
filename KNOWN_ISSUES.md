# Known issues — eval-watch

Honest disclosure. V1 scope was deliberately cut; this file names what's
deferred and why. Same pattern as the trilogy's KNOWN_ISSUES files.

## V1.0.3 — regression gate was inert in CI + remaining push-race hole

Two fixes, both surfaced while analyzing the failed 2026-06-10T11-25-24Z
run (the run that motivated v1.0.2 — it executed the pre-v1.0.2 workflow,
so the rebase fix never got exercised; the run's report and ~$2-3 of ARA
spend were lost with the runner workspace).

1. **The regression gate never fired in CI.** The baseline anchor and run
   history lived only in SQLite at `.tmp/eval-watch.sqlite` — gitignored,
   no cache step. Every CI run started with an empty DB, `get_baseline()`
   returned `None`, and the gate took the "first run, nothing to compare"
   path. The 4/8 baseline existed only on Anderson's machine; histograms
   in CI would always render a single point. **Fix:** the DB moved to
   `data/eval-watch.sqlite`, committed to the repo (45KB, monthly write
   cadence, pruned at 24 runs — binary-in-git is a non-issue at this
   scale). The bot commit now includes it, so baseline + history persist
   across CI runs with zero new infrastructure. This supersedes the V1.1
   plan to rehydrate SQLite from the `reports/` markdown archive — 
   persisting the source of truth beats re-parsing its rendering.

2. **Overlapping runs would die mid-rebase.** v1.0.2's `git pull --rebase`
   handles code commits landing mid-run, but two overlapping CI runs both
   commit `STATUS.md` (and now the DB) — the second run's rebase hits a
   content conflict and fails harder than the original race. **Fix:** a
   workflow `concurrency` group (`cancel-in-progress: false` — queue,
   don't kill a mid-flight paid eval) serializes runs, plus `-X theirs`
   on the rebase as a belt-and-suspenders so the bot's newer snapshot
   wins any residual conflict instead of stranding the rebase.

## V1.0.2 hotfix — bot push race condition

The first hotfix verification surfaced a related issue: the workflow's
"Commit STATUS.md" step pushes to `main`, but the run takes ~9 minutes.
If `main` moves during the run (e.g., a developer hotfix lands while
the cron is mid-execution), the bot's push fails with `non-fast-forward`.

The original V1.0.1 hotfix push collided with the cron run that was
verifying it — CI was running against the pre-hotfix SHA, and the
hotfix push landed on `main` mid-run.

**V1.0.2 fix:** added `git pull --rebase origin main` before the bot's
push in `.github/workflows/eval-watch.yml`. Rebasing handles the
concurrent-write case transparently — the bot's commit lands on top of
whatever has moved on main, push goes through.

## V1.0.1 hotfix — SM + MPA adapters failed on first cron run

The first auto-cron run on 2026-06-10 surfaced two issues that didn't
show up in the local smoke testing:

1. **`pytest` was missing from CI's Python environment.** eval-watch's
   `requirements.txt` originally only listed Pydantic + PyYAML + dotenv,
   and pytest was scoped to `[project.optional-dependencies.dev]`. CI
   ran `pip install -r requirements.txt` (no `[dev]` extras), so the
   SM + MPA adapters' `python -m pytest` subprocess invocations failed
   with `ModuleNotFoundError`. The adapters then tried to parse an
   empty JUnit XML file and raised `ParseError`.
2. **PYTHONPATH wasn't set when invoking sibling pytest.** Locally,
   each sibling's `.venv` is editable-installed so imports resolve. In
   CI's fresh checkout, the sibling repos are pulled via
   `actions/checkout` and aren't installed as packages — pytest's
   collection step fails because test files can't import sibling
   modules (`from state import ...` etc.).

**V1.0.1 fixes:**
- Promoted `pytest>=8.0` from `[dev]` to a top-level runtime dependency
  in `requirements.txt`. pytest is genuinely a runtime concern for
  eval-watch — adapters invoke it via subprocess.
- SM + MPA adapters now explicitly set `PYTHONPATH=<sibling_repo_path>`
  in the subprocess env. Belt-and-suspenders fix even when the sibling
  has `pythonpath = ["."]` in its own `pyproject.toml`.

The local smoke test path didn't catch this because Anderson's local
sibling checkouts have `.venv` with editable installs. CI's checkouts
are fresh.

## V1.1 housekeeping

- **GitHub Actions Node.js 20 deprecation.** The workflow uses
  `actions/checkout@v4` and `actions/setup-python@v5`, both of which
  run on Node.js 20. GitHub flips the default to Node.js 24 on
  2026-06-16 and removes Node.js 20 from runners on 2026-09-16. Before
  the September deadline, bump the action version pins to whatever
  supports Node.js 24 by then. Non-blocking for V1.0; surfaces as a
  warning in the GH Actions logs.
- ~~**CI SQLite resets every run.**~~ Fixed in v1.0.3 — the DB is now
  committed at `data/eval-watch.sqlite` and included in the bot commit,
  so baseline + history persist across CI runs. (The original V1.1 plan
  was to rehydrate from `reports/`; committing the DB is simpler and
  not lossy.)

## V1 status: v1.0 shipped 2026-06-10 (v1.0.1 hotfix same day)

All five ship gates passed:
1. ✓ Day 1 end-to-end smoke (SM 5/5 + MPA 22/22)
2. ✓ Day 2 checkpoint criteria all green (STATUS.md renders cleanly across all sections)
3. ✓ First live STATUS.md generated and committed (2026-06-09T23-04-31Z)
4. ✓ README + KNOWN_ISSUES + docs/architecture.md + tool page live
5. ✓ GH Actions workflow validated (`workflow_dispatch` from web UI)

## First live run disclosure

The inaugural live ARA run produced **4/8 goldens passing**. This is **not**
an eval-watch bug — it's a faithful snapshot of the trilogy's current
state. ARA's own
[KNOWN_ISSUES.md](https://github.com/aehirota/account-research-agent/blob/main/KNOWN_ISSUES.md)
documents a "vendor-vs-buyer mislabeling" issue across ~half of its
"strong fit" goldens (Clay and Apollo were originally labeled buyers,
but ARA correctly identifies them as GTM-tooling *vendors* who ship the
products Anderson uses, not *buyers* of his GTM Engineering services).
Eval-watch faithfully captures this state and reports it.

The first published STATUS.md is **intentionally honest** rather than
manufactured-clean. Same pattern as MPA's Vercel name-fidelity
disclosure on v1.0 — surface the truth, document the trade-off,
let the reader see how the architecture handles it.

The baseline anchor is set to this 4/8 run. Future monthly cron runs
will compare against it — any ARA golden that moves from passing to
failing surfaces as a regression; any that moves from failing to passing
surfaces as newly-fixed (informational). Pre-existing failures don't
trigger the gate.

## Live ARA cost is the design

ARA's existing `evals/eval_runner.py` makes real LLM calls (~$0.25-0.40 per
account); the 8-golden subset costs ~$2-3 per eval-watch run. At monthly
cadence, ~$30/year total operational cost.

This is **not** a bug to fix in V1 — it's how ARA's eval discipline currently
works. To get to $0 operational cost requires building an offline ARA fixture
suite (deferred to V1.1; ~1 day of work + ongoing fixture maintenance).

## Deferred to V1.1

- **ARA offline fixture build.** Bring eval-watch's per-run cost to $0 by
  building offline goldens for ARA the same way SM and MPA have. Requires
  fixturing ARA's scraped pages + web-search results + LLM completions.
  Worth ~1 day of work; gives infinite-cadence eval-watch.
- **Live re-evaluation against fresh real-world targets.** Currently
  eval-watch re-runs the same goldens against current models. A different
  drift class is "the world changed" — Vercel's COO leaves, retool's
  hiring posture changes. V1.1 could add a "live drift" mode that
  re-fetches signals for each golden and compares to the brief's evidence
  trail. Different architectural problem (no goldens to compare against).
- **Cross-version model drift.** Run the same goldens against Sonnet 4.6
  AND Sonnet 4.7 in parallel; flag any score deltas. Requires running each
  golden twice; doubles run cost. Defer to next Anthropic bump.

## Deferred to V1.2

- **Web dashboard UI.** V1 ships markdown. A web dashboard at
  `eval-watch.gtmsystemslab.com` (Astro on Cloudflare Pages) would render
  the history more richly. Worth it if portfolio narrative needs it.
- **Email digest via Resend.** V1 distribution is `STATUS.md` only. Email
  was explicitly skipped because the audience is the hiring manager
  reading the repo, not Anderson reading his inbox. V1.2 could add it if
  the discipline value emerges from a notification surface.

## Deferred indefinitely

- **LLM-as-judge meta-evaluation** (eval level E). The existing critic
  dimensions in ARA/SM/MPA already do LLM-judged evaluation at the leaf
  level. Adding another LLM judge above that is judging-judging-judging.
  Architectural over-engineering.

## Honest curation disclosures

### 8-golden ARA subset trades coverage for cost

The full 20-golden ARA eval would catch more drift but cost ~$5-8/run. The
8-golden subset preserves the four architecturally-meaningful classes
(buyer-fit, override, peer-vendor, hard-disqualifier) at ~60% lower cost.
The 12 dropped goldens (growth-stage marketplace, early-stage SaaS,
enterprise-incumbent classes) are diagnostically less central. If
eval-watch reports a regression on one of the 8, you should still run
ARA's full eval locally as a follow-up.

### Adapter pattern over upstream `--eval-json` PRs

The cleaner architectural move would have been to add a stable
`--eval-json` flag to each sibling's eval entry (the same pattern as the
`--json` flag MPA composition uses). eval-watch consumes JSON,
sibling-side change owns the contract.

The adapter pattern is the pragmatic V1 compromise: no sibling-side PRs
needed (preserves the 3-day budget), eval-watch owns the heterogeneity
in three small adapter files. The trade-off: adapter brittleness if a
sibling's eval output format ever drifts. Mitigation: adapters are small
(~100 lines each); fixing one is a 30-minute task. V1.1 could upgrade
to `--eval-json` if drift becomes a real cost.

### eval-watch's CI itself is not eval'd

There's a meta-question that eval-watch can't answer: how do you know
eval-watch is right? The honest answer is: you don't, not via more
automation. eval-watch's correctness is verified by code review +
end-to-end smoke testing + the fact that the same regression gate
catches synthetic failures. Adding "eval-watch evals" would be
architecturally circular — at some point the trust has to land somewhere
deterministic. eval-watch is that landing point.
