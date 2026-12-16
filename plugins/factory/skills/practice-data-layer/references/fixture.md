# Fixture: data-layer

Run the practice lens against each snippet; the first must produce the finding, the second none.

## Breaks `data-layer.guarded-delete` (and `data-layer.plain-returns`)

Expected: `[major] accounts.py: bare delete of a row other rows reference, and an ORM entity returned past its session. Fix: delete through the guarded helper that raises an in-use error; return a DTO built inside the scope.`

```python
# OrderRow.account_id references AccountRow, so other rows point at this one
def remove_account(account_id):
    with new_session() as session:
        row = session.get(AccountRow, account_id)
        session.delete(row)
        return row
```

## Fine

```python
def remove_account(account_id: str) -> None:
    with transaction():  # re-entrant scope: joins an outer one
        row = _get_or_raise(AccountRow, account_id)  # raises NotFound
        _delete_or_raise_in_use(row, entity="account")  # raises InUse; the edge maps it
```
