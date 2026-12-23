# #508: Test place_html's side-step label on a hand-built flow, not the shipped one

**Design:** awaiting review

## Description

`pages.place_html` labels a step's place in its stage: "n of N" over the stage's normal pass, or "side step, runs only when another step sends work here". Its only test (`test_the_place_indicator_numbers_the_normal_pass_only`, `engine/tests/test_flows_desk.py`) runs on the shipped `feature-delivery` flow and asserts that flow still has a stage mixing side and normal steps, so a change to that flow's layout makes the test fail or stop testing the label. The fix adds a test on the hand-built `side_view()` fixture, whose layout the test owns, and keeps the shipped-flow test only as the agreement check with `flowgraph`.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `engine/tests/test_flow_desk.py` | Modify | New test: `place_html` on `side_view()` with one stage holding `design`, `fix`, `fix2`, `approve`, `build` |
| 2 | `engine/tests/test_flows_desk.py` | Modify | Narrow the shipped-flow test's docstring to the agreement with `flowgraph`; drop its label assertions that the new test owns |

## Scope

```toml
files = [
  "engine/tests/test_flow_desk.py",
  "engine/tests/test_flows_desk.py",
]
```

## Technical Design

Root cause: the label's behaviour (side step has no number, normal steps count only the normal pass) is pinned only through a real flow whose shape the test does not own. The class is "a rule of a page part is tested on a shipped flow"; the fix gives the rule a fixture the test controls. No product code changes.

`view()` has no stages (`stages=()`), so `place_html` returns an empty place for it. The new test sets the stage with `dataclasses.replace` (already imported in the file) to one stage `Build` over the plan order of `side_view()`: `design`, `fix`, `fix2`, `approve`, `build`. Side steps: `fix`, `fix2`. Expected labels: `design` "Build · 1 of 3", `approve` "Build · 2 of 3", `build` "Build · 3 of 3"; `fix` and `fix2` the side-step sentence with no "n of N" in it. A second stage holding only side-free steps is not needed: the shipped-flow test still walks the stage-by-stage numbering against `flowgraph`.

| Decision | Choice | Rationale |
|---|---|---|
| Where the new test lives | `test_flow_desk.py`, beside the other `side_view()` tests | That is where the fixture is; one owner |
| How stages are set | `dataclasses.replace(v, stages=...)` | `FlowView` is a dataclass; no change to `view()` or `side_view()`, whose pinned hashes (`PINNED`) stay valid |
| Shipped-flow test | Keep, drop its label strings and the "stage holding a side step" precondition | Its job is that the page's numbers equal `flowgraph.numbers`; it needs side steps only to be a fair comparison, so it keeps `assertTrue(side)` but not `mixed` |

```python
# engine/tests/test_flow_desk.py  (a new method of the class that holds side_view(), after test_a_side_steps_files_are_not_offered_for_review)
    def test_the_place_label_numbers_the_normal_pass_and_names_a_side_step(self):
        """#508: on a flow this test builds, a stage's "n of N" counts its normal steps only and a side step says what it is."""
        v = replace(self.side_view(), stages=(("Build", ("design", "fix", "fix2", "approve", "build")),))
        plan = {x["id"]: x for x in v.plan}
        label = lambda sid: re.search(r'<span class="sub-fact">([^<]*)</span>', pages.place_html(v, plan[sid], "tok")).group(1)
        self.assertEqual([label(s) for s in ("design", "approve", "build")],
                         ["Build · 1 of 3", "Build · 2 of 3", "Build · 3 of 3"])
        side = "Build · side step, runs only when another step sends work here"
        self.assertEqual([label("fix"), label("fix2")], [side, side])
        unnamed = replace(v, stages=((("", ("design", "fix", "fix2", "approve", "build"))),))
        self.assertEqual(re.search(r'<span class="sub-fact">([^<]*)</span>',
                                   pages.place_html(unnamed, plan["fix"], "tok")).group(1),
                         "Stage · side step, runs only when another step sends work here")
```

The file must import `re`; it does not today (imports: hashlib, importlib.util, inspect, json, os, stat, subprocess, sys, tempfile, unittest), so add `import re` in that block.

```python
# engine/tests/test_flows_desk.py  (the whole method, replacing test_the_place_indicator_numbers_the_normal_pass_only)
    def test_the_place_indicator_numbers_agree_with_the_picture(self):
        """#379: the "n of N" the panel says is the number the picture (ui.flowgraph) draws, stage by stage, on the
        shipped flow. The label's own rules are pinned on a hand-built flow (#508, test_flow_desk)."""
        from engine.factory import flowgraph
        view = ops.base_flow_view(self.settings, ops.flows_view(self.settings), self.entry("feature-delivery"))
        side = {x["id"] for x in view.plan if x.get("side")}
        self.assertTrue(side, "the shipped flow has a side step to compare")
        drawn = flowgraph.numbers(flowgraph.nodes(view.plan, view.stages, view.title_of))
        before = 0  # the normal steps of the stages before this one
        for _, ids in view.stages:
            normal = [i for i in ids if i not in side]
            for sid in normal:
                panel = pages.place_html(view, next(x for x in view.plan if x["id"] == sid), "tok")
                said = re.search(r'<span class="sub-fact">[^<]*?(\d+) of (\d+)</span>', panel)
                self.assertEqual((int(said.group(1)), int(said.group(2))),
                                 (normal.index(sid) + 1, len(normal)), sid)
                self.assertEqual(drawn[sid][0], before + normal.index(sid) + 1, sid)  # the picture's number
            before += len(normal)
```

## Principles

- principles.reuse: reuses the existing `side_view()` fixture and `place_html`; no new fixture, helper or product code.
- principles.a-flow: no behaviour change; tests only.
- principles.generic: names no project; the hand-built flow is data the test owns.
- principles.root-cause: a rule of a page part was tested only through a shipped flow's layout; the rule now has its own fixture and the shipped-flow test keeps only what needs the real flow (agreement with the picture).
- principles.simple: one new test, one narrowed test; no helper beyond a local lambda.
- principles.prior-art: the practice `testing` (behaviour over inventory, factory fixtures); no new mechanism, so none read beyond it.
- principles.scales: the test's stage is data (`stages=`); more stages or side steps are more data.
- principles.a-setting: no value to tune.
- principles.one-owner: the label's rules are pinned in one place (`test_flow_desk`); the shipped test owns only agreement with `flowgraph`.
- principles.one-pattern: no page change.
- principles.decision-first: no page or report.

## Constraints & Verification

- No change to `engine/engine/desk/pages.py`, `view()` or `side_view()` (the `PINNED` hashes depend on `view()`).
- The new test builds its stage with `dataclasses.replace`; it never mutates the shared fixture.
- The shipped-flow test must still fail if `place_html` and `flowgraph` disagree on a number (it asserts both against the stage's normal order).
- No paid calls, no clock, no network.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | `test_the_place_label_numbers_the_normal_pass_and_names_a_side_step` | `engine/tests/test_flow_desk.py` | engine unit | Hand-built stage: normal steps 1, 2, 3 of 3; `fix`, `fix2` the side-step sentence; an unnamed stage reads "Stage" |
| 2 | `test_the_place_indicator_numbers_agree_with_the_picture` | `engine/tests/test_flows_desk.py` | engine unit | Shipped flow: each normal step's "n of N" equals its place in the stage and the number `flowgraph` draws |

Fixtures reused: `side_view()`, `view()`, the `Served`/`Isolated` desk fixtures already in `test_flows_desk.py`.

To prove test 1 is not vacuous, the build runs it once against a `place_html` with the side filter removed (a scratch edit, reverted) and sees it fail; the result is stated in the build's report.

## Implementation Checklist

1. Add `import re` to the imports of `engine/tests/test_flow_desk.py`.
2. Add `test_the_place_label_numbers_the_normal_pass_and_names_a_side_step` to `engine/tests/test_flow_desk.py` after `test_a_side_steps_files_are_not_offered_for_review`.
3. Replace `test_the_place_indicator_numbers_the_normal_pass_only` in `engine/tests/test_flows_desk.py` with `test_the_place_indicator_numbers_agree_with_the_picture` as written above.
4. Run the tests named in Testing Approach (`cd engine && python -m unittest tests.test_flow_desk tests.test_flows_desk`, narrowed with `-k place`) and fix what they report.

## Acceptance Criteria

- [ ] `engine/tests/test_flow_desk.py` has a test that calls `pages.place_html` on `side_view()` with a stage the test sets, and asserts "n of N" for the normal steps and the side-step sentence for `fix` and `fix2`.
- [ ] `engine/tests/test_flows_desk.py` has no assertion on the side-step sentence and no precondition that the shipped flow has a stage mixing side and normal steps; it still compares the panel's numbers with `flowgraph.numbers`.
- [ ] Removing the side filter in `place_html` makes the new test fail.
- [ ] No file outside the two test files changes.

## Open Questions

- [x] Should the hand-built stage be split in two to exercise stage-by-stage numbering? Decided no: the shipped-flow test keeps that agreement check; the new test covers the label within one stage, as the task asks.
