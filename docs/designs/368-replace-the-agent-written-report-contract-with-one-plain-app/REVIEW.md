# Review: #368 — Replace the agent-written report contract with one plain approval brief, and delete the machinery behind it

**Design:** [design.md](design.md) · **Mockup:** [mockup.html](mockup.html)

## What This Does

Stops an agent filling a strict form before each of your two approvals, and gives it one plain document to write instead.

- Today the "Write the report" step before the design approval takes about 8 minutes (median of 4 runs) and the one before the merge about 5 minutes (2 runs), then a checker can refuse the result and send it round again.
- After: the step writes one file, `brief.md`, in plain Markdown, shaped by the agent to the task: no fixed template, but you must be able to decide from it alone (where it stands, the decision and what each option costs, proven apart from not known, the words explained, how it is built, where to look). It reads the same in the Desk, in the terminal and as a file.
- A step that makes no brief, or an empty one, fails; that is the only check.
- The decision page you already approve on shows that file in full beside the design, its review and the mockup, or the change and its checks. Nothing new to learn.
- The Desk's Report page stays, but only with what the engine itself knows: state, stage, step times against their usual, proof counts, technical details.
- Everything that existed only to fill, check and draw the agent's blocks is deleted in the same change.

## Data Changes

- `<outputs>/reports/<project>/<kind>-<key>.json`
  Schema 2: only the engine's blocks. Old files are not read and the next refresh replaces them; nothing of record is lost, because the answers were never stored there and the facts come from the run record.

## New Files

None. The change only edits and deletes.

## Modified Files

- `plugins/factory/skills/report/SKILL.md`
  Rewritten as the instructions for the brief. Because a skill is how an agent is told what to give you.
- `plugins/factory/sdlc/flows/feature-delivery.json`
  The two report steps make `brief.md` and lose their contract check; the two approvals list it in full. Because that is the existing way a step hands a document to a decision.
- `plugins/factory/sdlc/blocks/report.toml`
  Says what the step now makes.
- `plugins/factory/sfactory/flow.py`
  The check that a step made its file also refuses a zero-byte file, so a step cannot pass with an empty brief.
- `plugins/factory/sfactory/reports/model.py`
  Shrinks to the engine's facts: the assistant's blocks, the decisions, the answer and question rules and the number-and-hash checks go.
- `plugins/factory/sfactory/reports/fill.py`, `page.py`, `layout.py`, `text.py`, `cli.py`, `__init__.py`
  One writer; the frame loses the door for answering and asking; the text view and commands lose what the blocks fed (`factory report write` goes).
- `plugins/factory/reports/default.html`
  The starter draws the facts only.
- `engine/engine/reports.py`, `factory.py`, `activities/agent.py`, `desk/pages.py`, `api.py`
  Follow the smaller report: an agent step is no longer given the reports folder; an old file has no link.
- Tests and the three sample reports
  Rewritten for what is left; the tests of deleted code are deleted; new tests prove a step without a brief fails and the skill keeps its headings.
- `docs/factory-sdlc.md`, `docs/BACKLOG.md`, `docs/designs/308-reporting-to-the-principal/design.md`
  Say what is true now; a new decision row records yours.

Totals: 0 new, 28 modified

## Key Decisions

- Why a kept file shown by the approval, and not a new page? Because the decision page already shows a step's file in full; building nothing is the least that can go wrong.
- Why no check that the brief follows the rules (name before number, proven apart from not known)? Because the checking is what cost the time. The rules move into the skill; the design review's designer reads what you see. The cost: a page that skips them is no longer refused.
- Why keep the step ids, the block and the skill name `report`? Because a project's own flow names those ids when it adjusts the factory's flow; renaming would break them for nothing.
- Why keep the 15-minute limit? Because today's times (8.1 and 9.5 at worst) give no evidence for a lower one; the gain shows in the step's own time, and lowering the limit is a follow-up.
- Landing needs a clear moment: a feature-delivery run begun before this lands and not yet past its report steps would call a command that no longer exists. Land when none is open; this change's own run is past both report steps by then.
- Why keep the engine's facts page? It costs no agent time and was decided two days ago; whether it earns its place is the first open question.

## Open Questions

- Keep the Desk's Report page of engine facts? Recommended: keep; deleting it later is a clean follow-up.
- Add a cheap check on `brief.md` if bare numbers or unexplained words come back? Recommended: wait and see; if so, one script hook, not a form.
- Read the after-time from the engine's own step times after three runs; no gate on it.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
