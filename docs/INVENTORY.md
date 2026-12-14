# Inventory: what lives where

A survey of the agent environment on 2026-10-31. A thing belongs in the factory when it is the same across repos or
laptops. It stays in a project when it encodes that project's domain or its live infrastructure.

## Moved into the factory (v0.1)

| Thing | Was | Now |
|-------|-----|-----|
| Skill linter | — (new) | `plugins/factory/skillcheck/` + SessionStart hook + `action.yml` |
| Skills review workflow | one-off session in FamilyOffice | `/factory:skills-review` |
| Task system (front matter records, generated tables, CI checks) | FamilyOffice `scripts/tasks.py` | `factory task` + `docs/tasks.md` (F-03); FamilyOffice's `scripts/tasks.py` forwards to it |
| Temporal core (client, data converter, sandbox, activity helpers, run history, signal-with-start, test kit) | FamilyOffice `common/temporal/` | `runtime/factory_runtime/temporal` (F-42 R1, v0.3); FamilyOffice's `common/temporal` binds it to its settings and installs it from the same commit as its action pin |
| YAML process engine (interpreters, step types, templates, schedules, on-demand runs) | FamilyOffice `workflows/interpreters/`, `workflows/schedulers/`, `yaml_utils`, `process_runs` | `runtime/factory_runtime/process` (F-42 R2, v0.4); FamilyOffice declares its four workflow classes and its decision step on it, and keeps its processes, UI vocabulary and decision domain |
| Agent spend and budgets (transcript reader and store, prices, budget meters, costs page) | — (new; the page reads like FamilyOffice's LLM-usage page) | `factory cost` + `sfactory/usage.py`, `cost.py`, `costpage.py`; budgets stop `factory run` and engine team runs (F-33) |
| Merged branches leave no trace (GitHub deletes a PR's branch on merge; this clone prunes and deletes merged branches; `--local` runs silently at session start, the full run after each fleet merge) | — (new; branches piled up after merges) | `factory branches tidy` + `sfactory/branches/` (host-neutral; `[branches]` settings, hosts: GitHub or none) |
| Org model (departments as functions, what each owns, who declares it) | FamilyOffice `org/org_structure.yaml` and agents' `department:` front matter (the model and format; no code moved) | `sfactory/org.py` + `org.toml`, `[org]` config, SKILL.md `metadata: department:` (F-35) |
| Dependency upgrades | by hand, occasionally | `/factory:upgrade` + `factory run/schedule upgrade` (F-01) |
| Session efficiency review | by hand, reading transcripts | `factory efficiency scan / show` + `/factory:efficiency` (F-32) |
| Fleet tower skill + `fleet.py` | `~/.claude/skills/fleet/` (untracked, backup in `~/.claude/backups/`) | `home/skills/fleet/`, symlinked back; Telegram rules split into a reference that loads only when Telegram is on |
| `tower` launcher | `~/.local/bin/tower` (untracked) | `home/bin/tower`, symlinked back |

## Stays where it is

| Thing | Where | Why |
|-------|-------|-----|
| Domain reviewer skills (architecture, DAL, Temporal, LLM, wealth, frontend, Tufte, testing) | FamilyOffice `.claude/skills/` | Until F-30 splits them: the general practice moves here, the domain facts (and `wealth-management` whole) stay |
| Task workflow skills (`/design-task` … `/complete-feature`, `/land`, `/review-code`) | FamilyOffice | Bound to its CI jobs and review gate until F-11 |
| LLM layer, agent jobs, support desk, process engine, notifications | FamilyOffice `common/`, `org/ops/`, `workflows/` | Product code today; each generic core moves to `runtime/` as a module the product keeps running itself ([designs/modules.md](designs/modules.md), D-15), with its task: agent jobs, decisions and support (F-41, F-13, F-24); the process engine has moved (R2) |
| Prod deployer and smoke checks | FamilyOffice `scripts/` | The generic flow becomes the deploy stage (F-19); hosts and secrets stay |
| `.claude/fleet-brief.md` | FamilyOffice main checkout (untracked) | Per-repo technical notes the tower appends to briefs |
| Orca `orca-cli` / `orchestration` skills | `~/.agents/skills/` | Vendor stubs that load guides from the Orca binary; versioned with Orca |
| Anthropic synced skills | `~/.claude/skills/synced/` | Managed by claude.ai sync |
| `~/.claude/settings.json` hooks (Orca hook relay, `notifyutil`) and status line | user settings | Written by Orca and per-machine apps; copying them would fight their installers |
| Auto memory | `~/.claude/projects/*/memory/` | Per project and per user by design |
| Backups, `.env*`, the prod host | FamilyOffice / `~/FamilyOffice-prod` | Live infrastructure, not tooling |

## Next

What to build next, and why: [BACKLOG.md](BACKLOG.md) (direction: [VISION.md](VISION.md)).
