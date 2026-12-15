# REVIEW.md template

Used by `design-task` and `review-design`. A two-minute read for the person who approves the design: what changes and
why. It sits next to `design.md` in the task's design folder (the folder `factory task design-path KEY` prints).

## Format rules

- Bullets, not paragraphs. Plain language, as to a smart colleague who has not read the design.
- Promises that change are bullets, one per ADDED, MODIFIED or REMOVED requirement, in the person's words, with no slugs
  and no test names: the approver approves promises, not code.
- No tables, no code blocks, no checklists, no test lists: those live in `design.md`.
- No bold around code paths (it renders as literal asterisks on some viewers): a path in backticks as a bullet, its
  description indented on the next line.

## Sections

```markdown
# Review: #{key} — {Task Name}

**Design:** [design.md](design.md)

## What This Does

One sentence: the capability this adds or the problem it fixes.

- The core change in plain terms
- The secondary change, if any
- How the user or the system benefits

## Data Changes

> Leave this section out when nothing stored changes.

- `store_or_table`
  Add field `x` (type). Needed because...

## New Files

- `path/to/new_file`
  Does X because nothing existing covers Y.

## Modified Files

- `path/to/existing_file`
  Change function_name() to ... Because...

Totals: N new, M modified

## Promises That Change

> Only for repos with a specs folder (`factory config` shows `[specs] dir`, and the folder exists); leave this
> section out otherwise, and when no promise changes.

- Added: the new promise in plain words.
- Changed: the promise as it will read, and what it said before.
- Removed: the promise that goes, and why.

## Key Decisions

> Only choices a reasonable person would question; one to three. Leave out if none.

- Why X instead of Y? Because X does Z and Y would need W.

## Open Questions

> Only the unresolved ones from the design, each with the recommended answer. Leave out if none.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
```

If the task is split into sub-tasks, one REVIEW.md in the parent's folder covers the whole scope, its approval covers
every sub-task, and it gets a `## Sub-Tasks` section after "What This Does" (one bullet per sub-task: key, what it
delivers, what it depends on); group the file bullets by sub-task key.
