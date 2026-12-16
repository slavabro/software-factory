# Review: #322 — One main flow for every task

**Design:** [design.md](design.md)

## What This Does

Every ticket runs one main flow. A ticket type only skips or changes steps of it.

- The backlog shows one set of columns: Open, Design, Build, Land, Done.
- Approving moves a ticket to the next step. It never closes it.
- A ticket is done only when its work is merged. Dropping is a separate choice.
- The Decide flow is removed.
- A new flow or stage appears by itself, with no code change.

## Data Changes

- None.

## Promises that change

- A ticket type with no setting of its own runs the main flow instead of being refused.
- Upkeep tickets get a short plan, as quality fixes do. Decision tickets get a written decision that is merged.
- A project's change to the main flow reaches every variant.

## Risks

- Product and release tickets use the main flow until they get their own variants (#302, #303).
- A run still waiting in Decide will fail instead of closing its ticket.

## Decisions for you

- None open. Product and release on the main flow is the recommendation taken.
