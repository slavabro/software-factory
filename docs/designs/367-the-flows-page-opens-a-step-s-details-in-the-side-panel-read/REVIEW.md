# Review: #367 — The Flows page opens a step's details in the side panel, read only

**Design:** [design.md](design.md)

## What This Does

The Flows page and a project's flow page become one page with one step panel, switched by scope: the base flow (the one every project follows; a project may patch or copy it) or one project.

- Every box on the Flows page opens the same side panel as on a project's page: what the step does, its settings, skill, prompt, checks, inputs and what it must make.
- The base flow is read from the factory's library itself, not through some project: no project's guidance, review defaults, extra models, patched called flows or trust shows on it, and it draws even when no project can be read.
- Spend, recent runs, access and the last output depend on a project. In a project's scope they show as today; in the base scope one section names those the step has and links to the same step in each project that follows the flow (to the flow's top where a project patched or copied it).
- Read only is the first state of the base scope: the service marks a view editable or not, and the page reads that in one place, so turning editing on later needs no new page, panel or assembler.
- The API gets the same read: one flow as every project starts from it.
- The project page's output does not change (a test pins it, beside tests that name each section it keeps).

## Write access later (not built)

- The service decides whether a scope may be changed by this person; the page only shows that answer.
- Base flow: a change opens a pull request to the library, through the factory's gate.
- A project: a patch to that project, or its own copy of the flow when it should diverge.
- Drafts for the base flow need their own key: that is the follow-up's design.

## New Files

None. The earlier plan for a second panel module and a read-only subject protocol is dropped.

## Modified Files

- `plugins/factory/sfactory/flow.py`
  Adds a reader for the library on its own, beside the one that reads a project's checkout.
- `tests/test_flow.py`
  Proves the library reader carries nothing of any project.
- `engine/engine/ops.py`
  The flow view gains a base scope (no project, no spend, no draft, not editable) and the read for the Flows page; the old picture-only read is removed.
- `engine/engine/api.py`
  A new read: one flow as the library defines it.
- `engine/tests/test_api.py`
  Tests the new read, its refusals and its 404.
- `engine/engine/desk/pages.py`
  The page body is shared by both pages; the panel and its parts read the scope; one function reads whether forms show.
- `engine/engine/desk/flows_pages.py`
  Draws the shared body; the "Read only here" line is gone; its flow links come from the shared page code.
- `engine/engine/desk/server.py`
  The Flows page reads the base flow view.
- `engine/tests/test_flows_desk.py`, `engine/tests/test_flow_desk.py`
  Base-scope tests, the project page pin, the switch, one component.
- `docs/factory-sdlc.md`
  One flow page in two scopes, the API read, and how write access plugs in.

Totals: 0 new, 11 modified

## Key Decisions

- Why read the base flow from the library and not through a project? Reading through any one project would put that project's guidance, models, patched called flows and trust on the page meant for all of them.
- Why does the service, not the page, decide whether a scope can be edited? Rights belong to the service; the page only renders its answer, so write access later is a change in one place.
- Why keep a pinned copy of the project page's HTML? You asked for a test that the project page's output stays the same; the testing reviewer prefers tests that name each promise, so both are there.

## Open Questions

- Should "Read the whole skill" work in the base scope? Recommended: not in this task; the skill's name and what it does show.
- Should a call box open a panel of its own? Recommended: link to the called flow's page, as the project page does.
- Base drafts and the library pull request. Recommended: their own task after this merges.
- Keep the pinned HTML in the project page test? Recommended: yes, as you asked; the change that later alters a project panel re-pins it.
- Is the task fully read? The task store could not be opened in this run. Recommended: re-read it before the build.

## Checked by hand

The base flow page and a step's panel were opened in a real browser at 1280 px and 390 px, in light and dark: the panel opens from the right, takes the full width on the phone, nothing scrolls sideways and nothing is cut off. Tap-target sizes and the panels of a script step, a human step and a called flow were not looked at.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
