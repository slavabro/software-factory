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

from sfactory import sdlc  # noqa: E402
from sfactory.ui import flowgraph, fmt, html as ui, tokens  # noqa: E402

PAGES = [ROOT / "engine" / "engine" / "desk" / "pages.py", ROOT / "engine" / "engine" / "desk" / "ci_pages.py",
         ROOT / "engine" / "engine" / "desk" / "backlog_pages.py", ROOT / "engine" / "engine" / "desk" / "overview.py",
         ROOT / "engine" / "engine" / "desk" / "inbox_pages.py", ROOT / "engine" / "engine" / "desk" / "flows_pages.py",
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
OLD_FILTERS = {"ui.chips(": "inbox_pages.py", 'class="bfilters': "backlog_pages.py"}  # until each moves to ui.toolbar
UI = ROOT / "plugins" / "factory" / "sfactory" / "ui" / "html.py"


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


def contrast(a: str, b: str) -> float:
    """The WCAG contrast ratio of two `hsl(H S% L%)` tokens."""
    import colorsys

    def luminance(token: str) -> float:
        h, s, light = map(float, re.findall(r"[\d.]+", token)[:3])
        rgb = colorsys.hls_to_rgb(h / 360, light / 100, s / 100)
        lin = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def seen(token: str, sight: tuple) -> tuple[float, float, float]:
    """An `hsl(H S% L%)` token in CIE Lab as `sight` sees it (a matrix on linear RGB)."""
    import colorsys

    h, s, light = map(float, re.findall(r"[\d.]+", token)[:3])
    rgb = colorsys.hls_to_rgb(h / 360, light / 100, s / 100)
    lin = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb]
    r, g, b = (min(1.0, max(0.0, sum(a * v for a, v in zip(row, lin)))) for row in sight)
    xyz = ((.4124 * r + .3576 * g + .1805 * b) / .95047, .2126 * r + .7152 * g + .0722 * b,
           (.0193 * r + .1192 * g + .9505 * b) / 1.08883)
    x, y, z = (t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116 for t in xyz)
    return 116 * y - 16, 500 * (x - y), 200 * (y - z)


SIGHTS = {"full": ((1, 0, 0), (0, 1, 0), (0, 0, 1)),  # Machado et al. 2009, severity 1
          "protan": ((0.152286, 1.052583, -0.204868), (0.114503, 0.786281, 0.099216), (-0.003882, -0.048116, 1.051998)),
          "deutan": ((0.367322, 0.860646, -0.227968), (0.280085, 0.672501, 0.047413), (-0.011820, 0.042940, 0.968881))}


class ProseTest(unittest.TestCase):
    def test_an_agents_markdown_reads_and_never_runs(self):
        out = ui.prose("## Why\n\n- **one** `two`\n  more\n- <img src=x>\n\n```\n<b>\n```\n[a](javascript:x)")
        self.assertIn("<h4>Why</h4><ul><li><strong>one</strong> <code>two</code> more</li><li>&lt;img src=x&gt;</li></ul>", out)
        self.assertIn('<pre class="text">&lt;b&gt;</pre><p>[a](javascript:x)</p>', out)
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
        for path in [*PAGES, UI]:
            found = SIZE.findall(path.read_text())
            self.assertEqual(found, [], f"{path.name}: a type size or a radius belongs in sfactory/ui/tokens.py")

    def test_every_stylesheet_parses(self):
        sheets = [(path.name, css) for path in [*PAGES, UI] for css in stylesheets(path)]
        self.assertGreaterEqual(len(sheets), 4)  # ui, the desk's, the backlog's, the costs page's
        for name, css in sheets:
            try:
                rules(css)
            except ValueError as e:
                self.fail(f"{name}: {e}")
        with self.assertRaises(ValueError):  # the fragment a bad merge once left in the desk's stylesheet
            rules("a{color:red}\nborder-radius:999px;color:var(--fg)}\nb{color:blue}")

    def test_a_page_never_restates_a_rule_the_design_system_owns(self):
        owned = {r for css in stylesheets(UI) for r in rules(css)}
        for path in PAGES:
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
        self.assertIn(".wrap{max-width:var(--page-width);margin:0 auto;", ui.CSS)
        self.assertIn(f"--page-width:{tokens.PAGE_WIDTH}", ui.CSS)
        self.assertIn("html{scrollbar-gutter:stable}", ui.CSS)
        for path in PAGES:
            for css in stylesheets(path):
                self.assertEqual(FRAME.findall(css), [], f"{path.name}: the page frame belongs to sfactory/ui")
        desk = (ROOT / "engine" / "engine" / "desk" / "pages.py").read_text()
        costs = (ROOT / "plugins" / "factory" / "sfactory" / "costpage.py").read_text()
        self.assertIn('<main class="wrap">', desk)
        self.assertIn('<main class="wrap">', costs)

    def test_every_token_reaches_the_stylesheet_in_both_themes(self):
        css = ui.CSS
        for name, (light, dark) in tokens.COLOURS.items():
            self.assertIn(f"--{name}:{light}", css)
            self.assertIn(f"--{name}:{dark}", css)
        for name in tokens.FONTS:
            self.assertIn(f"--{name}:", css)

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

    def test_parts_of_a_whole_are_sorted_bars_never_a_pie(self):
        out = ui.shares([("check", 1.0, "10%"), ("review", 9.0, "90%")], "time per step")
        self.assertLess(out.index("review"), out.index("check"))  # largest first
        self.assertIn('<rect width="100.0"', out)
        self.assertIn('<rect width="11.1"', out)  # each against the largest
        phone = ui.CSS.split("@media (max-width:640px)")[1]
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
            for part, page in OLD_FILTERS.items():
                if path.name != page:
                    self.assertNotIn(part, text, f"{path.name}: a list is narrowed through ui.toolbar")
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
        phone = ui.CSS.split("@media (max-width:640px)")[1]
        self.assertIn("ol.rail{grid-template-columns:1fr}", phone)
        self.assertIn('content:"↓"', phone)
        mid = ui.CSS.split("@media (max-width:900px)")[1].split("}\n}")[0]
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

    def test_figures_are_escaped_where_they_meet_a_page(self):
        self.assertEqual(fmt.usd(0.001), "<$0.01")  # plain text; a page escapes it (pages.usd, ci_pages.duration)
        self.assertEqual(ui.e(fmt.usd(0.001)), "&lt;$0.01")

    def test_long_text_is_clipped_at_a_word_and_says_so(self):
        title = "chore: declare production for the factory ([deploy]); pin software-factory 980b8bd"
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
                      ui.CSS.split("@media (max-width:640px)")[1])
        self.assertIn("details.projects:not([open]) ul", ui.JS)


if __name__ == "__main__":
    unittest.main()
