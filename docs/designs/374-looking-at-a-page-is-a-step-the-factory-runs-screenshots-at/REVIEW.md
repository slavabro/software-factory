# Review: #374 — Looking at a page is a step the factory runs

**Design:** [design.md](design.md)

## What This Does

A flow step opens the pages a design names in a real browser, at the widths and light/dark settings the design asks for. It keeps the screenshots and the facts about them where the next steps and you can open them.

- The step runs outside the agent's box, which is why the browser can start.
- A design lists what to look at in a `## Looks` block and points its criteria at it (`look:ID`). Complete then accepts the criterion from the step's evidence, with no hand edit.
- The pages are looked at twice: after the checks pass, for Complete, and again after the review gate. The merge approval and its report show the second set, taken at the commit you approve.
- A page that does not load, answers with an error, never shows the content the design waits for, or does not get the light/dark setting fails the look. A failed look never gives a misleading image. Pages wider than the screen and console errors are recorded next to each image.
- The light/dark fact proves the browser applied the setting. Whether the page actually reads well in it is judged from the image.

## New Files

- `plugins/factory/sfactory/look/`
  - `settings.py`: the `.factory.toml` `[look]` section, and the one place that says what a width or a scheme may be.
  - `spec.py`: reads a design's looks block.
  - `port.py`: the interface a browser is driven through, and the rules every driver keeps.
  - `providers/`: the in-memory driver, which tests use, and the Chrome driver with its small standard-library browser-protocol client.
  - `run.py`: serves the app and writes the evidence.
  - `cli.py`: the `factory look` command.
- `plugins/factory/sdlc/blocks/look.toml`
  The step's block.
- `tests/fixtures/look/session.json`
  A recorded browser conversation, so most tests need no browser.
- Tests for each part, including one suite that every driver must pass.

## Modified Files

- `plugins/factory/sdlc/flows/feature-delivery.json`
  - `look` after Verify, whose result Complete reads.
  - `look-again` after the review gate, whose result the merge report and approval show.
  - The design step now checks the looks block, and that the project can serve its app and the machine has a browser.
- `plugins/factory/sfactory/hostos.py`
  Where a Chrome-family browser lives, per OS.
- `plugins/factory/sfactory/config.py`, `cli.py`, `runner.py`
  Register `[look]`, route `factory look`, and share the existing "stop a process group" helper.
- `plugins/factory/sfactory/machine/tools.toml`
  A machine can install a browser through the existing setup. This also covers the headless browser task #245 wanted.
- The design, data-presentation, complete and implement skills
  Say how to ask for a look, and that no agent starts a browser.
- `docs/factory-toml.md`, `docs/factory-sdlc.md`
  The new section and the new step.

Totals: 19 new, 15 modified

## Key Decisions

- Why look twice? The review gate can commit fixes that change pages, and your merge approval is tied to the exact commit. The second look shows the pages you are actually approving.
- Why an interface with an in-memory driver before Chrome? The factory's engineering rules ask for the interface and its contract tests first. Another browser or a remote browser service can then plug in without touching the rest.
- What happens on failure? A failed look sends the work back to Build. If the factory could not look at all (no browser, or the app would not start), the step is tried again in place and then stops, so Build is never looped for a machine problem.

## Open Questions

- Should the PR itself say the looks were taken? Recommended: no, the merge approval and its report already show them.
- Does the Desk's run page show a kept image? Recommended: check during the build. `looks.md` links each image either way; a follow-up task adds an image view if needed.
- Close #245 with this task? Recommended: yes, unless it asks for more than a browser the factory drives.
- Touch emulation for phone shots? Recommended: not now. The declared width is what the phone-fit rule checks.
- The Linux CI job needs a browser. Recommended: the Ubuntu runners ship Chrome, and the real-browser test fails rather than skips in CI. Confirm when the build runs CI.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
