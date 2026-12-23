# Review: #512 — The Desk's Overview and Inbox are still slow, and every page stalls during a rollout

**Design:** [design.md](design.md)

## What This Does

Stops any Desk page from waiting more than half a second for a read, in the one layer every page shares.

- Today a page waits for the whole read when a value was never read, was just changed, or the engine was down; during a rollout that is a 5 to 10 s wait per look, in a queue.
- A failed engine read is now kept for 15 s instead of forgotten, so a down engine costs one wait behind the pages and not one per look.
- A change by an agent or a flow no longer makes your page wait; your own click still shows at once.
- The reads that fill the transcripts share two slots instead of all running together at a start (the likely source of the 1.5 GB; the build measures it).
- The Overview's last direct reads (answered decisions, run trend, machines, deploy plan) join the layer.

## Modified Files

- `engine/engine/readings.py`
  The bounded wait, kept failures, shared heavy slots, two new readers.
- `engine/engine/desk/server.py`
  The engine read keeps a failure; the Overview and Inbox use the new readers; agents' API changes don't make pages wait.
- `engine/tests/test_readings.py`
  Tests for each guarantee.
- `engine/tests/test_desk.py`
  Tests for a down engine and for the Overview's reads.
- `docs/designs/platform.md`
  The guarantee in §5 now says "at most half a second".

Totals: 0 new, 5 modified

## Key Decisions

- Measured numbers come from the build on the engine's machine, not from this design: nothing here could run the engine, so each cause is from the code and is confirmed or struck by the PR's before/after table.
- The hang of `factory engine get` and SIGTERM is left out: the issue's own correction ties it to the laptop sleeping.

## Open Questions

- If memory stays high after the slots, the transcript parser itself needs a follow-up task.
- The limits (two slots, half a second) are constants in the layer, not settings; say if you want them as settings.
