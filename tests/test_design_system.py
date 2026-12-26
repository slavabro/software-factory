"""The design system (sfactory/ui) is the one owner of how a factory page looks and how its figures read: no other
module writes a colour or a font stack, builds a table by hand, or boxes a page section as a card (the one box, the
part a page is acted from, is `ui.card`). A page that needs something the system lacks adds it there, for every
page."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(ROOT / "plugins" / "factory"))

from sfactory import sdlc, status  # noqa: E402
from sfactory.reports import page as report_page  # noqa: E402
from sfactory.ui import flowgraph, fmt, frame, html as ui, tokens  # noqa: E402

PAGES = [ROOT / "engine" / "engine" / "desk" / "pages.py", ROOT / "engine" / "engine" / "desk" / "ci_pages.py",
         ROOT / "engine" / "engine" / "desk" / "backlog_pages.py", ROOT / "engine" / "engine" / "desk" / "overview.py",
         ROOT / "engine" / "engine" / "desk" / "inbox_pages.py", ROOT / "engine" / "engine" / "desk" / "flows_pages.py",
         ROOT / "engine" / "engine" / "desk" / "design_page.py",
         ROOT / "plugins" / "factory" / "sfactory" / "costpage.py", ROOT / "plugins" / "factory" / "sfactory" / "status.py"]
COLOUR = re.compile(r"\b(?:hsla?|rgba?)\(|(?<![&\w])#[0-9a-fA-F]{3,8}\b")
FONT_STACK = re.compile(r"(?:Menlo|Georgia|Palatino|Roboto|Segoe UI|system-ui)")
TABLE = re.compile(r"<table\b")
CARD_SECTION = re.compile(r'<section class="card(?! confirm)')  # a confirm page is the one dialog the desk has
SIZE = re.compile(r"(?:font-size|border-radius):(?!999px)\d+(?:\.\d+)?px"  # 999px: fully round, a shape
                  r"|font:[^;}\"]*?\b\d+(?:\.\d+)?px")  # a size inside the font shorthand
STYLESHEET = re.compile(r'^(?:STYLE|CSS|[A-Z]+_CSS)(?:: str)? = [^\n]*"""(.*?)"""', re.S | re.M)
FRAME = re.compile(r"(?:\.wrap|\bmain)\b[^{}]*\{[^}]*\b(?:max-width|min-width|width|margin)\s*:")
LIST_PART = re.compile(r'class="(?:toolbar|menu|active-filters|list-summary)\b'  # a list's controls, or its rows and bands
                       r'|<(?:tbody|div|input)\b[^>]*\bdata-(?:group|band|row)\b')
UI = ROOT / "plugins" / "factory" / "sfactory" / "ui" / "html.py"
FRAME_PY = UI.with_name("frame.py")
FORM_PY, DETAIL_PY = UI.with_name("form.py"), UI.with_name("detail.py")
COMPONENTS = [UI, FRAME_PY, FORM_PY, DETAIL_PY]  # the design system's own sheets
DESK = ROOT / "engine" / "engine" / "desk"
OLD_SELECTORS = ("table.flowt", ".pgraph", ".pstage", ".pjob", ".pconn", ".pname", "td.nowrap", ".plain-table",
                 "tr.out-row", ".stage-name", ".face-event", ".face-gate", ".face-production", ".face-script",
                 "div.meta", "div.schedule", ".draft-strip", "details.more", "pre.text", "ul.chips")
# A ratchet on the component sheets: green from the start (it reads no `pages.py`) and kept green. What keeps rules
# out of `pages.py` is the first guard test. `form.act` is not listed: the board's own `.bsource form.act` stays (#401).
OWN_SHEET = {"backlog_pages.py"}  # the board's lists: #401 and #404 move them, and this entry goes with them
COSTPAGE = ROOT / "plugins" / "factory" / "sfactory" / "costpage.py"  # its own sheet holds the export's grid and no more
CLASS = re.compile(r'class="([^"{}]+)"')
SCRIPT_TEXT = re.compile(r'^(?:SCRIPT|JS)(?:: str)? = [^\n]*"""(.*?)"""', re.S | re.M)  # tests/ never imports the engine


def rules(css: str) -> list[tuple[str, str]]:
    """(at-rule, selector) for every rule of a stylesheet, in order; fails on a stylesheet that doesn't parse: a brace
    left open or closed twice, or declarations with no selector (the kind of fragment a bad merge leaves)."""
    out: list[tuple[str, str]] = []
    context, i = [], 0
    for m in re.finditer(r"[{}]", css):
        head = css[i:m.start()].strip()
        i = m.end()
        if m.group() == "}":
            if not context:
                raise ValueError(f"a brace closed twice, after: {head[-60:]!r}")
            kind = context.pop()
            if kind == "at" and head:
                raise ValueError(f"declarations with no selector: {head[:60]!r}")
            continue
        if not head or ";" in head.split("}")[-1]:
            raise ValueError(f"declarations with no selector: {head[:60]!r}")
        if head.startswith("@"):
            context.append("at")
            continue
        out.append((" ".join(c for c in context if c != "at") or "", " ".join(head.split())))
        context.append("rule")
    if context or css[i:].strip():
        raise ValueError("a rule left open at the end")
    return out


def stylesheets(path: Path) -> list[str]:
    return STYLESHEET.findall(path.read_text())


def rgb(token: str) -> tuple[float, float, float]:
    """A `#rrggbb` or an `hsl(H S% L%)` token as red, green and blue from 0 to 1."""
    import colorsys

    if token.startswith("#"):
        if len(token) != 7:
            raise ValueError(f"not an opaque colour: {token}")
        return tuple(int(token[i:i + 2], 16) / 255 for i in (1, 3, 5))
    h, s, light = map(float, re.findall(r"[\d.]+", token)[:3])
    return colorsys.hls_to_rgb(h / 360, light / 100, s / 100)


def linear(token: str) -> list[float]:
    return [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb(token)]


def contrast(a: str, b: str) -> float:
    """The WCAG contrast ratio of two opaque tokens."""
    hi, lo = sorted((sum(w * v for w, v in zip((0.2126, 0.7152, 0.0722), linear(x))) for x in (a, b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def seen(token: str, sight: tuple) -> tuple[float, float, float]:
    """An opaque token in CIE Lab as `sight` sees it (a matrix on linear RGB)."""
    lin = linear(token)
    r, g, b = (min(1.0, max(0.0, sum(a * v for a, v in zip(row, lin)))) for row in sight)
    xyz = ((.4124 * r + .3576 * g + .1805 * b) / .95047, .2126 * r + .7152 * g + .0722 * b,
           (.0193 * r + .1192 * g + .9505 * b) / 1.08883)
    x, y, z = (t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116 for t in xyz)
    return 116 * y - 16, 500 * (x - y), 200 * (y - z)


def at_width(css: str, query: str) -> str:
    """What every `@media (query)` block of a stylesheet holds, joined."""
    out = ""
    for part in css.split(f"@media ({query})")[1:]:
        depth = 0
        for i, c in enumerate(part):
            depth += (c == "{") - (c == "}")
            if c == "}" and not depth:
                out += part[part.index("{") + 1:i] + "\n"
                break
    return out


def declared(css: str, selector: str) -> str:
    """The declarations of every rule with exactly this selector."""
    found = re.findall(r"(?:^|[}\n{])" + re.escape(selector) + r"\{([^}]*)\}", css)
    if not found:
        raise AssertionError(f"no rule for {selector}")
    return ";".join(found)


SIGHTS = {"full": ((1, 0, 0), (0, 1, 0), (0, 0, 1)),  # Machado et al. 2009, severity 1
          "protan": ((0.152286, 1.052583, -0.204868), (0.114503, 0.786281, 0.099216), (-0.003882, -0.048116, 1.051998)),
          "deutan": ((0.367322, 0.860646, -0.227968), (0.280085, 0.672501, 0.047413), (-0.011820, 0.042940, 0.968881))}


def served_selectors() -> str:
    """Every selector of every sheet the Desk serves: the components', the marks' and the board's."""
    return " ".join(sel for path in [*COMPONENTS, UI.parent.parent / "status.py", DESK / "backlog_pages.py"]
                    for css in stylesheets(path) for _, sel in rules(css))


def script_text() -> str:
    """The text of the Desk's scripts only (pages.SCRIPT, backlog_pages.SCRIPT, ui.JS), not the files around them."""
    return "".join(m for path in (DESK / "pages.py", DESK / "backlog_pages.py", UI)
                   for m in SCRIPT_TEXT.findall(path.read_text()))


def names(text: str, name: str) -> bool:
    """`name` appears in `text` as a whole class name, not inside a longer one (`row` is not `rows`)."""
    return re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", text) is not None


class TestEveryPageIsTheSystems(unittest.TestCase):
    def test_a_page_carries_no_stylesheet_of_its_own(self):
        for path in PAGES:
            if path.parent == DESK and path.name not in OWN_SHEET:
                self.assertEqual(stylesheets(path), [], f"{path.name}: a page's rules belong in sfactory/ui")

    def test_the_costs_export_styles_its_grid_only(self):
        self.assertTrue(stylesheets(COSTPAGE), "costpage.py: its grid sheet is not found (renamed?)")
        for css in stylesheets(COSTPAGE):
            for _, sel in rules(css):
                self.assertTrue(sel.lstrip().startswith(".cost-grid"), f"costpage.py: {sel!r} belongs in sfactory/ui")

    def test_no_old_rule_comes_back(self):
        served = served_selectors()
        for old in OLD_SELECTORS:
            self.assertNotIn(old, served, f"{old}: its meaning is a component in sfactory/ui")

    def test_every_class_a_page_writes_is_styled_or_read_by_the_script(self):
        # A class built at run time (`tone-{tone}`) is skipped here; the component tests check those.
        served, script = served_selectors(), script_text()
        self.assertTrue(names("a rows b", "rows") and not names("rows", "row"))  # whole names, seen working
        for path in PAGES:
            # The costs export is its own document: it serves its grid sheet (test 1 keeps that sheet to the grid).
            own = " ".join(sel for css in stylesheets(path) for _, sel in rules(css)) if path == COSTPAGE else ""
            for classes in CLASS.findall(path.read_text()):
                for name in classes.split():
                    if names(script, name):  # a class only the script reads
                        continue
                    self.assertRegex(served + " " + own, rf"\.{re.escape(name)}(?![\w-])",
                                     f"{path.name}: class {name!r} is defined in no served stylesheet")


class ProseTest(unittest.TestCase):
    def test_an_agents_markdown_reads_and_never_runs(self):
        out = ui.prose("## Why\n\n- **one** `two`\n  more\n- <img src=x>\n\n```\n<b>\n```\n[a](javascript:x)")
        self.assertIn("<h4>Why</h4><ul><li><strong>one</strong> <code>two</code> more</li><li>&lt;img src=x&gt;</li></ul>", out)
        self.assertIn('<pre class="code">&lt;b&gt;</pre><p>[a](javascript:x)</p>', out)
        self.assertIn("<td data-label=\"A\">1</td>", ui.prose("| A |\n|---|\n| 1 |"))
        self.assertEqual(ui.prose("  "), "")


class DesignSystemTest(unittest.TestCase):
    def test_colours_and_font_stacks_are_tokens_only(self):
        for path in PAGES:
            text = path.read_text()
            self.assertEqual(COLOUR.findall(text), [], f"{path.name}: a colour belongs in sfactory/ui/tokens.py")
            self.assertEqual(FONT_STACK.findall(text), [], f"{path.name}: a font belongs in sfactory/ui/tokens.py")

    def test_tables_and_sections_come_from_the_components(self):
        for path in PAGES:
            text = path.read_text()
            self.assertEqual(TABLE.findall(text), [], f"{path.name}: build tables with sfactory/ui/html.py table()")
            self.assertEqual(CARD_SECTION.findall(text), [], f"{path.name}: a page section is part(); the part you act from is ui.card()")

    def test_sizes_and_radii_are_tokens_only(self):
        for path in [*PAGES, *COMPONENTS]:
            found = SIZE.findall(path.read_text())
            self.assertEqual(found, [], f"{path.name}: a type size or a radius belongs in sfactory/ui/tokens.py")

    def test_every_stylesheet_parses(self):
        sheets = [(path.name, css) for path in [*PAGES, *COMPONENTS] for css in stylesheets(path)]
        self.assertTrue(stylesheets(FORM_PY) and stylesheets(DETAIL_PY))  # read by the scan, not skipped
        self.assertGreaterEqual(len(sheets), 4)  # ui, the desk's, the backlog's, the costs page's
        for name, css in sheets:
            try:
                rules(css)
            except ValueError as e:
                self.fail(f"{name}: {e}")
        with self.assertRaises(ValueError):  # the fragment a bad merge once left in the desk's stylesheet
            rules("a{color:red}\nborder-radius:999px;color:var(--fg)}\nb{color:blue}")

    def test_a_page_never_restates_a_rule_the_design_system_owns(self):
        parts = {r for path in (UI, DETAIL_PY) for css in stylesheets(path) for r in rules(css)}  # the costs export's too
        framed = parts | {r for path in (FRAME_PY, FORM_PY) for css in stylesheets(path) for r in rules(css)}  # the Desk's
        for path in PAGES:
            owned = framed if path.parent.name == "desk" else parts
            for css in stylesheets(path):
                again = [sel for ctx, sel in rules(css) if (ctx, sel) in owned]
                self.assertEqual(again, [], f"{path.name}: sfactory/ui owns these rules; change them there")

    def test_panels_and_queues_are_built_only_by_the_design_system(self):
        for path in PAGES:
            made = re.findall(r'<aside class="drawer|<ul class="queue|<details class="answer|class="drawer-panel', path.read_text())
            self.assertEqual(made, [], f"{path.name}: use ui.panel, ui.queue, ui.reveal")
        row = ui.QueueRow("T <1>", "/x?open=1", "2 h ago", "Ship it?", ("Plan", "demo"))
        out = ui.queue([row] * 8, "Search what waits")
        self.assertIn('data-filter=".queue li"', out)
        self.assertIn("T &lt;1&gt;", out)
        self.assertNotIn("q-acts", out)
        self.assertIn('<div class="q-acts"><b>', ui.queue([ui.QueueRow("T", "/x", actions="<b>")]))
        self.assertNotIn("<input", ui.queue([row], "Search what waits"))
        opened = ui.panel("d", "k", "Title", "<p>b</p>", close="/x", opened=True)
        self.assertIn('<aside class="drawer is-open" id="d"', opened)
        self.assertEqual(opened.count('href="/x"'), 2)  # the backdrop and the ×

    def test_every_page_has_the_one_frame(self):
        """Test 2: the frame's parts, its item in use, and how it folds."""
        self.assertNotIn("max-width", declared(ui.CSS, ".wrap"))  # the content takes the full width
        self.assertIn("html{scrollbar-gutter:stable}", ui.CSS)
        for path in PAGES:
            for css in stylesheets(path):
                self.assertEqual(FRAME.findall(css), [], f"{path.name}: the page frame belongs to sfactory/ui")
        self.assertIn('<main class="wrap">', FRAME_PY.read_text())
        self.assertIn('<main class="wrap">', (ROOT / "plugins" / "factory" / "sfactory" / "costpage.py").read_text())
        nav = [frame.NavSection((frame.NavItem("/", "Overview", "overview"), frame.NavItem("/inbox", "Inbox", "inbox", 1234))),
               frame.NavSection((frame.NavItem("/backlog", "Work <1>", "backlog"),), "Doing & done")]
        out = frame.frame("Desk", nav, "/inbox", "<p>body</p>", "<i>state</i>")
        self.assertEqual(len(re.findall(r"<nav\b[^>]* popover\b", out)), 1)
        self.assertEqual(out.count('aria-current="page"'), 1)
        self.assertIn('<a href="/inbox" aria-current="page"><svg class="icon"', out)
        self.assertEqual(out.count('<svg class="icon"'), 4)  # three items and the menu button
        self.assertIn('<span class="count">1,234<span class="sr"> waiting</span></span>', out)
        self.assertEqual(out.count('class="count"'), 1)  # none for an item where nothing waits
        self.assertEqual(out.count('class="side-head"'), 1)
        self.assertIn("Doing &amp; done", out)
        self.assertIn("Work &lt;1&gt;", out)
        self.assertIn('popovertarget="side"', out)
        self.assertIn('id="side"', out)
        self.assertIn('<main class="wrap"><p>body</p></main>', out)
        rules(frame.FRAME_CSS)
        narrow = at_width(frame.FRAME_CSS, "max-width:900px")
        self.assertIn("display:none", declared(narrow, "nav.side[popover]:not(:popover-open)"))
        self.assertIn("display:inline-flex", declared(narrow, ".navbtn"))
        bar = declared(narrow, "header.top")
        for said in ("grid-row:2", "bottom:0", "position:sticky"):  # the last row, under the page
            self.assertIn(said, bar)
        self.assertIn("grid-template-rows:1fr minmax(var(--top-height),auto)", declared(narrow, ".app"))
        self.assertIn("flex-wrap:wrap", declared(frame.FRAME_CSS, ".top-right"))
        self.assertIn("display:none", declared(at_width(frame.FRAME_CSS, "max-width:640px"), ".top-right .fine"))
        for holder in (".page-head", ".table-foot", ".actions", ".toolbar"):  # a menu's panel is placed from it
            self.assertIn("position:relative", declared(ui.CSS + frame.FRAME_CSS, holder), holder)
        side = declared(frame.FRAME_CSS, "nav.side[popover]")
        self.assertIn("position:sticky", side)
        self.assertRegex(side, r"inset:auto;(.*;)?top:0")  # `inset` after `top` would reset it: the sidebar would scroll away
        self.assertIn("min-height:var(--control)", declared(frame.FRAME_CSS, ".page-head>a,.head-read a"))  # 44px on a phone
        for size in ("min-width:var(--control)", "min-height:var(--control)"):
            self.assertIn(size, declared(ui.CSS, "label.tick"))
        self.assertIn("max-width:62ch", declared(ui.CSS, "p,.note"))
        self.assertIn("width:min(var(--panel-width),100vw)", ui.CSS)
        self.assertIn("bottom:var(--top-height)", declared(at_width(FORM_PY.read_text(), "max-width:900px"), ".sticky-actions"))

    def test_only_the_phone_rule_forces_a_text_boxs_size(self):
        forced = []
        for path in [*PAGES, *COMPONENTS]:
            for css in stylesheets(path):
                forced += re.findall(r"([^{}]+)\{[^{}]*font-size:[^;}]*!important", css)
        self.assertEqual([x.strip() for x in forced], ["input:not([type=checkbox],[type=radio]),select,textarea"])
        self.assertIn(forced[0].strip(), at_width(ui.CSS, "max-width:640px"))

    def test_a_page_head_says_what_the_page_is_and_what_acts_on_it(self):
        """Test 3."""
        out = frame.page_head("Schedules", count=6, refresh="/s?a=1&b=2", read="read now", primary="<b>Go</b>",
                              more=('<a href="/x">Export</a>',))
        self.assertIn("<h1>6 Schedules</h1>", out)
        self.assertIn('<a href="/s?a=1&amp;b=2">Refresh</a>read now', out)
        actions = out.split('<div class="head-actions">')[1]
        self.assertLess(actions.index("<b>Go</b>"), actions.index("More actions"))
        self.assertLess(actions.index("More actions</summary>"), actions.index("Export"))
        plain = frame.page_head("<i>", back=("A & b", '/x"y'))
        self.assertIn('<a class="back" href="/x&quot;y">‹ A &amp; b</a>', plain)
        self.assertIn("<h1>&lt;i&gt;</h1>", plain)
        for absent in ("More actions", "head-read"):
            self.assertNotIn(absent, plain)
        self.assertNotIn('class="back"', frame.page_head("x"))
        self.assertIn("<h1>0 Runs</h1>", frame.page_head("Runs", count=0))

    def test_a_detail_pages_meta_line_sits_under_its_title(self):
        out = frame.page_head("Feature delivery", back=("Flows", "/flows"), meta="Manual · <b>Delivery</b>")
        self.assertIn('<h1>Feature delivery</h1>', out)
        self.assertLess(out.index("<h1>"), out.index('<p class="head-meta">Manual · <b>Delivery</b></p>'))
        self.assertNotIn("head-meta", frame.page_head("Feature delivery"))
        self.assertIn(".head-meta", " ".join(sel for _, sel in rules(frame.FRAME_CSS)))

    def test_no_stylesheet_uses_a_token_that_is_gone(self):
        """Test 1: every `var()` without a fallback names a token, or a property the stylesheets set."""
        sheets = {path.name: "".join(stylesheets(path)) for path in [*PAGES, *COMPONENTS]}
        sheets |= {"html.CSS": ui.CSS, "reports/page.py": report_page.HOST_CSS}
        known = set(re.findall(r"(--[\w-]+):", tokens.css_vars() + "".join(sheets.values())))
        for name, css in sheets.items():
            self.assertEqual(set(re.findall(r"var\((--[\w-]+)\)", css)) - known, set(), name)
        self.assertNotIn("serif", tokens.FONTS)

    def test_text_tones_and_pills_read_in_both_themes(self):
        """Test 1."""
        pills = {status.NEUTRAL: "muted", status.INFO: "ink", status.ATTENTION: "warn", status.NEGATIVE: "danger",
                 status.DONE: "done"}
        self.assertEqual(set(pills), set(status.URGENCY))
        for theme in (0, 1):
            colour = {name: pair[theme] for name, pair in tokens.COLOURS.items()}
            for ground in ("bg", "card", "stripe", "head"):
                for text in ("fg", *pills.values()):
                    self.assertGreaterEqual(contrast(colour[text], colour[ground]), 4.5, (text, ground, theme))
            for tone, text in pills.items():
                self.assertGreaterEqual(contrast(colour[text], colour[f"pill-{tone}"]), 4.5, (tone, theme))
            self.assertGreaterEqual(contrast(colour["on-accent"], colour["accent"]), 4.5, theme)
        self.assertAlmostEqual(contrast("#ffffff", "hsl(0 0% 0%)"), 21.0)  # both forms are read

    def test_a_pill_is_a_mark_and_counts_open_their_filter(self):
        """Test 4."""
        self.assertIn('class="mark negative pill"', ui.pill("failed"))
        self.assertIn("<svg", ui.pill("failed"))
        self.assertIn("<span>Didn&#x27;t</span>", ui.pill("failed", "Didn't"))
        out = ui.status_counts([("failed", "failed", 1234, "/x?a=1&b=2", False), ("done", "done", 0, "/y", True)])
        self.assertIn("1,234 failed", out)
        self.assertIn('<a href="/x?a=1&amp;b=2"><span', out)
        self.assertIn('<a href="/y" aria-current="true">', out)
        self.assertEqual(out.count("aria-current"), 1)
        self.assertEqual(ui.status_counts([]), "")
        tabs = ui.tabs("Run", [ui.Tab("Steps", "/a", 0, True), ui.Tab("Files", "/b")])
        self.assertIn('<a href="/a" aria-current="page">Steps <span class="count">0</span></a>', tabs)
        self.assertIn('<a href="/b">Files</a>', tabs)
        self.assertEqual(ui.tabs("Run", []), "")

    def test_a_row_opens_its_detail_and_holds_its_actions_behind_one_icon(self):
        """Test 4."""
        cols = [ui.Col("Step", phone=False), ui.Col("Took", num=True)]
        out = ui.table(cols, [["a", "1"], ui.Fold(["Build", "2"], "<p>one</p>", "Build"),
                              ui.Fold(["Ship", "3"], "<p>two</p>", "Ship <it>", True, "s-3"), ["z", "4"]])
        self.assertEqual(out.count("<tbody"), 4)  # what is between two folds keeps its order in a body of its own
        self.assertEqual(out.count('<tbody class="fold">'), 2)
        self.assertLess(out.index(">a</td>"), out.index("Build</td>"))
        self.assertLess(out.index("Ship</td>"), out.index(">z</td>"))
        self.assertIn('data-keep="fold:Build" aria-label="Details of Build"', out)
        self.assertIn('checked data-keep="fold:s-3" aria-label="Details of Ship &lt;it&gt;"', out)
        self.assertEqual(out.count(" checked"), 1)  # open only when asked
        self.assertEqual(ui.row_menu("x", []), "")
        menu = ui.row_menu("a <b>", ["<i>Stop</i>"], "o/a 1")
        self.assertIn('popovertarget="row-o-a-1" aria-label="Actions for a &lt;b&gt;"', menu)
        self.assertIn('id="row-o-a-1" popover', menu)
        self.assertIn("tbody.fold:nth-of-type(even)>tr{background:var(--stripe)}", ui.CSS)
        self.assertIn("padding:var(--space-xs) var(--space-s)", declared(ui.CSS, "td"))
        self.assertIn("padding:10px var(--space-s)", declared(at_width(ui.CSS, "max-width:640px"), "table.t tr"))
        self.assertIn('class="facts grid"', ui.facts([("a", "b")], grid=True))
        self.assertIn('class="button danger" href="/a&amp;b">x &gt;</a>', ui.button_link("x >", "/a&b", "danger"))
        named = ui.menu("<svg></svg>", "b", label="More", name="")
        self.assertIn('<details class="menu"><summary aria-label="More">', named)

    def test_every_token_reaches_the_stylesheet_in_both_themes(self):
        css = ui.CSS
        for name, (light, dark) in tokens.COLOURS.items():
            self.assertIn(f"--{name}:{light}", css)
            self.assertIn(f"--{name}:{dark}", css)
        for name in tokens.FONTS:
            self.assertIn(f"--{name}:", css)

    def test_a_long_cell_is_cut_to_its_column_and_read_whole_on_hover_focus_and_tap(self):
        out = ui.table([ui.Col("Run"), ui.Col("Reason")], [["a", "words that run on " * 30]])
        self.assertIn("words that run on " * 30, out)  # the text is whole in the page; the style cuts it
        cut = "table.t td:not(.num):not(.title):not(:has(details,form,button,input,select,textarea,.menu))"
        rule = declared(ui.CSS, cut)
        for part in ("max-width:var(--cell-measure)", "text-overflow:ellipsis", "overflow:hidden", "white-space:nowrap"):
            self.assertIn(part, rule)  # no cell is wider than the measure, and its cut ends in an ellipsis
        self.assertIn("white-space:normal", declared(ui.CSS, f"{cut}[data-cut]:focus,{cut}[data-cut]:focus-within"))
        self.assertIn("max-width:none", at_width(ui.CSS, "max-width:640px"))  # a phone stacks cells: nothing to cut
        self.assertIn("--cell-measure:32ch", ui.CSS)
        # the script gives a cut cell its whole text as a title and the focus (hover, keyboard, tap)
        self.assertIn("td.title = td.textContent", ui.JS)
        self.assertIn("td.tabIndex = 0", ui.JS)

    def test_every_table_is_drawn_by_the_shared_component(self):
        drawn = [p for root in ("plugins", "engine/engine") for p in (ROOT / root).rglob("*.py")
                 if TABLE.search(p.read_text()) and "tests" not in p.parts]
        self.assertEqual([p.relative_to(ROOT).as_posix() for p in drawn], ["plugins/factory/sfactory/ui/html.py"])

    def test_a_table_stacks_into_labelled_rows_on_a_phone(self):
        out = ui.table([ui.Col("Check", phone=False), ui.Col("Took", num=True)], [["Engine", "1 min"]])
        self.assertIn('<td class="num" data-label="Took">1 min</td>', out)
        self.assertIn("<td>Engine</td>", out)  # the row's title needs no label
        self.assertIn("table.t td[data-label]::before", ui.CSS)
        self.assertEqual(ui.table([ui.Col("x")], [], empty_text="Nothing yet."), '<p class="empty">Nothing yet.</p>')
        self.assertIn('colspan="2"', ui.table([ui.Col("a"), ui.Col("b")], [ui.Wide("detail")]))
        foot = ui.table([ui.Col("Project", phone=False), ui.Col("Tasks")], [["a", "1"]], foot=["All", "1"])
        self.assertIn('<tfoot><tr><td>All</td><td data-label="Tasks">1</td></tr></tfoot>', foot)  # totals say what they are

    def test_the_mechanics_are_folded_away_and_the_finding_is_a_block(self):
        self.assertIn("<details", ui.mechanics([("Build", "abc")]))
        self.assertEqual(ui.mechanics([]), "")
        self.assertTrue(ui.lede("x").startswith("<div"))  # a disclosure beside it stays inside it

    def test_a_second_part_of_a_bar_reads_by_its_shape_not_a_colour(self):
        out = ui.bars([3, 1], "runs", hollow=[1, 0], wide=True)
        self.assertEqual(out.count('class="hollow"'), 1)  # drawn only where there is some
        self.assertIn("svg.bars rect.hollow{fill:none;stroke:var(--ink)", ui.CSS)  # an outline, in the same ink
        self.assertIn('<span class="swatch hollow"', ui.legend(("now", "finished"), ("hollow", "didn’t finish")))
        self.assertNotIn('class="now"', ui.bars([1, 2], "x", now=False))
        third = ui.bars([3, 1], "runs", hollow=[1, 0], dashed=[0, 2], wide=True)  # a third part: dashed, on top
        self.assertEqual(third.count('class="dashed"'), 1)
        self.assertIn("svg.bars rect.dashed{fill:none;stroke:var(--ink);stroke-width:1;stroke-dasharray", ui.CSS)
        self.assertIn('<span class="swatch dashed"', ui.legend(("dashed", "didn’t start")))
        self.assertEqual(ui.bars([], "x"), "")

    def test_goal_component_sampled(self):
        """#450 test 24: `ui.goal` says where a figure stands in words, its bar only shows it (one tone, no colour
        pair); `/design` draws it through the function the flow page calls; no page writes its markup itself."""
        out = ui.goal('<a href="/x">Faster</a>', "Moved 50% of the way", "1 h 30 min", "1 h 07 min", "45 min", 0.5)
        self.assertIn('<p class="goal-words">Moved 50% of the way</p>', out)
        self.assertIn('<rect width="50.0" height="8"/>', out)
        self.assertIn("<dt>Baseline</dt><dd>1 h 30 min</dd><dt>Now</dt><dd>1 h 07 min</dd><dt>Target</dt>", out)
        self.assertIn('<rect width="0.0"', ui.goal("t", "No figure yet", "—", "—", "1", None))
        self.assertIn('<rect width="100.0"', ui.goal("t", "Target reached", "2", "0", "1", 3.0))  # never past the end
        self.assertIn(ui.GOAL_CSS, ui.CSS)
        self.assertNotRegex(ui.GOAL_CSS, r"fill:var\(--(?:ok|done|danger|warn)\)")  # no tone carries the meaning
        figures = ROOT / "engine" / "engine" / "desk" / "figures.py"
        self.assertIn("ui.goal(", figures.read_text())
        self.assertRegex((ROOT / "engine" / "engine" / "desk" / "design_page.py").read_text(),
                         r"figures\.flow_section\(FULL, KINDS, NAMES, tracked")
        for path in [*PAGES, figures]:
            self.assertNotIn('class="goal', path.read_text(), path.name)

    def test_parts_of_a_whole_are_sorted_bars_never_a_pie(self):
        out = ui.shares([("check", 1.0, "10%"), ("review", 9.0, "90%")], "time per step")
        self.assertLess(out.index("review"), out.index("check"))  # largest first
        self.assertIn('<rect width="100.0"', out)
        self.assertIn('<rect width="11.1"', out)  # each against the largest
        phone = at_width(ui.CSS, "max-width:640px")
        self.assertIn("ul.shares li>.note{grid-column:2", phone)  # on a phone the note goes under its bar

    def test_a_sorted_heading_says_its_direction(self):
        def head(**more):
            return ui.table([ui.Col("Cost", href="/x", **more)], [["1"]]).split("</thead>")[0]

        self.assertIn('<th aria-sort="ascending"><a href="/x">Cost ↑</a>', head(sort="ascending"))
        self.assertIn('<th aria-sort="descending"><a href="/x">Cost ↓</a>', head(sort="descending"))
        self.assertNotRegex(head(), "[↑↓]|aria-sort|title=")
        self.assertIn('title="At &lt;list&gt; rates"', head(hint="At <list> rates"))

    def test_a_page_draws_no_list_of_its_own(self):
        self.assertTrue(LIST_PART.search('<tbody id="x" data-group><tr class="band">'))  # the scan is seen failing
        self.assertTrue(LIST_PART.search('<details class="menu end">'))
        self.assertFalse(LIST_PART.search('region.querySelectorAll("input[data-band]")'))  # a script may read them
        for path in PAGES:
            text = path.read_text()
            self.assertEqual(LIST_PART.findall(text), [], f"{path.name}: use ui.summary, ui.toolbar, ui.list_table, ui.list_cards")
        flows = next(p for p in PAGES if p.name == "flows_pages.py").read_text()
        for own in ("<table", "<details", 'type="search"'):
            self.assertNotIn(own, flows)

    def test_the_list_is_compact_and_fits_a_phone(self):
        css = ui.TOOLBAR_CSS
        self.assertIn(css, stylesheets(UI))  # parsed and guarded with the rest
        self.assertIn(ui.FLOW_CSS, stylesheets(UI))

        def rule(selector: str, sheet: str) -> str:
            found = re.findall(r"(?:^|[}\n{])" + re.escape(selector) + r"\{([^}]*)\}", sheet)
            self.assertTrue(found, selector)
            return " ".join(found)

        desk, coarse = css.split("@media (pointer:coarse),(max-width:640px){")
        coarse, tablet = coarse.split("@media (max-width:900px){")
        tablet, phone = tablet.split("@media (max-width:640px){")
        self.assertIn(f"--control:{tokens.CONTROL}", ui.CSS)
        for control in (".toolbar input.filter", "details.menu>summary", ".menu-panel a", "nav.choice a",
                        "details.menu-facet>summary", ".band label", "table.list th a"):
            self.assertIn("min-height:var(--control)", rule(control, desk), control)
        self.assertIn("--control:var(--tap)", rule(":root", "{" + coarse))  # every one of them, under a finger
        self.assertIn("inset:calc((var(--space-l) - var(--control))/2) 0", rule("ul.active-filters a::after", desk))
        self.assertIn("min-height:var(--tap)", rule("ul.active-filters a", coarse))
        self.assertIn("font-size:var(--size-input)", rule(".toolbar input.filter", phone))
        self.assertGreaterEqual(int(tokens.SIZES["input"].removesuffix("px")), 16)  # smaller, and an iPhone zooms the page
        self.assertIn("position:static", rule("details.menu", "{" + tablet))  # a panel is placed from the toolbar
        self.assertIn("position:relative", rule(".toolbar", desk))
        self.assertIn("flex-wrap:wrap", rule("table.list tr", phone))
        self.assertIn("display:none", rule("table.list td.said", phone))
        self.assertLess(phone.index("table.list tr{"), phone.index("table.list tr[hidden]{display:none}"))  # search wins

    def test_a_token_count_keeps_the_zeros_of_a_whole_number(self):
        self.assertEqual([fmt.tokens(n) for n in (310_000, 100_000, 200e6, 1_500, 2_000_000, 12_300, 999, None)],
                         ["310K", "100K", "200M", "1.5K", "2M", "12.3K", "999", fmt.DASH])

    def test_a_rail_reads_left_to_right_and_stacks_on_a_phone(self):
        out = ui.rail([ui.Stage("Backlog", "/backlog", "9"), ui.Stage("CI", "/ci", "2", "queued", ui.mark("stuck"))],
                      "work")
        self.assertIn('<a class="rail-name" href="/backlog">Backlog</a>', out)  # each stage opens its page
        self.assertIn('<li class="rail-stage flagged">', out)
        phone = at_width(ui.CSS, "max-width:640px")
        self.assertIn("ol.rail{grid-template-columns:1fr}", phone)
        self.assertIn('content:"↓"', phone)
        mid = at_width(ui.CSS, "max-width:900px")
        self.assertIn(".split{grid-template-columns:minmax(0,1fr)}", mid)
        self.assertIn("repeat(4,minmax(0,1fr))", mid)  # wraps four to a row, the first of each without an arrow
        self.assertIn(".rail-stage:nth-child(4n+1)::before{content:none}", mid)

    def test_giving_a_thing_to_some_of_a_list_is_the_picker(self):
        def own_picker(text: str) -> list[str]:
            return re.findall(r'class="(?:picker|picks|pick-\w+)\b|\u2699', text)

        self.assertTrue(own_picker('<ul class="picks"><li>a</li></ul>'))  # the scan is seen failing
        self.assertTrue(own_picker('<a href="#x">\u2699</a>'))
        for path in PAGES:
            self.assertEqual(own_picker(path.read_text()), [], f"{path.name}: use ui.picker and ui.Pick")
        out = ui.picker("Projects", [ui.Pick("o/a", "A <1>", on=True, unset="Needs setup", setup="<p>fields</p>"),
                                     ui.Pick("o/b", "B", links='<a href="/x">Open steps</a>'),
                                     ui.Pick("o/c", "C", on=True, locked="every project has it")],
                        "/confirm", {"action": "flow-projects"})
        self.assertIn("Projects: 2 of 3 · 1 needs setup", out)
        self.assertNotIn("<details", out)  # always in view: nothing to unfold to find a project
        self.assertEqual(out.count('class="pick-setup"'), 1)  # fields only where there is something to set
        self.assertIn("Needs setup", out)  # said in words, not by an icon or a colour
        self.assertIn('name="was.o/a"', out)
        self.assertNotIn('name="was.o/c"', out)  # a locked row asks for nothing
        self.assertNotRegex(out, r'<label>(?:(?!</label>).)*Open steps')  # a link never ticks the row
        self.assertNotIn("\u2699", out)  # no gear
        self.assertNotIn("style=", out)
        shown = ui.picker("Projects", [ui.Pick("o/a", "A", on=True, setup="<p>fields</p>")], "", {})
        self.assertNotIn("<input", shown)  # read only without a form token
        self.assertNotIn("pick-setup", shown)

    def test_a_flow_is_drawn_left_to_right_with_each_kind_its_shape_and_word(self):
        plan = [
            {"id": "build", "kind": "agent", "face": "agent", "name": "Build", "calls": (), "group": ""},
            {"id": "verify", "kind": "script", "face": "script", "name": "Verify", "calls": (), "group": "",
             "on_fail": {"back_to": "build"}},
            {"id": "approve", "kind": "human", "face": "gate", "name": "Approve", "calls": (), "group": "",
             "exits": {"approved": "next", "changes": "build", "rejected": "end"}},
            {"id": "skip", "kind": "human", "face": "gate", "name": "Ask", "calls": (), "group": "",
             "exits": {"approved": "land.deploy"}},
            {"id": "land.open", "kind": "script", "face": "script", "name": "Open the pull request for this",
             "calls": (("land", "land"),), "group": ""},
            {"id": "land.deploy", "kind": "script", "face": "production", "name": "Deploy", "calls": (("land", "land"),),
             "group": ""},
        ]
        stages = [("Build", ["build", "verify"]), ("Land", ["approve", "skip", "land.open", "land.deploy"])]
        level = flowgraph.nodes(plan, stages, lambda f: "Land a change")
        words = {"failure": "If it fails", "changes": "Changes", "rejected": "Reject", "approved": "Approve"}
        out = ui.flowchart(level, lambda n: ui.NodeFace(open=n.kind == "flow"), words)
        for kind, word in ui.NODE_WORDS.items():
            self.assertIn(f'kind-{kind}"', out)
            self.assertIn(f">{word}<", out)
        self.assertIn("↩ If it fails: back to 1</span>", out)
        self.assertIn('title="Build">↩ If it fails', out)  # the target's name only as extra
        self.assertIn("↷ Approve: on to 6", out)
        self.assertIn("✕ Reject: ends", out)
        # each stage's name its own item just before its first step, the first before Start; no list per stage
        self.assertIn('<ol class="fc" aria-label="Steps"><li class="fc-head"><h3 class="fc-stage">Build</h3></li>'
                      '<li class="fc-end">Start</li><li class="fc-step">', out)
        self.assertIn('<li class="fc-head"><h3 class="fc-stage">Land</h3></li><li class="fc-step">', out)
        self.assertEqual(out.count("<ol"), 2)  # the flow's, and the call's opened in place
        self.assertIn('<details class="fc-call" open><summary>2 steps</summary>', out)
        self.assertIn('title="Open the pull request for this"', out)  # a shortened step keeps its whole name
        self.assertNotIn("style=", out)
        two = ui.flowchart(flowgraph.nodes(plan[:2], [("", ["build", "verify"])], str), lambda n: ui.NodeFace(), words)
        self.assertNotIn("fc-head", two)
        self.assertRegex(two, r'^<div class="flowchart"><ol class="fc" aria-label="Steps"><li class="fc-end">Start</li>'
                              r'<li class="fc-step">.*</li><li class="fc-step">.*</li><li class="fc-end">Done</li></ol></div>$')
        key = ui.flow_key()
        for word in ui.NODE_WORDS.values():
            self.assertIn(word, key)
        line = ui.flowline(["agent", "agent", "human", "flow"])
        self.assertIn('aria-label="2 agent steps, 1 decision, 1 called flow"', line)
        self.assertEqual(line.count('class="fl-node"'), 4)
        rules(ui.FLOW_CSS)
        phone = ui.FLOW_CSS.split("@media (max-width:600px)")[1]
        self.assertIn("ol.fc>li.fc-step{flex:0 0 50%}", phone)  # two steps a line on a phone

    def test_every_kind_of_step_has_its_tint(self):
        drawn = {*sdlc.KINDS, "production"}  # sdlc's face of a step; its `gate` is drawn as `human`
        self.assertEqual(set(ui.NODE_WORDS), drawn)
        self.assertEqual(set(ui.NODE_TINTS), drawn, "a new kind of step takes a row in ui.NODE_TINTS")
        for kind, token in ui.NODE_TINTS.items():
            self.assertIn(token, tokens.COLOURS)
            self.assertIn(f".kind-{kind}{{--tint:var(--{token})}}", ui.CSS)
            self.assertIn(f'class="shape kind-{kind}"', ui.flow_key())
        self.assertIn("--fill:var(--tint,var(--card))", ui.FLOW_CSS)
        self.assertEqual(COLOUR.findall(ui.FLOW_CSS), [])

    def test_step_tints_read_and_stay_apart_without_red_green(self):
        import itertools
        import math

        for theme in (0, 1):
            tints = {kind: tokens.COLOURS[token][theme] for kind, token in ui.NODE_TINTS.items()}
            for kind, tint in tints.items():
                for text in ("fg", "muted"):  # what is written inside a box
                    self.assertGreaterEqual(contrast(tokens.COLOURS[text][theme], tint), 4.5, (kind, text, theme))
            for sight, matrix in SIGHTS.items():
                for a, b in itertools.combinations(tints, 2):
                    apart = math.dist(seen(tints[a], matrix), seen(tints[b], matrix))
                    self.assertGreaterEqual(apart, 6, (a, b, sight, theme))

    def test_a_side_path_is_drawn_as_a_branch_of_its_route_and_says_where_it_goes_back_to(self):
        def one(sid, kind="script", **more):
            return {"id": sid, "kind": kind, "face": kind, "name": sid.capitalize(), "calls": (), "group": "", **more}

        plan = [one("build", "agent"), one("push"), one("sync", "agent", side=True),
                one("recheck", side=True, exits={"ok": "push"}), one("gate", exits={"conflict": "sync"}), one("land")]
        out = ui.flowchart(flowgraph.nodes(plan, [("", [p["id"] for p in plan])], str), lambda n: ui.NodeFace(),
                           {"conflict": "Conflict", "ok": "Passes"})
        self.assertEqual(out.count('<span class="fc-n">'), 4)  # the normal pass is numbered, the side path not
        self.assertIn('<span class="fc-n">3</span> Gate', out)
        self.assertIn('↳ Conflict:</span><ol class="fc-side" aria-label="Side path">', out)
        self.assertIn("↩ Passes: back to 2", out)  # recheck goes back to push, earlier than the gate
        self.assertLess(out.index("Gate"), out.index("Sync"))  # drawn off the gate, not inline after push
        self.assertNotIn("style=", out)
        rules(ui.FLOW_CSS)

    def test_the_calmer_tones_still_read_on_the_page(self):
        for theme in (0, 1):
            bg = tokens.COLOURS["bg"][theme]
            for name in ("warn", "danger", "ink"):
                self.assertGreaterEqual(contrast(tokens.COLOURS[name][theme], bg), 4.5, (name, theme))
            self.assertGreaterEqual(contrast(tokens.COLOURS["line"][theme], bg), 3.0, theme)

    def test_a_wait_reads_at_the_precision_a_decision_needs(self):
        self.assertEqual([fmt.age(s) for s in (None, 40, 720, 5 * 3600, 3 * 86400)],
                         [fmt.DASH, "40 s", "12 min", "5 h", "3 days"])
        # each unit gives way at its own boundary: a minute is 60 s, an hour 60 min, a day 24 h
        self.assertEqual([fmt.age(s) for s in (59, 60, 3599, 3600, 86399, 86400, 2 * 86400)],
                         ["59 s", "1 min", "59 min", "1 h", "23 h", "1 day", "2 days"])
        self.assertEqual([fmt.ago(s) for s in (30, 61, 3600, 86399, 86400, 3 * 86400)],
                         ["just now", "1 min ago", "1 h ago", "23 h ago", "1 day ago", "3 days ago"])
        # the second unit only while the first is one digit
        self.assertEqual([fmt.duration(s) for s in (118, 599, 600, 7500)], ["1 min 58 s", "9 min 59 s", "10 min", "2 h 05 min"])

    def test_usual_is_the_median_and_slow_is_outside_the_samples_own_spread(self):
        self.assertIsNone(fmt.spread([10, 20, 30]))  # no quarters from fewer than four: no usual yet, never 0
        self.assertIsNone(fmt.spread([10, None, 20, -1, 30]))  # a missing or negative time is no sample
        steady = fmt.spread([100, 101, 99, 100, 102, 98])
        noisy = fmt.spread([60, 100, 140, 80, 120, 100])
        assert steady is not None and noisy is not None
        self.assertEqual((steady.median, steady.n), (100, 6))
        # the same 110 is slow for a step that never strays and usual for one that often does: no ratio, no margin
        self.assertEqual([fmt.against(110, steady), fmt.against(110, noisy)],
                         [("usual 1 min 40 s", True), ("usual 1 min 40 s", False)])
        self.assertTrue(noisy.outside(noisy.fence + 1) and not noisy.outside(noisy.fence))
        self.assertEqual([fmt.against(None, steady), fmt.against(110, None)], [("", False), ("", False)])

    def test_counts_read_to_three_figures_and_sizes_in_their_binary_units(self):
        self.assertEqual([fmt.figures(v) for v in (1.234, 12.34, 123.4, 0.5)], ["1.23", "12.3", "123", "0.50"])
        self.assertEqual([fmt.tokens(n) for n in (950, 1234, 12_340, 123_400, 2_500_000)],
                         ["950", "1.23K", "12.3K", "123K", "2.5M"])
        self.assertEqual([fmt.size(n) for n in (512, 1024, 300 * 1024, 5 * 1024 * 1024)],
                         ["512 B", "1 KB", "300 KB", "5.0 MB"])
        self.assertEqual([fmt.usd(v) for v in (0.004, 9.99, 10, 1234.5)], ["<$0.01", "$9.99", "$10", "$1,234"])

    def test_figures_are_escaped_where_they_meet_a_page(self):
        self.assertEqual(fmt.usd(0.001), "<$0.01")  # plain text; a page escapes it (pages.usd, ci_pages.duration)
        self.assertEqual(ui.e(fmt.usd(0.001)), "&lt;$0.01")

    def test_long_text_is_clipped_at_a_word_and_says_so(self):
        title = "chore: declare production for the factory ([deploy]); pin solo@980b8bd4e1f0a2c9"
        clipped = fmt.clip(title, 70)
        self.assertTrue(clipped.endswith("pin…"), clipped)
        self.assertLessEqual(len(clipped), 70)
        self.assertEqual(fmt.clip("short", 70), "short")


class ProjectsTest(unittest.TestCase):
    """The one picture of "projects <-> flow" (`ui.projects`) at none, one, two and many."""

    def drawn(self, n: int, total: int | None = None, note: str = "") -> str:
        links = [ui.ProjectLink(f"p{i}", f"/flow?project=p{i}&process=f", note if i == 0 else "") for i in range(n)]
        return ui.projects(links, "row-/f", "Upgrade", total)

    def test_none_is_said_in_words(self):
        self.assertEqual(self.drawn(0), '<span class="projects note">No project</span>')

    def test_a_few_are_named_in_the_line(self):
        for n in (1, 2):
            out = self.drawn(n, note="changed here")
            self.assertNotIn("<details", out)
            self.assertEqual(out.count("<a href="), n)
            self.assertIn('href="/flow?project=p0&amp;process=f">p0</a> <span class="note">(changed here)</span>', out)

    def test_many_are_a_count_that_opens_a_searchable_scrolling_list(self):
        out = self.drawn(30, total=41, note="changed here")
        self.assertIn("<summary>30 of 41 projects · 1 changed<", out)
        self.assertEqual(out.count("<li>"), 30)  # every one is there: none cut off
        self.assertIn('data-filter="#projects-row--f li"', out)
        self.assertIn('<ul id="projects-row--f">', out)
        self.assertIn("All 30 projects<", self.drawn(30, total=30))
        self.assertRegex(ui.CSS, r"details\.projects ul\{[^}]*max-height:16rem;overflow-y:auto")
        self.assertIn(".projects a{display:inline-flex;align-items:center;min-height:var(--tap);overflow-wrap:anywhere}",
                      ui.CSS)
        self.assertIn("td .projects a,td details.projects>summary{min-height:var(--tap)}",
                      at_width(ui.CSS, "max-width:640px"))
        self.assertIn("details.projects:not([open]) ul", ui.JS)


if __name__ == "__main__":
    unittest.main()
