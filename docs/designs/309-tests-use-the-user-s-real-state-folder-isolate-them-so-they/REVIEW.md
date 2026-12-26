# #309 Review

**Verdict:** a small fix: two test-side changes; no box signature added.

- The "real state folder" leak in the ask does not reproduce: the folder named there is the old name, tests already run on a temp state folder, and the flow tests pass in the box (150 of 150).
- One Desk test still fails in the box, because it reads processes the box hides. It will skip inside a run, as two other tests already do.
- sqlite's `unable to open database file` is not added to the box list: it reads the same for a box refusal and a missing folder, so a test pins that it is not named the box's.

**Decision for you:** if the full suite in the box still shows a state leak after this, it becomes its own task (open question in the design).

## Modified Files

- `tests/test_agentresult.py`
  A negative test: the sqlite text in a failed test command is not boxed
- `engine/tests/__init__.py`
  Export `IN_A_RUN` beside `STATE`
- `engine/tests/test_desk.py`
  Skip the deploy-lock test inside a run, as `tests/test_engine_install.py` does for `ps`

Totals: 0 new, 3 modified, 0 deleted
