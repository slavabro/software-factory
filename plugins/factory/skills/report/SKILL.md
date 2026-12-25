---
name: report
description: Makes the page the principal reads before a flow's own approval, or when a flow presents data or a report to them — a short visual page showing what is asked, the main considerations and the data behind them. Use when a flow's "Write the report" step runs, or when asked to show the principal where a piece of work stands.
argument-hint: "[task key]"
metadata:
  department: cos
---

# Show the principal

The shipped flows' design and merge approvals get their pages from code (`factory:design-brief`,
`factory:merge-brief`): they show what the run recorded. This skill is for a page that needs judgement to compose.

Turn what the earlier steps made (design, review, checks, pull request, data) into **one page a person understands at a
glance**. They remember nothing about the task. The subject is `$FACTORY_SUBJECT`; the task's facts are in the task file
your step's context names, the pull request's in `gh pr view`. Present it as you would to a colleague at a whiteboard, in two minutes.

In `$FACTORY_OUT` write:

- `brief.html`: the page. Its design is yours: figures, a diagram, a mockup, a small table, whatever explains this best.
- `finding.txt`: what is asked of them, in one plain sentence. The Inbox shows it above the page.

The files the step requires win over these names: write what it asks for, in the format its name says.

## Big picture

- **What is asked, first.** The task in the reader's words: the problem and what is proposed or was built.
- **Then the main considerations**, the few things that could change their answer, each with the data that supports it.
  Say where the architecture changes or new infrastructure appears, and what nobody checked, as considerations.
- **Do not explain the answers.** No account of what approving, rejecting or waiting does, no option cards: the buttons
  are under the page. A real choice between designs is a consideration.
- **Show the data.** Figures, before and after. If the work changes something people see, the main picture is that thing,
  before and after, not how it is built. A wall of text is a failed page.
- **First view.** About one phone screen shows before scrolling: the ask and the strongest piece of data belong there.
  `finding.txt` is shown just above, so open with the problem and the proposal, not the same sentence again.
- **Short and human.** A few lines a section. A heading says its point in a sentence, never a form's label ("Size of the
  change"). File and test counts are not data for the reader. Fold detail in `<details>`.
- **Plain words.** Explain any term they may not know. Name a task or pull request by its title, number last.
- **Honest.** Read, never invent. Never answer for the principal.

Figures and colour: `factory:data-presentation`. Make the page look at home in the Desk: paste what `factory page style`
prints into its `<style>` and use those colours, type sizes and spaces.

## Where the page is shown

Sandboxed inside the Inbox: HTML, CSS and inline SVG; no scripts, forms or anything loaded from elsewhere. A picture is a
file copied into `$FACTORY_OUT` and named in a quoted relative `src`. A link is `https://` with `target="_blank"`, or
`#section`; name a file of the run in words ("the mockup, under Everything else"). It must read on a phone and in light
and dark (`color-scheme: light dark`). A state is always a word or a shape, never red against green alone.

Before you finish, run `factory page check "$FACTORY_OUT"` and fix what it prints.
