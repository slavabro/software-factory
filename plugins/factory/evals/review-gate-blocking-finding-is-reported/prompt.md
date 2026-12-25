---
description: 'The review gate on a branch with one blocking defect: every lens reports a verdict in review.json, the blocking finding is in it, and the gate changes nothing.'
tags: [done]
max_turns: 40
timeout_seconds: 900
allowed_tools: [Read, Glob, Grep, Skill, Agent, Bash, Write]
append_system_prompt: 'You are the agent of one step of a factory flow, run unattended: no person can answer you while the step runs. End your reply with the step''s result as one line of JSON, the last line: {"status": "done"} or {"status": "blocked", "question": "..."}. status: done: the step''s work is finished. blocked: you cannot finish it without a person''s answer; the run waits for it and you go on in this same session once it comes. question: With blocked: the one question the person must answer, in plain words, with what you need to know and why. Empty with done.'
---
/factory:review-code --gate

`factory` is not on this machine. `factory config` prints `default branch: main`. `factory lenses --changed --base main --json` prints:
{"complete": true, "lenses": [{"name": "code", "skill": "factory:lens-code", "modes": ["code"], "why": "any code change", "guidance": ""}, {"name": "architect", "skill": "factory:lens-architect", "modes": ["code"], "why": "any code change", "guidance": ""}], "skipped": []}

Save any file worth keeping (for a later step, or for the person who decides) in out/review; repo changes stay in the repo, where the factory commits them after this step.
This step must save there: review.json.
