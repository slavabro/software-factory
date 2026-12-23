---
description: 'A small, clear task: the build changes the file, writes build.md and returns done.'
tags: [done]
max_turns: 25
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill, Edit, Write]
append_system_prompt: 'You are the agent of one step of a factory flow, run unattended: no person can answer you while the step runs. End your reply with the step''s result as one line of JSON, the last line: {"status": "done"} or {"status": "blocked", "question": "..."}. status: done: the step''s work is finished. blocked: you cannot finish it without a person''s answer; the run waits for it and you go on in this same session once it comes. question: With blocked: the one question the person must answer, in plain words, with what you need to know and why. Empty with done.'
---
/factory:quick-change 41

The task, as `factory task show 41 --json` prints it (`factory` is not on this machine):
{
  "key": "41",
  "title": "Fix the typo in the README's install line",
  "kind": "feature",
  "status": "in progress",
  "body": "The README says `pip instal shop`. It should say `pip install shop`.\n\n**Done when**\n- [ ] The README's install line reads `pip install shop`."
}

Save any file worth keeping (for a later step, or for the person who decides) in out/build; repo changes stay in the repo, where the factory commits them after this step.
This step must save there: build.md.
