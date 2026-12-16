# Review: #301 — Every kind of task starts a flow that does its work

**Design:** [design.md](design.md)

## What This Does

Starting a task now runs a flow that does that kind of work, and a kind with no flow says so instead of closing the task.

- Quality tasks run "Quality fix", design tasks "Design to main", decision tasks "Decide"; feature tasks keep "Feature delivery".
- The old placeholder "Review" is gone; "Decide" is the same three steps under an honest name.
- Start refuses a kind with no flow, saying which kind, which department and how to bind one.
- The Desk shows the flow before Start runs.

## Data Changes

- None. No stored data changes; a task's labels change only when a flow runs.

## Promises that change

- Starting a quality task never closes it by an approval; only its merged PR does.
- Starting a task whose kind has no flow is refused and changes nothing.
- A department the factory adds later must either get a flow or be declared "no flow yet", or the build fails.

## Risks

- Product, release and upkeep tasks cannot be started until their own flows exist (three follow-up tasks).
- Operations tasks share "Decide" with decisions, so one approval closes them. Open question for you below.
- A project that bound `review` in its own actions file gets a clear error and must rename it to `decide`.

## Decisions for you

- Operations under "Decide": keep it for now, or add a kind-level binding so operations waits for its own flow? Recommended: add the kind-level binding.
