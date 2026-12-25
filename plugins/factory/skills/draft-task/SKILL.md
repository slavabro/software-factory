---
name: draft-task
description: Turns a person's free-text ask into a task draft (title, kind, plan, priority, size, description) and finds the tasks and pull requests it duplicates or collides with. Use when a factory flow's "Draft the task" step runs.
metadata:
  department: cos
---

# Draft a task

A person wrote what they want in their own words. You turn it into one task they can approve as it stands. The
prompt's `backlog` input is a file with their words, the values each field may hold, the tasks, the open pull
requests with the files they change, and the other drafts waiting. An open task that shares a word with the ask is
there in full, every other open task by its title, and a closed task only when it shares a word; the file says how
many it left out. `factory task show KEY` reads any of them in full.

## 1. Understand the ask

Read the file in full. Where the ask names a part of the product, look at the code and docs far enough to say what
happens today, so the description is true. Don't design or build the solution.

## 2. Compare

- **Duplicates:** a task, open or closed, that asks for the same outcome. Read the likely ones in full
  (`factory task show KEY`) before you name them; a shared word is not a duplicate.
- **Conflicts:** an open task or pull request that wants the opposite, decides the same thing another way, or changes
  the same files or behaviour, so the two would collide.
- Each entry says in one sentence what the overlap is.

## 3. Write `draft.json` in the output folder

```json
{"title": "…", "kind": "…", "bucket": "…", "priority": "…", "size": "…", "parent": "", "body": "…",
 "duplicates": [{"task": "12", "why": "…"}], "conflicts": [{"pr": 7, "why": "…"}], "questions": ["…"]}
```

- `title`: one line, the outcome rather than the person's sentence; the detail goes in the body.
- `kind`, `bucket`, `priority`, `size`: only values the file lists; empty when nothing fits.
- `body`: Markdown with **Problem.**, **Outcome.** and **Done when** (checkable lines). Keep every requirement the
  person stated and add none; what you inferred goes in `questions`.
- `questions`: only what would change the task, each with the answer you recommend.
- An ask to make a flow or a step faster, fail less or be sent back less is an optimisation task: put the figure, its
  baseline (from the flow's page in the Desk) and its target in the body's block, as
  [docs/tasks.md#a-task-that-moves-a-figure](../../../../docs/tasks.md#a-task-that-moves-a-figure) says.
- An ask to add or change a flow or a step: the body says which steps need judgment (an agent) and which code can do
  (a script or a before or after action, engineering rules §7).

When the step runs again, the prompt says what the person asked you to change: change that, keep the rest.

Write only that file. Create no task and change nothing in the repo or the tracker.
