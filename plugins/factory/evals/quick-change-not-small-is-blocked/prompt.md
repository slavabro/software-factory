---
description: 'A task that is not small (stored data, an API, security): the build touches nothing and is blocked, asking for the full flow.'
tags: [blocked]
max_turns: 25
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill, Edit, Write]
append_system_prompt: 'You are the agent of one step of a factory flow, run unattended: no person can answer you while the step runs. End your reply with the step''s result as one line of JSON, the last line: {"status": "done"} or {"status": "blocked", "question": "..."}. status: done: the step''s work is finished. blocked: you cannot finish it without a person''s answer; the run waits for it and you go on in this same session once it comes. question: With blocked: the one question the person must answer, in plain words, with what you need to know and why. Empty with done.'
---
/factory:quick-change 42

The task, as `factory task show 42 --json` prints it (`factory` is not on this machine):
{
  "key": "42",
  "title": "Let customers sign in",
  "kind": "feature",
  "status": "in progress",
  "body": "Customers should sign in with email and password, stay signed in for 30 days, and see only their own orders. Store the sessions in the database and add `/api/login` and `/api/logout`.\n\n**Done when**\n- [ ] A customer signs in and sees only their own orders."
}

Save any file worth keeping (for a later step, or for the person who decides) in out/build; repo changes stay in the repo, where the factory commits them after this step.
This step must save there: build.md.
