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

## Shape (modules.md)

A framework-free core (`sfactory/merge/`: the verdict, `decide` as a pure function of a snapshot, the code/world
classifier), a port for the forge (the pull request, its checks and files, merge, update-branch, re-run), a GitHub
binding over `gh` beside the CI provider (`sfactory/ci/github.py`), The core's tests run on a fake forge; the conformance suite a second binding must pass arrives with that binding.
`factory pr gate <n> [--json]` and `factory pr land <n>` are thin; `factory:land-pr` is the block a flow uses. Exit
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
