---
name: practice-data-layer
description: "Best practice for the persistence layer (ORM or query layer): transactions, plain returns, guarded deletes, N+1, pagination, safe migrations, one writer per invariant. Use when designing or changing models, queries, migrations or repositories."
metadata:
  department: design
---

# Data layer practice

The reviewer reads `references/checks.md` (its test is `references/fixture.md`); the project's addendum (where its store, helpers and invariant owners live) is shown by `factory practices show data-layer`.

## Digest

- data-layer.store-only: persistence code sits in one layer; other layers see plain data, not ORM entities.
- data-layer.session-scope: one owner of each transaction boundary: a multi-call operation commits or rolls back as one unit, and callers do not commit half of one.
- data-layer.plain-returns: store functions return plain data objects (DTOs), never ORM entities, and read no attribute after the session closes.
- data-layer.guarded-delete: a row other rows reference is deleted only through one helper that raises an in-use error, backed by foreign keys that state their delete behaviour (restrict).
- data-layer.error-map: domain errors are one set, mapped once at the edge (API/CLI); the data layer raises them and never builds responses.
- data-layer.retries: a store function called by a retried caller (job, queue consumer, workflow step) is idempotent, and the caller treats domain errors as non-retryable and transient database errors as retryable.
- data-layer.no-n-plus-one: collections a caller will read are loaded in the same query or one batched query, never one query per row.
- data-layer.paginate: any list that can grow is paginated with a stable order, and counts and sums run in SQL, not in application loops.
- data-layer.migration-ships: every schema change ships a reversible migration in the same change, reviewed by hand (autogeneration misses defaults, precision and special indexes), and tests that build the schema from models stay in step with it.
- data-layer.migration-compatible: a migration leaves the schema usable by the release still running: add first, backfill, switch, and drop or rename only in a later release.
- data-layer.migration-no-data-loss: a migration never destroys data the running release still reads or that no recorded decision calls disposable; the design names what is dropped and why.
- data-layer.one-writer: every business invariant (a balance, a status, a derived total) has exactly one writer, found through the project's CLAUDE.md; all other code calls it and never writes the fact itself.
- data-layer.exact-numbers: money, quantities and rates are exact decimals with a stated precision and currency, never floats; unknown stays null and is never turned into zero.

## Why and how

**store-only.** The persistence layer owns the schema (engineering rules section 3). A model imported in a route or a job couples every caller to the table shape, and the next column change breaks them all. Ask: if a table is renamed, how many files change? Frameworks whose convention is active-record (Rails, Django) satisfy this by keeping queries in models, managers or services, not scattered through views and handlers.

**session-scope.** One scope owns the boundary: `transfer()` that calls `debit()` and `credit()` commits or rolls back as one. A re-entrant scope that joins the outer transaction does it without a session argument. Passing sessions around invites a caller to commit half of an operation, or to leave one open.

**plain-returns.** An ORM entity returned past its session raises on first lazy access (`DetachedInstanceError`, a closed connection) or silently issues queries from a template. A DTO is also the contract tests and the API share. Return the DTO, convert inside the scope.

**guarded-delete.** A bare `delete` on a referenced row either fails with a raw integrity error or, with cascade, erases history. One helper checks references and raises `InUse`, which the edge maps. Cascade is a decision a design states per foreign key, not a default.

**error-map.** A new error is added to the one set and mapped in one place, so the edge never answers differently for the same cause. The data layer raises domain errors; it knows nothing of responses.

**retries.** `create` after a crash replays: it looks the row up by its natural key (a workflow or request id) and returns it. A not-found is not fixed by retrying, a dropped connection is.

**no-n-plus-one / paginate.** Eager-load by shape: a to-many relation with a separate batched query (select-in), a to-one with a join. Page by a stable sort plus a cursor or offset, and cap the page size; an unordered page skips and repeats rows.

**migration-ships / compatible / no-data-loss.** Deploys overlap: for minutes the old release runs on the new schema. So a rename is add, dual-write or copy, switch reads, and drop in a later release; a new non-null column has a default or is added nullable first. The downgrade restores structure; if data cannot come back, say so in the migration and why. Dropping data is allowed only where a recorded decision calls it disposable (a cache, a derived table) or the running release no longer reads it; a column still used in the same change is the finding.

**one-writer.** If two modules write the same column, they will disagree after the next change. The owner is named in the project's CLAUDE.md; a design that adds a second write path adds an owner call instead. Derived values (a total, a staleness flag) are computed by their owner, never re-derived at the call site.

**exact-numbers.** `0.1 + 0.2` is not `0.3` in a float; a sum of floats drifts by cents. Store numeric with scale, carry the currency, add amounts only in one currency, and keep the type from column to DTO to JSON (a string or decimal, not a double). A missing price is `None` and shown as unknown; zero is a claim.
