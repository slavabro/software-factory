# Review: #433 — The approval report is a visual page I can decide from

**Design:** [design.md](design.md) · mockup: [mockup.html](mockup.html)

## What This Does

You asked for something you can understand at a glance instead of a long wall of text. Each approval will show:

- One sentence saying what is asked.
- A short page an agent designs for the task: the considerations and the data behind them.
- One fold, "Everything else", with the documents, looks, checks and links.
- Small Approve, Ask for changes and Reject buttons, with no explanation of what each does.

The same applies to design approvals, merge approvals and any flow that adds the report step.

## Worth Weighing

- No template holds the agent, as you asked. The first real page arrives with the merge approval.
- The page cannot run scripts or load anything from outside. Links open only when clicked.
- Nothing here can screenshot the Inbox, so how it looks is yours to judge. The mockup uses the Desk's styles; it has not been viewed in a browser.
- The page scrolls inside the panel. On a phone, "Open full size" is the easier read.

## New Files

- `plugins/factory/sfactory/keptpage.py`
  Shows an agent's page safely and checks that it will draw.
- `tests/test_keptpage.py`
  Its tests.

## Modified Files

- `plugins/factory/skills/report/SKILL.md`
  New guidelines: the ask, the considerations, the data.
- `plugins/factory/sdlc/` flows and `blocks/report.toml`
  Approvals show the page; a broken page goes back to the agent.
- `engine/engine/desk/` and `engine/engine/factory.py`
  The new panel and the small buttons.
- `plugins/factory/sfactory/` brief, command and report docstrings
  The ask in the terminal; `factory page check`.
- Docs and three test files.

Totals: 2 new, 18 modified. No database or infrastructure change.

## Key Decisions

- Why no scripts? Diagrams and folds work without them, and the agent reads pull request text.
- Why keep old flows working? A run already in flight must not fail when this merges.

## Open Questions

- No screenshot of the Inbox. Recommended: merge, judge the sample page then, and file a task so looks can serve the Desk.
- Keep "no scripts"? Recommended: yes, until a real page needs one.
- Accept links that leave the walled-off page? Recommended: yes.
- That link rule also covers other saved HTML pages, such as mockups. Recommended: accept.
- A report for quick change too? Recommended: no, it is meant to be fast.
- A page for release notes and incident approvals? Recommended: no, you approve the document itself.
- Terminal shows only the sentence and the page's path. Recommended: enough.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
