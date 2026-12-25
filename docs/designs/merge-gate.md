# The merge gate: one owner of "may this land", for every project

Status: built. The gate's own loop (`factory pr gate|merge|watch|hold|release`, `merge/land.py` and its blocks) was
replaced by the lane below (#489, #495) and deleted; its rules (`decide.permits`) and its checks wait
(`merge/checks.py`) are what the lane asks. Found landing the first ticket end to end: a project's own 775-line script decided *may this pull
request merge*, a second (900 lines) decided *was the red CI the code's or the runner's*, and a third watched the
deploy. All three are the same three questions in every project, answered by a project's code: the factory's flow
could not tell a cancelled runner from a failed test, so it sent a pull request back to be rebuilt. A rule a
project has to re-write is a rule the next project gets wrong.

## What is generic, what is the project's

| The factory owns (same everywhere) | The project says (`.factory.toml [merge]`) |
|---|---|
| a rule's verdict: `ASK` (a person holds it), `FIX` (the work is wrong), `WAIT` (not open, or a draft) | nothing: the words are the contract |
| the checks: every gating check green on the candidate the lane tested, the default branch's own gate check not red | `[ci] gate` (the gate check's name, already there), `[ci] plumbing` |
| **code or world**: a check that ended `failure` is the code's; one `cancelled`, `timed_out` or never started is the world's: re-run once per head, then exit 75 (the flow runs the step again, never the build) | `ci_hold` (a command that says the CI system re-runs a red head itself) |
| the landing: the commit the lane tested, the branch deleted | nothing |
| the decision: a held pull request is `ASK`; a merge approval is of a head (`binds: head`) | `hold_label` |
| the project's own bar | `review_block` or `review_check` (a code PR's body must pass it), `review_exempt`, `light_check`, `docs_only` globs (such a PR needs its own checks, not the gate) |

The whole project side is a few lines:

```toml
[merge]
review_block = "## Review gate"
docs_only = ["docs/**", "*.md"]
```

Everything else has the default above. Nothing here is a flow setting: *whether* a flow asks a person is the flow's
(`asks`, `binds`, `requires`); *may it land* is the gate's, the same answer for a person at a terminal and a flow.

## Steps, not a script

Landing is not one thing a flow calls. Waiting for the checks on the head is a part of its own, apart from
may-this-land (`factory pr checks`, `factory:ci-checks`, `sfactory/merge/checks.py`): passed, red with the failed jobs'
log (read by the CI provider, `failed_logs`), or the world's; holds, reviews and conflicts are not its business, so a
flow waits for CI right after the build, long before it asks may-this-land. The yes puts the change in the lane
(`factory:queue`) and a step waits for it to land and for its rollout (`factory:landed`). Each is an ordinary step with
the settings every step has: `requires` the decision to merge (a decision `binds: head`, so a retry that changed the
work asks again), `on_fail`, `exits` (`conflict`, `checks`, `rules`, `rollout`; `docs/factory-sdlc.md` owns what a flow
does with each), `transient_exits` and `transient_retries` for the world's failures, `inputs` for how long to wait,
`env` for what the landing deploys to. A project's constants are `[merge]` and `[landing]`; nothing here is a script
to edit.

## The lane: one way onto the default branch

Landing is one lane per project, so nothing else moves the default branch between a change's test and its landing
(`sfactory/merge/lane.py`, its record `queue.py`, plain git in `gitrepo.py`). `factory pr queue N` is the yes: the
change takes its place in the lane's own record at the head the yes was for, the hold comes off and the `landing`
label goes on (a person labels a pull request made by hand the same way; `landing:first`, or a revert, jumps the
line and may pass a held lane). `factory pr lane` lands what is queued, one after another, in one pass: while a
candidate's checks are not known its step waits, holding nothing, for CI to finish on that commit (`ci.branch_*`,
which the event reader sends for the lane's `lane/` candidates too, and support leaves to the lane); a start of the
landing flow meanwhile reads again. `factory pr queued` shows
the lane with each reason.

- **What was tested is what lands.** The lane builds a candidate, the default branch plus the change, as its own
  commit (`git merge-tree`, no working tree touched), pushes it to `lane/<N>`, waits for the checks of that commit and
  moves the default branch to it by a fast-forward push. The change's branch is not touched, so the yes still stands
  for its head. A change already current with the default branch is its own candidate and lands on its own checks.
- **Facts are about one commit.** A conflict is what git says when it merges the two, never the forge's stored
  `mergeable`; checks not known yet mean wait.
- **Put out, and the lane goes on.** A conflict, red checks (after `[landing] reruns` re-runs: one flaky test does not
  eject a change; a job the world ended is re-run without using one), a push since the yes, or a rule of the gate
  (`decide.permits`: the gate stays the one owner of may-this-land) puts the change out with its reason, and the
  failed jobs' log, on the pull request and in the record, with the word its run routes on (`conflict`, `checks`,
  `rules`). Queued again, it keeps its place.
- **One CI verdict.** Every reader of a commit's CI (the lane's candidate, the default branch's state, a release)
  judges its check runs by one rule (`checks.judge` over `decide.standing`): a check is its newest finished run when
  that passed, else a run of it still going, else failed; every gating check decides, and `[ci] gate` must pass too
  when named. A pass stands while the same commit is tested again; a later failure is never hidden by it.
- **The lane holds** while the default branch is red by that verdict (whether or not a change waits: the lane's
  look counts a red base as work, so the hold is recorded and shown), or production's newest rollout failed
  (revert, or fix forward); only a change marked to go first passes. Support raises one case while it holds, and one
  for each change made by hand that it put out (a change a run queued goes back to that run).
- **Rollouts.** The lane does not wait while a rollout soaks: it records which production rollout carries each change
  it landed and how it went (`rollouts.py`, from `[deploy]`'s record; a project that ships nothing is done when it
  lands). `factory pr landed` reads it.
- **Seen and measured.** `factory engine get /projects/{project}/landing` (and `factory pr queued`) is the lane with
  each reason. The ruler counts each landing from the lane's record: its rollout, and whether a later revert (a
  revert's pull request names the one it reverts) undid it.
- **Heard, not polled.** A step waiting on a pull request (the checks, and the lane when the candidate is the change's
  own head) names it (its result's `about`); while any run of a project waits on one, one upkeep workflow per project
  (`pr-listen/<project>`, `engine/engine/prlisten.py`) holds the forge's own stream on each such pull request (on
  GitHub `gh event listen`; another forge has none). Each attach and each event is a read of the pull request that
  sends the event reader's events for it under the same ids, so the step wakes within seconds and nothing starts
  twice. The set is the run log's: a step that begins or stops waiting tells the workflow, which ends when none is
  left; a stream that expired attaches again while it is wanted; one the forge refused (its limit on subscriptions)
  is logged and left to the poll until the set changes. It holds no run place and no awake hold: on wake each attach
  reads what stands. The two-minute poll stays the net for what no stream covers: CI on `lane/` candidates (no pull
  request to stream) and the default branch, issues, and a stream that could not attach or dropped events.
- **The landing flow** (`plugins/factory/sdlc/flows/landing.json`, block `factory:lane`) runs `factory pr lane`, one
  run at a time per project, with no agent and no human step; its schedule is its switch. Its first step
  (`factory:lane-look`, `factory pr queued`) needs no checkout and ends the run when the lane has nothing to do
  (`lane.pending`: nothing waits, every landed change's rollout is recorded, no run waits for the lane's word on a
  settled change, nothing holds, nothing labelled by hand),
  so an idle start makes no worktree and runs no setup. It starts on what changes what it reads: a change queued
  (`lane.queued`, which `factory pr queue` leaves for the runner), a rollout ending (`rollout.failed`, and
  `rollout.succeeded` for every healthy one, engine/watch.py); a red default branch is fixed through the lane too (a
  change marked to go first). Its hourly schedule only catches a missed event: a pull request labelled by hand, a
  default branch fixed outside the lane.
- **The delivery flows' tail** is the lane's: after your yes, `queue` puts the change in the lane (`factory pr queue`;
  `factory pr land` says the same) and `landed` reads the lane's record (`factory pr landed`); until the change is
  landed with its rollout final, or put out, the step waits, holding nothing, for the lane's word on it (`lane.landed`,
  `lane.out`), which each landing pass sends to the runs waiting on a settled change (`lane.owed`); then `factory task
  step close` closes the run's task, from the same record (the task is done when its rollout is healthy, never on
  merge: the PR only names it). A tracker that fails to close it is the world's, not the change's (exit 75): the step
  runs again, and a landed change never goes back to its build. Put out, the word sends it back to its owner: `conflict` to the sync step, `checks` to the
  build with the log, `rollout` ends the run (the lane holds and asks). Before the merge approval, `unasked`
  (`factory pr unasked`) applies the `[landing]` rules: after a sync whose resolution stayed within the conflicting
  lines (`gitrepo.within`) your yes stands (`ask_after_repair`), and a flow named in `unasked` lands without asking
  on green checks, a clean review and no protected file. The approval then passes as automatic; otherwise you are asked.
- **A conflict the forge reports is confirmed by git** before a repair starts: `pr.conflicted` fires only when git
  conflicts merging the head into the base (`events.py`).
- **A merged pull request is the goal.** One the person merged by hand has landed: the lane records it so, at the
  forge's merge commit, whether it waited in the lane (`prepare`) or the run's `queue` step finds it merged (`enter`),
  so the lane stays its record's one writer and `landed` reads only the record. The checks step on a merged pull
  request ends `merged`, which the flows route to `queue` (whose `requires` takes the merge for the person's yes);
  nothing goes back to a build. Only one closed without merging is gone.
- **The default branch moved outside the lane:** the candidate is built again on it. A run of the lane that stopped
  goes on from its record, with the candidate it had.
- `[landing] candidates` tests more than one at once: the second on the default branch plus the first.
- CI must run on a push to `lane/**`: `factory ci check` says when no workflow does.

## Shape (modules.md)

A framework-free core (`sfactory/merge/`: the rules, `decide.permits` as a pure function of a pull request, its files
and the policy, the code/world classifier), a port for the forge (the pull request, its checks and files, labels,
comments, re-run), a GitHub binding over `gh` beside the CI provider (`sfactory/ci/github.py`). The core's tests run on
a fake forge; the conformance suite a second binding must pass arrives with that binding. A flow lands through the
lane (`factory:queue`, `factory:landed`). The policy is read from the default branch: a pull request cannot change its
own gate.

## Slices

1. **The contract and the core**: the rules, the classifier, the forge port and a fake. The existing project script's
   tests were ported first, generically, as the contract.
2. **`[merge]` and the GitHub binding.**
3. **A project moves**: its `[merge]` section replaces its script's constants; the script goes. The CI runner-fault
   retry moved into `sfactory/ci` beside the provider that owns CI health (`ci_hold`).
4. **The lane** lands every change and waits for its rollout through `[deploy]`. The gate's own merge and deploy watch
   (`[merge] method`, `risky`, `watch_deploy`) went with it: a project that still sets one is told by `factory sdlc
   check` (`config.RETIRED_KEYS`).

## Open

- A forge other than GitHub: the port is written for it, the second binding waits for the first project that needs it.
- Whether `ASK` should be a decision record (the hold label as a mirror of it, design: decisions.md) in slice 3 or after.
