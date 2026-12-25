# Vision: the factory produces the code

**The principal brings ideas. The factory turns them into shipped, reviewed, maintained code.** It does the
breaking down, designing, building, reviewing, landing and upkeep, and asks only where a decision is genuinely theirs.
It works across every repo the principal owns, on any laptop, the same way.

FamilyOffice is the first repo it serves; today the factory's parts there are hand-run skills (`/design-task` →
`/review-design` → `/implement-feature` → `/sync-docs` → `/complete-feature` → `/land`) plus the
tower that watches the agents. The direction is to make that pipeline the factory's own product: generic, driven by
the factory instead of by the principal typing each step, and with its quality checked by machines rather than
remembered.

## The picture

One analogy runs through every doc, the system map and the Desk. The factory is a **construction company**; each
project is a **house** it builds and maintains.

| In the picture | What it is |
|----------------|------------|
| The company | solo: its staff (agents and skills), its way of working, its house stack |
| A house | a project; FamilyOffice is the first |
| The house's rulebook, kept in the house | the project's `.factory.toml` and `.factory/` (processes, gates); changed only by a PR |
| The office | the Solo Desk: see and configure, never the day-to-day work (D-13) |
| The night crew and its notebook | the factory engine and its own Temporal: unattended work that picks up where it left off after a crash |
| A job order | a process: what starts it (an event, a schedule, a click), its steps, where it runs |
| A contractor | an agent session: it proposes (PRs, tasks) and never approves its own work |
| A fresh workshop per job | a worktree per run, so a job sees one project and one branch |
| The company credit card | the spend switch and the budgets |
| The inspector | CI and the gates; floors are inspections no house can waive |
| Appliances the company supplies | runtime modules: the same code installed in every house ([designs/modules.md](designs/modules.md)) |
| Living in the house | the product's production: its containers, its Temporal, its data, its users |
| Blueprints, the house manual, the renovation log, the brochure | every project's architecture map, docs, release notes and (where wanted) marketing materials, kept true by the drafting office (the docs department) and shown on the office's map wall ([designs/docs.md](designs/docs.md)) |

### Two sides: building and living

**The factory supplies; each product runs its own production** (D-15). The factory's side is development: the
engine, the Desk, agent sessions and the tower, on the principal's machine. A product's side is production: its
containers, its own Temporal, its database and the runtime modules it installed. The factory reaches a product only
through its repo (PRs, CI, the product's own deploy), so a product's users never wait on the factory's machine.

A runtime module (the process engine, agent jobs, decisions, support, notifications) is code the product runs
inside its own worker, API and database. It is never a service the factory operates. A module ships as its own
container, still run by the product, only when its design names a reason (section 2 of the modules design).

### Many projects, one machine

| Shared by every project on the machine | Separate per project |
|----------------------------------------|----------------------|
| the office (Desk), the night crew (engine, its Temporal), the credit card (one spend switch, one budget), the tower | the rulebook (`.factory/`), the workshops (worktrees), the merge and deploy gates, the live app |

The machine's limits are factory settings: how many agent runs at once across all projects, and the ports each
worktree's dev environment uses (D-16).

## The principal's experience

1. **An idea, in their words** — in a chat with Claude Code, on Telegram, or on the Desk ("the Costs page should compare
   last month"). Nothing else is required: no task ID, no format.
2. **A plan to approve** — the factory reads the repo, asks the few questions only the principal can answer (scope,
   trade-offs, what "done" looks like) and comes back with a plan: a clickable mockup, the architecture, the main
   considerations and the tasks. Nothing is built before the plan is approved; a comment regenerates it.
3. **The factory runs** — small tasks, each designed, reviewed, built, reviewed again and landed by agents, in
   parallel where the dependency graph allows.
4. **A feature to approve** — the finished feature comes back running on a preview, to click through; the principal
   approves it for production, or comments and it goes back in.
5. **Decisions arrive as decisions** — one inbox, answered from any window (chat, Telegram, the Desk; the first
   answer wins), with only what needs them: a design choice, a
   merge the rules mark ASK, a failed deploy, a question an agent can't answer from the code. Each with options and
   a recommendation. An approval shows what is asked, the main considerations and the data behind them; options only
   where there is a real choice.
6. **Upkeep happens on its own** — dependencies, skills, CI health, docs drift: found, proposed and mostly fixed
   without being asked.

## How work flows

Each stage below is a step in one of the project's processes (F-26): built from blocks (agent, check, command,
human, event), started by an event, a schedule or a click, and run in a developer's session, in the engine or in CI.
Every process that merges or deploys passes the project's two gates. Upkeep teams are processes too (D-10).

| Stage | Who | Output | The principal |
|-------|-----|--------|---------------|
| Intake | intake agent | idea recorded in the repo's task system, verbatim | — |
| Shape | product agent | problem, users and success measure; scope fixed; split into small vertical tasks with dependencies; roadmap kept current | answers questions, approves the split |
| UX design | UX designer | flows, screens and a mockup, reviewed against the repo's design rules | approves screens that change what users see |
| Technical design | architect + domain reviewers (fresh context each) | design per task, reviewed | approves designs above a size threshold |
| Build | implementer | code + tests on a branch, `make ci` green | — |
| Review | code / architect / designer lenses (fresh context) | review.json: findings by severity, held to the bar by the next step | — |
| QA | QA agent | the app run end to end against the acceptance criteria | — |
| Land | lander + tower gate | PR, CI green, merged when the rules say MERGE | OKs only ASK merges |
| Deploy | release agent | staging → health check → production → watch, rolled back on failure | OKs production while the record is short |
| Support | support agent | incidents: runbook first, then a diagnosis, an allowed action or a fix PR | gets only incidents with a diagnosis and a recommendation |
| Upkeep | standing teams (QA, DevOps, upgrades, security, code health, factory improver), each a process with a schedule or event trigger, run by the engine | small PRs through the normal gate, or tasks | sees results, decides on proposals |
| Docs | docs agent, docs check | the change's docs and map views updated in the same PR; release notes for each audience on every release; marketing drafts where the project wants them | approves anything published outside the repo |
| Learn | every stage | a correction becomes a rule (skill line, banned pattern, hook) so it can't recur | — |

## What the factory provides

In the picture above, the company owns the staff, the way of working, the house tech stack and the appliances it
supplies; a house owns its code, its domain knowledge, its rulebook (`.factory.toml`, `.factory/`) and its own
production.

| Layer | What it is | Each product keeps |
|-------|------------|--------------------|
| **Departments** | Product, design, engineering, review, QA, release, support, upkeep: generic agents and skills | Domain reviewers, runbooks, its own words |
| **Processes** | Shaping → design → build → review → land → deploy → operate, the same in every repo | Commands for verify, deploy, rollback |
| **Practice guides** | General rules for data access, workflows, LLM use, frontend, testing, data presentation | Project notes in its CLAUDE.md files (the guides point at them) |
| **House stack** | Temporal for anything that runs in the background, on a schedule, on an event, waits or retries (the factory's own processes included); LiteLLM for every model call; one default for databases and charts | Opt-outs, stated in config |
| **AI access** | One way to reach models: API keys and subscription sessions, model tiers, failover, budgets, cost per run | Its budget and tiers |
| **Shared runtime** | Modules a product installs and runs itself, instead of rebuilding them: process engine, agent jobs, decisions, support desk, notifications. Each is a framework-free core with thin bindings (Temporal, Postgres, FastAPI …) that pass a shared conformance suite ([designs/modules.md](designs/modules.md)) | Its composition root (which modules, which bindings), its processes, actions and data |

## Principles

- **Outcome first, inside second.** The default view is three things: an idea, a plan to approve, a feature to
  approve. Everything inside (departments, flows, runs, steps, logs) can be opened, and nobody has to.
- **Four kinds of step, always visible:** an agent, a script (deterministic and cheap), a person's decision, and a
  step that touches production, which is always marked and never hidden. Scripts check agents' work between steps.

- **Foundation first, no technical debt.** Infrastructure and shared foundations are built before the
  features that stand on them, and built the way they are meant to end up. Nothing is shipped as a stopgap to
  be replaced later; when a task finds its base missing, the base comes first. This holds for the factory and
  for every product it builds.
- **The factory supplies, the product operates.** The factory never runs what a product's users depend on; it
  contributes modules pinned by PR and works through the product's repo (D-15).
- **Cores know no framework.** A module's rules are plain code behind ports; each framework is a thin binding that
  uses all of that framework and passes the port's conformance suite. A new framework is a new binding, never a
  rewrite. No common layer hides a framework from its binding.
- **Ideas in, decisions out.** The principal never has to drive a step. Everything they see is either a result or a
  decision, with options where there is a real choice.
- **Small tasks, each landable alone.** A task that can't ship by itself is split again.
- **Fresh eyes review.** Reviewers never see the author's reasoning, only the diff and the rules.
- **Rules are code.** A practice that matters is enforced (linter, CI check, hook), not remembered. A correction
  from the principal turns into one of those, or into a skill line that points at its owner.
- **Autonomy is earned per capability.** Each stage starts by asking and moves to acting alone once its record is
  good (the merge gate's MERGE/ASK split is the model).
- **One owner per fact.** The factory points at a repo's own rules; it never copies them.
- **Portable.** Same behaviour on any laptop and in CI; repo specifics live in repo config, not in the factory.
- **The factory builds itself.** This repo is managed by the factory exactly like a product: its tasks in the
  factory's task system, its upkeep scheduled, its changes through the same gate, its release only on merge.
- **Red-green safe, plain words** in everything the principal reads.

## Not the goal

- Replacing the principal's judgement on what to build or on trade-offs that are theirs.
- Scale machinery for a team: this is one principal's factory.
