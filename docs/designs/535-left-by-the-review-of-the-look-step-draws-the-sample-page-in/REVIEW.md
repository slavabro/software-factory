# Review: #535 — Left by the review of the look step (#528)

**Design:** [design.md](design.md)

## What This Does

Fixes the eight small faults the review of #528 left, and gives the look's landing rule one owner.

- A look that ends on another page, or on no address, says so in one wording, quoting both paths.
- `factory look --plan` and `--ready` now catch a redirecting page before the look step does.
- The Desk-routing test no longer lets a route to the wrong page pass.

## Modified Files

- `plugins/factory/sfactory/look/port.py`
  New `landing_fault`: the one rule and sentence for where a page ended.
- `plugins/factory/sfactory/look/providers/chrome.py`
  A missing address is no address, not the path "None".
- `plugins/factory/sfactory/look/providers/memory.py`
  The reference driver can express "no address" too.
- `plugins/factory/sfactory/look/run.py`
  A request reports where it ended; the plan check fails a redirect.
- `docs/factory-toml.md`
  The landing rule in its own paragraph, saying what `--plan` does and does not see.
- `.factory.toml`
  The `[look]` comment describes the preview as it now is.
- `docs/designs/528-the-look-step-draws-the-sample-page-instead-of-the-page-the/REVIEW.md`
  A missing blank line.
- `engine/tests/test_desk_samples.py`, `tests/test_look_port.py`, `tests/test_look_run.py`
  Tests for each fix.

Totals: 0 new, 10 modified

## Key Decisions

- Why one function for the landing rule? Three places judged it and each worded it alone, which is how the plan check came to miss redirects.

## Open Questions

- The `/flows/one` test case may need a different real path; recommended: the build picks one the Desk really shares.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
