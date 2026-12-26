# #749: factory pr checks run by hand reruns red CI on every call, not once: the once is kept only in a flow run's folder

**Design:** approved

## Description

"Red checks run again once before they count" remembers the rerun only in `checks-asked.json` in a flow step's output
folder. By hand (`factory pr checks N`, no output folder) nothing is remembered, so every call to a red head asks for
another rerun: PR #400's Tests run was rerun 9 times in 90 minutes. The fact is the CI system's own: a run that was
rerun is on attempt 2 or more. The forge now answers "was this head's failure already run again", and the rule reads
that first, the same in a flow run and by hand.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/merge/forge.py` | Modify | Port: `reran(head)`, whether CI already ran a run of the head again |
| 2 | `plugins/factory/sfactory/merge/github.py` | Modify | `reran` from `gh run list --commit HEAD --json attempt` |
| 3 | `plugins/factory/sfactory/merge/checks.py` | Modify | Read the re-run from the forge; the file keeps only the wait for it to show |
| 4 | `tests/test_merge.py` | Modify | FakeForge `reran`; CLI path (`out=None`) twice on a red head reruns once; a GitHub forge test |

## Technical Design

`gh run list --json` has an `attempt` field per run (a rerun raises it at once, before any job restarts). So the
record of "asked once" is: any run of the head with `attempt > 1`. It outlives the process, the worker and the output
folder, and also counts a rerun a person pressed in the GitHub page (right: that head has had its second chance).

`check_once`, red or world-ended branch: `red`/`world` already asked = file mark **or** `forge.reran(head)`.
The file stays for what the forge cannot say: `since` (a rerun was asked, and the checks shown are still the run
before it), which only matters between reads of one waiting step. `red` and `world` counters are dropped from the
file; the world rule uses `forge.reran` too (one rerun per head, either kind, as today: a world rerun then a red
failure counts, because the second rerun would still be on attempt 2+).

Known small window: by hand, a call between the rerun request and the new run showing sees the old red with
`reran` true and reports red. Closed by treating a run still `queued`/`in_progress` as not read: `reran` is
therefore `True` only for a head whose reran runs have all completed; while one runs, `check_once` already returns
"not yet" from the pending state. The lagging rollup case is covered by `since` when a folder exists; by hand the
rollup is read in the same call as `gh pr view`, which lags the rerun by seconds, so `reran` returns
`None` (rerun running: wait) and `check_once` waits.

| Decision | Choice | Rationale |
|---|---|---|
| Where the fact lives | The forge (`run_attempt`) | The CI system's record, not ours; rule 10 (state before a chosen value) |
| Return type | `reran(head) -> bool \| None`: True ran again and finished, False never, None a rerun still going | Closes the lag window without a file |
| The file | Keeps only `since` | A flow step's wait between reads; nothing else needs it |
| Unreadable | `ForgeError` → exit 75, as any forge read | Never guess a rerun |

```python
# plugins/factory/sfactory/merge/forge.py  (add after rerun_failed)
    def reran(self, head: str) -> bool | None:
        """Whether CI already ran a run of `head` again (a run on its second attempt or more): True when every such
        run has finished, None while one still goes, False when none was. Raises ForgeError."""
```

```python
# plugins/factory/sfactory/merge/github.py  (add after rerun_failed)
    def reran(self, head: str) -> bool | None:
        runs = gh.every(lambda limit: self._run("run", "list", "--commit", head, "--limit", str(limit), "--json",
                                                    "attempt,status") or [])
        again = [r for r in runs or [] if int(r.get("attempt") or 1) > 1]
        if not again:
            return False
        return None if any(r.get("status") != "completed" for r in again) else True
```

```python
# plugins/factory/sfactory/merge/checks.py  (replace from `asked = _asked(out)` through the red branch's rerun)
    asked = _asked(out)
    mine = asked.get(seen.head, {})
    if mine.get("since") is not None:
        if seen.state in (State.RED, State.WORLD) and mine["since"] and newest_failed(pr.checks) <= str(mine["since"]):
            return None, pr.branch, pr.url  # a re-run was asked for, and what shows is still the run before it (a CI system
            # that gives no start time is taken at its word)
        _ask(out, asked, seen.head, since=None)  # it showed
    if seen.state in (State.WAIT, State.NONE):
        return None, pr.branch, pr.url
    try:
        again = forge.reran(seen.head)  # the CI system's own record: a rerun is on attempt 2 or more
    except ForgeError as e:
        say(f"NOT KNOWN #{number}: the forge could not be read ({e}) (exit {TEMPFAIL}: run it again)")
        return TEMPFAIL, pr.branch, pr.url
    if again is None:
        return None, pr.branch, pr.url  # a re-run goes: the next CI run to finish is the word
    if seen.state is State.WORLD:
        if again:
            say(f"NOT KNOWN #{number}: the world, not the code, ended a CI job again (exit {TEMPFAIL}: run it again)")
            return TEMPFAIL, pr.branch, pr.url
        say(f"CI: the world ended a job, not the code: re-running {short(seen.head)}")
        try:
            taken = forge.rerun_world_failures(seen.head)
        except ForgeError:
            taken = False
        if not taken:
            say(f"NOT KNOWN #{number}: the re-run was not taken (exit {TEMPFAIL}: run it again)")
            return TEMPFAIL, pr.branch, pr.url
        _ask(out, asked, seen.head, since=newest_failed(pr.checks))
        return None, pr.branch, pr.url
    answer = hold(seen.head)
    if answer is None and not again:  # once: red checks that fail on their own re-run count
        try:
            taken = forge.rerun_failed(seen.head)
        except ForgeError:
            taken = False
        if taken:
            say(f"CI: {seen.words}: running the failed jobs again, once, before it counts")
            _ask(out, asked, seen.head, since=newest_failed(pr.checks))
            return None, pr.branch, pr.url
```

The docstring line "the re-run asked for on each head is kept in `out` between reads, and counts once a failure newer than it
shows" becomes "whether a head was re-run is the CI system's record (`forge.reran`); `out` keeps only that a re-run
asked for has not shown yet". The module docstring is unchanged.

## Principles

- principles.reuse: reuses `check_once`, the `Forge` port, `gh.every` and the existing `_rerun` run listing; no new module.
- principles.a-flow: no new change of state; the rerun is still asked by the existing `ci-checks` step, now the same by hand.
- principles.generic: the port question `reran` names no project; GitHub's attempt number sits behind the port.
- principles.root-cause: the cause is a fact kept in a flow-only folder; the fix reads the CI system's own record, not a CLI-only patch.
- principles.simple: one port method and a shorter `check_once`; the `red` and `world` counters are deleted.
- principles.prior-art: GitHub's `run_attempt` is the CI system's own record of a rerun; `gh run list --json attempt` exposes it (open question: confirm on the installed `gh`).
- principles.scales: one `gh run list` read per red head; no per-call growth, and no further rerun however often it is called.
- principles.a-setting: no new setting; once per head is the rule as before, not a tunable.
- principles.one-owner: the CI system owns "was it rerun"; the file keeps no copy, only the wait for the rerun to show.
- principles.one-pattern: every caller (CLI by hand, flow step, restart, another worker) gets the rule from the same forge read.
- principles.decision-first: the one decision (ask the forge, not a file) is in the Decision table; the person's choice is in Open Questions.
- principles.no-magic-values: the answer comes from state (attempt number, run status), with no timer or chosen count.
- principles.code-over-agent: all code; no agent step.

## Constraints & Verification

- Other `Forge` implementations and fakes (grep `rerun_failed` in `plugins/factory/sfactory/merge/lane.py` and `tests/test_lane.py`) gain `reran`; no `getattr` fallback.
- `reran` raises `ForgeError` on an unreadable forge; never returns a guessed answer.
- Delete the `red`/`world` counters from the file; keep `ASKED` and `since`.
- No sleeps in tests.

## Testing Approach

| # | Test | File | Kind | Description |
|---|------|------|------|-------------|
| 1 | CLI path twice on a red head reruns once | `tests/test_merge.py` | unit | `out=None`; FakeForge whose `reran` turns True after `rerun_failed` is called; two calls: one `rerun-failed`, second exits 1 |
| 2 | A rerun still going waits | `tests/test_merge.py` | unit | `reran` None → `check_once` returns None, no rerun asked |
| 3 | `reran` reads attempts | `tests/test_merge.py` | unit | GitHubForge with a runner returning `attempt` 1, 2 completed/in_progress |
| 4 | Existing flow-step tests | `tests/test_merge.py` | unit | FakeForge `reran` mirrors its `calls`, so current CLI/Checks tests hold |

Reuse `FakeForge`, `run_checks`, `pr`, `ok`.

## Implementation Checklist

1. [x] Add `reran` to the `Forge` port in `plugins/factory/sfactory/merge/forge.py`.
2. [x] Implement `reran` in `plugins/factory/sfactory/merge/github.py`.
3. [x] Change `check_once` in `plugins/factory/sfactory/merge/checks.py` as shown and update its docstring.
4. [x] Add `reran` to every fake forge in `tests/test_merge.py` (and others that implement the port) and add tests 1-3.
5. [x] Run the tests named in Testing Approach (`python3 -m unittest tests.test_merge tests.test_lane`) and fix what they report.

## Acceptance Criteria

- [ ] `checks.check_once` with `out=None` called twice on a red head asks for one rerun (test 1).
- [ ] `Forge.reran` exists in `forge.py` and `GitHubForge.reran` reads `attempt` from `gh run list`.
- [ ] `checks-asked.json` no longer holds `red` or `world` counters.

## Open Questions

- [ ] A rerun a person pressed in the GitHub page also uses up the one automatic rerun. Recommended: keep it, because the head has had its second chance and the CI system says so.
- [x] `gh run list` `attempt` field availability. Recommended: confirm on the installed `gh` in build; if absent, use `gh api repos/.../actions/runs?head_sha=` `run_attempt` inside `reran`, the port unchanged.
