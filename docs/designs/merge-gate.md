# The merge gate: one owner of "may this land", for every project

Status: built (slices 1 and 2: `sfactory/merge/`, `factory pr`, the blocks, reviewed against the script it replaces); slices 3 and 4 are a project's move. Found landing the first ticket end to end: a project's own 775-line script decided *may this pull
request merge*, a second (900 lines) decided *was the red CI the code's or the runner's*, and a third watched the
deploy. All three are the same three questions in every project, answered by a project's code: the factory's flow
could not tell a cancelled runner from a failed test, so it sent a pull request back to be rebuilt. A rule a
project has to re-write is a rule the next project gets wrong.

## What is generic, what is the project's

| The factory owns (same everywhere) | The project says (`.factory.toml [merge]`) |
|---|---|
| the verdict: `MERGE`, `ASK` (a person holds it), `FIX` (the work is wrong), `WAIT` (the world is busy) | nothing: the four words are the contract |
| the checks: the gate check green on the PR's exact head, every other check green, no conflict, not behind the default branch in code, the default branch's own CI not red | `[ci] gate` (the gate check's name, already there) |
| **code or world**: a check that ended `failure` is the code's; one `cancelled`, `timed_out` or never started is the world's: re-run once per head, then exit 75 (the flow runs the step again, never the build) | nothing |
| the merge: pinned to the head the decision was given for, the branch deleted | `merge = "merge"` or `"squash"` |
| the decision: a held pull request is `ASK`; a merge approval is of a head (`binds: head`) | `hold_label` |
| the project's own bar | `review_block` (a code PR's body must carry it), `docs_only` globs (such a PR needs its own checks, not the gate), `risky` globs (never block; noted on the PR, and the deploy is watched), `watch_deploy` (a command that exits 0 once the merge is live) |

The whole project side is five lines:

```toml
[merge]
review_block = "## Review gate"
docs_only = ["docs/**", "*.md"]
risky = ["infra/**", ".env*", "Makefile"]
watch_deploy = "make deploy-status"
```

Everything else has the default above. Nothing here is a flow setting: *whether* a flow asks a person is the flow's
(`asks`, `binds`, `requires`); *may it land* is the gate's, the same answer for a person at a terminal and a flow.

## Steps, not a script

Landing is not one thing a flow calls: it is a gate, a merge and a deploy watch, and a flow decides which it has, in
what order, and what each does when it fails. So each is a command and a block (`factory pr gate --wait-minutes`,
`merge`, `watch`; `factory:merge-gate`, `factory:merge`, `factory:watch-deploy`), and `factory:land-pr` is only the
three in a row. Waiting for the checks on the head is a part of its own, apart from may-this-land (`factory pr
checks`, `factory:ci-checks`, `sfactory/merge/checks.py`): passed, red with the failed jobs' log (read by the CI
provider, `failed_logs`), or the world's; holds, reviews and conflicts are not its business, so a flow waits for CI
right after the build, long before it asks may-this-land. Each step is then an ordinary step with the settings every step has: `requires` the decision to merge
(and a decision `binds: head`, so a retry that changed the work asks again), `on_fail` (stop, continue, back to an
earlier step), `exits` (the gate reports `conflict`; `docs/factory-sdlc.md` owns what a flow does with it), `transient_exits` and `transient_retries` for the world's failures (the gate exits 75 itself), `inputs`
for how long to wait, `env` for what the merge deploys to. A flow that merges without a gate, or watches a deploy by a
step of its own, changes steps, not code. A project's constants are `[merge]`; nothing here is a script to edit.

## The lane: one way onto the default branch

Landing is one lane per project, so nothing else moves the default branch between a change's test and its landing
(`sfactory/merge/lane.py`, its record `queue.py`, plain git in `gitrepo.py`). `factory pr queue N` is the yes: the
change takes its place in the lane's own record at the head the yes was for, the hold comes off and the `landing`
label goes on (a person labels a pull request made by hand the same way; `landing:first`, or a revert, jumps the
line and may pass a held lane). `factory pr lane` lands what is queued, one after another; `factory pr queued` shows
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
  lands). `factory pr watch` waits on the same rollout when the project names no `[merge] watch_deploy` command.
- **Seen and measured.** `factory engine get /projects/{project}/landing` (and `factory pr queued`) is the lane with
  each reason. The ruler counts each landing from the lane's record: its rollout, and whether a later revert (a
  revert's pull request names the one it reverts) undid it.
- **The landing flow** (`plugins/factory/sdlc/flows/landing.json`, block `factory:lane`) runs `factory pr lane`, one
  run at a time per project, with no agent and no human step; its schedule is its switch. Its first step
  (`factory:lane-look`, `factory pr queued`) needs no checkout and ends the run when the lane has nothing to do
  (`lane.pending`: nothing waits, every landed change's rollout is recorded, nothing holds, nothing labelled by hand),
  so an idle tick makes no worktree and runs no setup. A failed rollout, and the first healthy one after it
  (`rollout.failed`, `rollout.succeeded`, engine/watch.py), start it at once.
- **The delivery flows' tail** is the lane's: after your yes, `queue` puts the change in the lane (`factory pr queue`;
  `factory pr land` says the same) and `landed` waits for it to land and for its rollout (`factory pr landed`), reading
  the lane's record only; then `factory task step close` closes the run's task, from the same record (the task is
  done when its rollout is healthy, never on merge: the PR only names it). Put out, the word sends it back to its owner: `conflict` to the sync step, `checks` to the
  build with the log, `rollout` ends the run (the lane holds and asks). Before the merge approval, `unasked`
  (`factory pr unasked`) applies the `[landing]` rules: after a sync whose resolution stayed within the conflicting
  lines (`gitrepo.within`) your yes stands (`ask_after_repair`), and a flow named in `unasked` lands without asking
  on green checks, a clean review and no protected file. The approval then passes as automatic; otherwise you are asked.
- **A conflict the forge reports is confirmed by git** before a repair starts: `pr.conflicted` fires only when git
  conflicts merging the head into the base (`events.py`).
- **The default branch moved outside the lane:** the candidate is built again on it. A run of the lane that stopped
  goes on from its record, with the candidate it had.
- `[landing] candidates` tests more than one at once: the second on the default branch plus the first.
- CI must run on a push to `lane/**`: `factory ci check` says when no workflow does.

## Shape (modules.md)

A framework-free core (`sfactory/merge/`: the verdict, `decide` as a pure function of a snapshot, the code/world
classifier), a port for the forge (the pull request, its checks and files, merge, update-branch, re-run), a GitHub
binding over `gh` beside the CI provider (`sfactory/ci/github.py`), The core's tests run on a fake forge; the conformance suite a second binding must pass arrives with that binding.
`factory pr gate <n> [--json]` is thin; a flow lands through the lane (`factory:queue`, `factory:landed`). Exit
codes: 0 merged (or MERGE), 1 FIX or ASK (a person has work), 2 WAIT (nothing to do yet, or still waiting at the deadline), 75
the world failed twice. The policy is read from the default branch: a pull request cannot change its own gate.

## Slices

1. **The contract and the core**: the snapshot and verdict types, `decide`, the classifier, the forge port, a fake and
   the conformance suite. The existing project script's tests are ported first, generically, as the contract: the new
   code must pass what the old one was held to.
2. **`factory pr gate|land`, `[merge]`, the block**, with the GitHub binding.
3. **A project moves**: its `[merge]` section replaces its script's constants; the script becomes a one-line call and
   then goes. The CI runner-fault retry (what the runner ended, re-run once) moves into `sfactory/ci` beside the
   provider that already owns CI health.
4. **The deploy watch** through `watch_deploy`, so no project script reads a deployer's state.

## Open

- A forge other than GitHub: the port is written for it, the second binding waits for the first project that needs it.
- Whether `ASK` should be a decision record (the hold label as a mirror of it, design: decisions.md) in slice 3 or after.
