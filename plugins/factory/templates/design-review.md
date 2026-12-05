# Design review

A reviewer's verdict on a design document: whether it should be built as written, and what must change first.

## Verdict

Approve, approve with changes, or rework; one sentence why.

## What works

The parts of the design that are right and should not change.

## Must change

Each problem that blocks approval, with what would fix it.

## Should consider (optional)

Improvements that don't block.

## Risks the design misses (optional)

What could go wrong that the design doesn't name.

- [ ] Every "must change" is addressed or answered
- [ ] The design builds its generic base (interface and contract tests) before the first implementation
- [ ] Each layer keeps its duty: rules in the model, SQL only in the store, outside calls only in providers, actions only in the service
