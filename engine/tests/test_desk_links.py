"""Every link on the Solo Desk goes where it says: a crawl from the Overview through every page, following each
link, GET form and redirect, that fails on a page that doesn't answer 200, a `#fragment` its page doesn't have, a link
that lands on the Overview without being meant to, and a nav item that doesn't open its own page."""

from __future__ import annotations

import asyncio
import html
import json
import re
import sys
import unittest
import uuid
from collections import deque
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit

from factory_runtime.temporal import data_converter
from factory_runtime.testing import local_env
from engine import attributes
from engine import ops
from engine import settings as settings_mod
from engine.desk import pages, repos
from engine.factory import flow as factory_flow, flowstats, install, runlog
from engine.settings import NAMESPACE
from tests.repo_fixture import PROJECT, git, make_repo
from tests.test_desk import Isolated, Served

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))
from test_runlog import write_run  # noqa: E402 — runs written at given times (tests/test_runlog.py)

LIMIT = 400  # pages a crawl reads at most: every kind of page, many times over
SHOWN = {path: ("view", "group", "sort") for path in ("/flows", "/runs", "/costs", "/projects")}  # a list's presentation (keys_of)
SHOWN |= {"/backlog": ("view", "group", "lanes", "sort", "fold"), "/inbox": ("open",)}  # the board's lanes; the open panel
SHOWN |= {"/flow": ()}  # a flow page: its time window is read once, as a page size is (keys_of)


def keys_of(target: str) -> tuple[str, ...]:
    """For a list whose address holds its presentation and its filters: a key for each. A link is read unless all
    were already read, so every filter combination, presentation, page, page size and hidden column is opened, not their
    product."""
    url = urlsplit(target)
    if url.path not in SHOWN:
        return ()
    pairs = sorted(parse_qsl(url.query))
    shown = [p for p in pairs if p[0] in SHOWN[url.path]]
    each = ("per", "page", "hide", "days")  # each value read once: the page's own size, place, columns and window
    filters = [p for p in pairs if p[0] not in (*SHOWN[url.path], *each)]
    paging = [f"{url.path} {k} {value}" for k, v in pairs if k in each for value in v.split(",")]
    return (f"{url.path} shown {urlencode(shown)}", f"{url.path} filters {urlencode(filters)}", *paging)


class Links(HTMLParser):
    """A page's links (`<a href>`), its GET forms (action plus their fields, as a browser would send them unchanged),
    its element ids and its title."""

    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[tuple[str, str]] = []  # (href, what the link says)
        self.ids: set[str] = set()
        self.sidebar = False  # the frame draws this page
        self.lit: list[str] = []  # the sidebar's items marked as where the reader is
        self._nav = False
        self.title = ""
        self._a: list[str] | None = None
        self._href = ""
        self._form: tuple[str, list[tuple[str, str]]] | None = None
        self._in_title = False
        self._select: str | None = None
        self._option_seen = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if a.get("id"):
            self.ids.add(a["id"])
        if tag == "nav" and a.get("id") == "side":
            self._nav = self.sidebar = True
        elif tag == "a" and self._nav and a.get("aria-current") == "page":
            self.lit.append(a.get("href", ""))
        if tag == "title" and not self.title:
            self._in_title = True  # the page's own: an SVG's <title> is a tooltip
        elif tag == "a" and "href" in a:
            self._a, self._href = [], a["href"]
        elif tag == "form" and a.get("method", "get").lower() == "get":
            self._form = (a.get("action", ""), [])
        elif self._form is not None and tag == "input" and a.get("name"):
            if a.get("type") not in ("checkbox", "radio", "submit") or "checked" in a:
                self._form[1].append((a["name"], a.get("value", "")))
        elif self._form is not None and tag == "select" and a.get("name"):
            self._select, self._option_seen = a["name"], False
        elif self._form is not None and tag == "option" and self._select and not self._option_seen:
            self._form[1].append((self._select, a.get("value", "")))  # a select sends its first option unless chosen
            self._option_seen = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag == "nav":
            self._nav = False
        elif tag == "a" and self._a is not None:
            self.hrefs.append((self._href, " ".join("".join(self._a).split())))
            self._a = None
        elif tag == "select":
            self._select = None
        elif tag == "form" and self._form is not None:
            action, fields = self._form
            self.hrefs.append((action.split("?")[0] + "?" + urlencode(fields), "a form"))
            self._form = None

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        if self._a is not None:
            self._a.append(data)


class Crawl:
    """Reads the Desk the way a person clicks through it, and lists what is wrong."""

    def __init__(self, get, origin: str, start: str = "/") -> None:  # type: ignore[no-untyped-def]
        self.get = get
        self.origin = origin  # host:port of the Desk: a link anywhere else isn't the Desk's to answer
        self.pages: dict[str, Links] = {}  # where a link landed → what that page holds
        self.landed: dict[str, str] = {}  # a link → where it landed (after redirects)
        self.shown: set[str] = set()  # each list presentation and filter combination read (keys_of)
        self.problems: list[str] = []
        self.fragments: list[tuple[str, str, str, str]] = []  # (link, #fragment, the page it is on, what it says)
        self.queue: deque[tuple[str, str, str]] = deque([(start, "(start)", "")])

    def follow(self, target: str) -> tuple[int, str, str]:
        """GET, following redirects within the Desk: (status, where it landed, body)."""
        for _ in range(5):
            status, headers, body = self.get(target)
            if status in (301, 302, 303, 307) and "location" in headers:
                target = urljoin(target, headers["location"])
                continue
            return status, target, body
        return 0, target, "too many redirects"

    def run(self) -> "Crawl":
        while self.queue and len(self.landed) < LIMIT:
            target, came_from, says = self.queue.popleft()
            keys = keys_of(target)
            if target in self.landed or (keys and self.shown.issuperset(keys)):
                continue
            self.shown.update(keys)
            status, landed, body = self.follow(target)
            self.landed[target] = landed
            where = f"{target} (from {came_from}: {says!r})"
            if status != 200:
                self.problems.append(f"{status}: {where}")
                continue
            page = Links()
            page.feed(body)
            self.pages[landed] = page
            if urlsplit(target).path != "/" and page.title == "Overview · Solo Desk":
                self.problems.append(f"lands on the Overview: {where}")
            for href, text in page.hrefs:
                url = urlsplit(urljoin(landed, href))
                if url.scheme not in ("http", "") or url.netloc not in ("", self.origin):
                    continue  # GitHub, Temporal's own UI
                path = url.path + (f"?{url.query}" if url.query else "")
                if url.path.startswith("/act/"):
                    self.problems.append(f"a link to a change (changes are POSTs): {path} on {landed}")
                    continue
                if url.fragment:
                    self.fragments.append((path, url.fragment, landed, text))
                self.queue.append((path, landed, text))
        for path, fragment, came_from, text in self.fragments:
            target = self.pages.get(self.landed.get(path, path))
            if target is not None and fragment not in target.ids:
                self.problems.append(f"#{fragment} is not on {path} (from {came_from}: {text!r})")
        return self


def crawl(get, origin: str, start: str = "/") -> Crawl:  # type: ignore[no-untyped-def]
    return Crawl(get, origin, start).run()


class CrawlTest(unittest.TestCase):
    def test_every_filter_and_every_presentation_is_read_not_their_product(self) -> None:
        """A made-up list: a filter linked only from the table is read too; one read both ways already is not."""
        filters = ("", "&department=a", "&department=a&project=p")
        links = [f"/flows?view=table{f}" for f in filters] + ["/flows?group=none", "/flows?group=none&department=a"]
        body = "".join(f'<a href="{href}">x</a>' for href in links)
        c = crawl(lambda target: (200, {}, body), "localhost:1", "/flows")
        self.assertEqual(c.problems, [])
        self.assertEqual(set(c.landed), {"/flows", *links[:4]})

    def test_a_page_a_page_size_and_a_hidden_column_are_each_read_once(self) -> None:
        """Test 16: each value of a long list's address is opened, not their product."""
        once = ["/flows?page=2", "/flows?per=25", "/flows?hide=cost", "/flows?hide=runs"]
        again = ["/flows?hide=cost%2Cruns", "/flows?page=2&per=25", "/flows?hide=runs&page=2&per=25"]
        body = "".join(f'<a href="{href}">x</a>' for href in once + again)
        c = crawl(lambda target: (200, {}, body), "localhost:1", "/flows")
        self.assertEqual(c.problems, [])
        self.assertEqual(set(c.landed), {"/flows", *once})


class DeskLinksTest(unittest.IsolatedAsyncioTestCase, Isolated, Served):
    """The Desk against a real local Temporal server, with a run in the log, one waiting for a person's decision,
    GitHub answering, and every page reached from the Overview."""

    async def asyncSetUp(self) -> None:
        self.env = await local_env(search_attributes=attributes.KEYS,
                                   namespace=NAMESPACE, data_converter=data_converter())
        self.addAsyncCleanup(self.env.shutdown)
        self.isolate(self)
        self.repo, self.state, tmp = make_repo(self, "true")
        self.addCleanup(tmp.cleanup)
        gate = {"name": "Gate", "runs_in": ["engine"], "triggers": [{"manual": True}],
                "steps": [{"id": "approve", "block": "factory:approve"}]}  # a flow that waits for a person
        (self.repo / ".factory/processes/gate.json").write_text(json.dumps(gate))
        git("add", ".", cwd=self.repo)
        git("commit", "-q", "-m", "a gate", cwd=self.repo)
        git("push", "-q", "origin", "main", cwd=self.repo)
        host, port = self.env.client.service_client.config.target_host.rsplit(":", 1)
        install.SETTINGS.write_text(f'repos = ["{self.repo}"]\ntime_zone = "UTC"\nserver_host = "{host}"\n'
                                    f"server_port = {port}\n")
        self.settings = settings_mod.load()
        await ops.reconcile(self.env.client, self.settings)
        done = runlog.start(PROJECT, str(self.repo), "qa", target="task", subject="T-1", executor="engine")
        runlog.finish(done.id, "ok")
        waits = runlog.start(PROJECT, str(self.repo), "gate", target="task", subject="T-2", executor="engine")
        runlog.begin(waits.id, "approve")
        self.serve(self)
        await asyncio.to_thread(self.sign_in)

    async def crawled(self) -> Crawl:
        ci = repos.CI("passing", "c0ffee", "https://github.com/x/y/actions/runs/1")
        prs = (repos.PR(7, "Open PR", "https://github.com/x/y/pull/7", "factory/upgrade-1", False, "2026-11-18T08:00:00Z"),)
        costs = ops.CostsView(30, {"cost": 0.0, "tokens": 0, "sessions": 0, "cache_hit": 0}, 0.0, [], [], [], [], [], [])
        with mock.patch.object(repos, "read_ci", return_value=ci), \
                mock.patch.object(repos, "read_prs", return_value=prs), \
                mock.patch.object(repos, "run_gh", side_effect=repos.GhError("gh: offline in tests")), \
                mock.patch.object(ops, "costs_view", return_value=costs), \
                mock.patch.object(ops, "flow_usage", return_value=factory_flow.Usage(  # not this machine's transcripts
                    datetime.now(timezone.utc) - timedelta(days=30), ())):
            return await asyncio.to_thread(lambda: crawl(lambda t: self.get(t), f"localhost:{self.port}"))

    async def test_every_link_lands_where_it_says(self) -> None:
        c = await self.crawled()
        self.assertEqual(c.problems, [], "\n".join(c.problems))
        self.assertLess(len(c.landed), LIMIT, "the crawl stopped at its limit: raise it, or it misses pages")
        reached = {urlsplit(t).path for t in c.landed.values()}
        for path in ("/", "/inbox", "/projects", "/backlog", "/runs", "/ci", "/production", "/fleet", "/costs",
                     "/engine", "/flow", "/run", "/decide", "/confirm"):
            self.assertIn(path, reached, f"the crawl never reached {path}")
        for item in (x for section in pages.NAV for x in section.items):  # each opens its own page, never the Overview
            page = c.pages[c.landed[item.href]]
            self.assertEqual(page.title, f"{item.label} · Solo Desk", f"the nav's {item.label} opened {page.title!r}")
        framed = {address: page for address, page in c.pages.items() if page.sidebar}
        self.assertGreater(len(framed), 20)
        for address, page in framed.items():  # one place lit: none only where a page is nowhere in the sidebar
            nowhere = urlsplit(address).path == "/design" or page.title == "Not found · Solo Desk"
            self.assertEqual(len(page.lit), 0 if nowhere else 1, f"{address} lights {page.lit}")
        # the Flows list: filters are opened together too, and every way to show it that a link offers
        opened = [dict(parse_qsl(urlsplit(t).query)) for t in c.landed if urlsplit(t).path == "/flows"]
        self.assertTrue(any({"department", "project"} <= set(q) for q in opened), opened)
        offered = {pair for page in c.pages.values() for href, _ in page.hrefs if urlsplit(href).path == "/flows"
                   for pair in parse_qsl(urlsplit(href).query) if pair[0] in SHOWN["/flows"]}
        self.assertLessEqual({"view", "group", "sort"}, {k for k, _ in offered})
        self.assertLessEqual(offered, {pair for q in opened for pair in q.items()})

    async def test_runs_behind_page(self) -> None:
        """#450 test 22: every figure's link (the list's, the flow page's, a panel's) answers, says what it lists and
        lists exactly the runs its figure counts; a figure with none says so; a link that can't be read is a 404."""
        now = datetime.now(timezone.utc)
        write_run([{"id": "qa-failed", "project": PROJECT, "process": "qa", "started": 3600, "ended": 3000,
                    "result": "failed", "steps": [{"step": "check", "begun": 3600, "ended": 3300, "result": "failed"},
                                                  {"step": "check", "begun": 3300, "ended": 3000, "result": "failed",
                                                   "note": "the checks did not pass"}]}],
                  now)
        view = ops.flows_view(self.settings)
        c = await self.crawled()
        self.assertEqual(c.problems, [], "\n".join(c.problems))
        crawled = {t for t in c.landed if urlsplit(t).path == "/runs" and "figure" in dict(parse_qsl(urlsplit(t).query))}
        self.assertTrue(any("step=" in t for t in crawled), crawled)  # a panel's figures
        self.assertTrue(any("step=" not in t for t in crawled), crawled)  # the flow page's
        for metric in flowstats.METRICS:
            step = "check" if metric.step and "script" in metric.kinds else "approve" if metric.step else ""
            process = "qa" if step != "approve" else "gate"
            for where in ({"project": PROJECT}, {"home": next(x.home for x in view.entries if x.id == process)}):
                with self.subTest(metric.key, **where):
                    target = "/runs?" + urlencode({**where, "process": process, "figure": metric.key,
                                                   **({"step": step} if step else {})})
                    status, _, body = await asyncio.to_thread(self.get, target)
                    self.assertEqual(status, 200, body[:500])
                    _, runs, _, _ = ops.runs_behind(self.settings, process, metric.key, step,
                                                    where.get("project", ""), where.get("home"))
                    listed = re.findall(r'href="/run\?[^"]*?id=([^"#&]+)', body)
                    self.assertEqual(listed, [r.id for r in runs])
                    if runs:
                        self.assertIn(html.escape(metric.listed), body)
                    else:
                        self.assertIn("No run counts in this figure.", body)
        failed = await asyncio.to_thread(self.get, "/runs?" + urlencode(
            {"project": PROJECT, "process": "qa", "figure": "failed", "step": "check"}))
        self.assertIn("the checks did not pass", failed[2])  # the latest attempt's words
        self.assertIn("#step-2", failed[2])  # each run opens at the step's latest attempt
        self.assertIn("Reason", failed[2])
        for target, why in (({"project": PROJECT, "process": "qa", "figure": "speed"}, "no figure"),
                            ({"project": PROJECT, "process": "qa", "figure": "finish", "step": "check"}, "name no step"),
                            ({"project": PROJECT, "process": "qa", "figure": "failed"}, "name the step"),
                            ({"process": "qa", "figure": "finish"}, "give one of project or home")):
            with self.subTest(why):
                status, _, body = await asyncio.to_thread(self.get, "/runs?" + urlencode(target))
                self.assertEqual(status, 404)
                self.assertIn(why, html.unescape(body))


if __name__ == "__main__":
    unittest.main()
