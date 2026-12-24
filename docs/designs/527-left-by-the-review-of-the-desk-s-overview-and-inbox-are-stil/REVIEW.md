# Review: #527 — Left by the review of The Desk's Overview and Inbox are still slow, and every page stalls during a rollout (#512)

**Design:** [design.md](design.md)

## What This Does

Closes the minor findings the review of #512 left, so the Overview and Inbox never say "nothing" or "0" about something they have not read.

- A failed first read of the run log no longer reads "Nothing is broken"; it says what could not be read, and why.
- The Overview's run log, machine registry and deploy plan are read separately, so one failing read shows its own reason and no other.
- The "being read" state is drawn as waiting (not as unknown), the Inbox's "Reading…" refreshes itself, and a down engine is asked about every 15 s instead of 60 s.
- The top bar and the readings layer each own their own facts (one place for "being read", one read of the queue); a few tests become deterministic.

## Modified Files

- `engine/engine/readings.py`
  A read can say "no answer yet" without storing anything; three readers replace the one for the Overview's record; failed readings are asked again at their retry time.
- `engine/engine/health.py`
  The being-read state gets its own key and is drawn with the waiting look.
- `engine/engine/desk/overview.py`
  One helper for "under way vs failed", one for what is broken, one for the queue's sentence; per-part reads.
- `engine/engine/desk/pages.py`
  The remove-repo page says the engine is being read; the top bar uses the waiting look for it.
- `engine/engine/desk/server.py`
  The kept engine read carries its reading even when down; one read of the queue; the top bar stops forgetting values itself.
- `engine/engine/desk/inbox_pages.py`
  The "Answered lately" fold refreshes while it is being read.
- `engine/tests/test_readings.py`, `engine/tests/test_desk.py`, `engine/tests/test_health.py`, `engine/tests/test_overview.py`
  Tests for each fix; two timing-dependent tests made deterministic.

Totals: 0 new, 10 modified

## Key Decisions

- Why three readers instead of catching errors inside the one record read? The readings layer already carries a reason per reader, so no second way to carry reasons is needed.
- Why a new "reading" key rather than a flag on "unknown"? "Unknown" already means "could not read"; mixing them is the finding.

## Open Questions

- One finding (a missing cleanup in the heavy-slot test) is already fixed in the tree. Recommended: leave it and note that in the pull request.
- A kept run list whose later refresh failed stays shown as "unknown", as before. Recommended: keep that.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
