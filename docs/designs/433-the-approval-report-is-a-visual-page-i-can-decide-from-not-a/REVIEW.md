# Review: #433 — The approval report is a visual page I can decide from

**Design:** [design.md](design.md) · mockup: [mockup.html](mockup.html)

## What This Does

The card you approve from becomes a visual page made for that task, led by a one-sentence verdict, with everything else folded away.

- The report step writes a page and a verdict instead of a long document, from short guidelines and no template.
- The Inbox shows: the verdict, the page, one fold called "Everything else", then your answer buttons. The panel is wider on a desk when it holds a page.
- "Open the whole brief" shows the same order, so it is no longer a wall of text either. A form you must tick stays in the open.
- The page scrolls inside its own frame. A link above it opens it full size, which is the easier read on a phone.
- A page that would not draw (a script, a missing picture, a dead kind of link) is sent back to the agent to fix.
- Screenshots and pictures show inside the page.
- Any flow that adds the report step gets the page and its check without repeating them.
- The terminal prints the verdict and where the page file is.
- Starts from the branch `slavabro/brief-page`; keeps its direction and fixes what it left open.

## New Files

- `plugins/factory/sfactory/keptpage.py`
  Says how an agent's page is shown safely and whether it will draw; the Desk and the brief take those rules from here.
- `tests/test_keptpage.py`
  Its tests.

## Modified Files

- `plugins/factory/skills/report/SKILL.md`
  Rewritten as short guidelines for a visual page.
- `plugins/factory/sdlc/flows/feature-delivery.json`, `design-to-main.json`, `blocks/report.toml`
  Both approvals show the page; the report block itself carries what is made and the draw check.
- `engine/engine/desk/inbox_pages.py`, `server.py`, `pages.py`, `engine/engine/factory.py`
  Draw the page first and fold the rest.
- `plugins/factory/sfactory/brief.py`, `cli.py`, `reports/` docstrings
  The verdict in the terminal; the new command.
- Docs (`factory-sdlc.md`, `BACKLOG.md`) and three test files.

Totals: 2 new, 18 modified

## Key Decisions

- Why no scripts in the page? Pictures, diagrams and fold-outs work without them, and the page is written by an agent that reads pull request text.
- Why a frame that scrolls by itself? A page that runs no script cannot tell the Inbox how tall it is.
- Why may links open outside the sandbox? Otherwise a link to the pull request opens broken. Only `https` links pass the check (it does not check that a link can be seen), and nothing happens without your click.
- Why keep old flows working? A run keeps the flow it started with, so a report already in flight must not fail when this merges.

## Open Questions

- Nothing can screenshot the Desk here, so no step proves it reads well on phone and desk, light and dark.
  Recommended: merge, judge the mockup now and a real sample page at the merge approval; file a task to let looks serve the Desk.
- Is "no scripts" too limiting? Recommended: keep none until a real page needs one.
- Accept links that leave the sandbox? Recommended: yes.
- The looser link rule covers every kept HTML page, not only report pages: accept? Recommended: yes.
- Add a report to quick change's merge approval? Recommended: no, it is meant to be fast.
- Give release notes, incident and similar approvals a page too? Recommended: no, you approve their document itself.
- Terminal shows only the verdict and the page's path: enough? Recommended: yes.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
