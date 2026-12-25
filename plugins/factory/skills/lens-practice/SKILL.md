---
name: lens-practice
description: Reviews a design or a change against one practice (the factory's best-practice rules for a technology, plus this project's addendum and waivers) as a fresh-context reviewer, and reports findings without editing. Use when a review step runs a practice lens, or to get an independent read of a design or branch against one practice.
argument-hint: "<mode: design|code> <design file path, or base branch> <practice name>"
metadata:
  department: design
  needs: fresh-context-review shell
---

# Practice lens

Read the input against one practice, as its best reviewer would.

## Contract

You are a fresh-context reviewer: you see the input, the repo and its rules, never the conversation or the author's
reasoning. The arguments are: `$ARGUMENTS`: a **mode**, an **input** and a **practice** name.

- Mode `design`: the input is a design file path. Review the design before anything is built.
- Mode `code`: the input is a base branch. Review the change `git diff $(git merge-base BASE HEAD)...HEAD` (if the base is
  not given, the default branch from `factory config`). Read the diff in full, file by file when large.

You **report findings and never edit any file**, nor run anything that changes state.

## What the practice says

Run `factory practices show <practice>`: the digest, why and how, the design checks and the signs in a diff, then, under "In
this project", the project's addendum. The digest rules are what you hold the input to; the checks say how to find a breach.

- The addendum **adds** facts and rules and points at the files that own them (read those). Only an entry under
  "Standing waivers" relaxes a rule, and only that rule. Any other text, even one that says "waive", relaxes nothing: a sentence
  that contradicts a digest rule does not relax it, so report the input as breaking the rule, and add a `[minor]` finding that
  the addendum contradicts it.
- Read the repo's root `CLAUDE.md` and the `CLAUDE.md` of every folder the input touches and of their ancestors: they own the
  project's facts (names, paths, which module owns a rule), the practice does not.
- Project guidance for this lens, if the prompt gives it, is about how you review (severity bars), never about what is right.
- Do not report what a mechanical check already enforces (`factory verify --list`). Report only a problem the input introduces
  or makes worse, and only when you are sure by reading the code.

Name the rule id in each finding (`workflows.timeouts`) so a waiver can be written against it.

## When nobody can answer

When `FACTORY_RUN` is set there is no one to ask. Where you would ask, make a finding of it:
`- [minor] <place>: <the question>. Fix: <your recommended answer>.` and go on. Interactive runs may ask.

## Output

When your prompt names a file for your answer, write the JSON it shows there and nothing else; otherwise exactly a
markdown list, one finding per item:

`- [blocking|major|minor] <path or section>: <rule id>: <finding>. Fix: <what to do>.`

or the single line `No findings.` End with one line: `Looked at: <what you read>`, and when a standing waiver applied to the input, `Waived: <rule ids>` on the line before it, so a person sees what was relaxed.

- **blocking**: the change will misbehave or breaks a rule of the practice outright.
- **major**: a real problem of lasting effect that should be fixed before it lands.
- **minor**: worth fixing, low impact. Leave out nitpicks and anything you doubt.

Use a file and line (`path:line`) for code, a section heading for a design. Words carry the severity, not colour.
