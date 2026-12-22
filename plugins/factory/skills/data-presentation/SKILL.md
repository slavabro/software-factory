---
name: data-presentation
description: Applies Tufte's principles and the principal's red-green-safe rules to every page, table, figure and number a product or the factory shows — states the finding, chooses the form, reads numbers at decision precision, and checks usability at desk and phone width. Use when designing, building or reviewing a UI or anything that shows data (a page, a dashboard, a table, a chart, a report, an agent's figures), or when asked for a UX/UI review.
argument-hint: "[design-file-or-page-path]"
metadata:
  department: design
---

# Data presentation and usability

Tufte is the design authority for every display of data; the reader is the principal, who reads to decide. Each
page should let them see the truth of the data at a glance, then reward a closer look. Principles and the questions
they answer: [references/principles.md](references/principles.md). A project's own tokens, components and
formatters (its design system) are where the rules become code: read them first and extend them, never bypass them;
a colour, a font, a table or a number format written outside them is a bug (the factory's own: `sfactory/ui`, held
by `tests/test_design_system.py`).

Input: `$ARGUMENTS`, a design file or a page or component to review; empty means the work in hand. For a design file,
edit it as its author; for code, make the changes (or list `file:line — rule — fix` when asked only to review).

## The reader: red-green colour-vision deficiency

A hard constraint (the factory's CLAUDE.md rule 6), in every product and every output:
- Red vs green is never the only signal. Every good/bad, up/down, on/off carries a word, a sign or a shape
  (`+$172K`, `▼ −0.9%`, "over", a status icon plus its word).
- A two-way colour pair is blue vs orange, never green vs red. No green-family series next to a red-family one.
- Self-test: view it in greyscale. If any meaning is lost, it fails.

## The page

1. **State the finding first.** The title or the first sentence says what the data shows ("Review took the most,
   37%"), not only what it is ("Spend").
2. **Choose the form for the question.** Exact values for under ~20 numbers: a table. Parts of a whole: a sorted
   bar or a table with an inline bar, never a pie. One value over time: a line or a sparkline beside the number.
   Several series: small multiples on one scale, or direct labels, not a legend. A sequence: a numbered rail.
3. **Headline numbers in one strip,** label above, figure at display size, a short note under; never one card per number.
4. **Group by space, separate by hairlines.** No boxes inside boxes, no equal-height cards padded with nothing.
5. **Plain words.** Name things as the reader does; explain a term once, where it appears; no internal jargon (refs,
   ids, flags) as the main label.
6. **The way back is at the top:** a back link (or breadcrumbs) above the title.
7. **Meaning before mechanics.** Three layers, in order: the decision (the finding), the meaning (named steps, each
   with what it is for and how it compares), the mechanics (IDs, hosts, paths, attempts, runners) folded away behind
   one "Technical details". Machinery that only runs the system (a router, a retry) is never shown as a step.
8. **Repeats fold.** The same thing run several ways (a test matrix, several runs of a step) is one row with its
   variants, not a card each.

## Layout and interaction

- **A list item's details open in a panel from the right,** over the list, which stays in view on a desk (dimmed);
  on a phone the panel takes the full width. One panel at a time; it closes with ×, the backdrop and Esc, and its
  address opens it again (a link to the item reopens its panel), so back and forward work.
- **A panel leads with one sentence** saying what the item is and does, then parts that each show their one key fact
  closed and open on demand. The part a person acts on comes first and opens by default; long text (a document, a
  list of dozens) is a count first, the rest one click away or on its own page.
- **Things that wait are a queue** (`ui.queue`): two tight lines each (what, the one sentence asked, how long), text
  capped to a readable measure; the text opens its panel and the quiet quick answers sit beside it; filters and search
  as it grows. The panel (`ui.panel`) leads with the
  finding, then the choices and what each does (`ui.options`); raw files folded; actions at its foot, one that needs
  words or a yes opening first (`ui.reveal`); answering opens the next (`ui.pager`).
- **One primary action per section;** the rest are quiet (outlined or a link). An action repeated on every row is
  quiet, never a row of primary buttons.
- **Controls go where the thing is shown**, with the current value, where it comes from, and a one-line hint; no
  separate settings page for something a panel already shows.
- **Edits to something structured gather in a draft** shown applied (each changed item marked new, moved or
  changed), listed in a bar with undo for each, reviewed once as before → after, then published as one change.
  A picker of many options is a compact grid with a filter, grouped as people look for them, each with its one line.

## Numbers

- Precision matches the decision: whole dollars above $10, cents below; counts in K, M, B to three figures.
- Right-aligned tabular figures; units in the header, not repeated in cells; thousands separators.
- Every figure answers "compared to what?": a share of the total, a prior period, a target or a limit. A duration
  says its usual (the median of earlier runs) and calls out, with a sign and a word, one notably slower.
- Missing is a dash, never zero; zero is zero. A value that doesn't apply is a dash too.
- The most important number is the heaviest ink on the page; structure is muted.

## Usability

- **Desk and phone, one page:** checked at 390 px wide. No sideways page scroll (a wide table scrolls in its own
  container, or stacks into labelled rows); text never cut off.
- Tap targets at least 44 px; inputs at least 16 px text on a phone.
- Every action shows what it will change before it changes it; the result is read back, not assumed.
- **Fast, or says so.** A page never waits for a slow read it has made before: keep it, show it with its age, read it
  again behind the page. An action shows it is working at once and can't be sent twice.
- Light and dark both designed, from the same tokens.
- Render it and look at it before calling it done: no clipped or colliding labels, nothing touching an edge.

## Checklist

- [ ] The finding is stated; the form fits the question; the comparison is visible
- [ ] Every status and direction survives greyscale (word, sign or shape)
- [ ] Numbers at decision precision, aligned, with units; missing shown as a dash
- [ ] Hairlines and space, not boxes; at most three type sizes per display; one display size for titles and figures
- [ ] Plain words; the way back at the top; mechanics folded, plumbing not a step, repeats folded
- [ ] Built from the design system: no colour, font, table or number format of its own
- [ ] No sideways page scroll at 390 px; tap targets 44 px; both themes checked by rendering the page.
  In a design this is asked for as a look (`design-task`: a `## Looks` block, criteria citing `look:ID`); the factory's look
  step takes the images and the sideways-overflow fact outside the agent's box. Read its images; do not try to start a browser.
