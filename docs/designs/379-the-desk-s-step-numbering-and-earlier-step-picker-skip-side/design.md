# #379: The Desk's step numbering and earlier-step picker skip side steps

**Design:** reviewed

## Description

A side step (`"side": true`, entered only by a route) is off the normal pass. The flow picture, `sdlc.following` and the
runner already read it that way, but the Desk and `check` still count side steps as ordinary wherever they ask "which
steps came before this one": the step panel's place indicator ("n of N"), the `inputs.from` picker, the human step's
"Files in full" picker and its save check, and `check`'s `input_problems` (which accepts `from: <side step>` for a
normal step). After this change all of them derive "earlier" from one new function beside `sdlc.following`, so the Desk
numbers the normal pass only, never offers a file from a step that may not have run, and `check` refuses such a file.

**Checked against the code today.** The issue's facts hold, but the steps changed: `recheck` is gone; the side steps of
`feature-delivery` are now `revise-design`, `sync` and `revise-merge` (`factory sdlc plan feature-delivery`). The effect
is bigger than the issue says: `revise-design` sits in the same unnamed first stage as the steps before `build`, and
`sync` / `revise-merge` in the landing stages, so the stage-local "n of N" is off by one to two there. The
"picture beside it" is `plugins/factory/sfactory/ui/flowgraph.py` (`nodes` numbers only non-side steps, read back by
`numbers`), which is already right. The pickers' fault is latent in the shipped flows: no shipped side step declares
`makes` today (neither in the flow nor in its block), so nothing wrong is offered yet; the first side step that makes a
file would be offered to every later step of the normal pass (`build`, `approve-merge`'s review files) and accepted by
`check`. The `on_fail` "Go back to" picker (`ops.py`, script branch) also lists
earlier steps, but it names a route target, not a file source; it is left alone (see Open Questions). The Revise
readers (`flow.revise_defaults` in `flow.py`, and the Revise picker in `pages.py` `revise_html`) already drop side
steps and answer a different question (who may revise and where the run resumes: the normal pass up to and including
the human step, calls left out); they stay as they are, and `flow.py` is out of bounds by the issue.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/sdlc.py` | Modify | Add `preceding(ids, side, at)`, the counterpart of `following`: the earlier steps of `at`, in list order, side steps only on their own path. |
| 2 | `plugins/factory/sfactory/sdlc.py` | Modify | `input_problems` refuses an `inputs.from` / `review.files` naming a step that is not in `preceding` for this step (a side step off its path). |
| 3 | `engine/engine/ops.py` | Modify | New `earlier_steps(view, entry)` over `sdlc.preceding`; `input_choices` and `review_change`'s save check use it. |
| 4 | `engine/engine/desk/pages.py` | Modify | `place_html` numbers the normal pass of the stage only and labels a side step as one; `review_html`'s "Files in full" picker uses `ops.earlier_steps`. |
| 5 | `tests/test_sdlc.py` | Modify | Unit tests of `preceding`; a `check` test refusing a side step's file for a normal step. |
| 6 | `engine/tests/test_flow_desk.py` | Modify | Picker tests (inputs and review files) on a plan with a side step. |
| 7 | `engine/tests/test_flows_desk.py` | Modify | Place-indicator test on the shipped `feature-delivery` (base scope). |

## Technical Design

Before: `place_html` counts `ids.index(id) + 1` of `len(ids)` over every id of the stage; `input_choices`
(`ops.py`), `review_change`'s `made` (`ops.py`) and `review_html`'s `earlier` (`pages.py`) take `view.plan[:index]`;
`input_problems` (`sdlc.py`) builds `made` in list order with side steps in it. All ignore the `side` flag, which
`flow.plan` sets on every plan entry and a flow file carries as `"side": true`.

After: one owner of "the earlier steps of this step", in `sdlc.py` next to `following` (the owner of "what comes
next"). Rule, by list position as `following` reads it: on the normal pass, the normal steps listed before it; a side
step also sees the side steps of its own path listed before it (the run of side steps in a row it belongs to, as
`following` and `side_pruned` define a path) and the normal steps listed before that path. A side step is never an
earlier step of a normal step. For a side step this is a safe under-count: a step that routes to the path from further
down (`landed` → `sync`) also ran, but is not offered; that is the same list order `check` uses today.

The Desk reads it through one helper, `ops.earlier_steps(view, entry)` (the plan entries `preceding` names, in plan
order), called by the inputs picker, the review-files picker and the review-files save check. `check` reads it in
`input_problems`: a `from` that names a step listed before this one but not in `preceding` is refused as "a side step
off this step's path: it may not have run". `step_input_problems` (a block's `step_inputs`, which name a step, not a
file it makes) is left as it is, like the `on_fail` picker.

`place_html` numbers within the stage over `[i for i in ids if i not in side]`. A side step has no number: its line reads
`<stage> · side step, runs only when another step sends work here` (says what it is, not what is missing; "another",
not "an earlier", because `sync` is entered from `landed`, listed after it). The move buttons and stage moves are unchanged (they edit the list, side steps
included).

| Decision | Choice | Rationale |
|---|---|---|
| Where the rule lives | `sdlc.preceding`, beside `sdlc.following` | One owner of pass order; the Desk's pickers and `check` then agree by construction, as the runner and picture already do through `following` and `ui/flowgraph.py`. |
| Numbering scope | Stay stage-local, drop side ids from numerator and denominator | The panel's "n of N" is the stage's today; the ask is "normal pass only", not a new global numbering. |
| Side step's earlier steps | Own path listed before it, plus normal steps listed before the path | Matches the issue: a side step is offered only to a step on its own path after it. Deriving it from the steps that route to the path is a bigger change; list order errs safe. |
| `check` (`input_problems`) | Judged through `preceding` too | One owner per fact (CLAUDE.md): else the Desk refuses what `check` and the runner's start check accept. No shipped or project flow names a side step's file (`grep` of `.factory/` and the shipped flows), so nothing valid today is refused. |
| Desk readers | One helper `ops.earlier_steps` | Three readers (inputs picker, review-files picker, review-files save) share one call instead of three slices. |
| Revise readers (`flow.revise_defaults`, `pages.py` Revise picker) | Unchanged | Already skip side steps; they pick a reviser and a resume point (the human step itself included, calls left out), not a file source; `flow.py` must not change (the issue). |
| `on_fail` back-to picker, `step_input_problems` | Unchanged | Each names a step (a route target, a step to read), not a file it made; a step on a side path may legitimately be named. |
| Runner `flow.py` | Untouched | Required by the issue. |

### Code Examples

```python
# plugins/factory/sfactory/sdlc.py  (new, directly after `following`)
def preceding(ids: Sequence[Any], side: Container[Any], at: Any) -> list[Any]:
    """The earlier steps of `at`, in list order: the normal steps listed before it. A side step is entered only by a
    route, so it is never one of them for a step of the normal pass; for a side step `at`, its own side path (the side
    steps in a row before it) counts, and the normal steps listed before that path. The counterpart of `following`,
    and the one owner of "which earlier steps' files a step may take" (input_problems, the Desk's file pickers)."""
    i = ids.index(at)
    if at not in side:
        return [x for x in ids[:i] if x not in side]
    start = i
    while start and ids[start - 1] in side:
        start -= 1
    return [x for x in ids[:start] if x not in side] + list(ids[start:i])
```

```python
# plugins/factory/sfactory/sdlc.py  (in input_problems: before the loop, and the `from` checks)
    order = [s for s in _all_steps(process) if isinstance(s.get("id"), str)]
    ids, side = [s["id"] for s in order], {s["id"] for s in order if s.get("side") is True}
    ...
        before = set(preceding(ids, side, step["id"])) if step.get("id") in ids else set(made)
        # inputs.<name>.from and review.files[].from, each after the "is not an earlier step" check:
                    elif item["from"] not in before:
                        found.append(f"{label}: inputs.{name}: `{item['from']}` is a side step off this step's path: "
                                     "it may not have run")
        # review.files:
                elif f["from"] not in before:
                    found.append(f"{label}: review.files: `{f['from']}` is a side step off this step's path: it may "
                                 "not have run")
```

```python
# engine/engine/ops.py  (new, before input_choices; input_choices and review_change call it)
def earlier_steps(view: FlowView, entry: dict[str, Any]) -> list[dict[str, Any]]:
    """The plan entries before `entry` whose files it may be given (`sdlc.preceding`): a side step's only to a step of
    its own side path. The Desk's one reader of "earlier" (the inputs picker, the review-files picker and its save)."""
    ids = [x["id"] for x in view.plan]
    if entry["id"] not in ids:
        return []
    before = set(factory_sdlc.preceding(ids, {x["id"] for x in view.plan if x.get("side")}, entry["id"]))
    return [x for x in view.plan if x["id"] in before]


def input_choices(view: FlowView, entry: dict[str, Any]) -> list[tuple[str, str, str]]:
    """What a step can be given, as (form value, words, group): files earlier steps make (`earlier_steps`),
    templates, sources, a repo path, plain text. Nobody types an address the factory can list."""
    earlier = earlier_steps(view, entry)
    out = [(f"file:{x['id']}:{m}", f"📄 {m} from {x['name']}", "A file an earlier step makes")
           for x in earlier for m in x.get("makes") or []]
    words = {"factory": "factory", "overridden": "overridden here", "project": "this project's"}
    out += [(f"template:{n}", f"{n} ({words.get(src, src)})", "A template") for n, src, _ in view.templates]
    out += [(f"source:{n}", f"{n}: {does}", "A source") for n, does in view.sources]
    out += [("path", "A file in the repo (give its path)", "Other"), ("text", "Text (give it)", "Other")]
    return out

# in review_change: the files a person may be shown, from the same helper
    made = {f"{x['id']}:{m}": x["id"] for x in earlier_steps(view, entry) for m in x.get("makes") or []}
```

```python
# engine/engine/desk/pages.py  (in review_html: replace the two lines `ids = ...` / `earlier = view.plan[:...]`)
    earlier = ops.earlier_steps(view, entry)
```

```python
# engine/engine/desk/pages.py  (in place_html: replace the final `return section(...)`, and add `side`/`normal`
# after the line `stage_name = ...`)
    stage_name = view.stages[here][0] if view.stages else ""
    side = {x["id"] for x in view.plan if x.get("side")}
    normal = [i for i in ids if i not in side]
    body = (ui.actions(moves, move_to) + split
            + ui_form.danger_zone(f'{remove}<span class="note">Into the draft, like every change here: undo it '
                                  'there.</span>'))
    if entry["id"] not in ids:
        place = ""
    elif entry["id"] in side:
        place = f"{stage_name or 'Stage'} · side step, runs only when another step sends work here"
    else:
        place = f"{stage_name or 'Stage'} · {normal.index(entry['id']) + 1} of {len(normal)}"
    return section("Place in the flow", e(place), body)
```

## Principles

- principles.reuse: reuses `entry["side"]` (set by `flow.plan`), `view.stages`, and `sdlc.following`'s side-path definition; one new function, `preceding`, because no existing one answers "earlier" (`following` only goes forward).
- principles.a-flow: no run's behaviour changes and no flow or engine path is named. Two kinds of change: the Desk's display and pickers, and a stricter shape check in `sdlc` (`input_problems` refuses a side step's file for a normal-pass step); no flow that exists today is refused (`factory sdlc check` passes; no shipped flow takes a file from a side step).
- principles.generic: derives from the `side` field of any flow; names no flow or step. The shipped `feature-delivery` is only a test subject.
- principles.root-cause: the root cause is the readers of "which earlier steps' files a step may take" (two Desk pickers, a save check, `check`'s `input_problems`) and the place indicator slicing the list by position instead of asking the owner of pass order; all now call it, so a future side step is handled by construction. The Revise readers already skip side steps and answer another question (see Technical Design).
- principles.simple: one function in `sdlc`, one Desk helper over it, one label; no new setting, field or page.
- principles.prior-art: no new mechanism: `preceding` is the counterpart of `following`, and the panel's numbering follows the rule `ui/flowgraph.py` already uses (side steps unnumbered).
- principles.scales: any number of side steps or paths is data via `side`; no code per step.
- principles.a-setting: no tunable value.
- principles.one-owner: `sdlc` owns pass order (`following`, `preceding`); the Desk's file pickers (through `ops.earlier_steps`) and `check` (`input_problems`) read it. The Revise readers keep their own normal-pass filter for a different question (reviser and resume point), named in Technical Design. The picture's own numbering in `ui/flowgraph.py` (`nodes`, read by `numbers`) is a separate derivation of the same rule: a test (below) asserts the panel's numbers agree with it on the shipped flow.
- principles.one-pattern: the same indicator line in the same panel part; only the words change.
- principles.decision-first: no report or decision page; a one-line label.

## Constraints & Verification

- Name the function `preceding`; call it as `factory_sdlc.preceding` in `ops.py` (already imported); `pages.py` calls `ops.earlier_steps` (`ops` already imported).
- No change to `plugins/factory/sfactory/flow.py`, `plugins/factory/sfactory/ui/flowgraph.py`, the move buttons, the `on_fail` picker or `step_input_problems`.
- `preceding` raises `ValueError` for an id not in `ids` (as `following` does); `earlier_steps` returns `[]` for an entry not in the plan, as the slices do today. `place_html` guards with `entry["id"] in ids`, as today (empty label).
- `input_problems` keeps its existing "is not an earlier step" message for a step not listed before; the new side-step message applies only to a step listed before but not in `preceding`.
- No compatibility shim; the old unfiltered slicing is removed.

## Testing Approach

All unit tier (`unittest`, the repo's only tier here); no paid calls.

| # | Test | File | Tier | Description |
|---|------|------|------|-------------|
| 1 | `test_preceding_skips_side_steps_for_the_normal_pass` | `tests/test_sdlc.py` | unit | ids `a b s c`, side `{s}`: `preceding(c) == [a, b]`; `preceding(a) == []`; an id not in `ids` raises `ValueError`. |
| 2 | `test_preceding_gives_a_side_step_its_own_path` | `tests/test_sdlc.py` | unit | ids `a s1 s2 b`, side `{s1,s2}`: `preceding(s2) == [a, s1]`, `preceding(s1) == [a]`; two paths `a s1 b s2`: `preceding(s2) == [a, b]`. |
| 3 | `test_check_refuses_a_side_steps_file_for_a_normal_step` | `tests/test_sdlc.py` (class `SideSteps`) | unit | A flow where a side step makes `x.md` and a later normal step takes `inputs.notes: {from: <side>, file: x.md}`: `check` reports "inputs.notes: `<side>` is a side step off this step's path"; a later human step's `review.files` naming it reports "review.files: `<side>` is a side step off this step's path"; the same `from` on the next side step of its path passes. |
| 4 | `test_a_side_steps_files_are_not_offered_to_the_normal_pass` | `engine/tests/test_flow_desk.py` | unit | plan from `view()` with `design` given a `makes`, plus a side entry that makes a file after `design`: `input_choices` for `build` offers `design`'s file and not the side step's; for a second side step after it, the side step's file is offered; `earlier_steps` for an entry not in the plan is `[]`. |
| 5 | `test_a_side_steps_files_are_not_offered_for_review` | `engine/tests/test_flow_desk.py` | unit | Same plan: `review_html` for a later human step has a checkbox for `design`'s file and none for the side step's; `review_change` with both `file-...=on` keeps `design`'s file and not the side step's. |
| 6 | `test_the_place_indicator_numbers_the_normal_pass_only` | `engine/tests/test_flows_desk.py` | unit | On the shipped `feature-delivery` base view: for every step the `Place in the flow` label equals `k of n` with `k`, `n` counted from non-side ids of its stage; each side step (taken from `view.plan`'s `side` flags, not named) reads "side step, runs only when another step sends work here", with a floor of at least one side step and one stage holding both kinds so the test cannot pass vacuously; no label's `n` exceeds the stage's normal count; the non-side steps' order agrees with the numbers `ui.flowgraph.numbers` gives over `ui.flowgraph.nodes` of the same plan. The counts are derived in the test from `view.plan`'s `side` flags, not hard-coded. |

Red first: tests 3 to 6 are written and run on the unfixed code before the fix, and each fails for the reported cause
(3: `check` accepts `from: <side>`; 4: `build` is offered the side step's file; 5: the side step's file has a checkbox
and is kept on save; 6: a label in a stage holding a side step reads "k of N" with side steps counted). Tests 1 and 2
fail with `preceding` missing.

The criterion "`factory sdlc check` passes on this repo's flows" is proved by the existing
`tests/test_backlog.py` `test_the_catalogs_actions_and_their_default_flows_are_every_projects` (unit), which asserts
`sdlc.check(config.load(ROOT)).errors == []`.

Fixtures reused: `SideSteps` (a `Project` with `assertProblem`) in `test_sdlc.py`; `view()` in `test_flow_desk.py`; `ops.base_flow_view` / `self.entry("feature-delivery")` in `test_flows_desk.py`.
Existing test at `test_flow_desk.py:290` (`"2 of 3"`, no side steps) must keep passing unchanged.

## Acceptance Criteria

- [ ] `sdlc.preceding` exists in `plugins/factory/sfactory/sdlc.py` and passes tests 1 and 2.
- [ ] `sdlc check` refuses a normal step's `inputs.from` or `review.files` naming a side step (each under its own label), and accepts it on that side step's own path (test 3).
- [ ] `ops.input_choices` offers no side step's file to a step of the normal pass, and offers it to a later step on the same side path (test 4).
- [ ] The review "Files in full" picker and its save offer and keep no side step's file for a normal step (test 5).
- [ ] `pages.place_html` numbers non-side steps of the stage over the normal count and shows a side step as "side step, runs only when another step sends work here", on the shipped `feature-delivery` (test 6).
- [ ] `factory sdlc check` passes on this repo's flows after the change (the existing `tests/test_backlog.py` repo-wide check test).
- [ ] `plugins/factory/sfactory/flow.py` has no diff.

## Implementation Checklist

1. [x] Add tests 1 and 2 to `tests/test_sdlc.py` and test 3 to its class `SideSteps`.
2. [x] Add tests 4 and 5 to `engine/tests/test_flow_desk.py`.
3. [x] Add test 6 to `engine/tests/test_flows_desk.py`.
4. [x] Run tests 1 to 6 on the unfixed code and confirm each fails for the cause Testing Approach names.
5. [x] Add `preceding` to `plugins/factory/sfactory/sdlc.py` after `following`.
6. [x] Change `input_problems` in `plugins/factory/sfactory/sdlc.py` to refuse a `from` (inputs and review files) not in `preceding`.
7. [x] Add `earlier_steps` to `engine/engine/ops.py` and use it in `input_choices` and `review_change`.
8. [x] Change `review_html` in `engine/engine/desk/pages.py` to take its earlier steps from `ops.earlier_steps`.
9. [x] Change `place_html` in `engine/engine/desk/pages.py` to number the normal pass and label side steps.
10. [x] Run `factory sdlc check`, the tests named in Testing Approach and `tests/test_backlog.py`, and fix what they report.

## Open Questions

- [x] The `on_fail` "Go back to" picker (`ops.py` script branch) keeps offering side steps: it picks a route target, which can be a side path's step, and the issue does not ask (see the decision table).
- [x] Numbering stays stage-local (as today), not flow-wide: the issue asks only to drop side steps from the count.
- [x] No `## Looks` section: a text label inside an existing panel, proven by a rendered-HTML test; no layout changes. `mockup.html` (added at review) shows the label before and after, and the pickers with an illustrative side step that makes a file.
