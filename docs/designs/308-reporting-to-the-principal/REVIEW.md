# Review: #308 — Reporting to the principal

**Design:** [design.md](design.md) · **Mockup:** [mockup.html](mockup.html), also a private page

## What This Does

Every piece of work gets one visual page, filled in as the work moves, with one link; a template is just one file you drop in.

- One page per task, mostly diagrams: where it is, how it works, where the time went, the proof, and your decision.
- A template is one HTML or Markdown file with a few placeholders. The factory ships one starter that serves every stage.
- Which file a piece of work gets is decided by its name (`failed.html`, `design.html`, then `default.html`). Nothing to configure.
- You add or change a template by dropping a file, or from the Desk, the API or the CLI. Each change is a reviewed pull request.

## Data Changes

- A report per task, kept with the run outputs, and a copy the Desk reads.
- New template files; nothing existing is rewritten.

## Promises that change

- You can open one link and see where a piece of work stands, what is proven and what you must decide, mostly in pictures.
- A decision never acts on one tap: you pick, see what it will do and cost, and confirm.
- Every item is named in words, with its number only as a tag.
- A template file cannot run code or load anything; a broken one never breaks a page.

## Risks

- A lot of new surface: a data model, a set of drawings, a template check, a templates page. It is built on the existing brief, templates and settings, in steps, tests first.
- Because layout is now free, pages can differ. The starter keeps the habit; a preview and a check catch mistakes.

## Decisions for you

- The agent you can run things with in the Desk is a separate decision, after reports exist.
