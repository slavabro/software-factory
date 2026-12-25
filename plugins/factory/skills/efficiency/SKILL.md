---
name: efficiency
description: Finds where agent sessions, factory runs and an app's own model calls waste tokens or repeat work — scans the transcripts and runtime usage, samples the worst sessions, and turns each pattern into a concrete fix (skill line, hook, CLAUDE.md change, script, model switch, cache) filed as a task or a small factory PR. Use when asked to review token spend, session efficiency or agent waste, or when a scheduled factory efficiency run starts.
argument-hint: "[--since 7d] [--all] [--report-only]"
metadata:
  department: upkeep
---

# Efficiency

You find waste and turn it into fixes. Everything repo-specific comes from `.factory.toml` (`factory config`,
section `[efficiency]`); the detectors, their thresholds and the cost model are in `sfactory/efficiency.py` and
the spec `docs/tasks/F-32-efficiency-scout.md` in the solo repo. An unattended run sets `$FACTORY_BRANCH`
and `$FACTORY_REPORT` (`.factory-run/report.md`, git-ignored). Arguments: `$ARGUMENTS` (`--report-only` = sections 1–3 and the report, nothing filed).

**Privacy.** Transcripts hold private data. Work from `factory efficiency scan` and `factory efficiency show`, which
carry only metrics, ids, paths, tool and command names. Never open a transcript JSONL, and never put prompt text,
file contents or tool output in a task, PR, commit or report.

## 1. The patterns

Code has scanned and grouped: your input `patterns` (by hand, `factory step efficiency-patterns` writes
`patterns.md` where you run it; `factory efficiency scan --json` is the raw scan). Each pattern is one department
(the owner of the skills, agents and runs its fix changes) and one detector, ranked by the machine time at stake (an upper
bound: findings overlap; its class of time lost beside it) and then by how often it recurs, with its $ shown but
never ranked by, at most `[efficiency] max_tasks` (the rest listed, one line each, for the next run). Each carries the paths or
commands behind it, its typical fix and the timeline of its worst session; a scan error (a failing `runtime_usage`
command) is a pattern of its own. `Direct` is the principal's own sessions: its fixes go to CLAUDE.md, hooks and
defaults, or to declaring an owner for the skills it ran. These are facts: don't scan, group or rank again.

## 2. Confirm the cause

From the worst session's timeline, confirm the cause: what came before the repeat, what the big result was, what
the user corrected after. Another session of the pattern: `factory efficiency show <session>`. A pattern that is
two causes is two fixes. For `base-context` run `skillcheck --strict <repo>` and compare skill sizes with the skills
the finding lists as used. For `user-correction`, the timestamp and category point at the turn.

## 3. State the fix

Start from the pattern's typical fix and make it exact: the line, the hook, the config key, where it goes, the
owning department, the evidence (findings, sessions, $) and the expected saving.

## 4. File

- A fix in the factory itself (a skill, hook, check or default here): a small PR on `$FACTORY_BRANCH-<slug>`,
  opened with `factory step open-pr --branch $FACTORY_BRANCH-<slug> --title "…" --body-file <file>`.
- Anything else: a task. Do not run `factory task new` or `factory task exists`: your box cannot write the task store. Keep the tasks in `tasks.json` in the folder for kept files: `{"tasks": [{"title", "body", "priority": "P2"}]}`, or `{"tasks": []}` when there are none; the flow's `file-tasks` step files them, not again under a title already open.
- Never merge, never push the default branch.

## 5. Report

Write the digest to `$FACTORY_REPORT` (never `git add` it) and print it last: the window and totals, then per
department the top patterns with the time and $ at stake and the fix filed for each (link), corrections worth a rule, and what was left for next run.
Plain words; no colour-only signals.
