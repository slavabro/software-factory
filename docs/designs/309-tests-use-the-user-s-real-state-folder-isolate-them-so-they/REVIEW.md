# #309 Review

**Verdict:** a small fix: two test-side changes and one added box signature.

- The "real state folder" leak in the ask does not reproduce: the folder named there is the old name, tests already run on a temp state folder, and the flow tests pass in the box (150 of 150).
- One Desk test still fails in the box, because it reads processes the box hides. It will skip inside a run, as two other tests already do.
- The box refusal text `unable to open database file` is added to the list the digest knows, with tests that it is not matched in normal output.

**Decision for you:** if the full suite in the box still shows a state leak after this, it becomes its own task (open question in the design).

## Modified Files

- `plugins/factory/sfactory/agentresult.py`
  `BOX_SIGNATURES["claude-stream"]` gains `unable to open database file`
- `tests/test_agentresult.py`
  A positive and a negative test for the new signature
- `engine/tests/__init__.py`
  Export `IN_A_RUN` beside `STATE`
- `engine/tests/test_desk.py`
  Skip the deploy-lock test inside a run, as `tests/test_engine_install.py` does for `ps`

Totals: 0 new, 4 modified, 0 deleted
