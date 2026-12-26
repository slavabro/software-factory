# #309: Tests use the user's real state folder: isolate them so they run inside an agent's box

**Design:** drafting

## Description

Proving #306 inside the real box, five engine tests failed: four Desk tests opened a sqlite file under a real state
folder the box cannot write ("unable to open database file"), one Temporal test server did not answer in time. The
digest that tells an agent "this was the box, not your change" matches only "operation not permitted", so it missed the
sqlite wording. This change adds that wording to the box signatures with a negative test, and makes the leaking tests
take their state from the tests' own temp folder, with a guard so the next leak fails by name.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/agentresult.py` | Modify | `BOX_SIGNATURES["claude-stream"]` also matches sqlite's "unable to open database file" |
| 2 | `tests/test_agentresult.py` | Modify | A failed shell result with that wording is a box refusal; the same words in a passing command or the agent's own text are not |
| 3 | `engine/tests/test_isolation.py` | Modify | A guard: the state, run log, tasks and every store path a Desk test resolves lie under the tests' own state, never under `~/.local/state` |
| 4 | `engine/tests/test_desk.py` | Modify | The four Desk tests the box run named take their state from `Isolated`/`STATE`, as their neighbours do (the exact lines are found by step 1 of the checklist) |
| 5 | `engine/tests/test_flow_hold.py` | Modify | Only if the Temporal start in the box is a state leak, not slowness: its server's files go where the tests' state says |

## Technical Design

**Root cause (to confirm in the box).** Today `engine/tests/__init__.py` already points `FACTORY_ENGINE_STATE`,
engine.toml, the builds and the run log at a temp folder (`tests/isolation.py`), and `grep` finds no `software-factory`
path in the code (the name predates the rename to `solo`). An outside-the-box run of `tests.test_desk`, `test_flow_desk`
and `test_flows_desk` here passes, so the leak is not visible without the box: it is a path some test builds from `~`
or from a default instead of from the settings. The build therefore starts by reproducing it where it happens.

**Probe, not guess (no-magic-values).** Run the five failing tests by name inside the box and read the traceback: its
last frame names the store that was opened and the code that chose its path. The fix follows that path:

- if a store's default is `~/.local/state/...` read at import (the pattern in `plugins/factory/sfactory/runlog.py:86`,
  `tasks/store.py:47`), the test sets the same variable the package sets, before the import, or patches the one owner;
- if the path comes from a `Settings()` built without the temp state, the test builds it with `STATE`.

The test never writes a path of its own: it uses the one `STATE` the package exports.

**The Temporal test.** `servers.time_skipping_env` already waits `START_WAIT`, the runtime's liveness bound
(`runtime/factory_runtime/testing/servers.py:53`), not the SDK's 5 s. A 5 s answer in the box therefore is not a timeout
setting: the probe says whether the server's download folder (`binaries.directory()`, `~/.cache`) or its records folder
(`~/.local/state/factory-runtime/test-servers`) is the unreadable one. If it is the box's allow list, that is the box's
setting, not a test fix: record it in the report and leave the test as it is.

**The guard (class fix).** One test in `test_isolation.py` runs a Desk request for the flow page in an interpreter with
`HOME` pointed at an empty, read-only folder, and fails with the path it tried. A test that reaches the user's state
again fails here, by name, outside the box too.

**Box signature.**

| Decision | Choice | Rationale |
|---|---|---|
| Where the new wording goes | A second pattern in the existing `claude-stream` row | The row is the one owner of what a refusal looks like; sqlite's text is how this client's shell tool reports it |
| What is matched | Only a failed shell tool result, as today | The same words in a passing command or the agent's words stay unmatched (negative test) |

```python
# plugins/factory/sfactory/agentresult.py
BOX_SIGNATURES: dict[str, tuple[re.Pattern[str], ...]] = {
    "claude-stream": (re.compile(r"operation not permitted", re.I),
                      re.compile(r"unable to open database file", re.I)),
}
```

```python
# tests/test_agentresult.py (inside the class holding test_the_same_words_where_they_are_not_a_box_refusal_are_not_one)
    def test_sqlites_refusal_in_a_failed_command_is_a_box_refusal_and_elsewhere_is_not(self):
        said = "sqlite3.OperationalError: unable to open database file"
        got = self.read(shell("1", "python -m unittest tests.test_desk"), answer("1", said, True))
        self.assertEqual(len(got.boxed), 1)
        for lines in ([shell("1", "echo hi"), answer("1", said, False)],
                      [event("assistant", {"type": "text", "text": said})]):
            with self.subTest(lines=lines[0][:60]):
                self.assertEqual(self.read(*lines).boxed, ())
```

The guard's body and the one-line fixes of rows 4 and 5 depend on the probe's finding; the build writes them as the
probe shows, as the smallest change that takes the path from `STATE` (no new setting, no new file).

## Principles

- principles.reuse: reuses `STATE` from `tests/isolation.py`, `Isolated` in `test_desk.py`, and the existing `BOX_SIGNATURES` row; no new mechanism.
- principles.a-flow: no behaviour a person changes; tests and a pattern list only.
- principles.generic: the signature is per client format (the row's key); isolation names no project.
- principles.root-cause: the root cause is a path chosen from `~` instead of the settings; the guard fails any later test that does the same, so the class is covered.
- principles.simple: three small edits plus the ones the probe proves; no helper, no setting.
- principles.prior-art: sqlite's own error text and the existing signature row are the sources; a fake HOME is the standard test-isolation idiom (pytest's `tmp_path`/`monkeypatch.setenv("HOME")`).
- principles.scales: a second client adds its own row in `BOX_SIGNATURES`; nothing here is a list of tests.
- principles.a-setting: none; the wait stays the runtime's `START_WAIT`.
- principles.one-owner: `BOX_SIGNATURES` owns the refusal wording; `tests/isolation.py` owns the test state.
- principles.one-pattern: no page.
- principles.decision-first: no page or report.
- principles.no-magic-values: the failing path is read from the traceback by a probe; no timeout is changed or added, no sleep in a test.
- principles.code-over-agent: classifying a refusal is a regex in code, not an agent's reading.

## Constraints & Verification

- Do not widen the signature to unscoped text: only a failed shell tool result is matched.
- No test writes under `~`; no test sleeps; no new setting; no timeout raised to hide a box limit.
- A path a test needs outside `STATE` (the Temporal binaries, the server records) stays per user by design (`servers.py`): only a path under the user's `solo` state is a leak.
- If the probe shows the one Temporal failure is the box's allow list, change no test and say so in the report.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|------|-------------|
| 1 | `test_sqlites_refusal_in_a_failed_command_is_a_box_refusal_and_elsewhere_is_not` | `tests/test_agentresult.py` | unit | Positive in a failed shell result, negative in a passing command and in the agent's text |
| 2 | a guard on the flow page with `HOME` unreadable | `engine/tests/test_isolation.py` | unit | Fails, naming the path, when a Desk read resolves a store outside `STATE` |
| 3 | the four Desk tests and the Temporal test | `engine/tests/test_desk.py`, `engine/tests/test_flow_hold.py` | existing | Pass inside the box (the build runs them there) |

Reuse `shell`, `answer`, `event` of `test_agentresult.py` and `STATE` from `engine/tests`.

## Implementation Checklist

1. Run the five named tests inside the box and record each traceback's last path and the code that chose it (in the report, not a file).
2. Modify `plugins/factory/sfactory/agentresult.py`: add the second pattern.
3. Modify `tests/test_agentresult.py`: add the test above.
4. Modify `engine/tests/test_desk.py`: take the four tests' state from `STATE`/`Isolated`, as step 1 shows.
5. Modify `engine/tests/test_flow_hold.py` only if step 1 shows a state leak there.
6. Modify `engine/tests/test_isolation.py`: add the guard.
7. Run the tests named in Testing Approach and fix what they report.

## Acceptance Criteria

- [ ] `BOX_SIGNATURES["claude-stream"]` in `plugins/factory/sfactory/agentresult.py` matches "unable to open database file", proved by test 1 including its negative cases.
- [ ] `engine/tests/test_desk.py`'s four tests resolve every store under `STATE`; verifiable by test 2 and by running them in the box.
- [ ] `engine/tests/test_isolation.py` fails when a Desk read resolves a store under the user's real state.
- [ ] The Temporal test passes in the box, or the report names the box setting that blocks it.

## Open Questions

- [ ] The ask names `~/.local/state/software-factory`, a folder the code no longer names, and the five tests pass here outside the box. Recommended: the build reproduces in the box first (checklist 1) and fixes the path it finds, because a guess would patch the wrong store.
- [ ] Is the Temporal 5 s failure a test problem? Recommended: no change unless the probe shows a state path; a slow start is the box's allow list (`~/.cache`, `~/.local/state/factory-runtime`), not a test to loosen.
