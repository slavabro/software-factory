# Review: #535 — Left by the review of the look step (#528)

**Design:** [design.md](design.md)

## What This Does

Fixes the eight small faults the review of #528 left, and gives every failed look one wording owned by the look's port.

- A look that ends on another page, or on no address, says so in one sentence: a real path is quoted, "no address" is
  plain words, never "None".
- `factory look --plan` now fails a page whose request is redirected, before the look step does, with the same sentence
  the browser check gives. A redirect done by the page's own script is still caught only by the look step's browser.
- Every other "the page failed" sentence (did not load, answered 404, a selector never appeared, could not be measured)
  and the 30-second load limit now live once, in the port, instead of a copy in each browser driver.
- The Desk-routing test no longer lets a route to the wrong page pass (`/flows/one` drawn as the flows list).

## Modified Files

- `plugins/factory/sfactory/look/port.py`
  New `landing_fault`: the one rule and sentence for where a page ended. Also holds every other failed-shot sentence
  and the load limit, moved from the drivers.
- `plugins/factory/sfactory/look/providers/chrome.py`
  A missing address is no address, not the path "None"; takes its sentences and load limit from the port.
- `plugins/factory/sfactory/look/providers/memory.py`
  The reference driver can express "no address" too; its hand-typed "30 s" goes.
- `plugins/factory/sfactory/look/run.py`
  A request reports where it ended after redirects; the plan check fails a redirect.
- `plugins/factory/sfactory/look/cli.py`
  The `--plan` help says it also fails a redirect.
- `docs/factory-toml.md`
  The landing rule in its own paragraph, saying what `--plan` sees and what only the browser sees.
- `.factory.toml`
  The `[look]` comment describes the preview as it now is (one comment line, nothing else).
- `docs/designs/528-the-look-step-draws-the-sample-page-instead-of-the-page-the/REVIEW.md`
  A missing blank line.
- `engine/tests/test_desk_samples.py`, `tests/test_look_port.py`, `tests/test_look_run.py`
  Tests for each fix. The browser-driver test suite now checks each failure's whole sentence against the port's, so a
  driver can't keep its own copy. The redirect test runs a real server that really redirects.

Totals: 0 new, 11 modified

## Key Decisions

- Why move every failure sentence to the port, not only the landing one? Each driver worded each failure alone. That
  is how the landing sentence came to say "None", and why the memory driver typed Chrome's 30 seconds by hand. The
  other sentences keep their words.
- Why does `--plan` behave differently now? A redirected page used to pass the plan and fail later in the look step. It
  now fails at the plan, with the same sentence, so the person fixes the look before the build. Every project that runs
  `factory look --plan` sees this.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
