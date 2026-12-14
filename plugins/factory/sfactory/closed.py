"""A table over a closed list (the input forms, a block's kinds, a status) that cannot drift from the list.

A closed list is data, and each layer that shows or runs its values keeps its own table keyed by it. `covering` is how
a table is made: it names the list it must cover, and a value missing from the table, or one the list no longer has,
stops the program where the table is defined, on import, so in every test, in CI and at start-up, with the table's
name and the values at fault. A new value in the list is therefore a new row in every table, or nothing runs; no
per-table test is needed, and a table added tomorrow gets the same guarantee by using this."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import TypeVar

V = TypeVar("V")


def covering(name: str, keys: Iterable[str], table: Mapping[str, V]) -> dict[str, V]:
    """`table`, once it has a row for every one of `keys` and none besides."""
    want = list(keys)
    missing = [k for k in want if k not in table]
    extra = [k for k in table if k not in want]
    if missing or extra:
        raise TypeError(f"{name}: " + "; ".join(
            ([f"no row for {', '.join(missing)}"] if missing else []) + ([f"unknown {', '.join(extra)}"] if extra else [])))
    return dict(table)

