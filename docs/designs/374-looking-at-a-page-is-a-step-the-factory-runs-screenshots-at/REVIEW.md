# Review: #374 — Looking at a page is a step the factory runs

**Design:** [design.md](design.md)

## What This Does

A flow step that opens the pages a design names in a real browser, at the widths and light/dark schemes the design asks for, and keeps the screenshots where the next steps and you can open them.

- The step runs outside the agent's box, which is why the browser can start.
- A design declares what to look at in a `## Looks` block and points its criteria at it (`look:ID`), so Complete accepts the criterion from the step's evidence with no manual edit.
- A look that is in the wrong colour scheme, a missing page or a page that never shows its content fails loudly; it never yields a misleading image.
- Sideways overflow and console errors are recorded as facts next to each image.

## New Files

- `plugins/factory/sfactory/look/`
  The reader of a design's looks, a small standard-library browser-protocol client, the browser launcher, and the runner that writes the evidence.
- `plugins/factory/sdlc/blocks/look.toml`
  The step's block.
- `tests/fixtures/look/session.json`
  A recorded browser conversation, so most tests need no browser.

## Changed Behaviour

- `feature-delivery` gains a `look` step between the gate and Complete; Complete reads its `looks.md`; your merge approval shows it.
- The design step now checks that the looks block is well formed.
- The design, data-presentation, complete and implement skills say how to ask for a look and that no agent starts a browser.
- A machine can install a browser through the existing setup (`chrome` tool); this also covers the headless browser task #245 wanted.
- `.factory.toml` gets an optional `[look]` section: how the project's app starts, default widths and schemes.

## Risks and Open Points

- The recorded browser conversation is first written from the protocol's documentation, because the build agent cannot start a browser. The one real-browser test runs in the gate and fails with a diff if the recording is wrong.
- A project must say how its app starts (`[look] serve`); without it, a design asking for looks fails the step with that instruction.
- Open choices, each with a recommendation in the design: stop or go back to Build when a look fails; whether the PR text mentions the looks; whether the Desk can show the images; closing #245.
