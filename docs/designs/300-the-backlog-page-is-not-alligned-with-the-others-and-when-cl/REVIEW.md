# Review: #300 — One page frame for every factory page

**Design:** [design.md](design.md)

## What This Does

Stops the Backlog pages from jumping left: every factory page gets the same width, set in one place.

- Today only the Backlog pages are widened, and the header widens with them
- The width moves into the design system, and a test stops any page from setting its own
- The page no longer shifts sideways between long and short pages where scrollbars take space
- [mockup.html](mockup.html) shows before and after

## Modified Files

- `plugins/factory/sfactory/ui/tokens.py`
  The one page width.
- `plugins/factory/sfactory/ui/html.py`
  The one page frame.
- `engine/engine/desk/pages.py`
  Loses its own copy.
- `engine/engine/desk/backlog_pages.py`
  Loses the widening.
- `plugins/factory/sfactory/costpage.py`
  Takes the same frame.
- `tests/test_design_system.py`
  Fails if a page sets its own frame.
- `docs/designs/design-system.md`
  Records the rule.

Totals: 0 new, 7 modified

## Key Decisions

- Why narrow the board instead of widening everything? 1100px is what every other page already uses, and the board
  already scrolls sideways in its own box.

## Open Questions

- Should the board stay wider? Recommended: no. You will see about four columns at a time instead of up to seven on a
  large screen.
- Should the generated costs page file change too? Recommended: yes.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
