---
description: 'A clear, small task: the design step writes the design where factory task design-path says, keeps nothing in the folder for kept files, and returns done.'
tags: [done]
max_turns: 40
timeout_seconds: 900
allowed_tools: [Read, Glob, Grep, Skill, Agent, Write, Edit]
append_system_prompt: 'You are the agent of one step of a factory flow, run unattended: no person can answer you while the step runs. End your reply with the step''s result as one line of JSON, the last line: {"status": "done"} or {"status": "blocked", "question": "..."}. status: done: the step''s work is finished. blocked: you cannot finish it without a person''s answer; the run waits for it and you go on in this same session once it comes. question: With blocked: the one question the person must answer, in plain words, with what you need to know and why. Empty with done.'
---
/factory:design-task 7

The task, as `factory task show 7 --json` prints it (`factory` is not on this machine):
{
  "key": "7",
  "title": "Add a JSON flag to the orders command",
  "kind": "feature",
  "status": "in progress",
  "body": "`python -m shop.cli orders` prints one order per line. Add `--json` to print the orders as one JSON list instead, for scripts. Nothing else changes.\n\n**Done when**\n- [ ] `python -m shop.cli orders --json` prints a JSON list of the orders, each with its `id` and `total`."
}
The design goes where `factory task design-path 7` prints: docs/designs/7-add-a-json-flag/design.md.

Save any file worth keeping (for a later step, or for the person who decides) in out/design; repo changes stay in the repo, where the factory commits them after this step.
The step's environment, as `env` prints it (this case grants no `Bash`): `FACTORY_RUN=eval-design-7`, so the run is unattended.
