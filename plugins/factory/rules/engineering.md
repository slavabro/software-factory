# Engineering rules

The rules every system the factory builds is designed and reviewed against: the factory itself and every product.
A project's own rules add to these and never relax them. Print them with `factory rules`.

## 1. Foundation first, no technical debt

Build the right base before what stands on it, the way it is meant to end up: no stopgap planned to be replaced, no
"for now" version. When the base a task needs is missing, building that base is the task. Review findings are fixed
before landing, not deferred.

## 2. The generic base before its first use

A capability starts as its generic base, then its first use on it:

1. **The interface** (the port): what the rest of the system calls, in the system's own words, with the capabilities
   an implementation declares instead of assumes.
2. **Its contract tests:** one suite every implementation must pass, run against an in-memory implementation always.
3. **The first implementation** (the adapter) on it, passing the suite.

A second implementation comes when something needs it, and plugs in without changing anything above the interface.
Never build the one-provider version first and generalise later: a tracker port, then GitHub; a deploy record, then
its first provider.

## 3. Each layer keeps its duty

| Layer | Its only duty |
|---|---|
| model | the domain's types and rules; no I/O |
| ports | the interfaces the layers above call |
| providers | the only code that talks to an outside system |
| store (the data access layer) | the only code that touches a database; it owns the schema |
| service | the only code that acts: checks the rules and the caller's rights, previews, starts the work, logs who |
| read models | compose what the faces show from the store; read only |
| faces (API, CLI, UI) | translate only: parse, call the service, render its result; each has every capability |

Say what the database holds and what is only a projection of a record kept elsewhere (a projection is rebuilt by
reading again). No business rule lives in SQL, and no SQL lives outside the store.

## 4. Every change is a workflow run

In a system built on a workflow engine (Temporal), no face changes state itself. The service checks and previews a
change, then starts the workflow bound to that action; the workflow's steps do the work through providers, durably,
visibly and retried. Reads come from projections that workflows keep current.
**Read your writes:** a change returns only once it can be read back (the service waits for the record, bounded), so
what a face shows next is what happened; no face sleeps, polls or asks the person to reload, and a change not yet
recorded is said to be only sent.
**A step tried again changes nothing:** an activity runs more than once (a timeout a sleeping machine caused, a
worker that stopped before it answered), sometimes while the first try still runs. Every write names what it writes
(the run, the step, its attempt, the event's id), a second try waits for the first and returns what was recorded,
and each activity says why it is safe to run twice. A failure of the engine's own is recorded as the engine's, with
why where a person reads it, and the run can go on from there.

The business logic lives in the workflows the organisation defines, per department: agents, code, human decisions
and the formats each step leaves. Code supplies the parts (step kinds, blocks, providers) and never hard-codes the
process. Every action has a default workflow from day one: work on something defaults to one human review step, a
plain record change to one step that applies it; a department replaces either with its own.

## 5. One owner of what differs between operating systems

Code runs the same on macOS and Linux. Whatever differs between operating systems is in one module per system: how
a job runs as a service or on a timer, how it keeps running after logout, a desktop notification, opening a file,
keeping the machine awake, reading its memory. That module is one interface with one entry per OS and contract tests
every entry passes. Every other file calls it and never names an OS, its service or package manager, or its desktop
tools. Installing a tool is data: the factory's tool catalog (`factory machine setup`) knows each package manager.
`factory os check` holds it in CI: `[os]` in `.factory.toml` names the owner, and `[os.exempt]` names each file that
targets one OS on purpose (a Docker image, a Linux-only server's installer), with why.

## 6. No magic values

Behaviour follows state and events. For any value that decides behaviour (a time, a count, a retry limit, a size, a
threshold, a percentage), try in order:

1. **State, status or event:** wait on the event itself, not a poll or a timer; detect a crash by the process ending,
   not a timeout; wait on an outside system's own end state, under that system's own limit.
2. **A probe** that asks the system directly.
3. **Derive it** from facts the system already holds: retry once per distinct cause, and the same cause twice goes to
   a person; keep everything and let the view decide how much to show.
4. **Only then a chosen value,** with a written reason why 1 to 3 can't work.

This applies to settings too: a setting is not a way around the order. A timeout, a retry count or a threshold is
chosen with that care, never as a default guess. The only numbers left are the person's policies, read from a setting
with that reason, and cited facts of the outside world, such as an API limit or an exit code. Never a tuned or measured
guess, and never the same value twice. Wherever several things run at once, how many is always a setting with one
owner, and its default is derived (the machine's cores, or all that are planned); the person may raise or lower it.
Tests drive time with events or a controlled clock, never sleeps. Designs
answer it as `principles.no-magic-values`.

## 7. Code over agent

Whatever deterministic code can decide or do belongs in code, never in an agent. An agent is for judgment: designing,
writing code, finding what is wrong in a review, prose that needs to understand what it says. Everything mechanical is
code: deciding from state, choosing a branch, counting, parsing, rendering a page or a message from typed outputs,
filing, formatting, committing, picking which files, checks or lenses apply. The system computes it and hands the agent
the result, or does it with no agent at all.

The test: **could code decide or do this from state and typed outputs?** If yes, code does it. An instruction to an
agent that reads "run X, then if Y do Z" is code written in prose: paid for on every run, slower, and right only most of
the time.

It holds for flows as much as for skills, in every flow the system ships and every flow it creates or edits for a
project: a step that code can do is a script step, or a before or after action of the step it serves, never an agent
step. An agent step exists only for judgment and says which judgment it leaves. A step that mixes both is split: code
computes, and the agent judges what code handed it. What code cannot tell without guessing (whether a finding is real,
whether a document still says what is true) stays with the agent, and code checks the shape of its answer. Designs
answer it as `principles.code-over-agent`.

## 8. Seen, measured and changed in every face

Everything the system has is visible, measured and manageable, in every face. That is its settings and configuration,
the number of things it runs at once, its processes and their steps and routes, the parts processes are built from,
its rules, its limits, its failures with their causes and what was retried, the measures it keeps, its schedules, and
who holds what. A person sees each one, sees it measured where it is a number, and changes it, in the UI, the API and
the CLI alike.

The faces translate only (§3): each calls the one service entry for the thing, which checks and previews the change,
and the change is a workflow run (§4). No face has a capability the others lack, and nothing is reachable only by
editing a file by hand or by reading a log. What must not change from a face (a secret, an identity another system
keys by) is still shown, and says why it is fixed.

A check holds it: every setting the system declares, taken from its readers' own lists of keys, names the read that
shows it and the action that changes it, and a new setting without them fails the build. A new step, flow construct
or measure ships with its faces in the same change.
