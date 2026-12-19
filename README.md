# software-factory

**Ideas in, shipped code out**: the system that produces slavabro's code — [docs/VISION.md](docs/VISION.md), work in [docs/BACKLOG.md](docs/BACKLOG.md).

The reusable half of how slavabro's agents work: the tools, skills and checks that are the same in every repo and on
every laptop. Each project keeps only what is specific to it (its domain reviewer skills, its task workflow, its
`.skillcheck.toml`).

## What's here

| Path | What | Installed as |
|------|------|--------------|
| `plugins/factory/skillcheck/` | **skillcheck** — lints skills, legacy commands, subagents and CLAUDE.md files: frontmatter and description rules, size and progressive-disclosure budgets, dead paths and links, copies that will drift, repo-specific banned patterns. Python 3.15, no dependencies | `skillcheck` on PATH; GitHub Action (`action.yml`); `pip install` (`pyproject.toml`) |
| `plugins/factory/hooks/` | SessionStart hook — runs skillcheck on the session's repo and `~/.claude/skills`; silent unless there are errors | part of the `factory` plugin |
| `plugins/factory/skills/skills-review/` | `/factory:skills-review` — the judgement half: verify every skill against the code, verdict report, apply approved fixes | part of the `factory` plugin |
| `plugins/factory/sfactory/` + `home/bin/factory` | **factory** CLI — reads a repo's `.factory.toml` ([reference](docs/factory-toml.md)); `factory task …` (the task system: [docs/tasks.md](docs/tasks.md)), `factory spec check` (capability specs proven by tests), `factory upgrade scan`, `factory upgrade deprecations`, `factory run <capability>` (one run now, fresh worktree, any agent CLI), `factory engine …` (the always-on engine: schedules, events, teams; [engine/README.md](engine/README.md)) | `factory` on PATH |
| `plugins/factory/skills/upgrade/` | `/factory:upgrade` — dependency upgrades end to end: release notes, code changes, verify, no deprecations, grouped PRs through the repo's gate | part of the `factory` plugin |
| `home/skills/fleet/` | `/fleet` — Orca control tower: one session watches, relays and lands for every agent | `~/.claude/skills/fleet` |
| `home/bin/tower` | starts the tower session (Sonnet, Telegram channel) | `~/.local/bin/tower` |
| `runtime/` | **factory-runtime** — the shared runtime products install ([runtime/README.md](runtime/README.md)): the Temporal core today (settings, client, data converter, sandbox, activity helpers, run history, test kit); the process engine next. Needs Temporal and Pydantic | `factory-runtime @ https://github.com/slavabro/software-factory/archive/<commit>.tar.gz#subdirectory=runtime` (same commit as the action pin) |
| `docs/INVENTORY.md` | what moved here and what stays per project | — |

Rule catalog with sources: [plugins/factory/skills/skills-review/references/rules.md](plugins/factory/skills/skills-review/references/rules.md).

## Install on a laptop

```sh
gh repo clone slavabro/software-factory ~/Dev/software-factory
~/Dev/software-factory/install.sh [PART …]
```

It symlinks, so `git pull` updates everything; new Claude Code sessions pick it up. Given parts (`factory`,
`<owner>/<repo>:production`, `<owner>/<repo>:dev`), it then sets them up on this machine — tools, checkout, secrets
and services — with `factory machine setup` ([docs/designs/machines.md](docs/designs/machines.md)). Alternative for a machine
without a clone: `claude plugin marketplace add slavabro/software-factory` then
`claude plugin install factory@software-factory` (plugin only — no `/fleet`, no PATH tools).

## Use in a repo

- Local: `skillcheck --strict` from the repo root (a `make skills-check` target is the convention).
- CI, as a PR check (the repo is public, so any repo can use the action):

  ```yaml
  - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
  - uses: slavabro/software-factory@<commit sha>  # pin it; Dependabot (github-actions) bumps it
  ```

- Config: `.skillcheck.toml` at the repo root — `[budgets]`, `[paths] allow/ignore`, `[scan] include` (extra docs such as a testing guide), `[flows] include` (flow files whose steps' `after` checks SC024 looks for in the step's skill; default `plugins/*/sdlc/flows/*.json`), `[[banned]]` patterns with the
  true replacement, `[severity]` overrides, `fail_on`. `skillcheck --rules` lists rule IDs.

## Develop

```sh
python3 -m unittest discover -s tests
PYTHONPATH=plugins/factory python3 -m skillcheck . --strict
claude plugin validate --strict . && claude plugin validate --strict plugins/factory
```
