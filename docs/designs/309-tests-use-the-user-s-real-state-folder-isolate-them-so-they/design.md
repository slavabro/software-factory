# #309: Tests use the user's real state folder: isolate them so they run inside an agent's box

**Design:** approved

## Description

The ask reports 4 Desk tests and 1 Temporal test failing in an agent's box because they use the user's real state folder, and a box refusal ("unable to open database file") the run's digest misses. An earlier run checked it in the box (PR #720): the leak does not reproduce (the path the ask names is the state folder under the project's old name; every engine test already takes its state from the temp folder of `tests/isolation.py`; flow tests pass 150 of 150), and the one test that fails there is the Desk deploy-lock test, which reads the process table the box hides. This change skips that test inside a run, as two tests already do for the same cause, and adds sqlite's `unable to open database file` to the box signatures, with a test.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/agentresult.py` | Modify | `BOX_SIGNATURES["claude-stream"]` also matches sqlite's `unable to open database file` |
| 2 | `tests/test_agentresult.py` | Modify | A failed shell result with that text is a box refusal; the same text in a passing command or the agent's own words is not |
| 3 | `engine/tests/__init__.py` | Modify | Export `IN_A_RUN` beside `STATE` |
| 4 | `engine/tests/test_desk.py` | Modify | Skip `test_a_second_deploy_is_refused_while_one_runs` inside a run |

## Technical Design

Root cause, one line each:
- The state leak: not present. The one owner of "tests never see the user's state" is `tests/isolation.py` (held by `IsolationTest`); nothing is added there.
- The deploy-lock test: it asks `host.process_table()` whether a deploy it started is alive, and the box hides other processes. The class is "a test that needs the machine's processes"; its one owner of "launched inside a run" is `isolation.IN_A_RUN`, which `tests/test_engine_install.py:405` and `tests/test_hostos.py:327` already use for the same cause.
- The digest: it matches only the OS's own words, so sqlite's text, which is what a box refusal of a state file looks like, is missed.

| Decision | Choice | Rationale |
|---|---|---|
| Process-reading test | `skipIf(IN_A_RUN, reason)` | The precedent; the flow's gate step runs it outside the box and CI runs it |
| Signature | A second pattern in the existing `claude-stream` row | The row owns what a refusal looks like; scope stays "a failed shell tool result", so the same words in a passing command or the agent's text stay unmatched |
| Four Desk tests, Temporal test | No change | They do not reproduce (the earlier run: `test_flow_hold`, `test_flow_desk`, `test_flows_desk` 150 of 150); the 5 s Temporal start did not recur |

```python
# engine/tests/__init__.py  (the import line and the last line become)
from isolation import IN_A_RUN, STATE  # noqa: E402

__all__ = ["IN_A_RUN", "STATE"]
```

```python
# engine/tests/test_desk.py  (the import at line 51 becomes; the decorator goes above the test at line 878)
from tests import IN_A_RUN, STATE, test_support as support_tests

    @unittest.skipIf(IN_A_RUN, "a flow step's box hides the process table: this test asks whether a deploy it started runs")
    def test_a_second_deploy_is_refused_while_one_runs(self):
```

```python
# plugins/factory/sfactory/agentresult.py
BOX_SIGNATURES: dict[str, tuple[re.Pattern[str], ...]] = {
    "claude-stream": (re.compile(r"operation not permitted", re.I),
                      re.compile(r"unable to open database file", re.I)),
}
```

```python
# tests/test_agentresult.py  (in ClaudeStreamTest, after test_the_same_words_where_they_are_not_a_box_refusal_are_not_one)
    def test_sqlites_refusal_in_a_failed_command_is_a_box_refusal_and_elsewhere_is_not(self):
        said = "sqlite3.OperationalError: unable to open database file"
        got = self.read(shell("1", "python -m unittest tests.test_desk"), answer("1", said, True))
        self.assertEqual(len(got.boxed), 1)
        for lines in ([shell("1", "echo hi"), answer("1", said, False)],  # a passing command printed it
                      [event("assistant", {"type": "text", "text": said})]):  # the agent's own words
            with self.subTest(lines=lines[0][:60]):
                self.assertEqual(self.read(*lines).boxed, ())
```

## Principles

- principles.reuse: reuses `isolation.IN_A_RUN` and the existing `BOX_SIGNATURES` row; a new isolation mechanism was weighed and none is needed, isolation exists.
- principles.a-flow: no behaviour a person changes; tests and a pattern list.
- principles.generic: names no project; the pattern sits in the per-client-format row.
- principles.root-cause: the leak is already closed by the one isolation module; the skip follows the class "needs the host's processes"; the digest gap is the pattern list.
- principles.simple: four small edits, each traced to a failing case.
- principles.prior-art: follows the `ps` skips in `tests/test_engine_install.py:405` and `tests/test_hostos.py:327`; the pattern is sqlite's own error text.
- principles.scales: a second client adds its own row and test; no list of tests.
- principles.a-setting: no tunable value.
- principles.one-owner: `tests/isolation.py` owns isolation and `IN_A_RUN`; `BOX_SIGNATURES` owns box wording.
- principles.one-pattern: no page.
- principles.decision-first: no page or report.
- principles.no-magic-values: no wait, timeout or count; no test sleeps.
- principles.code-over-agent: classifying a refusal is a regex in code.

## Constraints & Verification

- Match only a failed shell tool result, as today: never the agent's words or a passing command's output.
- No test changes `HOME`, `XDG_STATE_HOME` or any path outside `STATE`; no test sleeps; no exception list of tests: the skip is by the one cause and a reason.
- Keep the Files table to the four rows; do not rework the four Desk tests or the Temporal test.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|------|-------------|
| 1 | `test_sqlites_refusal_in_a_failed_command_is_a_box_refusal_and_elsewhere_is_not` | `tests/test_agentresult.py` | unit | Positive in a failed shell result; negative in a passing command and in the agent's text |
| 2 | `test_a_second_deploy_is_refused_while_one_runs` | `engine/tests/test_desk.py` | engine | Skips in a run, passes outside |
| 3 | existing `IsolationTest` | `engine/tests/test_isolation.py` | engine | Still passes with the widened `__all__` |

Fixtures reused: `shell`, `answer`, `event` of `tests/test_agentresult.py`.

## Implementation Checklist

1. [x] Modify `plugins/factory/sfactory/agentresult.py`: add the second pattern to the `claude-stream` row.
2. [x] Modify `tests/test_agentresult.py`: add the test above.
3. [x] Modify `engine/tests/__init__.py`: export `IN_A_RUN`.
4. [x] Modify `engine/tests/test_desk.py`: import `IN_A_RUN` and skip the deploy-lock test inside a run.
5. [x] Run the tests named in Testing Approach (`python3 -m unittest tests.test_agentresult`; `cd engine && python -m unittest tests.test_isolation tests.test_desk`) and fix what they report.

## Acceptance Criteria

- [x] `BOX_SIGNATURES["claude-stream"]` in `plugins/factory/sfactory/agentresult.py` matches `unable to open database file` in a failed shell result and nowhere else (test 1).
- [x] `test_a_second_deploy_is_refused_while_one_runs` in `engine/tests/test_desk.py` skips inside a run and still runs outside (reading the code).
- [x] `engine/tests/__init__.py` exports `IN_A_RUN`, and `IsolationTest` passes (test 3).

## Open Questions

- [x] The four Desk tests and the Temporal timeout: the person said to start from PR #720's verified finding. Decision: no change to them; they did not reproduce. A Temporal start that recurs slow in the box is a separate task.
- [ ] The earlier review dropped the sqlite signature because the text carries no path or errno, so it also appears when a folder was never made (a real bug). The person's feedback asks for it. Recommended: add it as asked, scoped to a failed shell result, because the digest only names the command once as a note and the gate step outside the box stays the authority.
- [ ] PR #720 is closed as superseded by this run's PR (a human or the flow does it, not this design).
- [ ] The build saw `SafetyTest.test_two_deploys_at_once_start_one` (`engine/tests/test_desk.py`) fail now and then: two of four parallel deploys answered 303 (`[303, 303, 409, 409]`). It does the same on the base commit (a5d46f7, 1 of 8 runs by name), the deploy lock is a file lock (`sfactory/engine.py` `deploy_running`), not the process table, and this change does not touch that path. Recommended: a separate task for the race between the Desk's lock probe and the deploy taking the lock; no change here (the design keeps to its four files).
- [ ] The evals tier failed one case, `magic-value-design-waiting-on-an-event-is-clean`, at 0.67 in one run: its `verdicts` grader found a `[blocking]` finding, or a no-magic-values finding, in the principles lens's answer on the fixture's clean excerpt. The case grades `lens-practice` against `practice-principles/references/fixture.md`, and this change touches neither. The case for the skill this change edits, `implement-feature-without-decision-is-blocked`, passed, as did the 9 others. The eval did not keep the lens's answer, and the build's box refuses the eval's model calls (`api.anthropic.com` denied), so the cause cannot be read here. Recommended: run the tier again. If the case fails again, open a separate task for the principles lens or its fixture (the excerpt's `code-over-agent` line was added on 2026-12-25 in 4842168); make no change here.
