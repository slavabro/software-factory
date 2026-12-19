"""A list's narrowing and presentation as data (docs/designs/design-system.md, "A list page"): a page declares its
`Spec` once, the registry of filter dimensions, groupings, sorts and views; `State` reads the query, says which items
show, in what groups and order, how many each choice would give, and every choice's address. No HTML: `ui.toolbar`,
`ui.list_table` and `ui.list_cards` draw it. A new dimension is one more `Facet` or `Grouping`.

Each filter takes one value at a time. A choice equal to its default (the first of its list) stays out of the
address."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Generic, NamedTuple, TypeVar
from urllib.parse import urlencode

T = TypeVar("T")
RESERVED = ("view", "group", "sort")


@dataclass(frozen=True)
class Choice:
    key: str
    label: str


@dataclass(frozen=True)
class Facet(Generic[T]):
    """One filter dimension: its query key, its name, every value it can take (in menu order) and an item's values."""
    key: str
    label: str
    values: Sequence[Choice]
    of: Callable[[T], Collection[str]]

    def word(self, value: str) -> str:
        return next((v.label for v in self.values if v.key == value), value)


class Band(NamedTuple):
    """The group an item sits in: bands show by `order`, then title."""
    order: int
    key: str
    title: str


@dataclass(frozen=True)
class Grouping(Generic[T]):
    """One way to group the list. Without `of`, not grouped: every item in one list (`ONE_LIST`)."""
    key: str
    label: str
    of: Callable[[T], Band] | None = None


ONE_LIST: Grouping[Any] = Grouping("none", "One list")  # a list offers it by naming it among its groupings


@dataclass(frozen=True)
class Sort(Generic[T]):
    """One order inside each group. With `value`, the largest comes first and an item with none comes last; without,
    by name. Ties are by name."""
    key: str
    label: str
    value: Callable[[T], float | None] | None = None

    @property
    def direction(self) -> str:
        return "ascending" if self.value is None else "descending"


@dataclass(frozen=True)
class Spec(Generic[T]):
    path: str
    name: Callable[[T], str]
    facets: Sequence[Facet[T]] = ()
    groupings: Sequence[Grouping[T]] = ()  # each list's first is its default
    sorts: Sequence[Sort[T]] = ()
    views: Sequence[Choice] = ()

    def __post_init__(self) -> None:
        keys = [f.key for f in self.facets]
        if len(set(keys)) != len(keys) or set(keys) & set(RESERVED):
            raise ValueError(f"a list's filter keys are each their own and none of {', '.join(RESERVED)}: {keys}")
        if not self.groupings or not self.sorts:
            raise ValueError("a list has at least one grouping and one sort")

    def defaults(self) -> dict[str, str]:
        return {"view": self.views[0].key if self.views else "", "group": self.groupings[0].key,
                "sort": self.sorts[0].key}


@dataclass(frozen=True)
class State(Generic[T]):
    spec: Spec[T]
    view: str
    group: str
    sort: str
    chosen: Mapping[str, str]  # facet key → the value in use; a value no item has matches nothing

    @classmethod
    def read(cls, spec: Spec[T], args: Mapping[str, str]) -> State[T]:
        allowed = {"view": [c.key for c in spec.views], "group": [g.key for g in spec.groupings],
                   "sort": [s.key for s in spec.sorts]}
        default = spec.defaults()
        use = {k: args.get(k, "") if args.get(k, "") in allowed[k] else default[k] for k in RESERVED}
        return cls(spec, use["view"], use["group"], use["sort"],
                   {f.key: args[f.key] for f in spec.facets if args.get(f.key)})

    def url(self, **change: str) -> str:
        """The list's address with `change` applied ("" removes a filter)."""
        keys = [*RESERVED, *(f.key for f in self.spec.facets)]
        if unknown := set(change) - set(keys):
            raise KeyError(f"not a choice of this list: {', '.join(sorted(unknown))}")
        now = {"view": self.view, "group": self.group, "sort": self.sort, **self.chosen, **change}
        default = self.spec.defaults()
        kept = [(k, now[k]) for k in keys if now.get(k) and now[k] != default.get(k)]
        return self.spec.path + (f"?{urlencode(kept)}" if kept else "")

    def cleared_url(self) -> str:
        return self.url(**{f.key: "" for f in self.spec.facets})

    def shown(self, items: Sequence[T], skip: str = "") -> list[T]:
        """The items every chosen filter keeps (`skip`: leave that dimension's out)."""
        wanted = [(f, self.chosen[f.key]) for f in self.spec.facets if f.key != skip and self.chosen.get(f.key)]
        return [x for x in items if all(value in f.of(x) for f, value in wanted)]

    def counts(self, facet: Facet[T], items: Sequence[T]) -> Counter[str]:
        """How many items each of `facet`'s values would show, under the other dimensions' choices."""
        return Counter(v for x in self.shown(items, skip=facet.key) for v in set(facet.of(x)))

    def active(self) -> list[tuple[Facet[T], str]]:
        return [(f, self.chosen[f.key]) for f in self.spec.facets if self.chosen.get(f.key)]

    def arranged(self, items: Sequence[T]) -> list[tuple[Band | None, list[T]]]:
        """The shown items in their groups, each group in the sort in use. Not grouped: one list, its band None (and
        nothing at all when no item shows)."""
        value = next(s.value for s in self.spec.sorts if s.key == self.sort)
        grouping = next(g for g in self.spec.groupings if g.key == self.group)

        def order(x: T) -> tuple[bool, float, str]:
            v = value(x) if value else 0.0
            return v is None, -(v or 0.0), self.spec.name(x).lower()

        shown = sorted(self.shown(items), key=order)
        if grouping.of is None:
            return [(None, shown)] if shown else []
        bands: dict[Band, list[T]] = {}
        for x in shown:
            bands.setdefault(grouping.of(x), []).append(x)
        return sorted(bands.items(), key=lambda kv: (kv[0].order, kv[0].title.lower()))
