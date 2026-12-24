# Review: #531 — A heartbeat timeout during sleep is recorded as a world failure, not interrupted

**Design:** [design.md](design.md)

## What This Does

A run whose machine slept during an agent step is recorded as interrupted (no verdict) and the step runs again, instead of a world failure.

- Today only a budget timeout gets that treatment; a stopped heartbeat or a spent retry window is recorded as a failure.
- The sleep is read from the attempt's own last heartbeat as well as its marker, because the killed attempt writes the marker only after it wakes, possibly after the verdict.
- One function now decides "the machine slept" for both routes.
- Sleeping laptops no longer build up a run of failures that can pause a flow's schedules.

## Modified Files

- `engine/engine/models.py`
  Two new fields: the step input says its session was lost to a timeout; the result says the step ended interrupted.
- `engine/engine/activities/agent.py`
  The heartbeat also carries the sleep and awake totals; one rule reads a marker or a heartbeat.
- `engine/engine/activities/flows.py`
  One shared sleep check used by the wait and the step end.
- `engine/engine/workflows/flow.py`
  Timeouts that are not the budget go to the step end as "lost"; an interrupted step runs again.
- `engine/tests/test_flow_engine.py`
  A slept-through timeout ends interrupted and reruns, with a real marker and with only a heartbeat (the race).
- `engine/tests/test_activities.py`
  The heartbeat is read by the same rule as the marker.
- `engine/tests/test_agent_budget.py`
  Which timeouts count as lost.

Totals: 0 new, 7 modified

## Key Decisions

- Why not just map the heartbeat timeout to interrupted? A hung or dead worker with no sleep is a real world failure; the existing sleep marker is what tells them apart.

## Open Questions

- Repeated sleeps: keep the existing `sleep_retries` bound. Recommended: yes, it already governs the budget route.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
