# Backlog

Direction: [VISION.md](VISION.md). Inventory of what exists and where: [INVENTORY.md](INVENTORY.md).
Until the factory has its own task system (F-03), this file is the record: one row per task, newest decisions in
the Status column. Each task becomes a spec under `docs/tasks/` when work starts.

The factory is the construction company and each project a house it builds (VISION → "The picture"); the system map
draws the same picture ([map/](map/README.md)). Phases run in
order, foundation before what stands on it (CLAUDE.md rule 1: no stopgaps, no technical debt); tasks
inside a phase can run in parallel. "From FamilyOffice" means the working version exists there and moves here as a generic piece, leaving the project-specific part behind.

## Now: milestone M1 — the main workflow end to end, first on FamilyOffice

**The most important task (F-60).** An idea said in any window ends as a change running in FamilyOffice's production.
The principal answers only the 3 to 5 decisions that are theirs, from chat here, Telegram or the Desk. Design:
[designs/end-to-end.md](designs/end-to-end.md). Everything else waits unless it is on this path.

**First, the slice (F-61):** on one project, see every step of the flow in order with its spend, and change one
setting (an agent step's model) through a PR. Design: [designs/flow-slice.md](designs/flow-slice.md).

| Step | What | Tasks | Status |
|------|------|-------|--------|
| 0a | **The slice:** the rulebook's folder cleared; spend per step (tokens, plan vs billed) from the usage store and the run log both executors write; FamilyOffice's flow as its process (with a script and a command around its agents); `factory sdlc plan / set / show --spend / run`, `/factory:run`; the Desk's Flow page with a step's model changed through a PR | F-61 | built (#45, #46; FamilyOffice #171) |
| 0 | Clean base: open PRs landed (done); the run state moves out of `/.factory/` (done, #45); the upgrade team's first run by hand on FamilyOffice (engine → agent → PR) | F-26, F-01 | partial |
| 1 | The engine runs processes: factory step types, long waits that end and resume, built from the runtime's kit | F-26 step 1b, F-51 | not built |
| 2 | The inbox (decisions module in the engine) and the chat window (`factory inbox`, `/factory:inbox`) | F-13, F-43 | not built |
| 3 | FamilyOffice's rulebook: its Feature delivery process from its own skills, its gates | F-26 step 5 | not built |
| 4 | Intake and shaping: idea → questions → split → `task.ready` | F-10 | not built |
| 5 | Events and the gate: GitHub and task reader, PR checks, `factory / gate`, merges by the project's gates | F-26 step 3, F-02 | not built |
| 6 | Release: production checkpoint, FamilyOffice's deploy as `[deploy]`, `release.published`, the "shipped" line | F-19, F-36 | not built |
| 7 | The other windows: Telegram on the inbox, the Desk's Inbox page | F-13 (D-19, D-20) | not built |

## Where each task sits

Each task builds one part of the picture. Status words are the map's: **built**, **partial**, **not built**.

| Part (in the picture) | What it is | Tasks |
|---|---|---|
| The office | the Factory Desk | F-25 (built), F-26 Desk views (not built) |
| The night crew and its notebook | the engine, its Temporal, schedules and events | F-50 (built), F-51 (not built), F-26 step 3 (not built), F-12 (not built) |
| The rulebook | `.factory.toml`, the SDLC catalog, a project's `.factory/` | F-26 step 1 (built), F-34 (built, adoption partial) |
| The client's line | one inbox, three windows: chat here, Telegram, the Desk | F-13 (not built), F-60 (the milestone) |
| Contractors | agents and skills, the departments | F-01 (built), F-11, F-10, F-17, F-18, F-19, F-23, F-24 (not built), F-14 (not built) |
| The inspector | CI, the gates, floors, hooks | F-02, F-15, F-27 CI runner pool (not built), F-26 gates (partial: data built, enforcement not) |
| The credit card | the spend switch, budgets, cost | F-25 spend switch (built), F-31, F-33 costs and budgets (built), F-35 org model (started) |
| Workshops and the machine | worktrees, dev environments, machine limits, laptops | F-20, F-52, F-06 (not built), F-05 (not built) |
| Appliances (runtime modules) | code each product installs and runs | F-42 Temporal core and process engine (built), F-43 module contract (not built), F-41, F-13, F-24 modules (not built) |
| The company itself | the factory as a project, its release, new houses | F-03 (built), F-04, F-21 (not built) |
| The drafting office | every project's map, docs, release notes and marketing | F-07 (partial), F-36, F-37 (not built) |

## Decisions

| ID | Decision | Recommendation |
|----|----------|----------------|
| D-1 | **Portability rule scope.** CLAUDE.md rule 2 (standard library only) — does it cover only the factory's tools and hooks, or also the shared runtime (F-42), which needs Temporal, LiteLLM and Pydantic? | **Decided 2026-11-11, updated 2026-11-13:** the rule covers the tools, skills, hooks and the CI action; `runtime/` and `engine/` are the two folders with their own dependencies (Temporal, LiteLLM, Pydantic), each tested in its own CI job |
| D-2 | **Where the shared runtime lives** — this repo or its own repo | **Decided 2026-11-13** (replaces 2026-11-11's own repo): this repo, in `runtime/`, as the installable package `factory-runtime`; products pin it by the factory's version tag (`git+…/software-factory@vX.Y#subdirectory=runtime`), so tools and runtime always match, and the upgrade capability (F-01) moves the pin |
| D-3 | **Who merges factory PRs** (F-02) | **Decided 2026-11-11:** the tower merges with the same gate; ASK for changes to hooks, guards and the gate itself |
| D-4 | **Release model for the factory** (F-05) | **Decided 2026-11-11:** a separate install copy on each laptop that follows `main` (updates itself about hourly), so a change is live only after it merges |
| D-5 | **Where the factory's engine code lives** (F-50). Its workflows need the Temporal SDK, and D-1 keeps this repo standard-library only | **Decided 2026-11-12:** an `engine/` package in this repo with its own dependencies, built on `runtime/` (F-42); rule 2 keeps covering the tools, skills, hooks and the CI action, which must run on a bare laptop |
| D-6 | **Where the SDLC is designed** (F-26) | **Decided 2026-11-22:** on the Factory Desk: each project's processes built from blocks (agents with their model, checks, commands, human steps, events), their triggers (event, schedule, click) and its gates; where that is stored is D-14 |
| D-7 | **How a human checkpoint stops asking** (F-26) | **Decided 2026-11-22:** a checkpoint set to "until trusted" asks the principal once, after 10 approvals as is in a row, whether to stop asking; only a yes stops it |
| D-8 | **What a miss does** (F-26) | **Decided 2026-11-22:** a change, rejection, revert, rollback or correction at a trusted checkpoint sends it back to asking at once, with the reason under Needs you |
| D-9 | **Specs and acceptance scenarios** (F-26 section 7, F-10, F-18) — adopt living specs (requirements with WHEN/THEN scenarios, ADDED/MODIFIED/REMOVED deltas per task)? | Open. Recommendation: yes, as an OpenSpec-compatible format built into the task system rather than the OpenSpec tool, offered as the capability "Living specs"; decide when F-10 and F-18 are designed |
| D-10 | **Standing teams become processes** (F-26, F-23) | **Decided 2026-11-22** (the principal: "add schedule or on trigger processes/workflows"): a team is a process with a schedule or event trigger, designed on the Desk; `[teams.*]` and `[upgrade] schedule` leave `.factory.toml` |
| D-11 | **Floors** — may the Desk remove the factory's always-ask gates (PRs changing `.factory.toml`, `.factory/` or CI, or the repo's ask paths; D-3's hooks, guards and gate; a first production deploy)? | **Decided 2026-11-24:** no; floors are factory data (`[[floors]]` in the SDLC catalog), changed only by PR to the factory, and a project's gates can't name or change them |
| D-12 | **New agents from the Desk** — may the principal write a new reusable agent (a skill) on the Desk? | **Decided 2026-11-24:** no; on the Desk any agent step gets its own instructions, model, tools and autonomy; a new reusable agent is a skill landed by PR with its trigger evals (F-14), then a block file makes it appear in the Library |
| D-13 | **What the Desk is for** (F-25, F-26) | **Decided 2026-11-24** (the principal: "it should not be the day to day running of the dev"): the Desk shows the factory's capabilities and health and configures each registered project's SDLC; tasks in flight, PRs waiting and agents' questions are handled in each developer's own tool (Claude Code, Cursor, Orca) and never shown on the Desk |
| D-14 | **Where each project's processes and gates are stored** (F-26) | **Decided 2026-11-24** (the principal: "make all of this generic and configurable"): in the repo, in the folder `[sdlc] dir` names (default `.factory/`): `processes/<id>.json`, `gates.json`, `blocks/<id>.toml`; read from the default branch and written by the Desk's publish, a PR it merges once the checks pass. Every vocabulary is data in the factory's SDLC catalog |
| D-15 | **Who runs a product's production** — may the factory run shared services (support desk, notifications, decisions) that products call? | **Decided 2026-11-29** (the principal took the recommendation): no. The factory supplies, each product runs its own production. Runtime modules run inside the product's worker, API and database, as a library by default; a module ships as its own container, still run by the product, only when its design names a reason (separate scaling, another runtime, heavy dependencies, isolation). The only run-time link between products is a typed call between their Temporals (Nexus), when a design names the need. Design: [designs/modules.md](designs/modules.md) |
| D-16 | **Many projects on one machine** | **Decided 2026-11-29:** one engine, one Desk, one spend switch and budget, one tower per machine; each project keeps its own rulebook (`.factory/`), worktrees, gates and production. The machine's limits are factory settings: agent runs at once across all projects, and each worktree's dev ports (F-52) |
| D-17 | **How runtime modules are built** — for Temporal and any framework that comes later | **Decided 2026-11-29** (the principal: "for any framework like Temporal, and others to come"): a module is a framework-free core behind ports, with one thin binding per framework that uses all of it (no common layer hiding a framework), passes the port's conformance suite and ships through the framework's own extension point (a Temporal plugin, a router, migrations); each product composes its modules in one composition root; modules talk only through named events; a second binding is written only when a second framework is chosen. Design: [designs/modules.md](designs/modules.md) |
| D-18 | **Docs for every project** — should every maintained project, the factory included, keep an architecture map, docs, release notes and (where wanted) marketing materials, kept true by a generic factory process? | **Decided 2026-11-29** (the principal: "every project i have including the factory … would have such maintained architecture map as part of its documentation and docs updates and release notes and where needed marketing materials"): yes. Each project keeps the content in its own repo (`docs/map/`, its docs, `CHANGELOG.md`, `docs/marketing/`); the factory supplies the map format, viewer and check, the docs blocks and templates, and the Desk's Maps page; anything published outside the repo always asks. Design: [designs/docs.md](designs/docs.md) |
| D-19 | **May the Desk carry an Inbox?** D-13 keeps day-to-day work off the Desk; M1 asks to operate from a UI too (the principal: "operate both in the UI and via a chat here or one of the channels") | Open. Recommendation: yes, narrowly: one Inbox page (ideas in, decisions out, each idea's progress); task boards, code review and agent terminals stay in GitHub, the editor and Orca; D-13 otherwise unchanged ([designs/end-to-end.md](designs/end-to-end.md)) |
| D-20 | **Who owns the Telegram bot** — the tower session today, so answers arrive only while it runs | Open. Recommendation: the engine owns it (always on, long polling, no inbound connection) and answers inbox items from their numbered options; free text and "do X" go to a Claude session (the tower), which reads the same inbox |
| D-21 | **Merge vs release on FamilyOffice** — its deployer ships every merge to main within 5 minutes, so a production checkpoint after the merge can't stop anything | Open. Recommendation: the Release process owns the release: the deployer ships a release tag cut after the production yes, not main's head; a FamilyOffice PR inside F-19 |

## Phase 0 — the factory runs on itself

| ID | Task | Why | Status |
|----|------|-----|--------|
| F-60 | **The main workflow end to end, first on FamilyOffice (milestone M1)** — see "Now" above and [designs/end-to-end.md](designs/end-to-end.md): one inbox (the decisions module in the engine) with three windows (chat here, Telegram, the Desk), first answer wins; idea → shaped tasks → design → build → PR → gate → release to production → "shipped", the principal answering 3 to 5 decisions and typing no terminal command | The factory delivers what the vision promises, once, for real; every later task makes this faster or wider | not built: the top priority |
| F-61 | **The first slice: see a project's flow and its spend per step, change one setting** — the Desk's Flow page (Projects → project → process: steps in order as cards, each with its settings, their sources and its spend) and `factory sdlc show --spend`; spend joined from the one usage store, by recorded run first and by stage (process skills now set it) otherwise, with "outside any step" kept; a `runs` table in that store that the session runner writes now and the engine later; FamilyOffice's existing pipeline written as its Feature delivery process; `factory sdlc plan / record / set`; `/factory:run` in its first form; the model of a step with its own context changed on the Desk and published as a PR through the one writer. Design: [designs/flow-slice.md](designs/flow-slice.md) | The principal sees how a project is built, step by step, what each step costs, and can tune it; the base every later stage, artifact and setting plugs into | **built** (#45, #46): the Flow page and `factory sdlc show --spend`; the run log (`runs.db`); `before`/`after` actions (a command or a repo script) around any agent step; `/factory:run`; FamilyOffice's Feature delivery process (FamilyOffice #171). Proven end to end with real sessions: a model changed by PR, merged, and the next run's subagent on it. Then: `factory sdlc init` and the Desk's **Add a flow…** (a flow from a repo's own skills, previewed, opened as a PR); the Flow page redesigned to the data-presentation rules (the finding first, headline numbers, the flow as a rail, one table of steps with cost share, phone layout). Next: artifacts per stage |
| F-62 | **A product's CI checks its SDLC, and a settings-only change lands light** — the factory's action runs `factory sdlc check` on every PR that touches the SDLC folder (a product gets it by moving its factory pin past F-61); `factory sdlc diff BASE HEAD` says whether a change is settings-only (models, asks, retries) or touches what runs (`run`, `script`, `args`, `run_from`, `before`/`after`, a block's commands); a product's gate takes the verdict, so a Desk model change needs only the SDLC check, while a change to what runs is code with its full review. Found by FamilyOffice's review gate on FamilyOffice #172: treating the whole folder as docs would let a broken flow or a new command merge unchecked. Until then a Desk change in FamilyOffice is a code PR (CI OK and a review block) | A setting changed on the Desk lands without ceremony, and nothing that runs ever lands unreviewed | not built |
| F-01 | **Upgrade capability** (dependency scout) — see spec below | Upgrades, security fixes and new capabilities are found by reading release notes, not by luck | built: `factory upgrade …`, `/factory:upgrade`, `factory run`; runs on the engine as the team `upgrade` (F-50). No scheduled run yet: the team waits for its first run by hand and the spend switch is off. Next: one run by hand on FamilyOffice, then its schedule |
| F-02 | **Factory PR ownership** — who reviews and merges factory PRs and whether Dependabot can bump the private action pin in consumer repos | Factory changes need the same landing discipline as product code | decided (D-3) — to build; the gate must read the repo's "CI passed" check name from `.factory.toml` (today it waits for FamilyOffice's `CI OK`, so factory PRs stay WAIT) |
| F-03 | **Task system as a factory product** — package FamilyOffice's `scripts/tasks.py` (front matter as the record, generated tables, IDs unique across worktrees, CI checks) for any repo | Every stage of the pipeline reads and writes tasks | built: `factory task` ([tasks.md](tasks.md)); FamilyOffice runs on it; this backlog moves onto it with F-04 |
| F-04 | **Dogfood** — this repo gets its own `.factory.toml`, its processes (Feature delivery, PR checks, Release, Upgrade, Skills review; [designs/sdlc.md](designs/sdlc.md) section 6), its tasks in F-03's system, and every change through the gate the factory gives products | The factory is held to its own standard; what hurts here gets fixed for every product | not built (F-26 step 6) |
| F-05 | **Release channel** — the laptop runs an install copy that follows `main` (`factory self-update`); development happens in a separate clone and worktrees | Today `install.sh` links the working checkout, so unmerged edits are live in every session | decided (D-4) — to build |
| F-06 | **Several laptops** — `factory doctor` checks a laptop's install, tools and logins; the home for schedules and unattended runs is one setting (`~/.config/software-factory`, default: the laptop where they are installed today), so two laptops never run the same job and moving to another laptop or a server is a config change; the tower on each laptop sees that laptop's agents | Same factory everywhere, no double runs | not built |
| F-07 | **Architecture map for every project** — a project's map is data in its own repo (`docs/map/`: views, boxes, arrows, briefings, a glossary with analogies; the same six lenses; status as word and shape); one generic viewer in the factory, built from today's map; `factory map check\|build\|open` (standard library; the check in CI through the action: every view, link, concept and cited proof resolves, text fits); the Desk's Maps page shows every registered project's map and an "All projects" view composed from them; software-factory's and FamilyOffice's maps move into their repos. Design: [designs/docs.md](designs/docs.md) (D-18) | Every project's architecture can be seen and followed in the picture's words, and the picture can't drift from the code | partial: the map is published (link in [map/](map/README.md)); the generic viewer, the check and the per-repo maps are next |

## Phase 1 — foundation

The base everything later stands on, built the way it is meant to end up. Design and build order:
[designs/foundation.md](designs/foundation.md).

| ID | Task | Why |
|----|------|-----|
| F-40 | **House stack** — the factory's defaults, written once: the default binding for each runtime port (D-17): Temporal for anything that runs in the background, waits for a person or retries; Postgres for storage; FastAPI for APIs; AI work through F-41 (LiteLLM underneath); one default chart library; opt-outs stated in `.factory.toml`; the new-repo template (F-21) starts from it | Agents get good at one stack; reviewers and the runtime work everywhere |
| F-42 | **Shared runtime package** (`runtime/` in this repo, D-2; products move to new versions through F-01's upgrade PRs) — the modules a product installs and runs itself (D-15): the process engine, agent jobs, decisions, support, notifications (Telegram and others), triggers; each built to the module contract (D-17, F-43); FamilyOffice becomes its first consumer (depends on F-40; the Temporal core and process engine come first, extracted from FamilyOffice `common/temporal/` and `workflows/`). **R1 done (v0.3):** `runtime/factory_runtime/temporal` (settings, client, converter, sandbox, activity helpers, run history, signal-with-start) and `factory_runtime.testing`; FamilyOffice runs on it in production. Products pin it at the same commit as the action (`archive/<sha>.tar.gz#subdirectory=runtime`, a test keeps the two equal; the repo is public, so no token). F-50 engine built. **R2 done (v0.4):** `factory_runtime.process` (the YAML process engine moved as is: step types plug in, run loops, schedules, on-demand runs; [designs/process-engine.md](designs/process-engine.md)); FamilyOffice runs on it in production since 2026-11-13, proven by golden runs of every step type and a replay of all its production histories (identical to the baseline, open runs included). v0.5: the golden harness is one copy, `factory_runtime.testing.golden`, which FamilyOffice binds to. v0.6: safe deploys step 1 ([designs/safe-deploys.md](designs/safe-deploys.md)): `WorkerDefinition`, the replay check and the patch report; v0.7: their review fixes (local activities, reset runs, the patch report as the gate for value-only patches, worker/check parity). v0.8: the engine's pinned quirks fixed in greenfield mode (process files validated when they load and when a run starts, placeholders inside text, `condition:` in every interpreter, clear run failures, `current_step`, `options:` for `kwargs:`, Hybrid and `signal_name` removed). Next: FamilyOffice's worker and deployer on them (step 2); then the process engine in the module shape (F-43) | Build each block once; every product gets the fixes |
| F-41 | **AI access, built the FamilyOffice way** — the agent-jobs module and the AI port's bindings (D-17, F-43): every piece of AI work is a typed job that runs on the backend config names: `worker` (the principal's own agent session — Claude Code or Codex on their subscription — claims the job and submits the answer), `api` (LiteLLM, pay per call, model tiers with failover, prompt caching) or `off`. Default "subscription first, then pay per call": a job no session answers in time, or one routed while a plan usage window is near its limit, follows its fallback. Budgets and an on/off switch for unattended spending, cost per product and job, every answer checked against the job's output model so behaviour holds on any backend. The principal's session can also be the operator, through the product's CLI. Switching is configuration, never code (from FamilyOffice `common/llm/`, `common/agent_jobs/`, `docs/architecture/agent-operated-office.md`). Every job's instruction ends with the principal's standing context: the agent-job side only appends the block a product registers (FamilyOffice 1.100b: its standing preferences and kept refusals) | No product rebuilds model access; one place for keys, limits and cost; the subscription does the work first |
| F-43 | **The module contract in code** — the shape every runtime module follows ([designs/modules.md](designs/modules.md), D-17): the layout (core, ports, events, bindings, testing), the port Protocols, the test kit's fakes and conformance base, a CI check that a core imports no framework and no module imports another; then the process engine split into its core and Temporal binding with the golden runs unchanged and FamilyOffice moved to the new imports in the same change; every later module (F-41, F-13, F-24) is built on it (depends on F-42 R2). **Not built** | Every module and every framework follows one pattern; a new framework is a new binding, never a rewrite |
| F-50 | **Factory engine on Temporal** — the factory's own Temporal (server, Postgres, UI in a Docker project; a host worker), separate from every product's. Each standing team runs as a workflow per (repo, team) (since D-10 a team is a process, run on the process engine with factory step types: F-26), woken by Temporal Schedules and by events, one run at a time, alive only while it has work; agent sessions are supervised, heartbeating activities; decisions end the run and come back as a wake; new code deploys with Worker Versioning (Pinned). The upgrade run (F-01) moves onto it from launchd. Design: [designs/engine.md](designs/engine.md) (depends on F-40, F-42). **Built:** `engine/` (team workflows, activities, schedules in the machine's time zone, versioned worker, CLI), `factory engine install / upgrade / status / run-now`; the upgrade run is its team `upgrade` and `factory schedule` (launchd) is gone | The base every standing team, the pipeline and the orchestrator run on, built once and right |
| F-51 | **Engine gaps found by the system map** — (1) three failed runs in a row pause a team but don't tell the tower, which [designs/engine.md](designs/engine.md) requires; (2) a drained build stays loaded until the next `factory engine upgrade`: retire it once its last pinned run closes; (3) the engine adopts the runtime's worker definition and replay check, so it is built from the same kit as a product (designs/modules.md section 8). **Not built** | The night crew reports when it stops, and carries no dead weight |

## Phase 2 — move what is already generic

| ID | Task | Why |
|----|------|-----|
| F-11 | **Engineering pipeline** — FamilyOffice's `/design-task` → `/review-design` → `/compact-design` → `/implement-feature` → `/sync-docs` → `/complete-feature` → `/land`, plus `/review-code`, `/bug-report`, `/debug-fix`, `/challenge`, `git-workflow`; project specifics (test tiers, gate rules, domain reviewers) move into `.factory.toml`; the skills carry F-34's capability-spec steps (FamilyOffice 2.50 adds them first) | Reuse in every repo; one place to improve |
| F-34 | **Capability specs** — one living file per capability (`specs/<capability>.md`): each requirement is one SHALL sentence in the principal's words plus the tests that prove it; a design names the requirements it ADDs, MODIFIEs or REMOVEs and the implementing PR edits the spec in place (no delta files, no archive merge); `factory spec check` fails CI on a cited test that no longer exists. Borrowed from OpenSpec without its delta merge — see [F-34 spec](#f-34-spec--capability-specs). **Status:** the check is built (`factory spec check`, `[specs]` in [factory-toml.md](factory-toml.md#capability-specs-specs)); to do, filed in FamilyOffice: 2.49 adopts the check (seed specs, `make ci`), 2.50 puts the pipeline pieces into its skills, which F-11 then moves | An agent or the principal reads what the product promises today in one short file instead of digging through finished designs; concurrent changes conflict in git instead of one being lost |
| F-30 | **Practice guides** — split each FamilyOffice reviewer into a generic factory skill and the project's notes: data access (schema, migrations, sessions, idempotent writes), Temporal workflows, LLM integration, frontend, testing patterns, data presentation (Tufte) **Data presentation done:** `/factory:data-presentation` (Tufte, red-green safe, numbers at decision precision, usability at desk and phone width), the generic part of FamilyOffice's `tufte-data-presentation`; the Desk follows it | Good practice is the same in every product; only the domain facts differ |
| F-31 | **Model and cost policy** — model per stage in the project's SDLC policy (F-26) (Opus for shaping and design, Sonnet for building and review, Haiku for triage and log reading); tokens and cost logged for every run and stage; a weekly cost report, including what each skill costs every session (absorbs the old F-22) | Choose models by evidence; keep spend visible |
| F-32 | **Efficiency scout** — finds wasted tokens and repeated work in the sessions the principal types (every repo and worktree), the factory's own runs and a product's runtime model calls (a `[efficiency] runtime_usage` command the product provides), prices each pattern, and turns it into a fix filed as a task or a factory PR; the measuring half of the factory improver (F-23), feeding the learning loop (F-16). Spec: [tasks/F-32-efficiency-scout.md](tasks/F-32-efficiency-scout.md). **v0.1 built:** `factory efficiency scan / show`, `/factory:efficiency`, `factory run efficiency`, the engine team `efficiency` (opt-in); every finding carries project and department, grouped by department in the digest; runtime schema v2 (department, process); totals match F-33's reader. Next: FamilyOffice emits runtime usage; take records, prices and department declarations from F-33 when #26 lands | Spend falls where it is wasted, found by machines rather than by reading transcripts |
| F-33 | **Costs page and budgets** (on F-31's `usage.py`, attributed by F-35's org) — `factory cost`: agent spend from every Claude Code transcript on the machine by department (a function: Chief of Staff, Product, Design, Engineering, Quality, Release, Upkeep, Direct) × project (a repo), by agent, process, task, session and model, priced per model at API list rates; the store is SQLite with raw signals per turn, so a changed org re-buckets history; `[[budgets]]` in a product's spending-rule vocabulary (`daily_spend_usd`, `monthly_spend_usd`, `monthly_call_count`, tokens, `run_spend_usd`), hard by default on project, factory-run and runtime spend, alert only on departments; a static page built like a product's own LLM-usage page with the department × project grid, cost per landed task by department and a Run section for the product's runtime spend; a hard budget over its limit stops `factory run` and engine team runs, a per-run cap stops a running `factory run`; a SessionStart line only at danger or over. Spec: [tasks/F-33-costs-budgets.md](tasks/F-33-costs-budgets.md). **v0.2 built** (PR open) | Spend is visible, attributed to who did the work, and capped the same way everywhere |
| F-35 | **A shared org model for the factory** — departments as functions (Chief of Staff, Product, Design, Engineering, Quality, Release, Upkeep, Direct) with a project as the second dimension, in the shape of a product's org registry (id, name, description, reports_to, and the skills, subagent types and capabilities each owns); the factory's skills and agents declare their department (SKILL.md `metadata: department:`), a repo maps only its own skill names, the user file owns the org. **Started with F-33:** `sfactory/org.py` + `org.toml`, `[org]` config, stage tracking for cost attribution, `factory cost org`. Next: every factory skill and agent declares its department and skillcheck checks it names one that exists; the standing teams (F-23), the orchestrator (F-12) and the decision queue (F-13) read departments from it; the product's runtime usage carries its own departments in the same record format | One answer to "who does this work", the same in the cost report, the pipeline and the decision queue |
| F-27 | **CI as a factory capability** — the self-hosted runner pool, the hosted/self-hosted/auto switch and the tier definitions, generic and configured from `.factory.toml` `[ci]` (host sizing in `engine.toml`); the pool manager runs on the engine (Temporal). Design: [designs/ci.md](designs/ci.md) (from FamilyOffice: `scripts/ci_runner.py`, `infra/ci-runner/`, `runner.yml`) | CI that keeps running when hosted minutes run out, set up once for every product; shares `[deploy]` (F-19) |

## Phase 3 — the departments

| ID | Task | Why |
|----|------|-----|
| F-10 | **Product** — idea in plain words → recorded verbatim → shaping questions → problem, users, success measure → small vertical tasks with dependencies; keeps the repo's roadmap current (generalises `/roadmap-add`) | The principal's only required input becomes the idea |
| F-17 | **UX design** — flows, screens and a mockup per user-facing task, reviewed against the repo's design rules and the data-presentation guide | Products get designed, not only engineered |
| F-18 | **QA** — runs the app (the `run` pattern) and checks each acceptance criterion end to end before landing | Tests prove code; QA proves the feature |
| F-19 | **Release and deploy** — the Release process (F-26's template) calls the repo's `[deploy]` commands in `.factory.toml` (environments, deploy, health, rollback); the product's own deployer does the deploy, on its own machine (D-15); staging → health → production → watch → roll back; production stays ASK until the record is good (from FamilyOffice: `deployer.py`, `smoke_prod.sh`) | One way to ship every product |
| F-24 | **Support** — two parts on the two sides (D-15): the **support module** a product installs and runs in its own production (conversations, tickets, the support agent's jobs, built to the module contract, F-43, from FamilyOffice's support desk), and the factory's **Incident process** on the development side (`deploy.failed`, `incident.opened`; F-26's template). Together: incident log, a support agent that investigates with read-only tools, actions only from an allowlist, fix PRs through the normal gate, escalation only with a diagnosis and a recommendation; the product keeps its runbooks and allowed actions (from FamilyOffice task 0.38) | Every live product gets watched and mended the same way |
| F-23 | **Standing teams** — system-wide improvers that are not tied to a feature, each a process (D-10) whose agent step runs its skill, run by the engine (F-50) and started by a schedule or an event: **QA** (untested code, flaky or slow tests, bugs fixed without a test), **DevOps** (slow or flaky CI, deploy health, images, CI minutes), **upgrades** (F-01), **security** (secrets, permissions, vulnerable packages), **code health** (dead code, duplication, oversized files, docs drift), **factory improver** (where agents fail or get corrected, what costs the most tokens; feeds F-16). Each picks the top few items per run, keeps a notebook of what it tried and what was rejected, stays inside its budget and the plan limits (F-41), and outputs small PRs through the normal gate or tasks (depends on F-50, F-02) | Quality improves all the time, not only when a feature touches the code |
| F-25 | **Factory Desk** — one page on the home machine to see and manage the factory: engine health, the spend switch, what needs the principal, projects, teams (pause, resume, run now), recent runs, deploys; part of the engine, every action through the CLI's own code. Design: [designs/desk.md](designs/desk.md) (depends on F-50). **Step 0 built (foundations):** `engine/ops.py` (snapshot and every action; the CLI is on it, plus `factory engine spend on\|off` and `repo add\|remove`), one engine.toml writer (atomic, locked; key `desk_port`), `state/actions.jsonl`, `COMMIT` and `source` per deploy, the deploy lock, `sfactory/status.py` (words, shapes, stylesheet; F-33's page to adopt it). **Step 1 built (read-only views):** `engine/desk/` (`python -m engine.desk`: overview with engine health, spend switch and Needs you; projects with factory pin, CI and factory PRs from `gh`, cached and never failing a page; team pages; runs with who woke them; engine with builds, workers and the source checkout), every request behind the Host check and the token cookie (`factory engine desk [--open]` gives the sign-in link; `status` says whether the desk is up, never the token), CSP, logs and notebooks by ID only. **Step 2 built (actions):** HTML forms, POST then redirect, through `ops` with who = desk: the spend switch, pause / resume with a note, run now, add / remove a repo, deploy (the source checkout's `factory engine upgrade`, detached, its log in `state/deploys/` shown by ID); spend on, run now, remove and deploy confirm on a server-rendered page; every POST needs the exact Origin and a form token; the result is read back from the engine; refusals are a page with the reason. Reconcile leaves an unchanged schedule alone (a digest in its action memo). **Step 3 built (service):** `com.software-factory.engine.desk` (launchd / systemd user unit, the worker's PATH, restarted on a crash, log in the state dir) on the current build; `install` and `upgrade` restart it onto the new build before retiring any, `start` and `stop` include it, the worker loops never take it for a build; the upgrade it starts outlives its restart. All four steps built | Manage the factory without a terminal; see at a glance what it did and what needs you |
| F-26 | **SDLC command center** — on the Desk the principal builds each project's processes from five kinds of block (agent, check, command, human, event), each with a card; processes start on an event, a schedule or a click and start each other through events; merge and production-deploy gates every process passes, with trust and locked floors; runs in a developer's session, the engine or CI; draft, preview, publish by PR to `.factory/`; views: Projects, Designer, Library, Triggers; day-to-day work stays in developers' tools; software-factory configured the same way (F-04). Design: [designs/sdlc.md](designs/sdlc.md) (D-6 to D-14; depends on F-25, F-42 R2, F-50; F-12 runs feature delivery in the engine) **Step 1 built (foundations, standard library):** the SDLC catalog (`plugins/factory/sdlc/catalog.toml`: models, autonomy ladder, ask modes, executors, outputs, tools, resources, events, default gates, floors), factory block files with cards and templates (Upgrade, Skills review, PR checks), the process and gates formats, `[sdlc]` in `.factory.toml`, `sfactory/sdlc.py` (loader, validator, resolution with sources, event-loop warnings, the one process writer) and `factory sdlc check|blocks|block|show|templates|new`; reference [factory-sdlc.md](factory-sdlc.md). Next: the factory step types on the engine. **Blocks step 2:** the runner git-excludes `/.factory/` in every worktree (its run report and agent lock live there), the same folder `[sdlc] dir` defaults to, so a process written in a run is invisible to git; the run state moves to a folder of its own | The principal designs how every project is built from parts they can see, and every tool and agent follows it |

## Phase 4 — the factory runs the work

| ID | Task | Why |
|----|------|-----|
| F-12 | **Orchestrator** — on the engine (F-50), next to the standing teams: runs a shaped task graph through each task's Feature delivery process (F-26), each stage a process step, agents in worktrees (Orca), parallel where dependencies allow and within the machine's limits (F-52), surviving restarts; a run that reaches a human step saves its place and ends, and the answer continues it | Removes the principal from step-driving |
| F-13 | **Decision queue (the inbox)** — one list of what needs the principal, with options and a recommendation, answered from any window (chat here through `factory inbox` and `/factory:inbox`, Telegram, the Desk's Inbox, D-19, D-20), the first answer winning; ideas recorded and each idea's progress shown there too (M1, [designs/end-to-end.md](designs/end-to-end.md)); the orchestrator's pause point (extends the tower's needs-you queue). Built as the decisions module (F-43): a product installs it for its own users' decisions, and the engine installs the same module for the principal's. Declined stays declined, from FamilyOffice 1.100a: a reject can keep a refusal on the decision (exact, or anything on the same target); every later matching proposal is withheld before it reaches the principal, and "Allow again" lifts it. The matcher and the withhold check are domain-free and move with the decisions | Decisions out, nothing else |
| F-36 | **Docs department** — the drafting office every project gets (D-18): SDLC blocks `docs-sync` (after Build, the change's docs and map views updated in the same PR; generalises FamilyOffice's `/sync-docs`), `docs-check` (in PR checks), `docs-drift` (weekly PRs or tasks for drift) and `release-notes` (on `release.published`: a `CHANGELOG.md` entry and the GitHub release for developers, "What's new" for users, only promised behaviour, from merged PRs, task records and spec changes); `[docs]` in `.factory.toml`; software-factory's notes batched weekly (D-4). Design: [designs/docs.md](designs/docs.md) (depends on F-07, F-26 step types, F-19 for `release.published`, F-34) | Docs, maps and release notes stay true without anyone remembering to update them |
| F-37 | **Marketing materials** — opt-in per project (`[docs] marketing`): on a release with a user-visible change, the `marketing` block drafts an announcement, landing copy, screenshots from a real run of the app (F-18's run pattern) and map excerpts into `docs/marketing/`; every claim checked against the capability specs; a new floor: anything leaving the repo for an outside audience always asks. Design: [designs/docs.md](designs/docs.md) (depends on F-36) | A product that ships can say so, accurately, without a separate effort |
| F-16 | **Learning loop** — when the principal corrects an agent, propose the rule that would have prevented it (banned pattern, skill line, hook) as a PR | Mistakes happen once |

## Alongside any phase

| ID | Task | Why |
|----|------|-----|
| F-14 | **Skill trigger evals** — `claude plugin eval` cases for every factory and repo skill: fires when it should, stays quiet otherwise | Skills are the factory's machinery; test them like code |
| F-15 | **Hook pack** — PreToolUse guards that block instead of advise: push to `main`, raw `pytest` where a tier script exists, `git stash` in shared worktrees, edits to generated tables | Rules are code |
| F-20 | **Worktree bootstrap** — one command for venv / node_modules links and `.env` from the example | Every new agent pays this today |
| F-52 | **Many projects, one machine** (D-16) — a machine-wide limit on agent runs at once across all projects (the engine waits, never fails, when it is reached); each worktree's dev environment gets its own ports from a range in the factory's settings; the Desk shows the machine's load next to each project | Several projects develop side by side without fighting over the machine |
| F-21 | **New project** — `factory new <name>` creates the repo from the template: CLAUDE.md skeleton, VISION/ROADMAP, `.factory.toml`, `.skillcheck.toml`, `docs/tasks/`, `make ci`, CI and Skills workflows, the house stack (Temporal, LiteLLM, AI access) as opt-in pieces; registers the project with the factory so schedules and the tower know it | A new repo starts inside the factory on day one |

---

## F-01 spec — Upgrade capability (dependency scout)

**Goal.** On a schedule, for each repo the factory serves: find every dependency that can move forward, read what
changed between our version and the latest, and turn it into work — safe upgrades as PRs, risky ones as tasks,
new capabilities as ideas — so the principal only sees results and decisions.

**What it covers** (each repo declares its manifests in repo config; FamilyOffice today):
- Python: `requirements.txt` (pinned `==`), `pyproject.toml`
- Frontend: `frontend/dashboard/package.json` + lockfile
- Containers: image tags in `infra/docker-compose*.yml` (Postgres, Temporal server / admin-tools / UI) and Dockerfiles
- GitHub Actions: already bumped by Dependabot — the scout only reads their release notes for opportunities
- Tooling pins: ruff, ast-grep (Makefile / CI), Node and Python versions, the software-factory pin itself

**How a run works.**
1. **Inventory** current versions from the manifests; latest versions from the registries (PyPI JSON API, `npm view`,
   Docker Hub / GHCR tags, GitHub releases). No credentials beyond read access.
2. **Read the notes** for every version between ours and the latest: GitHub releases, CHANGELOG files, PyPI/npm
   project pages. Summarise per package: security fixes (with advisory IDs), breaking changes, deprecations, new
   features, performance.
3. **Map to the code.** Grep the repo for the APIs each breaking change or deprecation touches; read the repo's
   VISION/ROADMAP/BACKLOG to spot new features that serve something planned or replace code we wrote ourselves.
4. **Classify each package:**
   - *safe* — patch/minor, no breaking change touching our usage → grouped upgrade PR, tests at the right tiers
   - *risky* — breaking change in code we use, major version, data/infra component (Postgres, Temporal) → a task in
     the repo's task system with the migration notes, never an auto PR
   - *opportunity* — a new capability worth using → an idea in the repo's inbox, with the release-note link and the
     place in our code it would change
   - *security* — any of the above with an advisory → top of the report and the principal's queue, whatever its size
5. **Report** one short digest (what moved, what was proposed, what needs a decision) to the decision queue; full
   detail in the PR/task bodies. Red-green safe, plain words.

**Rules.**
- Never merges; upgrade PRs land through the repo's normal gate (`make ci`, review gate, CI, tower).
- Respects repo policy: FamilyOffice upgrades Python/npm deps deliberately, so every upgrade is a reviewed PR,
  never a silent bump. Data components (Postgres, Temporal) are always *risky*.
- One upgrade PR per risk group per run, not one per package; skips packages with an open PR or task already.
- Read-only on registries and release notes; no tokens or private data leave the machine.

**Decided (2026-10-31, by the principal).**
1. **Generic**: a factory capability for every repo that has a `.factory.toml`, with generic skills — nothing
   repo-specific in the factory ([factory-toml.md](factory-toml.md)).
2. **Upgrades from day one** and runs the whole flow: notes → code changes → verify → no deprecations → land.
3. **Proves the code still works**: the repo's `[verify]` gate, plus `[upgrade] deprecation_check` piped through
   `factory upgrade deprecations` until no warning comes from our code.
4. **Configurable schedule** (`[upgrade] schedule`, cron); runs on the factory engine as the team `upgrade` (F-50,
   since 2026-11-13; it ran from launchd before), and moves to another machine or runner by changing config, not
   code (`[agent] command`).

**Done when:** a run on FamilyOffice produces a digest, at least one grouped upgrade PR that passes CI, tasks for the
risky items and inbox ideas for the opportunities — with every claim linked to a release note.

## F-34 spec — Capability specs

**Goal.** Every product the factory makes has one current answer to "what does this capability promise today",
short enough to read on demand, which cannot drift from the code without a check failing. Research and the full
comparison (OpenSpec, Spec Kit, Kiro, ADRs, BDD): FamilyOffice `docs/research/openspec-comparison.md`.

**Why not OpenSpec as-is.** Its change half (proposal, design, tasks, review, archive) is what the engineering
pipeline (F-11) and the task system (F-03) already do, more thoroughly. Its living specs are kept true by delta files
that `openspec archive` copies in, matched by requirement name with no base version. Two open changes to one
requirement can then silently lose an edit ([#1387](https://github.com/Fission-AI/OpenSpec/issues/1387)), and the
maintainers are asking whether archive should merge at all
([#2033](https://github.com/Fission-AI/OpenSpec/issues/2033)). `openspec validate` checks format only, never
whether code still behaves as written ([#880](https://github.com/Fission-AI/OpenSpec/issues/880)).

**The format** (`specs/` at the repo root; the folder is a `[specs]` setting in `.factory.toml`):
- One file per capability, named by function; front matter `capability:` (equals the file name) and `owners:`
  (directories whose CLAUDE.md links the spec).
- A requirement is a `## <slug>` heading, one or two sentences with SHALL / MUST, and a `Proven by:` list of test
  IDs. The tests are the scenarios: there is no WHEN/THEN prose restating them.
- No history: no task IDs, dates or rationale. Why lives in the finished task specs and in git.

**`factory spec check`** (standard library; run by the repo's `make ci`, so CI runs it):
1. Front matter, unique slugs, SHALL/MUST in every requirement, at least one proof each.
2. Every proof resolves without running anything. Resolvers are per test framework, starting with `pytest`
   (`path::function[param]`, by AST). A renamed, moved or deleted test fails with the requirement it orphaned.
3. Nothing historical: the repo's task-ID pattern (from `[tasks]`) and dates are refused.
4. The specs folder is not in any workflow's `paths-ignore`. Otherwise a spec-only PR skips CI and the merge gate
   treats spec commits on main as docs (in FamilyOffice, `docs/**` is docs-only, hence the root folder).

What a check cannot see — a cited test whose assertion changed while its sentence did not — becomes one line in the
review gate's architect lens.

**The pipeline** (these pieces belong to F-11's skills; if F-34 lands first they go into the repo's own skills
that F-11 will move):
- Design: reads `specs/<capability>.md` for each capability touched. It writes a `## Capability changes` section
  with ADDED / MODIFIED (full new sentence and its proving tests) and REMOVED (why), replacing the behavioural part
  of Acceptance Criteria.
- REVIEW: a "Promises that change" section, so the principal approves promises, not code.
- Review-design: every ADDED or MODIFIED requirement has a proving test in the test plan. Compact-design keeps the
  section.
- Implement: edits `specs/` in the same PR as the code and tests. There is no archive step: the task system's
  `complete` already moves the change folder, and git's three-way merge is the conflict detector.
- Sync-docs: behaviour sentences that a spec now owns leave the directory CLAUDE.md files.

**Rollout on a product.** Seed with the few capabilities that have the most design history (FamilyOffice:
evaluations, statement import, rebalancing), then grow on touch: a task that changes a capability with no spec
creates one. No backfill project.

**Done when:** FamilyOffice has `specs/` with three seed specs and `make ci` runs `factory spec check`; renaming a
cited test fails CI; and a design made by the pipeline carries a Capability changes section that the
implementing PR applied to `specs/`.
