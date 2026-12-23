# Design

A proposal for one change, written before it is built, so the people who decide can agree on the approach.

## Problem

What is wrong or missing today, for whom, and how we know.

## Goals and non-goals

What this change must achieve, and what it deliberately leaves out.

## Proposal

How it works: the parts that change, the data, the interfaces, and what a user sees.

## Base and layers

The generic base this stands on, built first: the interface and its contract tests, then the first implementation
on it (a second only when it is needed). Which layer owns each part: the model (rules, no I/O), the store (the only
code that touches a database), providers (the only code that talks to an outside system), the service (the only
code that acts: checks, authorises, logs) and the faces (API, CLI, UI: translate only). What the database holds,
and what is only a cache of a record kept elsewhere.

## Scope

The files the change will create, change or delete, and the tasks that must be done first, as one block a step reads:

```toml
files = ["path/from/the/repo/root.py"]
blocked_by = []  # task keys
```

## Alternatives

The other approaches considered, and why this one wins.

## Risks and how to undo it

What could go wrong, how we would notice, and how to roll it back.

## Rollout (optional)

The order of the work, flags, migrations and who is told.

## Open questions (optional)

What the decision still depends on.

- [ ] The problem is real and worth solving now
- [ ] The proposal is the simplest that meets the goals
- [ ] The base comes first: an interface with contract tests, then its first implementation
- [ ] Each layer keeps its duty, and only the store touches the database
- [ ] It can be undone
