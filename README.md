# eval-watch

> Discipline layer over the [pre-outbound stack](#the-pre-outbound-stack) trilogy. Wraps each sibling's existing eval via subprocess, tracks regression and drift in SQLite, commits a `STATUS.md` report back to the repo on a monthly GitHub Actions cron.

**V1 in development** — full README ships at v1.0 tag. See [CLAUDE.md](CLAUDE.md) for the current spec.

## What it does

On a monthly schedule (or any manual `workflow_dispatch` trigger), eval-watch:

1. Subprocess-invokes [ARA](https://github.com/aehirota/account-research-agent)'s `evals/eval_runner.py` against an 8-golden subset
2. Subprocess-invokes [SM](https://github.com/aehirota/signal-monitor)'s `pytest evals/replay/`
3. Subprocess-invokes [MPA](https://github.com/aehirota/meeting-prep-agent)'s `pytest evals/`
4. Aggregates pass/fail + cost + wall-clock per sibling into SQLite
5. Compares to a baseline run — flags any previously-passing golden that now fails
6. Renders unicode-block histograms of per-dimension scores over the last 6 runs
7. Writes `STATUS.md` to repo root + commits + pushes via the workflow's bot identity

Operational cost: ~$30/year (ARA's eval ~$2-3/run × 12; SM + MPA pytest = $0).

## The pre-outbound stack

| Repo | Answers | Status |
|---|---|---|
| [account-research-agent](https://github.com/aehirota/account-research-agent) | Who fits | v1.1.0 |
| [signal-monitor](https://github.com/aehirota/signal-monitor) | When to act | v1.1.0 |
| [meeting-prep-agent](https://github.com/aehirota/meeting-prep-agent) | What to say | v1.0 |
| **eval-watch** (this repo) | **How do you know your agents are right?** | V1 in development |

Same architectural through-line across all four: code-enforced rules over prompt-asked-nicely rules. eval-watch is the sixth instance of the pattern.

## License

MIT. See [LICENSE](LICENSE).
