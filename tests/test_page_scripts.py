"""The pages' scripts run by node over the components' own HTML: the list's search and menus (`ui.JS`) and the Desk's
live refresh (cut from the text of engine/engine/desk/pages.py: this suite has no engine dependencies). The document is
a stand-in that answers only the selectors the scripts use and throws on any other, so a script that starts to read
something else says so here."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
from isolation import need_node  # noqa: E402
sys.path.insert(0, str(ROOT / "plugins" / "factory"))

from sfactory.ui import html as ui  # noqa: E402
from sfactory.ui.listview import ONE_LIST, Band, Choice, Facet, Grouping, Sort, Spec, State  # noqa: E402

VOID = {"input", "br", "hr", "img", "meta", "link"}

DOM = r"""
const fs = require("fs");
const has = (name) => (el) => name in el.attrs;
const cls = (el, c) => (el.attrs.class || "").split(/\s+/).includes(c);
const inside = (el, test) => { for (let p = el.parentElement; p; p = p.parentElement) if (test(p)) return true; return false; };
const MATCH = {
  "[data-row]": has("data-row"), "[data-why]": has("data-why"), "[data-list]": has("data-list"),
  "[data-group]": has("data-group"), "[data-nomatch]": has("data-nomatch"), "[data-found]": has("data-found"),
  "[data-live]": has("data-live"), "[data-close]": has("data-close"), "summary": (el) => el.tag === "summary",
  ".row-panel": (el) => cls(el, "row-panel"), ".toolbar": (el) => cls(el, "toolbar"),
  ":popover-open": (el) => el.popped, "input[data-keep]": (el) => el.tag === "input" && "data-keep" in el.attrs,
  "input:checked": (el) => el.tag === "input" && el.checked,
  "input[data-band]": (el) => el.tag === "input" && "data-band" in el.attrs,
  "input.filter[data-filter]": (el) => el.tag === "input" && cls(el, "filter") && "data-filter" in el.attrs,
  "details.menu[open]": (el) => el.tag === "details" && cls(el, "menu") && el.open,
  "details > summary": (el) => el.tag === "summary" && el.parentElement?.tag === "details",
  "details.projects:not([open]) ul": (el) => el.tag === "ul" && inside(el, (p) => p.tag === "details" && cls(p, "projects") && !p.open),
  ".drawer.is-open": (el) => cls(el, "drawer") && cls(el, "is-open"),
  ".drawer.is-open [data-close]": (el) => "data-close" in el.attrs && inside(el, (p) => cls(p, "drawer") && cls(p, "is-open")),
};
const matcher = (s) => {
  if (MATCH[s]) return MATCH[s];
  if (s.includes(", ")) { const any = s.split(", ").map(matcher); return (el) => any.some((test) => test(el)); }
  const facet = /^\[data-facet=([\w-]+)\] li$/.exec(s);
  if (facet) return (el) => el.tag === "li" && inside(el, (p) => p.attrs["data-facet"] === facet[1]);
  const link = /^a\[href="(#[\w-]+)"\]$/.exec(s);
  if (link) return (el) => el.tag === "a" && el.attrs.href === link[1];
  throw new Error("the stand-in document does not answer: " + s);
};
class Element {
  constructor(node, parent) {
    this.tag = node.tag; this.attrs = {...node.attrs}; this.parentElement = parent;
    this.value = this.attrs.value || "";
    this.checked = "checked" in this.attrs; this.clicked = 0;
    this.nodes = (node.nodes || []).map((n) => (typeof n === "string" ? n : make(n, this)));
    const el = this;
    this.dataset = new Proxy({}, {
      get: (_, k) => el.attrs["data-" + k], set: (_, k, v) => { el.attrs["data-" + k] = v; return true; }});
  }
  get id() { return this.attrs.id || ""; }
  get title() { return this.attrs.title || ""; }
  get hidden() { return "hidden" in this.attrs; }
  set hidden(on) { this.toggleAttribute("hidden", on); }
  get open() { return "open" in this.attrs; }
  set open(on) { this.toggleAttribute("open", on); }
  get textContent() { return this.nodes.map((n) => (typeof n === "string" ? n : n.textContent)).join(""); }
  set textContent(t) { this.nodes = t ? [t] : []; }
  get innerHTML() { return this.nodes; }
  set innerHTML(nodes) { this.nodes = nodes.map((n) => (typeof n === "string" ? n : make(n, this))); }
  hasAttribute(k) { return k in this.attrs; }
  toggleAttribute(k, on) { if (on) this.attrs[k] = ""; else delete this.attrs[k]; }
  get form() { for (let p = this.parentElement; p; p = p.parentElement) if (p.tag === "form") return p; return null; }
  closest(s) { for (let p = this; p; p = p.parentElement) if (matcher(s)(p)) return p; return null; }
  matches(s) { return matcher(s)(this); }
  all() { return this.nodes.flatMap((n) => (typeof n === "string" ? [] : [n, ...n.all()])); }
  querySelectorAll(s) { return this.all().filter(matcher(s)); }
  querySelector(s) { return this.querySelectorAll(s)[0] || null; }
  getElementById(id) { return this.all().find((el) => el.id === id) || null; }
  contains(other) { for (let p = other; p; p = p.parentElement) if (p === this) return true; return false; }
  focus() { document.activeElement = this; }
  click() { this.clicked += 1; }
}
class HTMLInputElement extends Element {}
const make = (node, parent) => new (node.tag === "input" ? HTMLInputElement : Element)(node, parent);
const given = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const heard = {};
const document = make(given.tree, null);
Object.assign(document, {activeElement: null, hidden: false,
  addEventListener: (kind, f) => { (heard[kind] ||= []).push(f); },
  dispatchEvent: (ev) => { (heard[ev.type] || []).forEach((f) => f(ev)); }});
const window = {addEventListener() {}};
const location = {hash: "", href: "http://desk/flows"};
const fire = (type, more) => document.dispatchEvent({type, preventDefault() {}, ...more});
const out = {};
(async () => {
  %s
  console.log(JSON.stringify(out));
})().catch((err) => { console.error(err); process.exit(1); });
"""


class Tree(HTMLParser):
    """HTML as nested {tag, attrs, nodes}: what the stand-in document is built from."""

    def __init__(self, html: str) -> None:
        super().__init__()
        self.root: dict[str, Any] = {"tag": "body", "attrs": {}, "nodes": []}
        self._open = [self.root]
        self.feed(html)
        if len(self._open) != 1:
            raise ValueError(f"left open: {[n['tag'] for n in self._open[1:]]}")

    def handle_starttag(self, tag, attrs):
        node = {"tag": tag, "attrs": {k: v or "" for k, v in attrs}, "nodes": []}
        self._open[-1]["nodes"].append(node)
        if tag not in VOID:
            self._open.append(node)

    def handle_startendtag(self, tag, attrs):
        self._open[-1]["nodes"].append({"tag": tag, "attrs": {k: v or "" for k, v in attrs}, "nodes": []})

    def handle_endtag(self, tag):
        if self._open[-1]["tag"] != tag:
            raise ValueError(f"</{tag}> closes <{self._open[-1]['tag']}>")
        self._open.pop()

    def handle_data(self, data):
        self._open[-1]["nodes"].append(data)


def run(html: str, script: str, scenario: str, **given: Any) -> dict[str, Any]:
    """The script loaded over `html`, then the scenario (JS, which fills `out`); `given`: more JSON for it."""
    need_node()
    with tempfile.TemporaryDirectory() as tmp:
        code, data = Path(tmp) / "run.js", Path(tmp) / "given.json"
        code.write_text(DOM.replace("%s", script + "\n" + scenario))
        data.write_text(json.dumps({"tree": Tree(html).root, **given}))
        done = subprocess.run(["node", str(code), "", str(data)], capture_output=True, text=True, timeout=60)
    if done.returncode:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


ITEMS = [("Upgrade", "ops", "web-app"), ("Deliver", "build", "api"), ("Review", "build", "web-app")]
SPEC = Spec("/flows", name=lambda x: x[0],
            facets=(Facet("team", "Team", [Choice("ops", "Operations"), Choice("build", "Building")], lambda x: (x[1],)),),
            groupings=(Grouping("team", "Team", lambda x: Band(0, x[1], x[1])), ONE_LIST), sorts=(Sort("name", "Name"),),
            words=lambda x: (x[2],))


def page(view: str, group: str = "team", **args: str) -> str:
    """A toolbar and its list, each item found by its project too, which it does not show."""
    state = State.read(SPEC, {"group": group, **args})
    bands = state.arranged(ITEMS)
    made = (ui.list_table(state, bands, [ui.ListCol("Flow", lambda x: f'<a href="/f">{x[0]}</a>')], "flow",
                          actions=lambda x: ['<a href="/s">Stop it</a>'])
            if view == "table" else
            ui.list_cards(state, bands, lambda xs: ui.flow_cards([ui.FlowCard("/f", x[0], x[0].lower(), ["agent"], [], [x[2]])
                                                                  for x in xs]), "flow"))
    return ui.toolbar(state, ITEMS, "flow", "Search flows") + made


SEARCH = r"""
  const box = document.querySelectorAll("input.filter[data-filter]").find((b) => b.hasAttribute("data-list-search"));
  const look = (words) => {
    box.value = words;
    fire("input", {target: box});
    const rows = document.querySelectorAll("[data-row]");
    return {rows: rows.length, shown: rows.filter((r) => !r.hidden).map((r) => r.querySelector("[data-why]").textContent),
      names: rows.filter((r) => !r.hidden).map((r) => r.textContent),
      groups: document.querySelectorAll("[data-group]").map((g) => g.hidden),
      none: document.querySelector("[data-nomatch]").hidden, said: document.querySelector("[data-found]").textContent,
      searching: document.querySelector("[data-list]").hasAttribute("data-searching")};
  };
  out.box = box.hidden;
  out.name = look("deliver"); out.unseen = look("WEB-app review"); out.project = look("web-app");
  out.nothing = look("nowhere"); out.cleared = look("");
  box.value = "deliver"; fire("factory:updated"); // the list was read again under a typed search
  out.again = document.querySelectorAll("[data-row]").filter((r) => !r.hidden).length;
"""


class ListScriptTest(unittest.TestCase):
    def test_the_search_finds_what_the_components_draw(self):
        """Test 24."""
        for view in ("table", "cards"):
            for group in ("team", "none"):
                with self.subTest(view=view, group=group):
                    got = run(page(view, group), ui.JS, SEARCH)
                    grouped = group == "team"
                    self.assertFalse(got["box"])  # the script shows the box it makes work
                    self.assertEqual(got["name"]["rows"], len(ITEMS))  # one element an item, never a band
                    self.assertEqual(got["name"]["shown"], [""])  # its own name: no reason to give
                    self.assertIn("Deliver", got["name"]["names"][0])
                    self.assertEqual(got["name"]["said"], "1 matches the search")
                    self.assertTrue(got["name"]["searching"])
                    self.assertEqual(got["name"]["groups"], [False, True] if grouped else [])  # build, then ops: empty
                    self.assertEqual(got["unseen"]["shown"], ["matches web-app"])  # found by a word it does not show
                    self.assertEqual(got["project"]["shown"], ["matches web-app"] * 2)
                    self.assertEqual(got["project"]["said"], "2 match the search")
                    self.assertTrue(got["project"]["none"])
                    self.assertEqual((got["nothing"]["shown"], got["nothing"]["none"]), ([], False))
                    self.assertEqual(got["nothing"]["said"], "0 match the search")
                    self.assertEqual((len(got["cleared"]["shown"]), got["cleared"]["said"], got["cleared"]["searching"]),
                                     (len(ITEMS), "", False))
                    self.assertEqual(got["cleared"]["groups"], [False, False] if grouped else [])
                    self.assertEqual(got["again"], 1)
        hiding = re.findall(r"[^{}]*input:not\(:checked\)\)>[^{}]*\{display:none\}", ui.TOOLBAR_CSS)
        self.assertEqual(len(hiding), 1)
        for selector in hiding[0].split("{")[0].split(",\n"):
            self.assertTrue(selector.strip().startswith("[data-list]:not([data-searching]) "), selector)
        self.assertIn("tbody:has(>.band", hiding[0])  # rows and cards alike
        self.assertIn(".band-cards:has(>.band", hiding[0])

    def test_a_page_of_a_longer_list_says_so_and_one_opened_by_a_search_says_why(self):
        """Test 9."""
        got = run(page("table", q="web-app"), ui.JS, r"""
  const rows = document.querySelectorAll("[data-row]"), said = () => document.querySelector("[data-found]").textContent;
  out.loaded = [rows.map((r) => r.querySelector("[data-why]").textContent), said()];
  const box = document.querySelectorAll("input.filter[data-filter]")[0];
  box.value = "stop"; fire("input", {target: box});
  out.action = rows.filter((r) => !r.hidden).length;
""")
        self.assertEqual(got["loaded"], [["matches web-app"] * 2, "2 match the search on this page. Enter searches all"])
        self.assertEqual(got["action"], 0)  # what a row's menu says is not what the row is

    def test_esc_and_a_click_outside_close_a_menu(self):
        """Test 24a."""
        got = run(page("table") + ui.panel("d", "k", "Step", "<p>b</p>", opened=True), ui.JS, r"""
  const menu = document.all().find((el) => el.tag === "details" && cls(el, "menu"));
  const button = menu.querySelector("summary"), close = document.querySelector("[data-close]");
  const esc = () => fire("keydown", {key: "Escape", target: document});
  menu.open = true; esc();
  out.esc = [menu.open, document.activeElement === button, close.clicked];
  esc();
  out.panel = close.clicked;
  menu.open = true; fire("click", {target: button});
  out.inside = menu.open;
  fire("click", {target: document.querySelector("[data-row]")});
  out.outside = menu.open;
""")
        self.assertEqual(got, {"esc": [False, True, 0], "panel": 1, "inside": True, "outside": False})


def live_script() -> str:
    """The Desk's live-regions block, from the text of the module that serves it."""
    desk = (ROOT / "engine" / "engine" / "desk" / "pages.py").read_text()
    found = re.search(r"^// live regions \(ui\.live\).*?^\}\)\(\);$", desk, re.S | re.M)
    if not found:
        raise AssertionError("engine/engine/desk/pages.py has no live-regions block")
    return found.group()


STUBS = r"""
  const timers = [], asked = [], answers = [];
  let updates = 0;
  const setTimeout = (f, ms) => timers.push({f, ms}), clearTimeout = () => {};
  const fetch = async (url, opts) => {
    asked.push(opts.headers["If-None-Match"] || "");
    const a = answers.shift();
    if (!a) throw new Error("offline");
    return {status: a.status, ok: a.status === 200, headers: {get: () => a.tag}, text: async () => a.tree};
  };
  class DOMParser { parseFromString(tree) { return make(tree, null); } }
  document.addEventListener("factory:updated", () => { updates += 1; });
"""


class LiveScriptTest(unittest.TestCase):
    def test_the_live_refresh_keeps_what_the_reader_did(self):
        """Test 24b."""
        def desk(every: int, age: str) -> str:
            state = State.read(SPEC, {})
            cols = [ui.ListCol("Flow", lambda x: f'<a href="/f">{x[0]} {age}</a>')]
            return (ui.live("as-of", every, f"<p>{age}</p><details open><summary>How</summary>x</details>")
                    + ui.live("list", every, ui.list_table(state, state.arranged(ITEMS), cols, "flow")))

        got = run(desk(5, "old"), STUBS + live_script(), r"""
  const tick = async (answer) => { if (answer) answers.push(answer); await timers.at(-1).f(); };
  const page = (tree, tag) => ({status: 200, tag, tree});
  const row = () => document.querySelector("[data-row]").textContent.trim();
  const folds = () => document.querySelectorAll("input[data-band]");
  const snap = () => ({row: row(), wait: timers.at(-1).ms, asked: asked.at(-1), updates,
    open: document.querySelector("details > summary").parentElement.open, folds: folds().map((b) => b.checked)});
  out.first = timers.at(-1).ms;
  document.querySelector("details > summary").parentElement.open = false;  // it was drawn open; the reader closed it
  folds()[0].checked = false;
  await tick(page(given.next, "t1")); out.read = snap();
  document.querySelector("[data-row]").querySelector("[data-why]").focus();
  await tick(page(given.last, "t2")); out.focused = snap();
  const fold = folds()[1];
  fold.focus();
  await tick(page(given.last, "t3"));
  out.fold = {...snap(), again: document.activeElement !== fold && document.activeElement === folds()[1]};
  await tick({status: 304}); out.same = snap();
  await tick(null); out.offline = snap();
  await tick({status: 502}); out.failed = snap();
  await tick({status: 304}); out.back = snap();
""", next=Tree(desk(120, "new")).root, last=Tree(desk(60, "newer")).root)
        self.assertEqual(got["first"], 5000)
        kept = {"open": False, "folds": [False, True]}
        self.assertEqual(got["read"], {"row": "Deliver new", "wait": 120_000, "asked": "", "updates": 1, **kept})
        # the focus is in the list: that region is left, the page is not taken as read (no tag next time)
        self.assertEqual((got["focused"]["row"], got["focused"]["asked"]), ("Deliver new", "t1"))
        self.assertEqual((got["fold"]["row"], got["fold"]["asked"], got["fold"]["again"]), ("Deliver newer", "", True))
        self.assertEqual({k: got["fold"][k] for k in kept}, kept)
        self.assertEqual((got["same"]["asked"], got["same"]["wait"], got["same"]["updates"]), ("t3", 60_000, 3))
        self.assertEqual([got[k]["wait"] for k in ("offline", "failed", "back")], [120_000, 240_000, 60_000])

    def test_a_refresh_keeps_folds_and_ticks_by_their_row_and_waits_for_an_open_menu(self):
        """Test 14."""
        def desk(age: str, names: tuple[str, ...]) -> str:
            items = [(n, "ops", "web-app") for n in names]
            state = State.read(SPEC, {"group": "none"})
            listed = ui.list_table(state, state.arranged(items), [ui.ListCol("Flow", lambda x: f"{x[0]} {age}")], "flow",
                                   select=lambda x: x[0], bulk=ui.Bulk("/confirm", {}, (("Stop", "stop", "danger"),)),
                                   actions=lambda x: ['<a href="/s">Stop</a>'])
            steps = ui.table([ui.Col("Step")], [ui.Fold([f"Step {n} {age}"], "x", n) for n in names])
            return ui.live("list", 5, listed) + ui.live("steps", 5, steps)

        got = run(desk("old", ("A", "B", "C")), STUBS + live_script(), r"""
  const tick = async (answer) => { answers.push(answer); await timers.at(-1).f(); };
  const page = (tree, tag) => ({status: 200, tag, tree});
  const kept = () => Object.fromEntries(document.querySelectorAll("input[data-keep]").map((b) => [b.dataset.keep, b.checked]));
  const set = (key) => { document.querySelectorAll("input[data-keep]").find((b) => b.dataset.keep === key).checked = true; };
  const text = () => document.getElementById("live-list").querySelector("[data-row]").textContent;
  set("pick:A"); set("pick:B"); set("fold:C");
  const menu = document.querySelector(".row-panel");
  menu.popped = true;
  await tick(page(given.next, "t1"));
  out.menu = [text().includes("old"), document.getElementById("live-steps").textContent.includes("new"), kept()];
  menu.popped = false;
  await tick(page(given.next, "t2")); out.asked = asked.at(-1); out.read = [text().includes("new"), kept()];
""", next=Tree(desk("new", ("D", "B", "C"))).root)
        folds = {"fold:B": False, "fold:C": True, "fold:D": False}
        self.assertEqual(got["menu"], [True, True, {"pick:A": True, "pick:B": True, "pick:C": False, **folds}])
        self.assertEqual(got["asked"], "")  # that page was not taken as read
        self.assertEqual(got["read"], [True, {"pick:B": True, "pick:C": False, "pick:D": False, **folds}])


if __name__ == "__main__":
    unittest.main()
