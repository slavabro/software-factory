# Eval cases: a real agent with the factory's skills

What a stand-in agent cannot prove: that a real agent, given a skill the way a flow step gives it, ends with the step's
result (`{"status": "done"}`, or `{"status": "blocked", "question": "..."}`, sfactory/agentresult.py `SCHEMA`) and
says blocked when it should, instead of guessing or leaving a file unwritten. The `quick-change-`, `draft-task-`,
`complete-feature-`, `implement-feature-` and `support-` cases are each taken from a failure of the week of 15 to 22 Dec
(docs/designs/delivery-flow.md; the plan's item 11). The `design-task-` case checks that the design is written where
`factory task design-path` says and no copy is kept in the folder for kept files. The `magic-value-design-` cases run
`lens-practice` with the principles practice on the two excerpts of its own fixture
(`skills/practice-principles/references/fixture.md`): it marks `principles.no-magic-values` blocking in the one that
polls where an event exists, and flags no magic value in the one that waits on the event.

Every case is a paid run of `claude plugin eval` (docs: code.claude.com/docs/en/plugin-evals), so none runs in CI.
They are the `evals` test tier in `.factory.toml`: a change to a skill, a flow or a block runs them on the engine's
machine, and the full test suite flow runs them with every tier. By hand, run that tier's command from the repo root
(it is the one owner of the flags; add `--case '<glob>'` for one case).

How a case stands in for a step:
- The prompt is the step's own: the skill's slash command and the task key, then what the engine tells every agent
  step (`sfactory/flow.py` `context`: the inputs, where to keep files, the files the step must make).
- `factory` is not on the run's machine, so the prompt carries what `factory task show` (or `factory practices show`)
  would print.
- A real step runs with `FACTORY_RUN` set, and a skill reads it to know no one can answer. A case cannot set it (the
  eval's `env` passes only `EVAL_*` names) and most grant no `Bash` to read it, so a case whose skill keys on it says
  in the prompt what `env` would print: `FACTORY_RUN=...` (the `design-task-` and `magic-value-design-` cases).
- The engine asks for the result through the client's structured output (`--json-schema`); an eval run cannot pass
  that flag, so `append_system_prompt` gives the same schema's words and asks for it on the reply's last line, which
  is how the engine reads a client without structured output (agentresult `text`). tests/test_evals.py keeps the
  words the same as `SCHEMA`'s.
- `scaffold.sh` makes the repo the step works in; it runs only with `--scaffold`. A case built on a practice's
  fixture reads the excerpt from that file in the plugin, found from the scaffold's own path, so the fixture is the one
  source, and the scaffold stops when it cannot find it. The scaffold also writes the repo facts the fixture takes as
  given, which a reviewer checks the excerpt against: for the principles fixture, the support flow with its
  `run.failed` event (and its `cause`), its L1 operation list and its escalation to the project's owner, the run log
  that owns each failure and its cause, and the dispatch flow that owns the queue of runs to start (`docs/flows/`,
  written by the poll case's scaffold, which the clean case runs with its excerpt's heading). These facts say no more
  than the excerpts assume: a fact the clean excerpt would have to work around (an operation like the one it adds, a
  count) is a finding against it.
- A case that says a lens found nothing grades only what it claims (no blocking finding, no magic-value finding), and
  that the lens reported (its `Looked at:` line). tests/test_evals.py runs these hand-written graders on sample
  reports, a finding and a clean one.
- A grader asserts a file's absence with `file_exists` and `exists: false` (the design-task case: no `design.md` in
  the kept folder).

`results/` is each run's output and is not kept.
