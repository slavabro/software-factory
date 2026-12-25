"""Every page that moved onto the design system (#434), drawn from its sample (desk/samples.py) by the real page
function: in the one frame, with no stylesheet, inline style or colour of its own, and every state in a word and a
shape. The looks (`/sample/<key>`, desk/preview.py) open the same samples."""

from __future__ import annotations

import ast
import inspect
import re
import textwrap
import unittest
from typing import Any

from engine.desk import flows_pages, pages, preview, samples, server
from engine.factory import report_page

KEYS = ("run", "run-going", "flow", "add-step", "skill", "setup", "templates", "overview", "flows", "ci", "ci-pipeline",
        "engine", "deploy", "production", "fleet", "costs", "confirm", "confirm-settings", "message", "error", "act",
        "new-task", "settings", "decide", "report")  # the design's sample keys; each has a look
HEX = re.compile(r"(?<![&\w])#(?:(?=[0-9]*[a-fA-F])[0-9a-fA-F]{3,8}|[0-9]{6}|[0-9]{8})\b")  # not "#209", a task


class EverySamplePageTest(unittest.TestCase):
    def test_every_moved_page_has_a_sample_and_the_preview_serves_it(self):
        self.assertEqual(sorted(set(KEYS) - set(samples.PAGES)), [])
        for key in samples.PAGES:
            with self.subTest(key):
                served = preview.answer(f"/sample/{key}")
                self.assertIsNotNone(served)
                self.assertEqual(served[1], "text/html")
        self.assertIsNone(preview.answer("/sample/no-such-page"))

    def test_the_overview_is_at_its_own_path_and_each_route_serves_its_sample(self):
        served = preview.answer("/")
        self.assertIsNotNone(served)
        self.assertEqual(served, (samples.PAGES["overview"](), "text/html"))
        self.assertNotEqual(served, preview.answer("/design"))  # the design page stays at /design only
        self.assertIn("Sample runs", preview.answer("/design")[0])
        for path, key in samples.ROUTES.items():
            with self.subTest(path):
                self.assertIn(key, samples.PAGES)
                self.assertEqual(preview.answer(path), (samples.PAGES[key](), "text/html"))
        self.assertIsNone(preview.answer("/no-such-page"))

    def test_the_report_page_and_its_frame_are_sent_the_policy_the_desk_gives_them(self):
        for address in ("/sample/report", "/kept"):
            with self.subTest(address):
                self.assertEqual(preview.policy(address), report_page.HOST_CSP)
        self.assertEqual(preview.policy("/design"), "default-src 'self'")

    def test_every_page_a_sample_frames_is_served_too(self):
        # a look fails a page when a frame in it answers 404, so the preview serves each frame's address
        for key, build in samples.PAGES.items():
            for src in re.findall(r'<iframe[^>]* src="([^"]*)"', build()):
                with self.subTest(key, src=src):
                    served = preview.answer(src.replace("&amp;", "&"))
                    self.assertIsNotNone(served)
                    self.assertEqual(served[1], "text/html")

    def test_each_page_is_in_the_one_frame_and_styles_nothing_itself(self):
        for key, build in samples.PAGES.items():
            if key == "report":  # a document of its own: the report frame's host (test below)
                continue
            with self.subTest(key):
                page = build()
                self.assertEqual(page.count('<main class="wrap"'), 1)
                self.assertEqual(page.count("<h1"), 1)
                self.assertNotIn("style=", page)
                self.assertNotIn("<style", page)
                body = page.split("<body>", 1)[1]
                self.assertEqual(HEX.findall(re.sub(r'href="[^"]*"|id="[^"]*"', "", body)), [])

    def test_the_report_host_takes_its_look_from_the_tokens(self):
        """The host serves the template in a sandboxed frame (its CSP allows no stylesheet link, so the host's own
        frame rules are inline); what the host draws itself has no colour and no inline style."""
        host = re.sub(r'srcdoc="[^"]*"', "", samples.PAGES["report"]())
        self.assertNotIn("style=", host)
        outside = re.sub(r"<style>.*?</style>", "", host, flags=re.S)
        self.assertEqual(HEX.findall(re.sub(r'href="[^"]*"|id="[^"]*"', "", outside)), [])
        self.assertIn("var(--", host)

    def test_no_old_class_is_written(self):
        old = ("alert", "notice", "draft-mark", "draft-strip", "draft-bar", "sticky-submit", "chips", "meta",
               "schedule", "trow-svg", "add-tile", "add-stage", "with-unit", "field", "boxes", "row", "links", "needs")
        for key, build in samples.PAGES.items():
            classes = {c for found in re.findall(r'class="([^"]+)"', build()) for c in found.split()}
            with self.subTest(key):
                self.assertEqual(sorted(classes & set(old)), [])

    def test_the_failed_run_says_its_state_in_a_word(self):
        page = samples.run()
        self.assertIn("Failed", page)
        self.assertIn('role="note"', page)  # why it ended, a callout before the steps
        self.assertIn("Why it ended", page)

    def test_a_running_run_is_a_detail_page_with_its_actions_behind_more(self):
        page = samples.run_going()
        main = page.split('<main class="wrap"', 1)[1]
        self.assertIn('class="back" href="/runs?project=acme%2Fshop"', main)
        head = main.split("</h1>", 1)[0]
        self.assertRegex(head, r'class="mark \w+ pill"')  # its state, a pill
        self.assertIn('<dl class="facts grid">', main)
        more = main.split("More actions", 1)[1].split("</details>", 1)[0]
        for action in ("Stop…", "Resume…", "The run’s log"):
            self.assertIn(action, more)

    def test_the_changed_step_carries_the_draft_mark_with_its_word(self):
        page = samples.PAGES["flow"]()
        self.assertRegex(page, r'data-state="draft"><svg[^>]*>.*?</svg><span>(?:new|changed|moved)</span>')
        self.assertNotIn("Unknown", page.split('data-state="draft"', 1)[1][:400])


class NoticesStayAnnouncedTest(unittest.TestCase):
    def test_the_result_of_an_action_is_a_live_callout(self):
        started = pages.notice("running", "Started", "Feature delivery runs now.")
        self.assertIn('role="status"', started)
        sent = flows_pages.notices({"done": "act", "what": "Feature delivery"}, "")
        self.assertIn('role="status"', sent)
        self.assertIn("Sent", sent)
        self.assertIn('role="status"', pages.change_started("Tracker"))


ASSETS = {"/desk.js", "/desk.css", "/design"}  # served by the Desk and the preview alike, not a sample
PREVIEW_OWN = {"/inbox"}  # drawn by preview._inbox, not a PAGES sample


def _resolve(expr: ast.expr, scope: dict[str, Any]) -> Any:
    """The object a dotted name (`pages.INBOX`, `overview_page.page`) names in a module's globals; None when it names
    none (`self.inbox`, a local)."""
    if isinstance(expr, ast.Name):
        return scope.get(expr.id)
    if isinstance(expr, ast.Attribute):
        base = _resolve(expr.value, scope)
        return None if base is None else getattr(base, expr.attr, None)
    return None


def _drawn(node: ast.If, path: str, scope: dict[str, Any]) -> set[Any]:
    """The page functions the branch for `path` draws its 200 answer with: the call that is `Response(200, ...)`'s
    body, in the branch's own `body` (never its `orelse`) and not in a nested `if` that tests only other paths."""
    def calls(stmts: list[ast.stmt]) -> set[Any]:
        found: set[Any] = set()
        for stmt in stmts:
            if isinstance(stmt, ast.If):
                literals, _ = _paths(stmt.test, scope)
                if literals and path not in literals:
                    continue
                found |= calls(stmt.body) | calls(stmt.orelse)
                continue
            for n in ast.walk(stmt):
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "Response" \
                        and len(n.args) > 1 and isinstance(n.args[0], ast.Constant) and n.args[0].value == 200 \
                        and isinstance(n.args[1], ast.Call) and (f := _resolve(n.args[1].func, scope)) is not None:
                    found.add(f)
        return found
    return calls(node.body)


def _delegate(body: list[ast.stmt]) -> str:
    """The Desk method a branch hands `path` to (`self.backlog_page(path, ...)`), or ''."""
    return next((n.func.attr for b in body for n in ast.walk(b) if isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)
                 and n.func.value.id == "self" and n.args and isinstance(n.args[0], ast.Name)
                 and n.args[0].id == "path"), "")


def _paths(test: ast.expr, scope: dict[str, Any]) -> tuple[set[str], bool]:
    """The paths an `if` test names (`path == "/x"`, `path in ("/x", "/y")`, `path == pages.INBOX`), and whether it
    is a prefix (`path.startswith("/backlog")`). A test of `path` the walk cannot read fails, so no page hides."""
    paths: set[str] = set()
    prefix = False
    for n in ast.walk(test):
        if isinstance(n, ast.Compare) and isinstance(n.left, ast.Name) and n.left.id == "path":
            for c in n.comparators:
                if isinstance(c, ast.Constant) and isinstance(c.value, str):
                    paths.add(c.value)
                elif isinstance(c, (ast.Tuple, ast.Set, ast.List)) and all(
                        isinstance(e, ast.Constant) and isinstance(e.value, str) for e in c.elts):
                    paths |= {e.value for e in c.elts if isinstance(e, ast.Constant)}
                elif isinstance(value := _resolve(c, scope), str):
                    paths.add(value)
                else:
                    raise AssertionError(f"a test of path the walk cannot read: {ast.unparse(n)}")
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name) \
                and n.func.value.id == "path":
            if n.func.attr != "startswith":
                raise AssertionError(f"a test of path the walk cannot read: {ast.unparse(n)}")
            prefix = True
    return {p for p in paths if p.startswith("/")}, prefix


def desk_branches() -> dict[str, set[Any]]:
    """Each path `Desk.page` answers, with the page functions its branch draws a 200 answer with: the most specific
    branch (`path == "/production"` inside `path in ("/production", "/production/project")`), so a path drawn with
    its sibling's page does not pass on the sibling's calls. A branch that hands `path` to another Desk method
    (`self.backlog_page(path, ...)`) is followed into it; a prefix (`path.startswith(...)`) that hands it to none
    fails, since its paths cannot be listed."""
    scope = vars(server)
    tree = ast.parse(textwrap.dedent(inspect.getsource(server.Desk)))
    methods = {n.name: n for n in tree.body[0].body if isinstance(n, ast.FunctionDef)}  # type: ignore[attr-defined]
    found: dict[str, set[Any]] = {}
    narrowest: dict[str, int] = {}  # how many paths the branch that set `found[path]` tests
    walked: set[str] = set()

    def walk(name: str) -> None:
        walked.add(name)
        for node in ast.walk(methods[name]):
            if not isinstance(node, ast.If):
                continue
            literals, prefix = _paths(node.test, scope)
            into = _delegate(node.body)
            if prefix and not into:
                raise AssertionError(f"a prefix branch whose pages cannot be listed: {ast.unparse(node.test)}")
            for path in literals:
                calls = _drawn(node, path, scope)
                if len(literals) < narrowest.get(path, len(literals) + 1):
                    found[path], narrowest[path] = set(), len(literals)
                if len(literals) == narrowest[path]:
                    found[path] |= calls
            if into and into not in walked:
                walk(into)

    walk("page")
    return found


def route_mismatch(path: str, key: str, branches: dict[str, set[Any]]) -> str:
    """Why `ROUTES[path] = key` would draw another page than the Desk draws at `path`, or '' when it draws the same."""
    if path not in branches:
        return "the Desk answers no such path"
    sample = ast.parse(textwrap.dedent(inspect.getsource(samples.PAGES[key])))
    drawn = {f for n in ast.walk(sample) if isinstance(n, ast.Call) and (f := _resolve(n.func, vars(samples))) is not None}
    if not branches[path] & drawn:
        names = sorted(f"{f.__module__}.{f.__qualname__}" for f in branches[path])
        return f"{path} draws {names}, its sample {key} draws none of them"
    return ""


class PreviewKeepsStepWithDeskTest(unittest.TestCase):
    """The preview answers a Desk path with the page the Desk draws there: a new, renamed or re-drawn Desk page fails
    here instead of a look drawing the wrong page (#512)."""

    def test_the_walk_finds_the_desks_pages(self):
        # a walk that finds nothing proves nothing; /inbox is a named constant, /backlog/new behind a prefix and a method
        self.assertTrue({"/", "/flows", "/fleet", "/costs", "/inbox", "/backlog", "/backlog/new", "/ci/project"}
                        <= set(desk_branches()))

    def test_every_route_is_a_path_the_desk_answers_with_the_same_page(self):
        branches = desk_branches()
        for path, key in samples.ROUTES.items():
            with self.subTest(path):
                self.assertEqual(route_mismatch(path, key, branches), "")

    def test_a_route_to_another_page_fails(self):
        branches = desk_branches()
        self.assertIn("draws none of them", route_mismatch("/costs", "error", branches))  # the branch's error page is not its page
        self.assertIn("draws none of them", route_mismatch("/", "flows", branches))
        self.assertIn("draws none of them", route_mismatch("/flows/one", "flows", branches))
        self.assertIn("no such path", route_mismatch("/nowhere", "overview", branches))

    def test_the_walk_reads_only_a_branchs_own_body(self):
        def a_page() -> str: return "a"
        def b_page() -> str: return "b"
        node = ast.parse(textwrap.dedent("""
            if path == "/a":
                return Response(200, a_page())
            elif path == "/b":
                return Response(200, b_page())
            """)).body[0]
        assert isinstance(node, ast.If)
        self.assertEqual(_drawn(node, "/a", {"a_page": a_page, "b_page": b_page}), {a_page})

    def test_every_desk_page_is_a_route_or_named_with_its_reason(self):
        covered = set(samples.ROUTES) | set(samples.UNSAMPLED) | ASSETS | PREVIEW_OWN
        self.assertEqual(sorted(set(desk_branches()) - covered), [], "a Desk page with no ROUTES entry and no UNSAMPLED reason")
        self.assertTrue(all(samples.UNSAMPLED.values()))
        self.assertEqual(sorted((set(samples.UNSAMPLED) | set(samples.ROUTES)) - set(desk_branches())), [], "a path the Desk no longer answers")
        self.assertEqual(sorted(set(samples.ROUTES) & set(samples.UNSAMPLED)), [])


if __name__ == "__main__":
    unittest.main()
