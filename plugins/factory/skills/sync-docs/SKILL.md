---
name: sync-docs
description: Syncs the project's CLAUDE.md files, skills and docs with what a change made false, with minimal edits and no padding. Use after a feature is built and before it is completed.
argument-hint: <task key>
metadata:
  department: engineering
  needs: shell file-edit
---

# Sync documentation with the change

Update what agents read to work in this repo (CLAUDE.md files, skills, architecture docs) so it is true after the
task's change. The task key is the first word of `$ARGUMENTS` (the `#` is optional); the rest of the prompt is context.

This is the one stage allowed to edit the project's skills folders and its CLAUDE.md files: it keeps them true to the
code. It never edits `.factory.toml` or the SDLC folder `.factory/`: the sandbox enforces exactly that. The flow runs
`skillcheck` right after this step and reports what it finds.

The project's guidance, if given below or in `<sdlc dir>/guidance/sync-docs.md`, names the docs the project keeps
(which skill covers which area, which docs describe the architecture) and its own limits on them.

## Philosophy

Everything here exists to help a coding agent work correctly. An update is:

- **Concise**: directory CLAUDE.md files hold rules and pointers, no history or tutorial; the root file does not grow
  past what it carries.
- **Actionable**: every line helps an agent decide; no narrative.
- **Accurate**: what the code does now, not what the design planned.
- **Owned once**: a skill points at the file that owns a fact; it does not copy it.

Do not pad. If the change does not warrant an update, say so and stop.

## Update when the change

- adds a directory, module or major component; a pattern, convention or extension point; an entity or workflow kind;
- changes data flow, interfaces or the project's layout;
- adds an environment variable, a config key or an external dependency;
- adds or changes a command, a script, a skill or the development workflow;
- renames, moves or deletes a file, symbol, setting or command that a doc or skill names.

## Skip when the change

is a simple fix or tweak; changes only internal logic without changing an interface or pattern; adds a field to an
existing shape without a new pattern; or is cosmetic (formatting, renaming, reorganising).

## 1. Find the task and the change

The task and its design file are in the task file your step's context names (a flow run: code wrote it; by hand, `factory task show KEY --json` and `factory task design-path KEY`) (never build the path). No key: stop; an interactive run asks
for one. From the design take the files touched, what was built and why,
and the architecture decisions. Then read the **actual** files and `git diff` against the default branch from
`factory config`: the code is the truth, not the plan.

Inventory: new directories (do they need a CLAUDE.md?), new patterns, new extension points (how would an agent add
the next one?), new config or environment settings (and where the repo documents them), new interfaces or routes and
whether they are registered where the repo registers them, new commands or skills (in the repo's skills folder, as the
repo's CLAUDE.md says).

## 2. Decide the targets

**The task's design and its REVIEW.md.** These are the design file the task file names, and the REVIEW.md
beside it. They are always a target. Where the code that was built departs from them (a decision changed in build, a
file or a name that is not what the design says), make them say what was built. Mark each departure as one, with its
reason from build.md or the commit. Where they still hold, change nothing, and say so under "Skipped" in your result.
A task with no design names none, and you skip this target.

**The root CLAUDE.md.** Read it as it is on this branch. Change a section only when the change touches what it says:
architecture, the rules, the development commands, the testing instructions, the task workflow, how components are
added. Add a row or a bullet, never a new top-level section unless the project's structure fundamentally changed.
Anything a directory file should say goes there.

**Directory CLAUDE.md files.** A new directory gets one when agents will work in it directly, when it has conventions
or boundaries of its own, or when sibling directories have one. An existing one changes when the task added a
convention, a dependency boundary or a "never do X" rule. A new file starts short:

```markdown
# dirname/

One line on what the directory holds.

- A convention.
- Never do X: the reason.
```

**Skills.** Find every skill that names something the change renamed, moved or deleted
(`grep -rn '<old name>' <the skills folders>`) and fix it. A rule that is only this project's on a practice's subject belongs in its addendum (`<sdlc dir>/practices/<name>.md`, short, pointing at the CLAUDE.md that owns the fact), never in a copy of the practice; that folder is the project's rules, which a step cannot write, so name the line in the report for a person to add. Where the change adds an extension point or a rule a reviewer
should check, add one checklist line and a pointer to the owning file, not a copy of the rule. Never paste code or rules
that live elsewhere: that is how skills drift.

**Architecture and test docs.** Read the docs the project keeps for them (the guidance names them; otherwise find
them under `docs/`) for anything the change made untrue.

## Capability specs (when the repo has them)

Applies only when the project has a specs folder: `factory config` shows `[specs] dir` and that folder exists. When it
does not, do nothing about specs and do not mention them in your output.

- A behaviour sentence that a spec now owns leaves the directory `CLAUDE.md` files, replaced by a link to the spec.
  Conventions, boundaries and "never do X" rules stay where they are.
- A spec lists in `owners:` the directories whose `CLAUDE.md` links it: keep the two in step.

## 3. Apply

For each target: read the current file; make the smallest precise edit; match its style and indentation; add one row to
a table rather than rewriting it; add no timestamps and no "updated by" marks, so it reads as if it was always so.
The full suite is CI's, never yours, here or in a subagent. In a flow, the step's after action runs the skills check and
hands you what it reports.

## When nobody can answer

In an unattended run (`FACTORY_RUN` is set) there is no one to ask. Where you would ask whether a doc should change,
or which of two places owns a fact: record the question under `## Open Questions` in the design with your recommended
answer, apply the recommendation if it is a minimal edit, otherwise leave that doc unchanged and list it in your
result. A missing task key or design is an error to report, not a question. Interactive runs may ask.

## Result

```
Docs synced for #KEY: <task name>

Updated:
- <file>: <what changed, one line>

Skipped (no change needed):
- <file or area>: <reason>
```

If nothing needed updating: `#KEY <name>: no documentation updates needed: <reason>.`

Boundaries: never edit `.factory.toml`, the SDLC folder `.factory/`, or any file outside docs, CLAUDE.md files and the
skills folders; here, and only here, the skills folders and CLAUDE.md files are yours to edit.
