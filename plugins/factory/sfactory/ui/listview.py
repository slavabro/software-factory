"""A list's narrowing and presentation as data (docs/designs/design-system.md, "A list page"): a page declares its
`Spec` once, the registry of filter dimensions, groupings, sorts and views; `State` reads the query, says which items
show, in what groups and order, how many each choice would give, and every choice's address. No HTML: `ui.toolbar`,
`ui.list_table` and `ui.list_cards` draw it. A new dimension is one more `Facet` or `Grouping`.

Each filter takes one value at a time. A choice equal to its default (the first of its list) stays out of the
address."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Generic, NamedTuple, TypeVar
from urllib.parse import parse_qsl, urlencode, urlsplit

T = TypeVar("T")
RESERVED = ("view", "group", "sort", "q", "per", "page", "hide")
ALL = "all"  # the window of every record, whenever: what a view shows until the person picks a shorter one
# source: the calendar, in days: two weeks, a month, a quarter, a year (the windows a person picks a view's from)
WINDOWS = (14, 30, 91, 365)


def window(raw: str | None) -> int | None:
    """The days a view's `days` address key asks for; anything else (none, `all`, not a count) is every record."""
    return int(raw) if raw and raw.isdigit() and int(raw) > 0 else None


def window_words(days: int | None) -> str:
    """A window as a page says it after what it counts: "in the last 30 days", or "so far"."""
    return "so far" if days is None else "in the last day" if days == 1 else f"in the last {days} days"


def fold(items: Sequence[T], needs: Callable[[T], bool], glance: int) -> tuple[list[T], list[T]]:
    """(shown, folded): every item that needs the person (waiting on them, failing, held, overdue) is shown however
    many there are, and `glance` of the rest, in the items' order; the others fold behind "N more"."""
    shown: list[T] = []
    rest: list[T] = []
    others = 0
    for x in items:
        if needs(x):
            shown.append(x)
        elif others < glance:
            shown.append(x)
            others += 1
        else:
            rest.append(x)
    return shown, rest


@dataclass(frozen=True)
class Choice:
    key: str
    label: str


@dataclass(frozen=True)
class Facet(Generic[T]):
    """One filter dimension: its query key, its name, every value it can take (in menu order) and an item's values.
    `default`: the value in use when the address names none (a window of days), so it is never off and never a tag;
    without one, no value means every item."""
    key: str
    label: str
    values: Sequence[Choice]
    of: Callable[[T], Collection[str]]
    default: str = ""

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
class Quick:
    """A named set of filter values (All, Failures, Running), shown above the list. `filters`: facet key → value."""
    key: str
    label: str
    filters: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Spec(Generic[T]):
    path: str
    name: Callable[[T], str]
    facets: Sequence[Facet[T]] = ()
    groupings: Sequence[Grouping[T]] = ()  # each list's first is its default
    sorts: Sequence[Sort[T]] = ()
    views: Sequence[Choice] = ()
    quick: Sequence[Quick] = ()
    words: Callable[[T], Sequence[str]] = lambda x: ()  # what an item is found by besides its name
    per: int = 100  # the page size when the address names none

    def __post_init__(self) -> None:
        keys = [f.key for f in self.facets]
        if len(set(keys)) != len(keys) or set(keys) & set(RESERVED):
            raise ValueError(f"a list's filter keys are each their own and none of {', '.join(RESERVED)}: {keys}")
        if not self.groupings or not self.sorts:
            raise ValueError("a list has at least one grouping and one sort")
        if unknown := {k for q in self.quick for k in q.filters} - set(keys):
            raise ValueError(f"a quick view filters by the list's own filters, not {sorted(unknown)}")
        if self.per < 1:
            raise ValueError(f"a page holds at least one item, not {self.per}")

    def defaults(self) -> dict[str, str]:
        return {"view": self.views[0].key if self.views else "", "group": self.groupings[0].key,
                "sort": self.sorts[0].key, "q": "", "per": str(self.per), "page": "1", "hide": ""}


@dataclass(frozen=True)
class Page(Generic[T]):
    """One page of the arranged list: its bands with the items on it, each band's items in all, and where it is."""
    bands: list[tuple[Band | None, list[T]]]
    whole: Mapping[Band, Sequence[T]]
    total: int
    number: int
    pages: int
    first: int  # 1-based position of the page's first item; 0 when there is none


@dataclass(frozen=True)
class State(Generic[T]):
    spec: Spec[T]
    view: str
    group: str
    sort: str
    chosen: Mapping[str, str]  # facet key → the value in use; a value no item has matches nothing
    q: str = ""
    per: int = 100  # items a page holds; 0: every one, on one page (`per=all`)
    page: int = 1
    hidden: frozenset[str] = frozenset()  # column keys not shown

    @classmethod
    def read(cls, spec: Spec[T], args: Mapping[str, str]) -> State[T]:
        allowed = {"view": [c.key for c in spec.views], "group": [g.key for g in spec.groupings],
                   "sort": [s.key for s in spec.sorts]}
        default = spec.defaults()
        use = {k: args.get(k, "") if args.get(k, "") in allowed[k] else default[k] for k in allowed}
        asked = args.get("per", "")
        per = (0 if asked == ALL else int(asked) if asked.isascii() and asked.isdigit() and int(asked)
               else spec.per)  # any page size the person asks for, or all of it
        number = args.get("page", "")
        page = int(number) if number.isascii() and number.isdigit() and len(number) < 7 and int(number) else 1
        return cls(spec, use["view"], use["group"], use["sort"],
                   {f.key: args[f.key] for f in spec.facets if args.get(f.key) and args[f.key] != f.default},
                   args.get("q", "").strip(), per, page,
                   frozenset(k for k in args.get("hide", "").split(",") if k))

    def url(self, **change: str) -> str:
        """The list's address with `change` applied ("" removes a filter). Any change but the page itself or the
        columns goes back to the first page."""
        keys = [*RESERVED, *(f.key for f in self.spec.facets)]
        if unknown := set(change) - set(keys):
            raise KeyError(f"not a choice of this list: {', '.join(sorted(unknown))}")
        now = {"view": self.view, "group": self.group, "sort": self.sort, "q": self.q, "per": str(self.per or ALL),
               "page": str(self.page), "hide": ",".join(sorted(self.hidden)), **self.chosen}
        if set(change) - {"page", "hide"}:
            now["page"] = "1"
        now.update(change)
        default = {**self.spec.defaults(), **{f.key: f.default for f in self.spec.facets}}
        kept = [(k, now[k]) for k in keys if now.get(k) and now[k] != default.get(k)]
        joint = "&" if "?" in self.spec.path else "?"  # a list scoped by its path (one project's) keeps that scope
        return self.spec.path + (f"{joint}{urlencode(kept)}" if kept else "")

    def query(self) -> dict[str, str]:
        """The list's own choices as its address keeps them (`url`), with its scope: what a control beside the list
        keeps when it changes something else (a time window)."""
        return dict(parse_qsl(urlsplit(self.url()).query))

    def cleared_url(self) -> str:
        return self.url(q="", **{f.key: "" for f in self.spec.facets})

    def found(self, item: T) -> bool:
        """Whether the search's words are all in the item's name or its `words`."""
        said = " ".join([self.spec.name(item), *self.spec.words(item)]).lower()
        return all(w in said for w in self.q.lower().split())

    def shown(self, items: Sequence[T], skip: str = "") -> list[T]:
        """The items the search and every chosen filter keep (`skip`: leave that dimension's out)."""
        wanted = [(f, self.chosen.get(f.key) or f.default) for f in self.spec.facets
                  if f.key != skip and (self.chosen.get(f.key) or f.default)]
        return [x for x in items if all(value in f.of(x) for f, value in wanted) and self.found(x)]

    def count_of(self, quick: Quick, items: Sequence[T]) -> int:
        return len(replace(self, chosen=dict(quick.filters)).shown(items))

    def paged(self, items: Sequence[T]) -> Page[T]:
        """The arranged list's page in use; a page past the end is the last one."""
        bands = self.arranged(items)
        total = sum(len(found) for _, found in bands)
        size = self.per or max(total, 1)  # all: one page holds every item
        pages = max(1, -(-total // size))
        number = min(self.page, pages)
        start, end = (number - 1) * size, number * size
        out: list[tuple[Band | None, list[T]]] = []
        at = 0
        for band, found in bands:
            part = found[max(0, start - at):max(0, end - at)]
            at += len(found)
            if part:
                out.append((band, part))
        whole = {band: found for band, found in bands if band is not None}
        return Page(out, whole, total, number, pages, start + 1 if total else 0)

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
