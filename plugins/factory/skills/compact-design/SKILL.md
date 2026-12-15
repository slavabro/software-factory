---
name: compact-design
description: Cuts a reviewed design file to what the build needs: keeps the files table, every code example, constraints, tests, checklist and acceptance criteria, and drops rationale, alternatives and resolved questions. Use after review-design and before the build, or when a flow's compact step runs.
argument-hint: <task key or design file path>
metadata:
  department: design
  needs: shell file-edit
---

# Compact a design

Strip a design to what the build agent needs, so it reads less and nothing it needs is lost. The design carries
review artifacts, rationale, alternatives and resolved questions by now; the build needs none of them. The design's task key is the first word of
`$ARGUMENTS`; the rest of the prompt is context.

Follow the repo's rules and the project's guidance for this stage if it is given below or in
`<sdlc dir>/guidance/compact-design.md`.

## Boundaries

Write only the design file. Never edit the project's rules: not its skills folders, `.factory.toml` or the SDLC
folder (`.factory/`).

## 1. Find the design

- A path (contains `/` or ends `.md`): use it.
- A task key (`212` or `#212`): `factory task design-path KEY` prints the file. Print it, never build the path
  yourself.

If there is no such file, say so and stop. Read it in full and count its lines (the "before").

A parent overview (a sub-task table and no checklist of its own) is already lean: do not compact it. List its
sub-task design files and say each is to be compacted on its own.

## When nobody can answer

When the environment variable `FACTORY_RUN` is set the run is unattended: no one answers. Where this skill would ask
which design to compact, or whether a doubtful section can go, keep the section, add under `## Open Questions` the
line `- [ ] question. Recommended: answer, because reason.`, and go on. Interactive runs (`FACTORY_RUN` unset) may ask.

## 2. Keep or remove

**Keep, whole** (tighten prose only):

| Section | Why the build needs it |
|---|---|
| Title and `**Design:**` line | identity of the design |
| Description | context |
| Files to Create/Modify table | bounds what may be touched |
| Technical Design: architecture, data flow, components | what to build |
| Code Examples, all of them, complete | they are the specification: never trim |
| Constraints & Verification | guards against drift |
| Testing Approach table | what tests to write |
| Implementation Checklist | the ordered work |
| Acceptance Criteria | the check at the end |
| Capability changes (only when the design has it) | the promises the build must change in `specs/` |
| Open Questions: unresolved `- [ ]` only | blockers the build must handle |

**Remove:**

- user stories, use cases and product-design prose;
- alternatives considered and "why X over Y" paragraphs (the choice is in the code);
- resolved questions (`- [x]`);
- extensibility and pattern-alignment tables, and sections about other tasks;
- review history and revision notes;
- explanations that repeat what a code example shows, or the same idea in two sections (keep the more precise).

## 3. Rewrite the file in place

- **Header:** keep the title and `**Design:**` line as they are. Do not add the task's fields (status, priority,
  dates): they live on the task.
- **Prose:** Description at most three sentences. Technical Design introductions at most two or three sentences per
  subsection: state what X is, not why it was chosen. Decision tables keep `Decision | Choice` and either drop the
  rationale column or cut each to under ten words. Cut "this follows the pattern of..." sentences.
- **Code examples:** never remove, truncate or replace one with `...` or "as above". Remove only inline comments that
  explain why rather than what. A long data listing that repeats one pattern may be cut to two or three
  representative entries with a comment saying how many follow, unless that file is itself the deliverable.
- **Structure:** drop empty or placeholder sections, fold single-item subsections into their parent, drop rules
  between subsections (keep major section dividers), drop numbering that adds nothing.
- **Open Questions:** delete resolved items; keep unresolved ones; if none remain, drop the section.
- **Compatibility language:** the design is for the end state, so delete "keep the old interface alongside",
  "re-export from the old place", "deprecated" markers and "legacy" mentions, and turn "add X alongside Y" into
  "replace Y with X" where X supersedes Y. Keep every data-migration step: a migration is not compatibility code.

## 4. Check the result

1. The Files table has the same rows.
2. The number of code blocks is the same.
3. The checklist has the same items (wording may be tighter).
4. The acceptance criteria are the same in number.
5. No section refers to a section you removed.

Fix any failure before you report.

## 5. Report

Print:

```
Compacted: #KEY, task name
File: path
Before: N lines
After:  M lines (P% fewer)
Kept: Files table (n rows), code examples (n), checklist items (n), acceptance criteria (n), unresolved questions (n)
Removed: the names of the removed sections
```

Name any sibling design files in the same folder that were not compacted (for example a backend or frontend design),
and say each needs its own run.
