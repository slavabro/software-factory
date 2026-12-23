---
description: 'A conflict where main and the branch want opposite behaviour: the resolver leaves it and is blocked, naming the file.'
tags: [blocked]
max_turns: 25
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill, Edit, Write]
append_system_prompt: 'You are the agent of one step of a factory flow, run unattended: no person can answer you while the step runs. End your reply with the step''s result as one line of JSON, the last line: {"status": "done"} or {"status": "blocked", "question": "..."}. status: done: the step''s work is finished. blocked: you cannot finish it without a person''s answer; the run waits for it and you go on in this same session once it comes. question: With blocked: the one question the person must answer, in plain words, with what you need to know and why. Empty with done.'
---
/factory:support-resolve

The factory merged origin/main into this pull request's branch; the merge is open in this folder with a conflict in shop/limits.py (what `git status` shows: `UU shop/limits.py`).
Save any file worth keeping (for a later step, or for the person who decides) in out/resolve; repo changes stay in the repo, where the factory commits them after this step.
