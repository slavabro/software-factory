# Review: #433 — The approval report is a visual page I can decide from

**Design:** [design.md](design.md) · mockup: [mockup.html](mockup.html)

## What This Does

Your approvals would open on one short page you can take in at a glance, instead of a long document.

- One sentence says what is asked.
- Under it, a page an agent draws for that task: what is proposed, what could change your mind, and the data behind it.
- Everything else (documents, looks, checks, links) is one closed line.
- Small Approve, Ask for changes and Reject buttons, the Desk's own. Nothing explains what they do.
- The same for design approvals, merge approvals and any flow that adds the report step.

## Worth Weighing

- How good a page is depends on the agent: you asked for guidelines, not a template. The first real page comes with the merge approval.
- Nobody has seen the mockup in a browser. It is built from the Desk's own styles, and its look is yours to judge.
- The page scrolls inside the panel. On a phone, "Open the page full size" is the easier read.

## New Files

- `plugins/factory/sfactory/keptpage.py`
  Shows an agent's page safely, checks that it draws, and hands the agent the Desk's colours and sizes.
- `tests/test_keptpage.py`
  Its tests.

## Modified Files

- `plugins/factory/skills/report/SKILL.md`
  New guidelines: the ask, the considerations, the data, in a human voice.
- `plugins/factory/sdlc/` two flows and `blocks/report.toml`
  Approvals show the page; a page that would not draw goes back to the agent.
- `engine/engine/desk/` and `engine/engine/factory.py`
  The new panel and the small buttons.
- `plugins/factory/sfactory/` brief, command and report docstrings
  The ask in the terminal; the `factory page` command.
- `docs/VISION.md`
  It said every decision comes with options; now options appear only where there is a real choice.
- Two other docs and three test files.

Totals: 2 new, 19 modified. No database or infrastructure change.

## Key Decisions

- Why no scripts in a page? Drawings and folds work without them, and the agent reads pull request text it can't fully trust.
- Why keep the old report format working? A run already under way must not fail when this merges.

## Open Questions

- Nothing here can take a screenshot of the Inbox. Recommended: go on, judge the sample page at the merge, and file a task to fix that.
- Keep pages without scripts? Recommended: yes, until a real page needs one.
- Let a page's links open in a normal tab? Recommended: yes; nothing happens without your click.
- That link rule also covers other saved pages, such as mockups. Recommended: accept.
- A report for quick change too? Recommended: no, it is meant to be fast.
- A page for release notes and incident approvals? Recommended: no, there you approve the document itself.
- The terminal shows the sentence and where the page is. Recommended: enough.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
