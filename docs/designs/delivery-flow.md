# The delivery flow: one flow that takes a task to main, for every project

Status: built (F-11 Engineering pipeline, #120; F-71 The reference R&D flow, #123; the inputs FamilyOffice #344 and #346). A project's
move onto it is its own change (FamilyOffice first, then the factory runs its own tasks on it).
Revised after two rounds of independent reviews (design: architecture and rules, future-proofing, project side; then the code:
correctness and security, the skills and the flow end to end): the review log at the end says what each changed.

Found moving FamilyOffice onto the merge gate: its `feature-delivery` flow, seven skills, two blocks and a script are its
own copy of a process every project needs, and the factory, a project like any other, has none. A flow a project has to
re-write is a flow the next project gets wrong. The factory ships the flow, the stage skills and the mechanisms by which a
project makes them its own; a project's own part is configuration and guidance, never a fork.

## What is generic, what is the project's

| The factory owns (same everywhere) | The project says | Where |
|---|---|---|
| the flow: start, design, review, **you approve the design**, build, docs, PR (opened held), the checks on it (red: back to build with the log), complete, review gate, the reviewed work pushed and the checks on it again (red: back to build), name the task, **you approve the merge**, release, merge gate, merge, watch | which of its departments' tasks run it; a change to one step | `[[kinds]] department` in tasks.toml; a patch flow (below) |
| the stage skills: how to design, review, build, sync docs, finish, review | rules only this project has | guidance files (below) |
| the reviewers and when each runs | its own reviewers; a different scope for a general one | `[[lens]]` |
| hold and release of a pull request, by the label the merge gate reads | the label | `[merge] hold_label` |
| where a task's design lives | the pattern | tasks.toml `designs` (the one owner, built) |
| the gate, the merge bar, CI | `[verify]`, `[merge]`, `[ci]` (built) | `.factory.toml` |

Nothing the factory ships names a project, a kind, a folder of the project's or a tool of its own.

## Four mechanisms

**1. Guidance: a project adds to a stage; it does not replace it.** `<sdlc dir>/guidance/<skill>.md` (for example
`.factory/guidance/design-task.md`) is appended to the stage's prompt, read **from the default branch** at the step's
start. This is where a project's own rules for a stage live: a migration rule for design, the test tiers for build, a
reviewer's extra bar. A project keeps all of the factory's procedure and every later improvement of it, and its own rules
stay one small file. `factory sdlc check` and the block card list every guidance file in use.

**2. Block replacement: the explicit escape.** `[sdlc] replace = { "factory:design-task" = "skill:my-design" }` runs the
project's block in the place of the factory's, for every flow that names it. It is declared (a skill that merely has the
same name as a factory skill is **not** a replacement: the repo's skills folder is shared with its interactive skills),
read from the default branch, checked by `factory sdlc check` (the target exists, has the same kind, needs nothing more),
shown on the block's card and listed by the doctor. A block can be replaced; a flow is patched, not replaced:

**3. A patch flow: a project changes one thing without forking.** A project's flow file may be
`{"extends": "feature-delivery", "patch": {"set": {"build": {"model": "sonnet"}}, "skip": ["docs"], "insert":
[{"after": "docs", "step": {…}}]}}`. The shipped flow is resolved fresh each time and the patch applied to it, so a factory
fix reaches every project. A patch that names a step id the base lacks fails `factory sdlc check` loudly: **step ids and
block ids of shipped flows are a public contract**, a rename keeps an alias for a release (`ALIASES`, a doctor warning).
`factory sdlc set` writes into the patch of such a flow. A full copy (`factory sdlc new --from`) stays for a flow that is
another flow; it records `copied_from: <id>@<hash>`, and `factory sdlc check` says when the factory's has moved on.

**4. Lenses: reviewers are data.** `[[lens]]` entries; the factory ships the general ones (code, architect, designer) in the
same format, and a project re-scopes or disables one by its `name` or adds its own:

```toml
[[lens]]
name = "data-access"                    # the id; a project's entry of a shipped lens's name replaces its fields
skill = "data-access-layer"             # a skill of the repo, or factory:<skill>
mode = "both"                           # design, code or both (default both)
when = ["common/data/**", "storage/**"] # changed paths (code) or paths the design names (design)
when_text = ["schema", "migration"]     # regexes on the design's words (design mode)
when_added = ["send_notification_activity"]  # regexes on the diff's added lines (code mode)
```

A lens with no `when*` runs always; with any, when **any** of them hits. Order is config order, shipped first. **Unknown
means all**: when the diff cannot be computed, or a design names no paths, every lens of the mode runs and the output
says why (never a silent skip). Matching is code (`factory lenses --changed|--design`), one glob dialect shared with
`[[verify.tier]]` (`**` crosses folders, `*` does not cross `/`), changed paths from `git diff -z --no-renames`. A lens
skill's contract: it is a fresh-context reviewer given the mode and the input (a design path, or a base branch); it
**reports findings** (severity, place, finding, fix) and never edits; the stage's orchestrator applies them. `factory
sdlc check` fails a lens whose skill does not exist.

## Trust: a run cannot change what judges it

Settings are read from the default branch so a pull request cannot loosen the rules it is judged by (D-14). Three places
did not hold to that, and the delivery flow, whose last agent step reviews the work of the first, closes them:

- **The engine loads the agent's config from the default branch**, not the worktree (`config.trusted`, shared with the
  merge gate): the fence an agent runs in, the lenses, guidance and replacements are what main says.
- **Protected paths are not writable by an agent step**: the repo's skills folders, `.factory.toml` and the SDLC folder.
  The deny is generated from config into the agent's settings and verified by the sandbox check. A block that must edit
  them (`sync-docs` keeps skills true to the code) declares `edits_rules = true`; a change to a flow, a skill or the gate
  is made by its own path (a PR, `factory sdlc set --pr`), not as a side effect of building a feature, unless the approved
  design names that file in its `## Scope` block (`designscope.allowed`): then the fence and `rulesguard` open exactly
  the files it names, as it stood when the person approved it, and the brief before that approval lists them.
- **A change to them is never docs-only for the merge gate**: a PR touching a protected path, **or moving a file out of one**,
  needs the gate whatever `[merge] docs_only` says.
- **Which branch is trusted is not the branch's word**: `config.trusted` takes the default branch from the engine's project, else
  `origin/HEAD`, else the main checkout's file (a run's worktree is a linked one), and only then this checkout's own; a branch
  that names `factory/x` as its default reads nothing of its own.
- **The check that does not depend on knowing every route**: after each engine agent step `rulesguard` compares the rules in the
  work tree with what they were when the step began and with what the remote's tip really has (a merge of main is legitimate);
  anything else fails the step, whatever made it: a tool, git plumbing, a moved ref. The fence also shuts git's own hooks and
  config (git runs outside the box and trusts them), the client's settings and hooks, `.mcp.json`, and denies ref plumbing and
  releasing a held PR. A step that keeps skills true (`edits_rules`: `sync-docs`, `skills-review`) may write the skills,
  commands and subagents, never the config, the flows, nor a skill that is one of the project's reviewers.
- Verified against the real client: `factory agent probe` (19 probes, a real session) and the Edit and Write tools refused on a
  protected skill and the config.

## Hold and release

The principal's yes is a decision record (`approve-merge`, `binds: head`; `merge` requires it); the `hold` label is its
mirror, which the merge gate reads (`ASK`). The PR **opens held** (`factory step open-pr` with `hold = true` puts the label on at
creation), so no window exists in which a green, unlabelled PR could be merged; release runs only after the decision; the
merge requires the decision, not the label. Hold and release are the merge module's (`factory pr hold|release`, the forge
port's `set_label`), by `[merge] hold_label`, once.

## The flow

Written in full in `plugins/factory/sdlc/flows/feature-delivery.json`; settings that carry behaviour, as FamilyOffice runs
them today: per-step models, `requires: {approve: approved}` on build with `inputs.design_decision`, `exits` on both
approvals (`changes` back to design or build, `rejected` to the end), `binds: head` on the merge approval, `on_fail
back_to build` (2 retries on verify, 1 on the merge gate), `makes: review-gate.md` on the gate and `inputs.body` from it on
open-pr, `env: production` on merge, `on_fail: continue` on the watch, a `budget_minutes` per agent step.

Changes from the FamilyOffice flow, each tested:

- **docs before verify.** The one gate judges the finished tree. The cost: a gate failure goes back to build, which re-runs
  docs. Docs carries a generic after-action, `skillcheck` (the factory's own check, which `[verify]` need not include),
  so a docs mistake is caught where it is made.
- **No "task exists" script**: starting a run refuses an unknown task (`targets.check`, pinned by a test added here).
- **No separate hold step**: the PR opens held.
- **The no-answerer note is the engine's**, not a step's: every agent step in the engine gets the same standing
  instruction (record questions under *Open Questions* with a recommended answer, go on), once, from the catalog.

## Binding: through the department, not the kind

Kinds are the project's vocabulary; departments are the factory's. The catalog binds `task.start` per **department**
(`engineering` → `feature-delivery`); a project's kinds name their department already (`[[kinds]] department`), so every
project whose features and bugs are Engineering's gets it with no line of config. Order: the project's binding for the
kind, its `*`, the department's default, the action's default (`review`). `actions.toml` still wins.

## The skills

Lifted from FamilyOffice's seven, procedure kept, what names a project removed. Each carries `metadata.department`
(`design`, `engineering`, `quality`; FamilyOffice #346 then needs no mapping of its own) and `metadata.needs` (the agent
capabilities it uses: `fresh-context-review`, `shell`, `file-edit`), the seam for another agent runtime. A block file per
skill names its `skill` only; its description is the SKILL.md's, derived, never restated.

| Skill | Does | Reads |
|---|---|---|
| `design-task` | research, questions, the design, REVIEW.md, a mockup for UI | `factory task design-path KEY`, CLAUDE.md files, guidance |
| `review-design` | one lens per applicable reviewer, findings applied, a coherence pass | `factory lenses --design` |
| `implement-feature` | builds from the checklist, tests as it goes | the design, `factory config` for the default branch |
| `sync-docs` | CLAUDE.md files, skills and docs the change made false | the diff |
| `complete-feature` | checks the acceptance criteria, commits | the design |
| `review-code` | the **Review gate** block (the factory's format, which a project's `[merge] review_block` names) | `factory lenses --changed` |

The agent-runtime seam is stated, not solved: the skills assume an agent with fresh-context subagents and the three
capabilities above; the lens fan-out becomes separate engine steps when the engine's parallel steps land (F-71's "×3").

## What an agent is told, and what owns it

- **Where a task's design lives**: `factory task design-path KEY` (tasks.toml `designs`, default `docs/designs/{key}-{slug}/design.md`:
  a folder per task, its REVIEW.md and mockup beside it); `--exists` for a step that must leave one. `[delivery] designs` of the
  first draft is gone: one owner.
- **What proves a change**: `factory verify` runs `[verify]` and the `[[verify.tier]]` the change touches (every tier when git cannot
  tell, or when the change touches a path no tier declares). The delivery flows do not run it: CI on the pull request is the one
  full run (`factory:ci-checks`); the `test-suite` flow runs it by hand, and the agent that builds runs the tests it names
  ([factory-sdlc.md](../factory-sdlc.md#the-full-test-suite-is-a-flow)).
- **Why a step runs again**: the engine adds to a re-run step what sent it back (a failed step's note, or that the person asked
  for changes and where to read what) and reminds that a ticked checklist is not a proof; the stage skills have a re-entry section.
- **That a step really finished**: `build` and `complete` declare `makes` (`build.md`, `complete.md`), written only when the
  checklist is done and the named tests pass, or every criterion is verified; without it the step fails and the run waits for a person.
  `design` checks that the task is on the board before and that the design exists after.
- **Unattended**: the catalog's one `unattended` note is added by the engine to every agent step; an unattended design never splits
  a task (the split is a person's), it is recorded under Open Questions.

## Slices

1. **Foundations (code, tests):** block replacement, guidance, patch flows and aliases, lenses (shipped and project,
   modes, triggers, fail-closed), trusted config, protected paths, department binding, `factory task design-path`,
   hold/release and open-held, start-time `needs` check, derived block descriptions, one glob owner.
2. **The flow and the skills**, with the lint that pins every shipped stage skill (department, needs, the findings
   contract) and every step to a block.
3. **FamilyOffice moves onto it**: its flow file, blocks, script go; its rules become guidance files, its reviewer table
   `[[lens]]`; its skills shrink to what is its own or vanish; its sandbox allows `factory task`; the plan is compared
   with the old one by a script, differences listed.
4. **The factory runs on it**, then FamilyOffice #298, both from the Desk, watched.

## Not in this deliverable (filed, with evidence)

- **A run's plan snapshot**: the engine replans each step from the default branch, so a flow or skill changed while a run
  waits for a person takes effect on its next step. Step and block ids are kept stable here (contract above); pinning a
  run to the plan it began on is an engine change (the engine-gaps task, #106).
- **Config skew across factory versions** (a key newer than the pin): `.factory.toml` stays strict; a `factory_min` is
  the engine-gaps task's too.

## Review log

- **Round 1** (three reviewers, 2026-12-15). Changed: by-name skill shadowing → explicit `replace` plus guidance;
  `[delivery] designs` removed for tasks.toml's; `[delivery]` section → `[[lens]]` (name clash with `delivery.py`); lens model
  (built-ins as data, modes, text and diff triggers, fail-closed, check that the skill exists); trusted config and
  protected paths; open held; docs-only never covers protected paths; department binding; patch flows and copy markers;
  block descriptions derived; claims verified (the missing-task test is added here; skills-check is a docs after-action).
- **Round 2: the code** (two reviewers, 2026-12-15). Security: git plumbing could move the trusted ref or commit a rule without
  touching the tree; git hooks and config were writable; `trusted()` read the default branch from the branch's own file;
  `edits_rules` lifted the whole fence; a rename out of a protected folder looked docs-only; start-time needs were not checked on a
  schedule's or an event's start; a held PR could be released by its own agent. Behaviour: `factory config` crashed, `$FACTORY_OUT`
  is not set for agents, the designer lens could never be ruled out, `build` and `complete` had no way to stop the flow, a re-run
  step was told nothing, REVIEW.md collided across tasks under the flat default, and an unattended design could split tasks
  unapproved. Each is fixed and pinned by a test that does the thing (a real git repo, a real session, the engine's activity),
  not by a test that restates the settings.
