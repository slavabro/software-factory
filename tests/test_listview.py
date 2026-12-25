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

from sfactory import display  # noqa: E402
from sfactory.ui import html as ui, listview  # noqa: E402
from sfactory.ui.listview import ONE_LIST, Band, Choice, Facet, Grouping, Quick, Sort, Spec, State  # noqa: E402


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
QUICK = replace(SPEC, quick=(Quick("all", "All"), Quick("new", "New", {"tag": "new"}),
                             Quick("new-b", "Long in Biology", {"tag": "long", "shelf": "b"})))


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

    def test_a_filter_with_a_default_is_never_off_and_a_scoped_path_keeps_its_scope(self):
        """A window (the backlog's done window): with no value in the address its default narrows, choosing the
        default leaves the address, and its menu has no "All". A list scoped by its path (one project's) keeps it."""
        windows = Facet("within", "Pages up to", [Choice("500", "500"), Choice("1000", "1000")],
                        lambda x: ("500", "1000") if x.pages is None else tuple(w for w in ("500", "1000")
                                                                                  if x.pages <= int(w)),
                        default="500")
        spec = replace(SPEC, path="/books?shelf-of=me", facets=(*SPEC.facets, windows), views=())
        st = state(spec)
        self.assertEqual(names(st.shown(BOOKS)), ["Cells", "Paint", "Dust"])  # apes' 900 pages are past the default
        self.assertEqual((dict(st.chosen), st.active(), st.url()), ({}, [], "/books?shelf-of=me"))
        wide = state(spec, within="1000")
        self.assertEqual(len(wide.shown(BOOKS)), 4)
        self.assertEqual(wide.url(), "/books?shelf-of=me&within=1000")
        self.assertEqual(wide.url(within="500"), "/books?shelf-of=me")
        self.assertEqual(dict(state(spec, within="500").chosen), {})
        self.assertEqual(dict(st.counts(windows, BOOKS)), {"500": 3, "1000": 4})  # what each would show
        self.assertEqual(st.count_of(Quick("all", "All"), BOOKS), 3)
        bar = ui.toolbar(st, BOOKS, "book", "Search books")
        menu = bar.split('data-facet="within"', 1)[1].split("</details>", 1)[0]
        self.assertNotIn(">All<", menu)
        self.assertIn('aria-current="true"><span class="menu-tick" aria-hidden="true">✓</span>500', menu)
        self.assertIn('<form class="search" method="get" action="/books"', bar)  # a GET form drops its action's query
        self.assertIn('<input type="hidden" name="shelf-of" value="me">', bar)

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

    def test_a_quick_view_is_a_named_set_of_the_lists_own_filters(self):
        """Test 5: new and long are on two books each, Cells holding both."""
        self.assertEqual([state(QUICK).count_of(q, BOOKS) for q in QUICK.quick], [4, 2, 1])
        self.assertEqual(state(QUICK, q="cells").count_of(QUICK.quick[1], BOOKS), 1)  # under the search in use
        for broken in ({"quick": (Quick("x", "X", {"colour": "red"}),)}, {"per": 0}):
            with self.assertRaises(ValueError, msg=str(broken)):
                replace(SPEC, **broken)

    def test_the_search_reads_names_and_the_words_a_row_is_found_by(self):
        """Test 6."""
        spec = replace(SPEC, words=lambda x: (SHELVES[x.shelf], *x.tags))
        self.assertEqual(names(state(spec, q="cel").shown(BOOKS)), ["Cells"])
        self.assertEqual(names(state(spec, q="  LONG bio ").shown(BOOKS)), ["Cells"])  # every word, wherever it is
        self.assertEqual(names(state(q="long").shown(BOOKS)), [])  # only by the words the list names
        st = state(spec, q="new", shelf="b")
        self.assertEqual(st.url(), "/books?q=new&shelf=b")
        self.assertEqual(st.cleared_url(), "/books")
        self.assertEqual(st.url(q=""), "/books?shelf=b")

    def test_a_page_is_as_long_as_the_person_asks_and_all_is_one_page(self):
        many = [Book(f"Book {n:03}", "b") for n in range(130)]
        self.assertEqual(state(per="7").paged(many).pages, 19)  # any whole number, not one of a fixed few
        every = state(per="all").paged(many)
        self.assertEqual((every.pages, sum(len(f) for _, f in every.bands)), (1, 130))
        self.assertEqual(state(per="all").url(), "/books?per=all")
        footer = ui.table_footer(state(), state().paged(many), "book", [])
        self.assertIn(">100<", footer)  # the list's own page
        self.assertIn(">All<", footer)
        self.assertNotIn(">25<", footer)  # no sizes chosen in the code

    def test_a_page_of_the_arranged_list(self):
        """Test 7."""
        many = [Book(f"Book {n:03}", "b" if n < 60 else "a") for n in range(130)]  # Biology 60, then Art 70
        page = state(per="25", page="3").paged(many)
        self.assertEqual((page.number, page.pages, page.total, page.first), (3, 6, 130, 51))
        self.assertEqual([(b.key, names(found)[0], names(found)[-1], len(found)) for b, found in page.bands],
                         [("b", "Book 050", "Book 059", 10), ("a", "Book 060", "Book 074", 15)])
        self.assertEqual({b.key: len(found) for b, found in page.whole.items()}, {"b": 60, "a": 70})  # whole, not this page's
        last = state(per="25", page="99").paged(many)
        self.assertEqual((last.number, last.first, sum(len(f) for _, f in last.bands)), (6, 126, 5))
        st = state(per="25", page="3")
        self.assertEqual(st.url(), "/books?per=25&page=3")
        for change in ({"shelf": "b"}, {"q": "x"}, {"per": "50"}, {"sort": "pages"}, {"group": "lent"}):
            self.assertNotIn("page=", st.url(**change).replace("sort=pages", ""), change)
        self.assertIn("page=3", st.url(hide="lent"))
        for junk in ("x", "-1", "0", "1.5", "9999999", "²", ""):
            self.assertEqual(state(page=junk).page, 1, junk)
        for junk in ("x", "-1", "0", "1.5", "²", ""):
            self.assertEqual(state(per=junk).per, 100, junk)
        none = state(q="nowhere").paged(many)
        self.assertEqual((none.bands, none.total, none.first, none.pages, none.number), ([], 0, 0, 1, 1))
        self.assertEqual(ui.table_footer(state(q="nowhere"), none, "book", []), "")


class ComponentsTest(unittest.TestCase):
    def test_a_new_dimension_is_a_registry_entry_and_long_ones_fold(self):
        """Test 4."""
        glance = display.glance()  # the person's one display setting (tokens.GLANCE by default)
        for many, folds in ((glance, False), (glance + 1, True), (80, True)):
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
        found_by = replace(SPEC, words=lambda x: [SHELVES[x.shelf], "a <b>"])
        out = table(state(found_by))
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
        # a band split across pages says what all its rows have in common, not only this page's
        split = [Book(f"Book {n:03}", "b", lent="ann" if n > 24 else "no") for n in range(40)]
        st = state(per="25")
        page = st.paged(split)
        self.assertEqual({x.lent for x in page.bands[0][1]}, {"no"})
        out = ui.list_table(st, page.bands, COLS, "book", page)
        self.assertIn("40 books", out)
        self.assertNotIn("all no", out)
        self.assertEqual(out.count('<td data-label="Lent">no</td>'), 25)
        same = [replace(b, lent="no") for b in split]
        page = st.paged(same)
        self.assertIn("40 books · all no", ui.list_table(st, page.bands, COLS, "book", page))
        bad = table(state(replace(SPEC, words=lambda x: ['"q"'])), [Book("<i>", "b")])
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
        at = [bar.index(w) for w in ("data-list-search", "<summary>Add filter", "<summary>Group", 'aria-label="View"',
                                     "<summary>Sort")]
        self.assertEqual(at, sorted(at))
        self.assertEqual(bar.count('<div class="toolbar">'), 1)
        offered = Choices(bar)
        self.assertEqual(offered.summaries[0], "Add filter")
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
        searched = ui.toolbar(state(q="<x>", shelf="b", view="table"), BOOKS, "book", "Search books")
        self.assertIn('aria-label="Remove filter Search: &lt;x&gt;"', searched)
        form = searched.split('<form class="search" method="get" action="/books"')[1].split("</form>")[0]
        self.assertIn('name="q" value="&lt;x&gt;"', form)  # Enter searches the list, with what else is in use
        self.assertIn('<input type="hidden" name="shelf" value="b">', form)
        self.assertIn('<input type="hidden" name="view" value="table">', form)
        self.assertNotIn('name="sort"', form)  # a default stays out of the address
        self.assertNotIn('name="page"', form)
        self.assertIn('data-pages="yes"', form)
        self.assertNotIn("data-pages", bar)  # every row is on the page: typing is enough
        single = replace(SPEC, groupings=SPEC.groupings[:1], sorts=SPEC.sorts[:1], views=(), facets=())
        self.assertNotIn("<details", ui.toolbar(state(single), BOOKS, "book"))  # nothing to choose: no control
        said = ui.summary("4 books", "<p>Counted by hand.</p>", "<i>now</i>")
        self.assertRegex(said, r'^<div class="list-summary"><p>4 books</p><i>now</i><details class="menu about" name="toolbar">'
                               r".*How this is counted</summary>.*Counted by hand")
        self.assertNotIn("<details", ui.summary("4 books"))

    def test_quick_views_stand_above_the_toolbar(self):
        """Test 5."""
        out = ui.toolbar(state(QUICK, tag="new", view="table"), BOOKS, "book")
        self.assertLess(out.index('aria-label="Quick views"'), out.index('class="toolbar"'))
        self.assertIn('<a href="/books?view=table&amp;tag=new" aria-current="page">New <span class="count">2</span></a>', out)
        self.assertIn('<a href="/books?view=table">All <span class="count">4</span></a>', out)
        self.assertIn('<a href="/books?view=table&amp;shelf=b&amp;tag=long">Long in Biology', out)
        self.assertEqual(out.split("</nav>")[0].count("aria-current"), 1)
        self.assertNotIn("aria-current", ui.quick_views(state(QUICK, tag="new", shelf="a"), BOOKS))  # neither one
        self.assertEqual(ui.quick_views(state(), BOOKS), "")

    def test_the_footer_pages_the_list_and_chooses_its_columns(self):
        """Test 8."""
        many = [Book(f"Book {n:03}", "b") for n in range(60)]
        st = state(group="lent", per="25", page="2", hide="pages,nonsense")
        page = st.paged(many)
        out = ui.list_table(st, page.bands, COLS, "book", page)
        self.assertIn("26–50 of 60 books", out)
        self.assertIn("2 of 3", out)
        self.assertIn('rel="prev" href="/books?group=lent&amp;per=25&amp;hide=nonsense%2Cpages"', out)
        self.assertIn('rel="next" href="/books?group=lent&amp;per=25&amp;page=3&amp;hide=nonsense%2Cpages"', out)
        self.assertIn("60 books", out.split('class="band"')[1].split("</th>")[0])  # the band's whole count
        head = out.split("</thead>")[0]
        self.assertNotIn(">Pages", head)  # hidden
        self.assertIn("Shelf", head)
        menu = out.split("<summary>Columns</summary>")[1]
        self.assertIn("hide=nonsense\"", menu)  # Pages is offered back
        self.assertIn('<span class="menu-tick" aria-hidden="true"></span>Pages', menu)
        self.assertNotIn("Book</a></li>", menu)  # the column that names the row always shows
        self.assertIn("Book", ui.list_table(state(hide="book"), state().arranged(BOOKS), COLS, "book").split("</thead>")[0])
        self.assertIn("No book on this page matches. Press Enter to search all.", out)
        whole = ui.list_table(state(), state().paged(BOOKS).bands, COLS, "book", state().paged(BOOKS))
        self.assertIn("No book matches the search.", whole)
        self.assertIn("1–4 of 4 books", whole)
        self.assertNotIn('class="move"', whole)
        self.assertNotIn("table-foot", table(state()))

    def test_rows_are_acted_on_one_by_one_or_ticked_together(self):
        """Test 8."""
        bulk = ui.Bulk("/confirm", {"action": "lend <1>"}, (("Lend", "lend", "secondary"), ("✕ Drop", "drop", "danger")))
        out = table(state(), select=lambda x: f"id-{x.name}", bulk=bulk, actions=lambda x: ['<a href="/b">Open</a>'])
        self.assertIn('<form class="bulk-form" method="get" action="/confirm">', out)
        self.assertIn('name="action" value="lend &lt;1&gt;"', out)
        self.assertIn('<button type="submit" class="danger" name="do" value="drop">✕ Drop</button>', out)
        self.assertEqual(out.count('name="pick.id-'), len(BOOKS))
        self.assertIn('data-keep="pick:id-Cells" aria-label="Select Cells"', out)
        first = out.split('<td class="title">')[1].split("</td>")[0]
        self.assertLess(first.index("row-menu"), first.index('<a href="/b">apes'))  # before what names the row
        self.assertIn('popovertarget="row-id-apes"', first)
        plain = table(state(), select=lambda x: x.name)
        for absent in ("bulk", "pick.", "row-menu"):
            self.assertNotIn(absent, plain)


class AWindowIsThePersonsAndEveryRecordUntilTheyPickOne(unittest.TestCase):
    """A view's time window (F): every record by default, a window only when the person picks one, and no count of
    days standing for "all"."""

    def test_the_address_names_the_window_and_anything_else_is_every_record(self):
        self.assertEqual([listview.window(raw) for raw in (None, "", "all", "0", "-3", "soon", "30", "40000")],
                         [None, None, None, None, None, None, 30, 40000])
        self.assertEqual([listview.window_words(d) for d in (None, 1, 30)],
                         ["so far", "in the last day", "in the last 30 days"])

    def test_the_control_offers_each_window_and_all_and_keeps_the_rest_of_the_address(self):
        out = ui.windows("/costs", {"project": "a/b", "days": "30"}, 30)
        for days in listview.WINDOWS:
            self.assertIn(f'href="/costs?project=a%2Fb&amp;days={days}"', out)
        self.assertIn('<a href="/costs?project=a%2Fb" aria-current="true">', ui.windows("/costs", {"project": "a/b"}, None))
        self.assertIn('days=30" aria-current="true">', out)
        self.assertEqual(out.count("aria-current"), 1)


if __name__ == "__main__":
    unittest.main()
