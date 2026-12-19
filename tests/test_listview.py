"""A list page's model (sfactory/ui/listview.py) and the components that draw it (`ui.toolbar`, `ui.list_table`,
`ui.list_cards`), over a list made up here: no page's own filters or columns (docs/designs/design-system.md, "A list
page")."""

from __future__ import annotations

import re
import sys
import unittest
from dataclasses import dataclass, replace
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(ROOT / "plugins" / "factory"))

from sfactory.ui import html as ui, listview  # noqa: E402
from sfactory.ui.listview import ONE_LIST, Band, Choice, Facet, Grouping, Sort, Spec, State  # noqa: E402


@dataclass(frozen=True)
class Book:
    name: str
    shelf: str
    tags: tuple[str, ...] = ()
    pages: float | None = None
    lent: str = "no"


SHELVES = {"b": "Biology", "a": "Art", "z": "Archive"}
BOOKS = [Book("Cells", "b", ("new", "long"), 300), Book("apes", "b", ("new",), 900), Book("Paint", "a", ("long",), 500),
         Book("Dust", "z", (), None)]


def shelf_band(x: Book) -> Band:
    return Band({"b": 0}.get(x.shelf, 1), x.shelf, SHELVES[x.shelf])  # Biology first; the rest by title


SPEC = Spec("/books", name=lambda x: x.name,
            facets=(Facet("shelf", "Shelf", [Choice(k, v) for k, v in SHELVES.items()], lambda x: (x.shelf,)),
                    Facet("tag", "Tag", [Choice("new", "New"), Choice("long", "Long"), Choice("rare", "Rare")],
                          lambda x: x.tags)),
            groupings=(Grouping("shelf", "Shelf", shelf_band), Grouping("lent", "Lent", lambda x: Band(0, x.lent, x.lent)),
                       ONE_LIST),
            sorts=(Sort("name", "Name"), Sort("pages", "Pages", lambda x: x.pages)),
            views=(Choice("cards", "Cards"), Choice("table", "Table")))
COLS = [ui.ListCol("Book", lambda x: f'<a href="/b">{ui.e(x.name)}</a>', sort="name"),
        ui.ListCol("Shelf", lambda x: ui.e(SHELVES[x.shelf]), band="shelf"),
        ui.ListCol("Pages", lambda x: str(x.pages or "—"), num=True, sort="pages", hint="How long it is"),
        ui.ListCol("Lent", lambda x: ui.e(x.lent), fold=True)]


def state(spec: Spec = SPEC, **args: str) -> State:
    return State.read(spec, args)


def table(st: State, items=BOOKS, cols=COLS, **more) -> str:
    return ui.list_table(st, st.arranged(items), cols, "book", **more)


def names(found) -> list[str]:
    return [x.name for x in found]


class Choices(HTMLParser):
    """What a toolbar offers: each link's address and words, each disclosure's summary, in order."""

    def __init__(self, html: str) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self.summaries: list[str] = []
        self._into: list[str] | None = None
        self._href = ""
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag in ("a", "summary"):
            self._into, self._href = [], dict(attrs).get("href") or ""

    def handle_endtag(self, tag):
        if tag in ("a", "summary") and self._into is not None:
            words = " ".join("".join(self._into).split())
            if tag == "a":
                self.links.append((self._href, words))
            else:
                self.summaries.append(words)
            self._into = None

    def handle_data(self, data):
        if self._into is not None:
            self._into.append(data)


class ModelTest(unittest.TestCase):
    def test_defaults_stay_out_of_the_address(self):
        """Test 1."""
        st = state()
        self.assertEqual(st.url(), "/books")
        self.assertEqual(st.url(view="cards", group="shelf", sort="name"), "/books")
        full = st.url(tag="new", sort="pages", shelf="b", group="lent", view="table")
        self.assertEqual(full, "/books?view=table&group=lent&sort=pages&shelf=b&tag=new")  # one order, however asked
        chosen = state(shelf="b", tag="new")
        self.assertEqual(chosen.url(shelf=""), "/books?tag=new")
        self.assertEqual(chosen.cleared_url(), "/books")
        self.assertEqual(state(shelf="b & c").url(), "/books?shelf=b+%26+c")
        with self.assertRaises(KeyError):
            st.url(colour="red")

    def test_reading_the_query(self):
        """Test 2."""
        st = state(view="sideways", group="colour", sort="weight", shelf="gone", other="x")
        self.assertEqual((st.view, st.group, st.sort), ("cards", "shelf", "name"))
        self.assertEqual(dict(st.chosen), {"shelf": "gone"})  # kept, so that it shows and can be removed
        self.assertEqual(st.shown(BOOKS), [])
        facet = SPEC.facets[0]
        for broken in ({"facets": (facet, facet)}, {"facets": (replace(facet, key="sort"),)}, {"groupings": ()},
                       {"sorts": ()}):
            with self.assertRaises(ValueError, msg=str(broken)):
                replace(SPEC, **broken)

    def test_counts_are_under_the_other_filters(self):
        """Test 3: Biology holds Cells (new, long) and apes (new); Art holds Paint (long); Archive holds Dust."""
        shelf, tag = SPEC.facets
        self.assertEqual(dict(state().counts(tag, BOOKS)), {"new": 2, "long": 2})
        self.assertEqual(dict(state(shelf="b").counts(tag, BOOKS)), {"new": 2, "long": 1})
        self.assertEqual(dict(state(shelf="b").counts(shelf, BOOKS)), {"b": 2, "a": 1, "z": 1})  # not under its own
        self.assertEqual(dict(state(tag="long").counts(shelf, BOOKS)), {"b": 1, "a": 1})
        self.assertEqual(names(state(shelf="b", tag="long").shown(BOOKS)), ["Cells"])  # what the count said

    def test_bands_and_order(self):
        """Test 5."""
        by_name = [(b.title, names(found)) for b, found in state().arranged(BOOKS)]
        self.assertEqual(by_name, [("Biology", ["apes", "Cells"]), ("Archive", ["Dust"]), ("Art", ["Paint"])])
        unknown = [*BOOKS, Book("Worms", "b"), Book("bees", "b")]
        first = state(sort="pages").arranged(unknown)[0]
        self.assertEqual(names(first[1]), ["apes", "Cells", "bees", "Worms"])  # 900, 300, then no figure, by name
        self.assertEqual([s.direction for s in SPEC.sorts], ["ascending", "descending"])


class ComponentsTest(unittest.TestCase):
    def test_a_new_dimension_is_a_registry_entry_and_long_ones_fold(self):
        """Test 4."""
        for many, folds in ((7, False), (8, True), (80, True)):
            items = [Book(f"Book {i:02}", f"s{i}") for i in range(many)]
            spec = replace(SPEC, facets=(Facet("shelf", "Shelf", [Choice(f"s{i}", f"Shelf {i}") for i in range(many)],
                                               lambda x: (x.shelf,)),),
                           groupings=(Grouping("shelf", "Shelf", lambda x: Band(0, x.shelf, x.shelf)),))
            bar = ui.toolbar(state(spec), items, "book")
            self.assertEqual(bar.count('href="/books?shelf='), many)
            self.assertEqual('data-filter="[data-facet=shelf] li"' in bar, folds, many)
            self.assertEqual('data-facet="shelf" open' in bar, not folds, many)  # the only filter: open unless long
        grown = replace(SPEC, facets=(*SPEC.facets, Facet("lent", "Lent to", [Choice("no", "Nobody"), Choice("ann", "Ann")],
                                                         lambda x: (x.lent,))),
                        groupings=(*SPEC.groupings, Grouping("size", "Size", lambda x: Band(0, "big", "Big ones"))))
        bar = ui.toolbar(state(grown), BOOKS, "book")
        self.assertIn("Lent to", bar)
        self.assertIn('href="/books?lent=no"', bar)
        self.assertNotIn("Ann", bar)  # no book gives it: choosing it would show nothing
        self.assertIn("Ann", ui.toolbar(state(grown, lent="ann"), BOOKS, "book"))  # unless it is the one in use
        self.assertIn('href="/books?group=size"', bar)
        self.assertIn('<span class="band-title">Big ones</span>', table(state(grown, group="size")))

    def test_the_table_has_one_header_and_folding_bands(self):
        """Test 7."""
        out = table(state(), find=lambda x: [SHELVES[x.shelf], "a <b>"])
        self.assertEqual(out.count("<thead>"), 1)
        self.assertEqual(re.findall(r'<tbody id="([^"]+)" data-group>', out), ["shelf-b", "shelf-z", "shelf-a"])
        self.assertEqual(len(re.findall(r'<input type="checkbox"[^>]* checked>', out)), 3)
        self.assertEqual(out.count("<tr data-row"), len(BOOKS))
        self.assertIn('data-search="Biology\na &lt;b&gt;"', out)
        self.assertNotIn("a <b>", out)
        self.assertIn('<p class="empty" data-nomatch hidden>No book matches the search.</p>', out)
        self.assertNotIn(">Shelf<", out)  # the bands say it
        self.assertNotIn(">Lent<", out)  # every group says one thing: said in each band, no column
        self.assertIn("2 books · all no", out)
        self.assertIn("1 book · no", out)  # "all" of one is just it
        self.assertIn('title="How long it is"', out)
        # one group agrees and one doesn't: the column stays, the value said once where it is shared
        mixed = [replace(b, lent="ann") if b.name == "apes" else b for b in BOOKS]
        out = table(state(), mixed)
        self.assertIn(">Lent<", out)
        biology, archive = out.split('id="shelf-b"')[1].split('id="shelf-z"')
        self.assertIn('<td data-label="Lent">ann</td>', biology)
        self.assertNotIn("all no", biology)
        self.assertIn('<td class="said"><span class="sr">no</span></td>', archive)
        bad = table(state(), [Book("<i>", "b")], find=lambda x: ['"q"'])
        self.assertNotIn("<i>", bad)
        self.assertIn('data-search="&quot;q&quot;"', bad)

    def test_one_list_has_no_bands(self):
        """Test 7a."""
        one = state(group="none", sort="pages")
        [(band, found)] = one.arranged(BOOKS)
        self.assertIsNone(band)
        self.assertEqual(names(found), ["apes", "Paint", "Cells", "Dust"])  # 900, 500, 300, none: across the shelves
        self.assertEqual(state(group="none", shelf="gone").arranged(BOOKS), [])
        out = table(one)
        self.assertEqual(out.count("<tbody"), 1)
        for gone in ('class="band', "checkbox", "data-group"):
            self.assertNotIn(gone, out)
        self.assertEqual(out.count('<td data-label="Lent">no</td>'), len(BOOKS))  # no band to say it
        self.assertIn('<td data-label="Shelf">Art</td>', out)
        self.assertIn('<td data-label="Shelf">Art</td>', table(state(group="lent")))
        self.assertNotIn('data-label="Shelf"', table(state()))  # only under its own grouping
        cards = ui.list_cards(one, one.arranged(BOOKS), lambda xs: "".join(f"<i data-row>{x.name}</i>" for x in xs), "book")
        self.assertEqual(cards.count("data-row"), len(BOOKS))
        self.assertNotIn("band", cards)
        self.assertIn('<div id="shelf-b" class="band-cards" data-group>',
                      ui.list_cards(state(), state().arranged(BOOKS), lambda xs: "", "book"))

    def test_the_toolbar_is_one_line_and_needs_no_script(self):
        """Test 8."""
        bar = ui.toolbar(state(), BOOKS, "book", "Search books")
        at = [bar.index(w) for w in ("data-list-search", "<summary>Filter", "<summary>Group", 'aria-label="View"',
                                     "<summary>Sort")]
        self.assertEqual(at, sorted(at))
        self.assertEqual(bar.count('<div class="toolbar">'), 1)
        offered = Choices(bar)
        self.assertEqual(offered.summaries[0], "Filter")
        self.assertIn("Group: Shelf", offered.summaries)
        self.assertIn("Sort: Name", offered.summaries)
        self.assertTrue(all(href.startswith("/books") for href, _ in offered.links))
        for said in ("Pages", "One list", "Table"):  # every choice is a link
            self.assertIn(said, [w for _, w in offered.links])
        self.assertNotIn("<button", bar)
        self.assertNotIn("<select", bar)
        self.assertRegex(bar, r'<a href="/books" aria-current="true"><span class="menu-tick" aria-hidden="true">✓</span>Name')
        self.assertNotIn("narrow", bar)
        self.assertIn('<details class="menu end narrow" name="toolbar"><summary>Sort',
                      ui.toolbar(state(view="table"), BOOKS, "book", headings_sort=True))
        self.assertNotIn("data-list-search", ui.toolbar(state(), BOOKS, "book"))
        self.assertNotIn("active-filters", bar)
        one = ui.toolbar(state(shelf="a"), BOOKS, "book")
        self.assertIn("Shelf: Art", one)
        self.assertIn('aria-label="Remove filter Shelf: Art"', one)
        self.assertIn("1 of 4 books", one)
        self.assertNotIn("Clear all", one)
        two = ui.toolbar(state(shelf="b", tag="long", view="table"), BOOKS, "book")
        self.assertIn('<a class="clear" href="/books?view=table">Clear all</a>', two)
        self.assertIn("Shelf: gone", ui.toolbar(state(shelf="gone"), BOOKS, "book"))  # an unknown one can be removed
        single = replace(SPEC, groupings=SPEC.groupings[:1], sorts=SPEC.sorts[:1], views=(), facets=())
        self.assertNotIn("<details", ui.toolbar(state(single), BOOKS, "book"))  # nothing to choose: no control
        said = ui.summary("4 books", "<p>Counted by hand.</p>", "<i>now</i>")
        self.assertRegex(said, r'^<div class="list-summary"><p>4 books</p><i>now</i><details class="menu about" name="toolbar">'
                               r".*How this is counted</summary>.*Counted by hand")
        self.assertNotIn("<details", ui.summary("4 books"))


if __name__ == "__main__":
    unittest.main()
