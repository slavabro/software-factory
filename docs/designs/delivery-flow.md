# The delivery flow: one flow that takes a task to main, for every project

Status: proposed (F-11 Engineering pipeline, #120, and F-71 The reference R&D flow, #123). Found moving FamilyOffice onto
the merge gate: its `feature-delivery` flow, seven skills, two blocks and a script are its own copy of a process every
project needs, and the factory, a project like any other, has none. A flow a project has to re-write is a flow the next
project gets wrong.

## What is generic, what is the project's

| The factory owns (same everywhere) | The project says |
|---|---|
| the flow: start, design, review, compact, **you approve the design**, build, docs, verify, complete, review gate, PR, hold, **you approve the merge**, release, merge gate, merge, watch | nothing: a project that wants another order copies it (`factory sdlc new`) and owns the copy |
| the stage skills: how to design a task, review a design, build it from its checklist, sync the docs, finish, review the code | rules that only this project has, in a skill of the same name (below) |
| hold and release of a pull request, by the label the merge gate already reads | `[merge] hold_label` |
| which reviewers run on which change, and how | **lenses**: the project's own reviewer skills and the paths they cover (`[[delivery.lens]]`) |
| the verdicts and the gate | `[verify]`, `[merge]`, `[ci]` (built) |
| where the design lives | `[delivery] designs`, default `docs/designs` |

Nothing in the flow, the blocks or the shipped skills names a project, its folders or its tools.

## Three pieces

**1. A project's skill of the same name wins.** A factory block names a skill (`factory:design-task` runs the plugin's
`design-task`). When the project has a skill of that name in its skills folders, a run invokes that one. This is the rule
the document templates already follow (a project's `templates/<name>.md` wins by name), and it is the one way a project
adds what is its own: it writes `design-task` and the flow runs it. The block card says which one runs and why. Nothing
is copied and nothing is patched; a project that has no skill of that name runs the factory's.

**2. Lenses are declared, and matching them is code.** FamilyOffice's `review-design` and `review-code` each carry a table
of reviewer skills and when they apply, in prose an agent re-reads and re-judges on every run. That is project
configuration, and path matching is not a judgment:

```toml
[[delivery.lens]]
skill = "data-access-layer"            # a skill of the repo, run as a fresh-context reviewer
when = ["common/data/**", "storage/**"]  # changed paths (code review) or paths the design touches (design review)
```

A lens with no `when` always runs. `factory lenses --changed [--base BRANCH]` prints the lenses that apply to the branch's
diff, `--design FILE` the lenses whose paths the design names (words, or `--json` for a skill), each with its reason. The factory ships the
three general lenses (code, architect, designer) in the review skill; a project's lenses are added to them.

**3. Hold and release are the merge module's.** The flow holds a pull request so the merge gate answers ASK until the
principal approves, then releases it. The label was written twice, in a project's two blocks and in the gate's
`hold_label`: one fact in two places. The forge port gains `set_label`, `factory pr hold|release` use the configured
label, and `factory:hold-pr` / `factory:release-pr` are the blocks.

## Built for the flows that come next

Every part is a block or a setting, never a property of this one flow, so a bug-fix flow, a hotfix, a docs-only change, a
spike or a department's own process is made of the same parts in another order:

- **Stage blocks are separate and reusable**: `factory:design-task`, `review-design`, `compact-design`, `implement-feature`,
  `sync-docs`, `complete-feature`, `review-code`, `hold-pr`, `release-pr` each stand alone. A flow lists the ones it needs;
  a bug-fix flow is `start, implement, docs, verify, complete, gate, open-pr, …` with no design gate. The gates (human
  steps with `binds: head`, the merge gate) are the same blocks everywhere.
- **Override by name is the only extension point for skills.** A department's own design skill, a different reviewer
  for one project, a stricter `complete-feature`: a skill of that name in the repo. No new mechanism per stage.
- **Lenses serve any step that reviews**: a flow that reviews something else (a release note, an incident report) asks
  `factory lenses` the same question about its own paths.
- **The kinds a flow serves are the catalog's binding**, per kind, overridden per project in `.factory/actions.toml`; a new
  flow takes a kind by one line.
- **What a project must provide is declared, not discovered by failing**: the blocks' `needs` (`verify`, `merge`, …) are
  checked by `factory sdlc check` and the doctor before a run, so a project without `[verify] commands` is told so by
  name, not by a failed build step.

## The flow

Steps and gates as FamilyOffice runs them today, with two changes that make it generic:

- **The post-build check is the project's gate**, not a project command. FamilyOffice ran its docs step and then
  `make skills-check`; here `docs` comes before `verify`, so the one gate (`[verify]`) judges the finished tree, and a
  failure goes back to build as it does now.
- **No before-script for "the task exists"**: `task-start` fails on a task that is not on the board (a test pins it).

The flow ships in `plugins/factory/sdlc/flows/feature-delivery.json`, loaded for every project like `doctor`, and is a
starter too. The catalog binds `task.start` for the kinds `feature` and `bug` to it; a project binds its own per kind in
`.factory/actions.toml` as now. F-71's longer reference (staging, production approval, preview) are later steps of this
flow, each a block, not a second flow.

## The skills

Lifted from FamilyOffice's seven, generalised: the procedure stays, what names a project goes. Each carries
`metadata.department` (cost reports, FamilyOffice #346) and the capability-spec steps of F-34 when they land
(FamilyOffice #344). A run with nobody to answer (the engine) records its questions under *Open Questions* with a
recommended answer and goes on; the approval gate is where a person answers.

| Skill | Does | Reads from the project |
|---|---|---|
| `design-task` | researches, asks, writes `design.md`, REVIEW.md, a mockup for UI | the task, CLAUDE.md files, `[delivery] designs` |
| `review-design` | one fresh-context reviewer per lens, then a coherence pass | `factory lenses --design` |
| `compact-design` | strips the design to what the build needs | the design |
| `implement-feature` | builds from the checklist, tests as it goes | the design, `[verify]` |
| `sync-docs` | updates CLAUDE.md files, skills and docs the change made false | the diff |
| `complete-feature` | checks the acceptance criteria, commits | the design |
| `review-code` | the Review gate block: code, architect, designer and the project's lenses | `factory lenses --changed` |

## Slices

1. **Foundation (code, tests):** a project's skill wins by name; `[delivery]` and `[[delivery.lens]]` with
   `factory delivery lenses`; `set_label`, `factory pr hold|release`, the two blocks.
2. **The flow and the skills:** the seven skills, their blocks, `feature-delivery.json`, the catalog binding, the starter,
   tests that pin every step to a block and the shipped files to no project name.
3. **FamilyOffice moves onto it:** its flow file, blocks and script go; its lenses become `[[delivery.lens]]`; a skill it
   needs of its own stays under the same name. The plan is compared step by step with the flow it replaces.
4. **The factory runs on it:** its own `.factory.toml` carries what the flow reads; a small factory ticket and
   FamilyOffice #298 go through it, from the Desk.

## Open

- **The longer reference** (F-71: staging, production approval) waits for the deploy slices; the flow's tail is where it joins.
- **Parallel design review** (F-71 says ×3): the lens subagents run in one step today; whether they become parallel steps
  is the engine's, after the first runs say what it costs.
