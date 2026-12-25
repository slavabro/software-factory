# Eval cases: a real agent with the factory's skills

What a stand-in agent cannot prove: that a real agent, given a skill the way a flow step gives it, ends with the step's
result (`{"status": "done"}`, or `{"status": "blocked", "question": "..."}`, sfactory/agentresult.py `SCHEMA`) and
says blocked when it should, instead of guessing or leaving a file unwritten. The `quick-change-`, `draft-task-`,
`complete-feature-`, `implement-feature-` and `support-` cases are each taken from a failure of the week of 15 to 22 Dec
(docs/designs/delivery-flow.md; the plan's item 11). The `review-gate-` cases stand in for the flow's review gate
(`/factory:review-code --gate`): every lens it chose has a verdict in `review.json`, and the gate changes nothing. The
`design-task-` case checks that the design is written where `factory task design-path` says and no copy is kept in the
folder for kept files. The `magic-value-` cases hold the lenses to `principles.no-magic-values`: a diff or a design that
polls where an event exists is flagged, and one that waits on the event is not.

Every case is a paid run of `claude plugin eval` (docs: code.claude.com/docs/en/plugin-evals), so none runs in CI.
They are the `evals` test tier in `.factory.toml`: a change to a skill, a flow or a block runs them on the engine's
machine, and the full test suite flow runs them with every tier. By hand, from the repo root:

    claude plugin eval plugins/factory --trust-plugin --scaffold --ablation none --runs 1 --model sonnet \
      --allow-tools Bash Write Edit --no-publish --max-cost-usd 5

How a case stands in for a step:
- The prompt is the step's own: the skill's slash command and the task key, then what the engine tells every agent
  step (`sfactory/flow.py` `context`: the inputs, where to keep files, the files the step must make).
- `factory` is not on the run's machine, so the prompt carries what `factory task show` would print, and a gate's
  prompt what `factory config` and `factory lenses --changed --base main --json` would print (the lenses it runs).
- The engine asks for the result through the client's structured output (`--json-schema`); an eval run cannot pass
  that flag, so `append_system_prompt` gives the same schema's words and asks for it on the reply's last line, which
  is how the engine reads a client without structured output (agentresult `text`). tests/test_evals.py keeps the
  words the same as `SCHEMA`'s.
- `scaffold.sh` makes the repo the step works in; it runs only with `--scaffold`. A gate's scaffold also makes a bare
  clone beside it as `origin`, so the skill's `git fetch origin main` and merge-base work as they do in a flow; the gate
  runs git, hence `Bash` among the granted tools.
- A grader asserts a file's absence with `file_exists` and `exists: false` (the design-task case: no `design.md` in
  the kept folder).

`results/` is each run's output and is not kept.
