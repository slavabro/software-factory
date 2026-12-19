# Review: #417: The support department

**Design:** [design.md](design.md) · [mockup.html](mockup.html)

## What This Does

When something in a running system goes wrong, support notices, keeps one case per cause, fixes what needs no new change, files a ticket that waits when code must change, and asks you for the rest.

## Your questions

- **The same support agent for FamilyOffice's feeds and prices?** The same code and rules, but one instance next to each system. The factory's instance covers runs, CI and pull requests of every repo it serves. Feeds and prices are handled by FamilyOffice's own instance, once it adopts the module; that is a follow-up task, and until then its current support desk keeps doing it.
- **What can it do with no pull request?** Resume or restart a run, run CI again, resume a paused schedule, release a stale hold, bring a branch up to date, and any command a project declares (restart or bring up a service, re-fetch data). Each can be automatic, ask-first or off.
- **Conflicts and main moved ahead?** Support merges main into the pull request's branch, an agent resolves conflicts, the project's checks run, it pushes, and the stopped run goes on. A run still working on that branch does this itself; support steps in when that run stops without having done it. Nothing is pushed if the checks fail, and an approval given for the old version does not carry over.
- **Only code changes wait?** Yes. The ticket is filed open, never approved. What happens to it is the task flows' business.
- **Will it scale to more events and projects?** A new kind of trouble or a new action is a few lines in the project's settings, and an action only ever runs for the trouble it was written for. The steps support follows are in the shared module, so every project gets the same department.
- **Another computer?** The module knows nothing about hosts. It runs inside whatever runs the system.

## Data Changes

- `support.v1.db`
  A new store of cases, the signals behind them and each attempt. A new field later keeps the open cases.
- `production-events`
  Becomes version 2: it also remembers the newest succeeded rollout.

## New Files

- `runtime/factory_runtime/support/`
  The shared support module: the rules and what is done at each step, the four connections a system supplies, case storage, running a project's command, test doubles.
- `engine/engine/support/`
  The factory's own wiring: what it watches, what it may do, the flow steps and commands.
- `plugins/factory/sdlc/flows/`
  Four flows: support (known fixes and questions to you; no model runs), diagnose, bring a branch up to date, close a case.
- `plugins/factory/skills/`
  How to triage, diagnose and resolve a conflict.

## Modified Files

- `engine/engine/activities/flows.py`
  Every event is offered to support; runs announce how they ended; a failed event send is retried.
- `engine/engine/workflows/flow.py`
  A run whose workspace could not be prepared now ends failed instead of staying open for ever, and its workspace is set up again when it is resumed.
- `plugins/factory/sfactory/`
  Flows can branch on a successful step, start from a pull request's branch and mark an agent read-only; conflicting pull requests and CI results on the factory's own branches are now seen, the latter under their own event name so nothing that watches main changes.
- `engine/engine/desk/inbox_pages.py`
  Lists open cases and what support may do on its own.

About 95 files.

## Key Decisions

- Why a shared module and not the factory reaching into FamilyOffice? You already decided the factory never operates a product's production (D-15). Sharing code gives one support department without that.
- Why is the quick fix its own flow? A retry must not need a fresh workspace or a model: those fail for the same reasons as the thing it repairs.
- Can it do something twice? No. That an action starts is written down first; one cut off midway is not repeated, it counts as a try and moves on.
- How do separate instances talk? Only through the project's ticket list.
- Where is the line for a ticket? Finishing work already in progress is support's; changing what the product does is a ticket.
- What can't it do? Merge, approve, force a push, touch a person's branch, or restart the engine it runs in (the computer's service manager does that).

## Open Questions

- Split it? Recommended: yes, in four parts: shared module; factory flow and actions; branch updating; diagnosis, tickets and screens.
- When does FamilyOffice adopt it? Recommended: as its own task right after, under [support for products](../../tasks/F-24-support.md).
- In FamilyOffice a code fix now opens a draft pull request at once. Under this it waits as a ticket. Recommended: the ticket.
- Resolve conflicts without asking you? Recommended: yes; the checks and your merge approval still apply.
- The screenshots of the Inbox can't be taken here yet, so one criterion (how it looks on a phone and in both themes) stays unproven. Recommended: accept, and add that setting as its own task.
- With spending switched off, should the free actions still run? Recommended: no, one switch stops everything.
- A case count on the backlog page, and a "dispatch stalled" signal? Recommended: with the [dispatch flow](https://github.com/slavabro/software-factory/issues/415).

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
