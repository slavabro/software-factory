# Design: the first slice — see a project's flow, its spend per step, and change one setting (F-61)

The first piece of milestone M1 ([end-to-end.md](end-to-end.md)), small enough to finish and use. On one project
the principal sees every step of the development flow in order (which agent comes after which), what each step has
cost, and changes one setting: an agent step's model. It's built the way everything after it will use: the same
process files, the same resolver, one store for spend and runs, one writer, one publish path. FamilyOffice is the
first project; nothing here names it.

## The picture

The house's rulebook is pinned up in the office as a row of job cards, one per step, in order. Each card shows who
does the step and what it has cost so far. The client can change one thing on a card, which contractor grade does
the step (the model). The change is filed as an amendment to the house's rulebook (a PR), and the next job follows
it.

## 1. What the principal sees and does

**On the Desk:** Projects → FamilyOffice → Feature delivery (sample numbers; Land runs `complete-feature`, then `land`).

```
Feature delivery · FamilyOffice · published (main)        last 30 days: 18.4M tokens · $41.20 (plan $33.10 · billed $8.10) · 23 runs
 1 Design          2 Review          3 Compact        4 Approve        5 Build          6 Verify   7 Docs      8 Land
 ┌─────────────┐   ┌─────────────┐   ┌────────────┐   ┌────────────┐   ┌────────────┐   ┌──────┐   ┌───────┐   ┌──────┐
 │ AGENT       │ → │ AGENT       │ → │ AGENT      │ → │ HUMAN      │ → │ AGENT      │ → │CHECK │ → │AGENT  │ → │AGENT │
 │ design-task │   │review-design│   │compact-des.│   │asks: when  │   │implement-f.│   │make  │   │sync-  │   │land  │
 │ in your chat│   │ fresh · opus│   │fresh·sonnet│   │ large      │   │fresh · opus│   │ ci   │   │docs   │   │      │
 │ 4.1M · $9.80│   │ 3.0M · $7.10│   │0.9M · $1.20│   │ —          │   │6.8M ·$16.40│   │ —    │   │1.1M · │   │2.0M ·│
 │ plan        │   │ plan        │   │ plan       │   │            │   │ billed     │   │      │   │$2.10  │   │$4.60 │
 └─────────────┘   └─────────────┘   └────────────┘   └────────────┘   └────────────┘   └──────┘   └───────┘   └──────┘
 Outside any step: $3.90 (turns before the first step's skill, or after /clear)
```

- Each card shows tokens and cost, and says how the cost was paid: **plan** (the principal's subscription: the
  equivalent at API list rates, not a bill) or **billed** (pay per call, through an API key).
- Each card opens to show its settings, where each value came from (the step, its block, or the catalog's default),
  and its spend by model, sessions and runs.
- Status is a word and a shape (`published`, `PR open`, `draft`), never colour alone.
- **The one setting:** on an agent step that runs with its own context, a model menu. Choosing a model shows a
  confirm page with the change, then publishes it as a PR to the project's repo (section 6). The card shows "PR
  open" with the link until it merges.

**From a chat or a terminal**, the same things:

```sh
factory sdlc show feature-delivery --spend [--since 30d]   # the same cards as text, with spend per step
factory sdlc set feature-delivery build model=sonnet        # the same change, through the same writer
/factory:run feature-delivery --task 2.61                   # run the flow in this session, step after step
```

## 2. The pieces, each with one owner

| Piece | Owner | What it does |
|---|---|---|
| The flow | the project's `.factory/processes/<id>.json` and `.factory/blocks/*.toml` | which steps, in what order, with what settings |
| Resolving it | `sfactory/sdlc.py` | each step's settings and their sources; the ordered plan; validation |
| Changing it | `sdlc.py`'s one process writer | `factory sdlc set` and the Desk both write through it |
| Spend | `sfactory/usage.py` records, priced by its price table | every agent turn, with its project and stage |
| Runs | `runs.v<schema>.db` in the factory's state folder (`sfactory/runlog.py`) | which run ran which step, when, with what result, and the actions around it |
| Seeing it | the Desk's Flow page and `factory sdlc show --spend` | both read the four owners above; neither keeps state |

## 3. Clear the rulebook's folder

The runner keeps its run report and the agent's lock in `.factory/` inside each worktree and adds `/.factory/` to
the repo's git exclude list. That hides the rulebook, which lives in the same folder. So:
- run state moves to `.factory-run/`;
- the runner removes the `/.factory/` line it wrote before, in the same change.

This also unblocks F-26 step 2.

## 4. The project describes the flow it already has

A project starts from what it does today. FamilyOffice's pipeline is its own skills, so its rulebook is:
- one block file per skill (`kind = "agent"`, `skill = "design-task"` …);
- one block per check (`run_from = "verify"`);
- the human approval;
- one process file, `feature-delivery.json`, listing them in order.

`factory sdlc check` validates it (in FamilyOffice's CI once its factory pin moves past this change). A factory
`feature-delivery` template comes with F-11's generic stage agents: a template may only use available blocks, and
those are still planned.

**Which steps run with their own context** (`fresh_context`) is the project's call. A step that talks to the
principal (FamilyOffice's `design-task` asks questions) runs in the conversation. A step that only works (compact,
implement, docs) runs as a subagent of its own. That matters for the setting in section 6.

## 5. Spend per step, from the data that already exists

Every usage record already carries its project and its **stage**: the last mapped skill invoked in its session
(`usage.py`). Two additive changes:

1. **A skill that is a step in the project's processes sets the stage,** as an org-mapped skill does today. So
   FamilyOffice's past sessions of `/design-task`, `/implement-feature` … count under their steps without being
   re-run.
2. **Runs are recorded exactly.** A run writes `start`, `step`, `end` events to its own store, `runs.v<N>.db` (not the
   usage store, which is a cache rebuilt from transcripts; runs are not) (run id;
   process; step id; executor; model; result), and a turn inside a recorded run belongs to that step. Hand-run
   sessions fall back to the stage. The session runner writes these events now, and the engine writes the same
   events later.

`factory sdlc show --spend` joins records to steps, by run first and by stage otherwise. Turns that match no step
are shown as "outside any step", never dropped.

**Tokens and money.** Every record already holds its tokens by kind: input, output, cache read, cache write. A card
shows the total, and opens to the four kinds and the model mix. Every amount is priced at API list rates (the same
price table as the costs page), and each record says how it was paid:
- **billed:** a run whose AI backend is pay per call (F-41's `api`, LiteLLM). The amount is what was charged.
- **plan:** a run on the principal's subscription (an agent session: F-41's `worker`, or a session the principal
  ran). The amount is the equivalent cost, not a bill.

A recorded run states its backend (`factory sdlc run start --billing`, plan by default). A hand-run session counts as
plan. Totals show plan and billed apart and never add them up as one bill.

## 6. The one setting: an agent step's model

- **Where it applies.** A step running with its own context runs as a subagent with the step's model, which the
  session runner passes. A step running in the conversation uses the session's model. `factory sdlc check` refuses a
  `model` on such a step: "this step talks to you, so it runs in your conversation and uses its model; give it
  `fresh_context` to set its own". So a setting the principal sees is always a setting that takes effect.
- **How it changes.**
  1. The Desk (or `factory sdlc set`) writes the new value through the one writer, into a branch of the project's
     repo, and validates it.
  2. It opens a PR that changes only `.factory/processes/<id>.json`.
  3. That PR is a floor (D-11: a change to `.factory/` always asks), so the principal merges it.
  4. Runs read the default branch, so the next run uses the new model (D-14).
- **Why the model first.** It closes the loop the page shows: see a step's spend, change its model, see the next
  runs' spend under the new model. Every other step setting follows the same path later (the agent settings table
  in [factory-sdlc.md](../factory-sdlc.md)).

## 7. The session runner, minimal and real

`/factory:run PROCESS [--task T]`, the session executor (F-26 step 5), in its first form:

1. It reads `factory sdlc plan PROCESS --json`: the resolved, ordered steps from the default branch, the same
   resolution `show` uses.
2. It runs each step in turn:
   - **an agent step in the conversation:** invokes its skill here;
   - **an agent step with its own context:** a subagent with the step's model, told to invoke the skill;
   - **a check:** runs its commands, and on failure goes back to the step `on_fail` names, within its retries;
   - **a human step:** asks the principal, and follows the exit for the answer (`asks: never` passes straight on).
3. It records each step through `factory sdlc record`.

The engine executor (M1 step 1) later runs the same plan and writes the same records. Nothing here is replaced.

**Deterministic actions around an agent.** Any agent step may list `before` and `after` actions: a shell command
(`{"run": "make skills-check"}`) or a script in the repo (`{"script": ".factory/scripts/task-ready.sh"}`). They run
through `factory sdlc run begin` and `end`, never through the agent, so they run the same way every time. A blocking
one that fails fails the step; each is recorded with its exit code and time. The Flow page shows them on the step's
card (reference: [factory-sdlc.md](../factory-sdlc.md)).

## 8. Ready for what comes next

These come later, and each is additive to the formats above:
- **Artifacts per stage.** Blocks already declare `outputs`. A later slice adds `artifacts`: what a step produces
  (a design, docs, a mockup, notes, release notes) and whether it starts from a template or updates what exists.
  The cards then show each stage's artifacts and their links.
- **More settings, more flows, more projects:** the same page, writer and publish path.
- **The engine as executor, and events as triggers** (M1 steps 1 and 5): the same plan and run records.

## Build order (each a PR that stands alone)

1. Run state to `.factory-run/` and the exclude line removed (section 3).
2. `usage.py`: process skills set the stage, and the `runs` table; `factory sdlc show --spend`.
3. The factory's `feature-delivery` template; FamilyOffice's rulebook (a PR in FamilyOffice), checked in its CI.
4. `factory sdlc plan | record | set`; `/factory:run`; the `model` rule in `factory sdlc check`.
5. The Desk's Flow page, read-only: Projects → project → process, with spend per step.
6. The model menu on the Flow page: confirm, then publish as a PR.

## Done when

- The Desk shows FamilyOffice's Feature delivery as its steps in order, each with its settings and its 30-day spend
  from real sessions.
- Changing the Build step's model on the Desk opens a PR in FamilyOffice that changes only that value.
- Once merged, `/factory:run feature-delivery --task <id>` runs Build on the new model, and the Flow page shows that
  run's spend under Build, with the new model.

## Tests

- The resolver and the plan agree with `show` for every template.
- `check` refuses a model on a conversation step, and a step or block it can't find.
- Spend: a recorded run's turns land on their steps; a hand-run session lands by stage; the rest is "outside any
  step"; totals equal the costs page's.
- The writer changes one value and nothing else in the file.
- The Desk's publish opens a PR that touches only `.factory/`.
- The runner follows `on_fail` and human exits.
