# Review: #308 — Reporting to the principal

**Design:** [design.md](design.md) · **Mockup:** [mockup.html](mockup.html), also a private page

## What This Does

Every piece of work gets one page, filled in as the work moves, with one link; its look follows the stage, and the templates are settings you change.

- One page per task, with five fixed layers: verdict, big picture, zoom, proof, your decisions.
- Five templates by stage: where it stands, a design to approve, something failed, a question for you, delivered.
- Templates, the rules that pick one, and the state words are configuration: factory defaults, a project's own by name.
- You change them from the Desk, the API or the CLI, and each change is a reviewed pull request.

## Data Changes

- A report per task, kept with the run outputs, and a copy the Desk reads.
- New files for templates and rules; nothing existing is rewritten.

## Promises that change

- You can open one link and see where a piece of work stands, what is proven, and what you must decide.
- A decision never acts on one tap: you pick, see what it will do and cost, and confirm.
- Every item is named in words, with its number only as a tag.
- A change to a template reaches new pages only after its pull request is merged.

## Risks

- A lot of new surface: a model, five templates, a settings page. It is built on the existing brief, templates and settings, in steps with tests first.
- Assistants write the zoom and decisions; until written, the page says so and still shows the automatic facts.

## Decisions for you

- Where should a report for a question asked in a chat session live? Decided in the design: the same kind of page, keyed by the session.
- The agent you can run things with in the Desk is a separate decision, after reports exist.
