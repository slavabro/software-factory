# Review: #306 — The agent's box runs the gate's tests, says when it blocks something, and a stopped step keeps its output

**Design:** [design.md](design.md)

## What This Does

Agent steps now run the gate's tests inside their sandbox, say so clearly when the sandbox blocks something, and keep their output when they are stopped.

- Our code reads the process table through the operating system instead of running `ps`, which the sandbox refuses; the box itself stays as strict as it is.
- A command the box refuses is named once in the digest and the step's failure, with the fix, instead of showing up as hundreds of test errors.
- A `must_run` list in the config is proved by the agent probe before any run.
- A step stopped at its budget keeps what the agent said and its last commands, is not retried blindly, and the run says why.

## Data Changes

- A process's identity string changes format; nothing converts old ones (greenfield).
- The agent's raw output file becomes a stream of events.

## Promises that change

- Tests that need to look at processes pass or fail on their merits inside the agent's box.
- A step that ran out of time leaves a readable account of what it was doing.
- A step that ran out of its budget fails once, not twice.

## Risks

- Reading process info through the OS library is OS-specific code; each OS has its own reader and its own test.
- The guess that "Operation not permitted" means the box is a heuristic, kept per client, with tests for what it must not match.
- Runs open at deploy keep their old build (worker versioning), so the change is proved by a replay test.

## Decisions for you

- Should a stopped step also keep a half-written output file? Recommended: no, only the trail.
