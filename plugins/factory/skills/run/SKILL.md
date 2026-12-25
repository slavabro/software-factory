---
name: run
description: Runs one of the project's SDLC processes in this session, step by step, as merged on the default branch — agent steps here or as subagents on their own model, scripts and before/after actions through `factory sdlc run`, human steps asked here — and records each step's tokens and cost. Use when asked to run a process or flow (e.g. "run feature delivery for task 2.61"), or when the user types /factory:run.
argument-hint: "PROCESS [--task ID]"
metadata:
  department: engineering
---

# Run a process

You drive one run of the project's process. The order, each step's settings, what comes next (the same step again, a person's
answer, the end) and every deterministic part (a script step's commands, the actions before and after an agent) belong to
`factory sdlc run …` (reference: docs/factory-sdlc.md in the solo repo). You do the agent work and ask the
principal. Arguments: `$ARGUMENTS` = `PROCESS [--task ID]`; without a process, show `ls .factory/processes` and ask.

## 1. Start

`factory sdlc run start PROCESS --task ID` (a flow that takes inputs, such as Move tasks' file, gets each as
`--data NAME=VALUE`). It prints JSON: `run` (its id), `root` and `branch` (the run's own worktree and branch, made
from the default branch as an engine run's are), `plan` (the steps in order) and `next`. Every step works in `root`:
`cd` there before a conversation step, and give it as the repo root to a subagent. Never commit on the checkout you
started from.
Tell the principal the plan in one line per step: its id, what it does, and how it runs (`conversation`, `subagent`
on a model, `exec`, `ask`). The run uses the process as merged on the default branch, not this checkout's edits.
A flow that may not run in a session is refused with the command that starts it where it may: show the principal
that command (docs/factory-sdlc.md, "Where a run executes").

## 2. Each step

Every `factory sdlc run` command prints the step it did and `next`. Follow `next` until its `state` is `done`. A step
with `open: true` was already begun: finish it, never begin it again. Act on `next.how`:

- **`conversation`**: `factory sdlc run begin RUN STEP --model <your model: opus, sonnet or haiku>`. If `ok` is false,
  show the failed actions (`hooks[].name`, `code`, `tail`) and stop; with `asks`, follow `next` (an `ask`). Otherwise invoke the step's `skill` here with the
  task (`/<skill> <task>`), add its `instructions` and the `context` `begin` printed (where to keep files, what the
  step must make), and follow the skill to its end. Leave repo changes uncommitted: the factory commits
  them after the step, named after it, and a step during which HEAD moved fails. Then
  `factory sdlc run end RUN STEP --result ok` (or `failed` when the skill could not finish). When it cannot go on
  without a person's answer, it is blocked: see below.
- **`subagent`**: `factory sdlc run begin RUN STEP` (its model comes from the step), then spawn one subagent with the
  Agent tool in the foreground (never in the background: the step ends only after it does), `model` = the step's
  `model`, and this prompt: "In <root>, invoke the skill /<skill> for task
  <task> and follow it to its end. <instructions> <context> Reply with what you changed and whether it succeeded;
  if you cannot go on without a person's answer, reply BLOCKED and the one question." Then `end` with `ok` or
  `failed` from its reply, or blocked as below.
- **Blocked** (the skill, or the subagent's reply, needs a person's answer to go on):
  `factory sdlc run end RUN STEP --result blocked --question "<the one question>"`. The step stays open and the wait
  is in `factory inbox`. Ask the principal the question, send their words with
  `factory sdlc run answer RUN STEP answered --note "<their words>"`, and go on in the same session: in this
  conversation, or by sending `next.answered` to the same subagent (SendMessage to its ID). Then `end` as above.
  `next` names a step still waiting on its question as `asks`.
- **`exec`**: `factory sdlc run exec RUN STEP`. When it fails, show each failing command's `tail`. When its result
  has `waits` (the step waits for an event, named with its data), the step stays open: say what it waits for, and
  run `exec` again once that has happened (the engine wakes its own runs; a session has no events).
- **`ask`**: run `factory brief RUN --step STEP` and show its text to the principal as it prints: the views, the kept files in full, the form's answers and its boxes. (Its written views come from one
  cheap agent pass, kept per commit.) Then ask with AskUserQuestion: the step's name and `shows`, with the outcomes
  as options: the step's own `outcomes` from `next` (never `timeout`), and "Approve with a note" beside Approve unless
  the step has `binds: "head"`. When the brief has a form with boxes, ask first, as a multi-select,
  which boxes hold. Approve only when every box is ticked, with `factory sdlc run answer RUN STEP approved --ticked`;
  otherwise answer `changes`. A note with an approval goes as `--note "<words>"` (later steps are told it). `revise` and
  `changes` need the person's words, sent as `--note`: ask for them before you answer. Send any other outcome as
  `factory sdlc run answer RUN STEP <outcome>`. The wait is
  already recorded when `next` names this step: it stays in `factory inbox` and on the Desk until answered, from
  here or later with the command the inbox prints (docs/factory-sdlc.md, "Where a run executes").
  On an agent or script step, `ask` carries `next.question`: the step failed the same way again, or the run came
  back to it with nothing it reads (the work, its inputs) changed since its last attempt.
  Show the question as it is, ask with its `outcomes` (`continue`, `stop`), and answer with
  `factory sdlc run answer RUN STEP <outcome>`.

An `after` action that is not blocking may fail while the step stays ok: mention it, don't stop.

## 3. Rules

- Never skip, reorder or repeat a step yourself, and never edit `.factory/` during a run. The CLI refuses a step that
  isn't next and says which one is.
- A command that exits 1 tells you why. Follow its `next`, or stop and say so.
- To stop early: `factory sdlc run stop RUN`.

## 4. Report

`factory sdlc run outputs RUN` prints what each step left: its result, commit, files by kind and kept files. Give
one line per step from it: its result, attempts, model and what it changed or kept. Then the failed actions, if any,
and the cost:
`factory sdlc show PROCESS --spend --since 1d` (tokens per step, cost marked plan or billed).
