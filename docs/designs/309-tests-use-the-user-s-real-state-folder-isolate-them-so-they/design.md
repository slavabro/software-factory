# #309: Tests use the user's real state folder: isolate them so they run inside an agent's box

**Design:** approved

## Description

The ask reports 4 Desk tests and 1 Temporal test failing in an agent's box because they use the user's real state folder, and a box refusal ("unable to open database file") that the digest misses. Checked in the box on this tree (`~/.local/state/software-factory` is the folder's old name, now `~/.local/state/solo`): every engine test already takes its state from the temp folder (`tests/isolation.py`, `engine/tests/__init__.py`, `tests/test_isolation.py`), `test_flow_hold`, `test_flow_desk` and `test_flows_desk` pass (150 of 150), and `test_desk` passes but for one test, `test_a_second_deploy_is_refused_while_one_runs`, which reads the process table the box hides. What changes: that test skips inside a run like its siblings, and `BOX_SIGNATURES` learns the sqlite refusal so a box refusal is named as one.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/agentresult.py` | Modify | `BOX_SIGNATURES["claude-stream"]` gains `unable to open database file` |
| 2 | `tests/test_agentresult.py` | Modify | A positive and a negative test for the new signature |
| 3 | `engine/tests/__init__.py` | Modify | Export `IN_A_RUN` beside `STATE` |
| 4 | `engine/tests/test_desk.py` | Modify | Skip the deploy-lock test inside a run, as `tests/test_engine_install.py` does for `ps` |

## Technical Design

Root cause, one sentence each:
- The state leak: it was the folder's pre-rename path and is gone; the one owner of "tests never see the user's state" is `tests/isolation.py`, held by `IsolationTest`. Nothing to add there, and no test sets a second home for state. Not reproduced in the box (see Open Questions).
- The deploy test: it asks `host.process_table()` whether a deploy it started is alive; the box hides other processes (the same cause as the `ps` skip in `tests/test_engine_install.py:405`). The class is "a test that needs the machine's processes"; its one owner is `isolation.IN_A_RUN`, which the host-reading tests already use.
- The signature: `BOX_SIGNATURES` is keyed by format and matched only on a failed shell tool result, so adding the sqlite text cannot match an agent's words or a passing command.

| Decision | Choice | Rationale |
|---|---|---|
| Signature text | `unable to open database file`, case-insensitive, same row | sqlite's own words for a path it cannot create or write; the box's refusal says it instead of "Operation not permitted" |
| Process-reading test | `skipIf(IN_A_RUN)` with a reason | the precedent; the flow's gate step runs it outside the box, CI runs it |
| No state-related change | none | tests already isolate; moving `HOME` or `XDG_STATE_HOME` would break `factory_runtime.testing.servers` (its records dir is per user on purpose) |

```python
# plugins/factory/sfactory/agentresult.py  (replace the BOX_SIGNATURES block)
BOX_SIGNATURES: dict[str, tuple[re.Pattern[str], ...]] = {
    "claude-stream": (re.compile(r"operation not permitted", re.I),
                      re.compile(r"unable to open database file", re.I)),  # sqlite in a box that cannot write the folder
}
```

```python
# engine/tests/__init__.py  (the end of the file)
from isolation import IN_A_RUN, STATE  # noqa: E402  (the import line above becomes this one)

__all__ = ["IN_A_RUN", "STATE"]
```

```python
# engine/tests/test_desk.py  (imports: `from tests import IN_A_RUN, STATE, test_support as support_tests`;
# above the test)
    @unittest.skipIf(IN_A_RUN, "a flow step's box hides the process table: this test asks whether a deploy it started runs")
    def test_a_second_deploy_is_refused_while_one_runs(self):
```

```python
# tests/test_agentresult.py  (in ClaudeStreamTest, after the "many times" test)
    def test_sqlite_refusing_a_folder_is_a_box_refusal_only_in_a_failed_shell_result(self):
        said = "sqlite3.OperationalError: unable to open database file"
        got = self.read(shell("1", "python -m unittest tests.x"), answer("1", said, True))
        self.assertEqual([b.command for b in got.boxed], ["python -m unittest tests.x"])
        for lines in (
            [shell("1", "echo hi"), answer("1", said, False)],  # a passing command printed it
            [event("assistant", {"type": "text", "text": said})],  # the agent's own words
            [shell("1", "sqlite3 missing.db"), answer("1", "Error: unable to open", True)],  # other words
        ):
            with self.subTest(lines=lines[0][:60]):
                self.assertEqual(self.read(*lines).boxed, ())
```

## Principles

- principles.reuse: reuses `BOX_SIGNATURES` and `isolation.IN_A_RUN`; a new isolation mechanism was weighed and none is needed, isolation exists.
- principles.a-flow: no behaviour a person changes; tests and a signature table.
- principles.generic: names no project; the row is per agent format as the table is.
- principles.root-cause: the leak is already closed by the one isolation module; the skip follows the class "needs the host's processes".
- principles.simple: four small edits, each traced to a failing case.
- principles.prior-art: follows `tests/test_engine_install.py:405` and `tests/test_hostos.py:327` skips; no new mechanism.
- principles.scales: a second client adds its own row and test, as the table says.
- principles.a-setting: no tunable value.
- principles.one-owner: `tests/isolation.py` owns isolation and `IN_A_RUN`; `BOX_SIGNATURES` owns box text.
- principles.one-pattern: no page.
- principles.decision-first: no page or report.
- principles.no-magic-values: no wait, timeout or count; the test drives no time.
- principles.code-over-agent: no agent step.

## Constraints & Verification

- No test changes `HOME`, `XDG_STATE_HOME` or any path outside `STATE`; no test sleeps.
- The new signature is matched only in a failed shell tool result, as the existing one.
- Do not add an exception list of tests; the skip is by the one cause and reason.

## Testing Approach

| # | Test | File | Kind | Description |
|---|------|------|------|-------------|
| 1 | `test_sqlite_refusing_a_folder_is_a_box_refusal_only_in_a_failed_shell_result` | `tests/test_agentresult.py` | unit | positive and three negatives |
| 2 | `test_a_second_deploy_is_refused_while_one_runs` | `engine/tests/test_desk.py` | engine | skips in a run, passes outside |
| 3 | existing `IsolationTest` | `engine/tests/test_isolation.py` | engine | still passes with the widened `__all__` |

Fixtures reused: `shell`, `answer`, `event` in `tests/test_agentresult.py`.

## Implementation Checklist

1. [ ] Modify `plugins/factory/sfactory/agentresult.py`: add the sqlite row to `BOX_SIGNATURES`.
2. [x] Modify `engine/tests/__init__.py`: export `IN_A_RUN`.
3. [x] Modify `engine/tests/test_desk.py`: import `IN_A_RUN` and skip the deploy-lock test inside a run.
4. [x] Modify `tests/test_agentresult.py`: add the test above.
5. [x] Run `python3 -m unittest tests.test_agentresult tests.test_isolation` and `(cd engine && python -m unittest tests.test_isolation tests.test_flow_hold)` and fix what they report.

## Acceptance Criteria

- [ ] `BOX_SIGNATURES["claude-stream"]` in `plugins/factory/sfactory/agentresult.py` matches `unable to open database file` (test 1).
- [x] That text in a passing command's output, in the agent's words, or as partial text is not a refusal (test 1).
- [x] `test_a_second_deploy_is_refused_while_one_runs` skips when launched inside a run and still runs outside (reading the code).
- [x] The engine tests inside the box end with no failure: pass or skip (run in the box).

## Open Questions

- [ ] The ask's 4 Desk tests and the Temporal timeout did not reproduce in the box on this tree (flow tests 150 of 150, `test_desk` 101 of 102). Recommended: treat the leak as already fixed by the rename and the isolation module, and re-run the full engine suite in the box when the build ends; if a test still fails with the sqlite text, fix its own path the same way (state from `STATE`): the text is the change's to fix, not a box line (next question).
- [ ] The Temporal server's 5 s start in the box. Recommended: leave it; a start waiting on the server's own readiness is a separate task if it recurs, since it did not fail here.
- [ ] The sqlite row in `BOX_SIGNATURES` (checklist 1, criterion 1), raised by the review (code and architect lenses).
  Recommended and done: drop it. sqlite prints `unable to open database file`, with no path and no errno, both for a
  folder the box refuses and for a folder the change never made (checked in the box: `~/Library/x.db` and
  `$TMPDIR/no-such-dir/x.db` print the same line), so no condition on that text can tell the box's refusal from a bug,
  and naming it the box's would hide the very leak this task is about. Item 1 is left unticked on purpose, the skill keeps
  its old wording, and test 1 becomes its negative: that text in a failed test command is not boxed. A box refusal that
  shows the OS's own words (`Operation not permitted`) is still named, by the existing row.
