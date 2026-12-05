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

The business logic lives in the workflows the organisation defines, per department: agents, code, human decisions
and the formats each step leaves. Code supplies the parts (step kinds, blocks, providers) and never hard-codes the
process. Every action has a default workflow from day one: work on something defaults to one human review step, a
plain record change to one step that applies it; a department replaces either with its own.
