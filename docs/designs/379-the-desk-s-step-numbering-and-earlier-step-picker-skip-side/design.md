# #379: The Desk's step numbering and earlier-step picker skip side steps

**Design:** awaiting review

## Description

A side step (`"side": true`, entered only by a route) is off the normal pass. The flow picture, `sdlc.following` and the
runner already read it that way, but two Desk readers still count side steps as ordinary: the step panel's place
indicator ("n of N") and the `inputs.from` picker of earlier steps. After this change both derive their answer from one
new function beside `sdlc.following`, so the Desk numbers the normal pass only and never offers a step that did not run.

**Checked against the code today.** The issue's facts hold, but the steps changed: `recheck` is gone; the side steps of
`feature-delivery` are now `revise-design`, `sync` and `revise-merge` (`factory sdlc plan feature-delivery`). The effect
is bigger than the issue says: `revise-design` sits in the same unnamed first stage as the steps before `build`, and
`sync` / `revise-merge` in the landing stages, so the stage-local "n of N" is off by one to two there. The
"picture beside it" is `flowgraph.number` (side steps skipped), which is already right. `build`'s picker today offers
`revise-design`'s files, `push`'s offers `sync`'s. The `on_fail` "Go back to" picker (`ops.py`, script branch) also lists
earlier steps, but it names a route target, not a file source; it is left alone (see Open Questions).

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/sdlc.py` | Modify | Add `preceding(ids, side, at)`, the counterpart of `following`: the steps a pass has been through when it reaches `at`. |
| 2 | `engine/engine/ops.py` | Modify | `input_choices` takes its earlier steps from `sdlc.preceding`. |
| 3 | `engine/engine/desk/pages.py` | Modify | `place_html` numbers the normal pass of the stage only and says a side step is on a side path. |
| 4 | `tests/test_sdlc.py` | Modify | Unit tests of `preceding`. |
| 5 | `engine/tests/test_flow_desk.py` | Modify | Picker test on a plan with a side step. |
| 6 | `engine/tests/test_flows_desk.py` | Modify | Place-indicator test on the shipped `feature-delivery` (base scope). |

## Technical Design

Before: `place_html` counts `ids.index(id) + 1` of `len(ids)` over every id of the stage; `input_choices` takes
`view.plan[:index]`. Both ignore `entry["side"]`, which `flow.plan` already sets on every plan entry.

After: one owner of "what a pass has gone through before this step", in `sdlc.py` next to `following` (the owner of
"what comes next"). Rule: on the normal pass, the earlier normal steps; a side step also sees the side steps of its own
path before it (the run of side steps in a row it belongs to, as `following` and `side_pruned` define a path) and the
normal steps before that path. A side step is never an earlier step of a normal step.

`place_html` numbers within the stage over `[i for i in ids if i not in side]`. A side step has no number: its line reads
`<stage> · on a side path, no number`. The move buttons and stage moves are unchanged (they edit the list, side steps
included).

| Decision | Choice | Rationale |
|---|---|---|
| Where the rule lives | `sdlc.preceding`, beside `sdlc.following` | One owner of pass order; the flow picture, runner and Desk then agree by construction. |
| Numbering scope | Stay stage-local, drop side ids from numerator and denominator | The panel's "n of N" is the stage's today; the ask is "normal pass only", not a new global numbering. |
| Side step's earlier steps | Own path before it, plus normal steps before the path | Matches the issue: a side step is offered only to a step on its own path after it. |
| `on_fail` back-to picker | Unchanged | It picks a route target, which may legitimately be a step on a path; out of the ask. |
| Runner `flow.py` | Untouched | Required by the issue. |

### Code Examples

```python
# plugins/factory/sfactory/sdlc.py  (new, directly after `following`)
def preceding(ids: Sequence[Any], side: Container[Any], at: Any) -> list[Any]:
    """The steps a pass has gone through when it reaches `at`, in order: the normal steps before it. A side step is
    entered only by a route, so it is never one of them for a step of the normal pass; for a side step `at`, its own
    side path (the side steps in a row before it) counts, and the normal steps before that path. The counterpart of
    `following`, and the one owner of "earlier" for the Desk's numbering and its input picker."""
    i = ids.index(at)
    if at not in side:
        return [x for x in ids[:i] if x not in side]
    start = i
    while start and ids[start - 1] in side:
        start -= 1
    return [x for x in ids[:start] if x not in side] + list(ids[start:i])
```

```python
# engine/engine/ops.py  (whole function)
def input_choices(view: FlowView, entry: dict[str, Any]) -> list[tuple[str, str, str]]:
    """What a step can be given, as (form value, words, group): files earlier steps make, templates, sources, a repo
    path, plain text. Nobody types an address the factory can list. An earlier step is one the pass has gone through
    (`sdlc.preceding`): a side step is offered only to a step of its own side path."""
    ids = [x["id"] for x in view.plan]
    side = {x["id"] for x in view.plan if x.get("side")}
    before = set(factory_sdlc.preceding(ids, side, entry["id"])) if entry["id"] in ids else set()
    earlier = [x for x in view.plan if x["id"] in before]
    out = [(f"file:{x['id']}:{m}", f"📄 {m} from {x['name']}", "A file an earlier step makes")
           for x in earlier for m in x.get("makes") or []]
    words = {"factory": "factory", "overridden": "overridden here", "project": "this project's"}
    out += [(f"template:{n}", f"{n} ({words.get(src, src)})", "A template") for n, src, _ in view.templates]
    out += [(f"source:{n}", f"{n}: {does}", "A source") for n, does in view.sources]
    out += [("path", "A file in the repo (give its path)", "Other"), ("text", "Text (give it)", "Other")]
    return out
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
        place = f"{stage_name or 'Stage'} · on a side path, no number"
    else:
        place = f"{stage_name or 'Stage'} · {normal.index(entry['id']) + 1} of {len(normal)}"
    return section("Place in the flow", e(place), body)
```

## Principles

- principles.reuse: reuses `entry["side"]` (set by `flow.plan`), `view.stages`, and `sdlc.following`'s side-path definition; one new function, `preceding`, because no existing one answers "earlier" (`following` only goes forward).
- principles.a-flow: no behaviour of a flow changes; a read-only Desk display.
- principles.generic: derives from the `side` field of any flow; names no flow or step. The shipped `feature-delivery` is only a test subject.
- principles.root-cause: the root cause is two readers re-deriving pass order by list position instead of asking the owner of pass order; both now call it, so a future side step is handled by construction.
- principles.simple: one function, two call sites, one label; no new setting, field or page.
- principles.prior-art: none needed; mirrors `following` and `flowgraph.number` already in the repo (CI UIs such as Temporal's and GitHub Actions' do not number off-path jobs either).
- principles.scales: any number of side steps or paths is data via `side`; no code per step.
- principles.a-setting: no tunable value.
- principles.one-owner: `sdlc` owns pass order (`following`, `preceding`); Desk and picture read it. The picture's own numbering in `flowgraph.number` is a separate derivation of the same rule: a test (below) asserts the panel's numbers agree with the picture's step numbering on the shipped flow.
- principles.one-pattern: the same indicator line in the same panel part; only the words change.
- principles.decision-first: no report or decision page; a one-line label.

## Constraints & Verification

- Name the function `preceding`; import it as `factory_sdlc.preceding` in `ops.py` (already imported); `pages.py` needs no new import.
- No change to `plugins/factory/sfactory/flow.py`, `flowgraph.py`, the move buttons or the `on_fail` picker.
- `preceding` raises `ValueError` for an id not in `ids` (as `following` does); `input_choices` guards with `entry["id"] in ids` as today. `place_html` guards with `entry["id"] in ids`, as today (empty label).
- No compatibility shim; the old unfiltered slicing is removed.

## Testing Approach

All unit tier (`unittest`, the repo's only tier here); no paid calls.

| # | Test | File | Tier | Description |
|---|------|------|------|-------------|
| 1 | `test_preceding_skips_side_steps_for_the_normal_pass` | `tests/test_sdlc.py` | unit | ids `a b s c`, side `{s}`: `preceding(c) == [a, b]`; `preceding(a) == []`. |
| 2 | `test_preceding_gives_a_side_step_its_own_path` | `tests/test_sdlc.py` | unit | ids `a s1 s2 b`, side `{s1,s2}`: `preceding(s2) == [a, s1]`, `preceding(s1) == [a]`; two paths `a s1 b s2`: `preceding(s2) == [a, b]`. |
| 3 | `test_a_side_steps_files_are_not_offered_to_the_normal_pass` | `engine/tests/test_flow_desk.py` | unit | plan from `view()` plus a side entry that makes a file after `design`: `input_choices` for `build` lacks it; for a second side step after it, it is offered. |
| 4 | `test_the_place_indicator_numbers_the_normal_pass_only` | `engine/tests/test_flows_desk.py` | unit | On the shipped `feature-delivery` base view: for every step the `Place in the flow` label equals `k of n` with `k`, `n` counted from non-side ids of its stage; each side step (`revise-design`, `sync`, `revise-merge`) reads "on a side path"; no label's `n` exceeds the stage's normal count; each non-side step's global rank agrees with `flowgraph.number`. The counts are derived in the test from `view.plan`'s `side` flags, not hard-coded. |

Fixtures reused: `view()` in `test_flow_desk.py`; `ops.base_flow_view` / `self.entry("feature-delivery")` in `test_flows_desk.py`.
Existing test at `test_flow_desk.py:290` (`"2 of 3"`, no side steps) must keep passing unchanged.

## Acceptance Criteria

- [ ] `sdlc.preceding` exists in `plugins/factory/sfactory/sdlc.py` and passes tests 1 and 2.
- [ ] `ops.input_choices` offers no side step's file to a step of the normal pass, and offers it to a later step on the same side path (test 3).
- [ ] `pages.place_html` numbers non-side steps of the stage over the normal count and shows a side step as "on a side path", on the shipped `feature-delivery` (test 4).
- [ ] `plugins/factory/sfactory/flow.py` has no diff.

## Implementation Checklist

1. Add `preceding` to `plugins/factory/sfactory/sdlc.py` after `following`.
2. Change `input_choices` in `engine/engine/ops.py` to use `factory_sdlc.preceding`.
3. Change `place_html` in `engine/engine/desk/pages.py` to number the normal pass and label side steps.
4. Add tests 1 and 2 to `tests/test_sdlc.py`.
5. Add test 3 to `engine/tests/test_flow_desk.py`.
6. Add test 4 to `engine/tests/test_flows_desk.py`.
7. Run the tests named in Testing Approach and fix what they report.

## Open Questions

- [ ] Should the `on_fail` "Go back to" picker (`ops.py` script branch) also stop offering side steps? Recommended: no, it picks a route target, which can be a side path's step, and the issue does not ask; file a task if it turns out to mislead.
- [x] Numbering stays stage-local (as today), not flow-wide: the issue asks only to drop side steps from the count.
- [x] No `## Looks` section or mockup: a text label inside an existing panel, proven by a rendered-HTML test; no layout changes.
