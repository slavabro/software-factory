# Review: #367 — The Flows page opens a step's details in the side panel, read only

**Design:** [design.md](design.md)

## What This Does

The Flows page and a project's flow page become **one page with one step panel**, switched by scope: the base flow (the one every project follows; a project may patch or copy it) or one project. Today the Flows page has a picture whose boxes open nothing.

- Every box on the Flows page opens the same side panel as on a project's page: what the step does, its settings, skill, prompt, checks, inputs and what it must make.
- The base scope is read only. That is only the first state of the scope: the forms are switched off in one place (`can_edit`), so turning them on later needs no new page, panel or assembler.
- Spend, recent runs, access and the last output depend on a project. In a project's scope they show as today; in the base scope one section says they depend on the project and links to the same step in each project that has the flow.
- The base flow shows the library's definition, not a project's patch.
- The project page's output does not change (a test pins it).

## Write access later (not built)

- **Base flow:** a change opens a pull request to the library, through the factory's gate.
- **A project:** a patch to that project, or its own copy of the flow when it should diverge.
- The forms already carry the project and flow to the confirm page; the follow-up adds the scope. Drafts for the base flow need their own key: that is the follow-up's design.

## New Files

None. The earlier plan for `step_panel.py` and `markup.py` is dropped: one scoped panel needs no second module, no second assembler and no read-only subject protocol.

## Modified Files

- `engine/engine/ops.py`: the flow view gains a base scope (no project, no spend, no draft) and `base_flow_view`; `entry_plan` is removed.
- `engine/engine/desk/pages.py`: the page body is extracted as `flow_body`; the panel and its skill, output and settings parts read the scope; `can_edit` is the switch.
- `engine/engine/desk/flows_pages.py`: draws `flow_body`; the "Read only here" line is gone.
- `engine/engine/desk/server.py`: the Flows page reads the base flow view.
- `engine/tests/test_flows_desk.py`, `engine/tests/test_flow_desk.py`: base-scope tests, the project page pin, the switch.
- `docs/factory-sdlc.md`: one flow page in two scopes, and how write access plugs in.

Totals: 0 new, 7 modified

## Key Decisions

- **One page, not a variant.** Both pages call one body; they differ in their furniture and in the flow view they pass.
- **Scope is the flow view.** No project means the base; project-only sections ask that one question.
- **Library over patch.** The base page shows what every project starts from.

## Open Questions

- **Should "Read the whole skill" work in the base scope?** Recommended: not in this task; the skill's name and what it does show.
- **Should a call box open a panel of its own?** Recommended: link to the called flow's page, as the project page does.
- **Which catalog supplies the models the base panel lists?** Recommended: the holding project's, since the factory's catalog is the same everywhere.
- **Base drafts and the library pull request.** Recommended: their own task after this merges.
- **Is the task fully read?** The task store could not be opened in this run. Recommended: re-read it before the design review.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
