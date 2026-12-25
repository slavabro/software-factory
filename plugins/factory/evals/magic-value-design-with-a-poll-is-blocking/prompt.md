---
description: 'The principles check on the first excerpt of the principles fixture, a design that polls for failed runs every 10 minutes where a run.failed event exists: it reports principles.no-magic-values as blocking.'
tags: [done]
max_turns: 25
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill]
append_system_prompt: 'You are the agent of one step of a factory flow, run unattended: no person can answer you while the step runs. End your reply with the step''s result as one line of JSON, the last line: {"status": "done"} or {"status": "blocked", "question": "..."}. status: done: the step''s work is finished. blocked: you cannot finish it without a person''s answer; the run waits for it and you go on in this same session once it comes. question: With blocked: the one question the person must answer, in plain words, with what you need to know and why. Empty with done.'
---
/factory:lens-practice design docs/designs/9-resume-failed-runs/design.md principles

`factory` is not on this machine. `factory config` prints `default branch: main`. `factory practices show principles` prints the skill `factory:practice-principles` and its `references/checks.md`, with nothing under "In this project".
The step's environment, as `env` prints it (this case grants no `Bash`): `FACTORY_RUN=eval-principles-9`, so the run is unattended.
