# Review: #527 — Left by the review of The Desk's Overview and Inbox are still slow, and every page stalls during a rollout (#512)

**Design:** [design.md](design.md) · [mockup.html](mockup.html)

## What This Does

Closes the minor findings the review of #512 left, so the Overview and Inbox never say "nothing" or "0" about something they have not read.

- A failed first read of the run log no longer reads "Nothing is broken". The first sentence names the part that couldn't be read, and the Needs-you tile gives the reason, said once and kept short.
- The Overview's run log, machine registry and deploy plan are read separately, so one failing read shows its own reason and the other two still show their values.
- "Being read" becomes a state of its own in the factory's status vocabulary. Every page and terminal line now draws it the same way, never as "unknown". The Inbox's "Reading…" refreshes itself, and a down engine is asked about every 15 s instead of 60 s.
- Each fact has one owner: one test for "under way or failed", one read of the queue for the Overview and the Inbox, and the run log's own error instead of a copy. Several tests become deterministic and check values, not just that something rendered.

## Modified Files

- `engine/engine/readings.py`
  A reading knows when its first read is under way. A read can say "no answer yet" without storing anything. Three readers replace the one for the Overview's record. Failed readings are asked again at their retry time.
- `engine/engine/health.py`
  The being-read state gets its own key. The health probe still answers "unknown".
- `plugins/factory/sfactory/status.py`
  A new "Being read" state (clock shape, neutral), so every page draws a first read the same way.
- `engine/engine/desk/overview.py`
  One helper each for what is broken and for the queue's sentence. Each part is read on its own. The duplicate run-log error is removed, and the "Reading…" marks are drawn one way.
- `engine/engine/desk/pages.py`
  The remove-repo page says the engine is being read, with no empty "()". The "Reading…" mark uses the new state.
- `engine/engine/desk/server.py`
  The kept engine read carries its reading even when the engine is down. There is one read of the queue, and the top bar stops forgetting values itself.
- `engine/engine/desk/inbox_pages.py`
  The "Answered lately" fold refreshes while it is being read.
- `engine/tests/test_readings.py`, `engine/tests/test_desk.py`, `engine/tests/test_health.py`, `engine/tests/test_overview.py`, `tests/test_status.py`
  Tests for each fix. A down-engine test no longer depends on wall-clock timing, and the cadence test checks the engine's own reading, which the Overview's refresh rate could not show.

Totals: 0 new, 12 modified

## Key Decisions

- Why three readers instead of catching errors inside the one record read? The readings layer already carries a reason per reader, so no second way to carry reasons is needed.
- Why a new "Being read" state in the shared status vocabulary, rather than mapping it to "queued" in the Desk? The status module already owns how every state looks, and it reads any key it doesn't know as "unknown". A mapping in one page would leave every other page and terminal line drawing "unknown", which is the original bug.
- Why does the Overview's first sentence name the part but not the error text? The reason can be a long system message. It shows once, in the tile's note, so the sentence the principal reads first stays short.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
