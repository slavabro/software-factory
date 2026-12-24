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

Behaviour follows state and events. A number that decides behaviour (a time, a count, a retry limit, a size, a
threshold, a percentage, a budget) is allowed only as one of three:

- **A bound** that detects a failure where nothing signals it (a process that hangs): named for what it bounds,
  declared in one place, and correctness never depends on its exact value. Meeting it is reported as a failure, never
  taken as done.
- **A policy the person chooses:** a setting with its reason, not a code constant.
- **A fact of the domain,** such as a protocol or API limit: named, and its source cited.

Never a measured or tuned guess standing in for a missing signal, and never the same value in two places: derive a
value from state or from another declared value when you can. Tests drive time with events or a controlled clock,
never sleeps. Designs answer it as `principles.no-magic-values`.
