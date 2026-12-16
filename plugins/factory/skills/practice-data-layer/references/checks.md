# Data layer checks

## Design checks

- Does the design name the store function for every read and write it needs, and who calls each? A caller that needs a model or a session is a `store-only` breach.
- For each new foreign key: the delete behaviour (restrict, cascade, set null) and why; for each delete, the guarded helper (`guarded-delete`).
- For each new error: where it is mapped at the edge, and whether a retrying caller retries it (`error-map`, `retries`).
- For each list: the sort, the page size cap and the index that serves the filter (`paginate`); for each relation read in a loop, how it is loaded (`no-n-plus-one`).
- For each schema change: the migration steps across releases, what the previous release does against the new schema, and what is lost on downgrade (`migration-*`). A one-release rename or a drop in the same release as the code change is a finding.
- For each stored fact: its single writer, and who the design makes call it. A second writer, or a derived value recomputed in a consumer, is a finding (`one-writer`).
- For each amount, quantity or rate: column type and scale, currency, rounding place (`exact-numbers`); what an unknown value looks like end to end.

## Signs in a diff

Grep the changed files, then read around each hit; report only what the change introduces.

- `store-only`: model or ORM-session imports (`sqlalchemy`, `django.db`, `gorm`, `@prisma/client`, `ActiveRecord::Base`) in a route, job, service or UI module; raw SQL strings outside the store and migrations.
- `session-scope`: `Session(`, `sessionmaker(`, `.commit()`, `.rollback()`, `begin()` outside the store's scope helper; a `session` parameter on a public function. Django: `transaction.atomic` nested without need is fine; ActiveRecord: `transaction do` around calls that each open their own is fine. GORM: `db.Begin()` held across calls; Prisma: `$transaction` callback that calls other store functions on the global client instead of the transaction client.
- `plain-returns`: store functions typed to return a model class, `return row`/`return obj` without conversion, `.all()` or `scalars()` results returned unconverted; DTO fields filled after the scope closes. Django `QuerySet` and ActiveRecord relations returned across the boundary are the same breach (lazy, still a query).
- `guarded-delete`: `session.delete(`, `.delete()` on a queryset, `destroy`, `db.Delete(`, `prisma.x.delete(` outside the helper; `ondelete="CASCADE"`, `on_delete=CASCADE`, `dependent: :destroy`, `onDelete: Cascade` without a stated reason.
- `error-map`: `except NotFound`/`IntegrityError` and an `HTTP` status inside a route; the data layer building a response or status; errors mapped in more than one place; catching a database error and returning null.
- `retries`: an insert in a retried caller with no lookup by natural key or unique constraint; broad `except` around store calls that turns every error into non-retryable (or retryable).
- `no-n-plus-one`: a store call, `.get(`, `.filter(`, `findUnique` or attribute access on a relation inside a `for` or comprehension. SQLAlchemy: missing `selectinload`/`joinedload`. Django: missing `select_related`/`prefetch_related`. ActiveRecord: missing `includes`. GORM: missing `Preload`. Prisma: missing `include`.
- `paginate`: `.all()`, `findMany()` or `SELECT` without `LIMIT` behind a list endpoint; `LIMIT` or `OFFSET` with no `ORDER BY`; `len(rows)`, `sum(` or `count` over fetched rows instead of `COUNT`/`SUM` in SQL.
- `migration-ships`: a model, column or index change in the diff with no new file under the migrations folder; a migration with an empty or `pass` downgrade (`down`, `reverse`) and no stated reason.
- `migration-compatible`: `ALTER TABLE ... RENAME`, `rename_column`, `RenameField`, `alter_column(... nullable=False)` or `ADD COLUMN ... NOT NULL` without a default, in the same change as the code that stops using the old name.
- `migration-no-data-loss`: `DROP TABLE`, `DROP COLUMN`, `drop_column`, `RemoveField`, `TRUNCATE`, a narrowing `ALTER ... TYPE`, or `DELETE FROM` in a migration; a finding only when the same change still uses the dropped column or the design states no decision for the loss (a copy step, or a recorded call that the data is disposable, clears it).
- `one-writer`: an `UPDATE`, `.update(`, `.save(` or assignment to a column the project's CLAUDE.md names an owner for, from another module; a total recomputed in a consumer.
- `exact-numbers`: `float`, `Float`, `double`, `real`, `number` or `Number(` on an amount or rate; `Numeric` with no precision and scale; `or 0`, `?? 0`, `COALESCE(x, 0)` on a nullable money or price column; amounts of different currencies summed.
