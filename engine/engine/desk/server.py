"""The Solo Desk's server (docs/designs/desk.md, "The desk itself" and "Safety").

A standard-library `ThreadingHTTPServer` on engine.toml's `listen` (127.0.0.1 by default) that renders each page on the server from fresh reads. The
Temporal client lives on one asyncio loop in a background thread, and only Temporal calls run there; request threads
hand it coroutines with `run_coroutine_threadsafe`. Pages are GETs; a change is a form POSTed to `/act/<action>` and
made through `engine.ops` (as the CLI makes it, logged with who = desk), then redirected to a page that reads the
result back from the engine (post-redirect-get). Changes that spend money or deploy (and removing a repo) open a
server-rendered confirm page first (`/confirm`), so no script is needed.

Every request, reads included, passes these checks before anything is read:

- **Host** is `localhost:<port>`, `127.0.0.1:<port>` or `public_url`'s host (defeats DNS rebinding); pages served over
  https (public_url) set a Secure cookie and take changes only from that Origin.
- **Token**: the first visit carries `?token=` (the link `factory engine desk` prints); it is traded for an
  HttpOnly, SameSite=Strict cookie and a redirect to the URL without it. The cookie holds a value derived from the
  token, never the token: cookies are not scoped by port, so every other app on localhost receives it.
- **A POST** also needs an `Origin` equal to `http://<its Host>` (a missing one is refused: SameSite treats every
  localhost port as the same site) and the form token (`form_token`, derived from the token, compared in constant
  time).
- Responses carry CSP `default-src 'self'` and no CORS headers; a run's log is found from its run in the run log,
  never from a path the client gives.

Every response carries `X-Factory-Desk`, so `factory engine status` can tell the desk from another program on its
port (`probe`).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import hmac
import http.client
import re
import sys
import threading
import time
from collections.abc import Callable, Coroutine, Hashable
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field, replace
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Literal, TypeVar, cast
from urllib.parse import unquote, parse_qs, parse_qsl, urlencode, urlsplit

from temporalio.client import Client
from temporalio.service import RPCError

from factory_runtime.temporal import get_client
from engine import actions, api, backlog, hooks, ops, production, registry, reports, schedules, tokens
from engine import health as engine_health
from engine import settings as settings_mod
from engine.activities import flows as flow_acts
from engine.desk import act_pages, assets, backlog_pages, ci_pages, flows_pages, inbox_pages, overview, pages, repos
from engine.factory import atonce
from engine.desk import line_pages, review_pages, settings_pages, user_pages
from engine.factory import board as factory_board
from engine.factory import brief as factory_brief
from engine.factory import report_page as factory_report_page
from engine.factory import targets as factory_targets
from engine.readings import Kept, Reading, Readings, Stamped, Unanswered
from engine.factory import agent as factory_agent
from engine.factory import flow as factory_flow
from engine.factory import usage as factory_usage
from engine.factory import install, keptpage, outputs, runlog, ui, ui_list
from engine.models import FlowRef
from engine.settings import EngineSettings
from engine.support import service as support_service

T = TypeVar("T")

BODY_LIMIT = hooks.BODY_LIMIT  # the most a request's body may hold
# Kept files served as they are (in a sandbox); every other kept file shows as text.
KEPT_TYPES = {**dict.fromkeys(keptpage.PAGES, "text/html; charset=utf-8"), **keptpage.PICTURES, ".pdf": "application/pdf"}
# The sign-in holds while desk.token stays the same (a changed token refuses it): kept as long as a browser keeps any.
# source: draft-ietf-httpbis-rfc6265bis, "The Max-Age Attribute": a user agent caps Max-Age at 400 days
COOKIE_MAX_AGE = 400 * 24 * 3600
MARKER = "X-Factory-Desk"
CSP = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
# The new-task page alone shows what a person picks before it is sent (a thumbnail from the file, a blob: URL).
CSP_PICKED_IMAGES = CSP.replace("default-src 'self';", "default-src 'self'; img-src 'self' blob:;")
HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    # same-origin, not no-referrer: under no-referrer a browser sends `Origin: null` even on a same-origin form POST
    # (Fetch, "serialize a request origin"), and the Origin check would refuse every change. same-origin still sends
    # no Referer (so no ?token=) to another site. The confirm page's form and every other form post from a page the
    # desk served under this policy, so they carry the desk's real Origin; a 303 after a POST becomes a GET, which
    # needs none.
    "Referrer-Policy": "same-origin",
    "Cache-Control": "no-store",
    MARKER: "1",
}
SECRET = re.compile(r"(token=)[^&\s'\"]*")
REFUSED = ("This is the Solo Desk. Open it with the link `factory engine desk` prints (`factory engine desk --open` "
           "opens it); the link signs this browser in.\n")


def base_url(settings: EngineSettings) -> str:
    """The Desk's address as people reach it (engine.toml `public_url`, default http://localhost:<port>)."""
    return settings.desk_url + "/"


def signed_url(settings: EngineSettings, token: str) -> str:
    """The link that signs a browser in: what `factory engine desk` prints."""
    return base_url(settings) + "?" + urlencode({"token": token})


def served_hosts(settings: EngineSettings, port: int) -> dict[str, str]:
    """Each Host the Desk answers → the scheme pages are served over to it: the public address, and loopback on the
    port it listens on (a request naming any other host is refused: DNS rebinding)."""
    public = urlsplit(settings.desk_url)
    return {f"localhost:{port}": "http", f"127.0.0.1:{port}": "http", public.netloc: public.scheme}


def on_this_machine(settings: EngineSettings, host: str, port: int) -> bool:
    """The request came from this machine: its Host is loopback and not the public address (a person at another
    machine reaches the Desk by `public_url`), so a terminal opened here is in front of them."""
    public = urlsplit(settings.public_url).netloc if settings.public_url else ""
    return host in (f"localhost:{port}", f"127.0.0.1:{port}") and host != public


def answer_words(given: dict[str, str]) -> dict[str, str]:
    """An answer's words as the service takes them (`note`), refused when they are in the wrong box. The decision
    page sends two: `approve_note` (a note for later steps, with Approve) and `note` (what to change, with the other
    answers); words in the box the answer does not send are never dropped. Revise and Ask for changes need words."""
    given = dict(given)
    outcome = given.get("outcome", "")
    if "approve_note" in given:
        kept, note = given.pop("approve_note").strip(), given.get("note", "").strip()
        if outcome == "approved" and note:
            raise ops.OpError(inbox_pages.CHANGE_WORDS)
        if outcome != "approved" and kept:
            raise ops.OpError(inbox_pages.NOTE_WORDS)
        if outcome == "approved":
            given["note"] = kept
    if outcome in inbox_pages.NEEDS_WORDS and not given.get("note", "").strip():
        raise ops.OpError("say what to change: the step that runs again reads your words")
    return given


def cookie_value(token: str) -> str:
    """What the cookie holds: derived from the token, so an app on another localhost port that receives the cookie
    still can't make the sign-in link."""
    return hmac.new(token.encode(), b"desk-cookie", hashlib.sha256).hexdigest()


def form_token(token: str) -> str:
    """What every form carries: derived from the token and the cookie's value, so only a page the desk served (to a
    browser holding the cookie) has it, and a new token voids old pages' forms."""
    return hmac.new(token.encode(), b"desk-form|" + cookie_value(token).encode(), hashlib.sha256).hexdigest()


def cookie_named(header: str | None, name: str) -> str | None:
    """The cookie `name` from a Cookie header, parsed by hand: other localhost apps' cookies (JSON values, spaces,
    stray quotes) must not hide the desk's, as they would from http.cookies."""
    for part in (header or "").split(";"):
        key, sep, value = part.partition("=")
        if sep and key.strip() == name:
            return value.strip()
    return None


DeskState = Literal["up", "not running", "not answering", "port held by something else"]


def probe(port: int, timeout: float | None = None, host: str = "127.0.0.1") -> DeskState:
    """Whether the desk answers on `port`: an unauthenticated request it refuses, recognised by its header. Its
    answer is waited for; `timeout` (the engine's liveness bound, heartbeat_timeout_seconds) is how long a Desk that
    listens may go unheard before it is "not answering"."""
    conn = http.client.HTTPConnection("127.0.0.1" if host in ("0.0.0.0", "::") else host, port, timeout=timeout)
    try:
        conn.request("GET", "/", headers={"Host": f"localhost:{port}"})
        resp = conn.getresponse()
        resp.read()
        return "up" if resp.getheader(MARKER) == "1" else "port held by something else"
    except ConnectionRefusedError:
        return "not running"
    except TimeoutError:  # something listens but went unheard for the liveness bound: a desk that is stuck
        return "not answering"
    except (OSError, http.client.HTTPException):
        return "port held by something else"
    finally:
        conn.close()


@dataclass(frozen=True)
class Request:
    method: str
    target: str  # path and query, as sent
    host: str | None
    cookie: str | None
    port: int  # the port the desk listens on
    origin: str | None = None
    body: bytes = b""  # a POST's form, or the API's JSON
    authorization: str | None = None  # the API's bearer token
    idempotency_key: str | None = None  # the API: a retried action answers what it answered
    referer: str | None = None  # the Desk page a change was sent from (sent same-origin only: Referrer-Policy)
    headers: dict[str, str] = field(default_factory=dict)  # every header, names lowercased (a webhook's signature, event)


API_ROOT = "/api/v1"


def came_from(referer: str | None, scheme: str, host: str | None) -> str:
    """The Desk page a change was sent from (path and query), for the way back from a refusal: only the Desk's own
    origin, never a change's own address; the Overview when it can't be told."""
    if not referer:
        return "/"
    parts = urlsplit(referer)
    if f"{parts.scheme}://{parts.netloc}" != f"{scheme}://{host}" or not parts.path.startswith("/") \
            or parts.path.startswith("/act/"):
        return "/"
    return parts.path + (f"?{parts.query}" if parts.query else "")


def counted(settings: EngineSettings, project_id: str) -> overview.Tasks | None:
    """A project's board counts (sfactory/board.py) and its tasks' titles, or None when it keeps no tasks in a
    tracker."""
    if not backlog.has_tracker(settings, project_id):
        return None
    board = backlog.board(settings, project_id, factory_board.Filters()).board
    return overview.Tasks(dict(board.counts), {c.task.key: c.task.title for c in board.cards})


class EngineDown(Exception):
    """The engine's Temporal server can't be reached, so a change could not be made."""


class BeingRead(Exception):
    """A page's slow read has no value yet and none failed: the page says so and asks again when it ends."""

    def __init__(self, title: str, what: str, back: str = "") -> None:
        super().__init__(what)
        self.title, self.what, self.back = title, what, back


def transcripts_read() -> str:
    """What a page whose transcript read is under way says it reads: the usage store, while it is rebuilt once after
    an update (usage.rebuilding), else the transcripts."""
    try:
        rebuilt = factory_usage.rebuilding()
    except Exception:  # noqa: BLE001 — the store can't be opened: the read itself says why when it ends
        rebuilt = False
    return ("the usage store, being rebuilt from the session transcripts (once, after an update)" if rebuilt
            else "the session transcripts")


@dataclass
class Response:
    status: int
    body: str | bytes
    content_type: str = "text/html; charset=utf-8"
    headers: dict[str, str] = field(default_factory=dict)


def refused(status: int, text: str) -> Response:
    return Response(status, text, "text/plain; charset=utf-8")


def _short(error: BaseException) -> str:
    text = str(error).strip() or type(error).__name__
    return text.splitlines()[0][:300]


def changed_only(fields: dict[str, str]) -> dict[str, str]:
    """An action's form as it is sent on: a box still holding what the page was filled with (`was.<name>`) is left
    out, so a change writes only what you changed and never writes back a value someone else has moved on since. A
    browser sends a textarea's lines with CRLF; they are compared and kept with LF."""
    lf = {k: v.replace("\r\n", "\n") for k, v in fields.items()}
    was = {k.removeprefix("was."): v.replace("\r\n", "\n") for k, v in lf.items() if k.startswith("was.")}
    return {k: v for k, v in lf.items()
            if not k.startswith("was.") and not (k.startswith("in.") and was.get(k[3:]) == v)}


def _schedule_owner(settings: EngineSettings, sid: str) -> str:
    """The project a flow's schedule belongs to, "" when none of the engine's."""
    return next((p for _, p in ops.ci_projects(settings) if sid.startswith(f"schedule/{p}/flow-")), "")


class Desk:
    """The pages and their reads. `handle` is the whole request path: checks first, then the page."""

    def __init__(self, load_settings: Callable[[], EngineSettings] = settings_mod.load,
                 github: repos.GitHub | None = None, background: bool = True) -> None:
        self.load_settings = load_settings
        self.readings = Readings(background)  # every live read, kept and refreshed behind the pages (readings.py)
        self.github = github or repos.GitHub(self.readings)
        self._flows_lock = threading.Lock()
        self._refused: dict[tuple[str, str, str], str] = {}  # a draft change refused: shown once, in its panel
        self._discussed: dict[str, dict[str, Any]] = {}  # run -> what Discuss answered: its notice, never from a URL
        # what each transcript reading read last (usage.Kept), by its reading and key: its next read costs what changed
        self._kept: dict[tuple[str, Hashable], factory_usage.Kept] = {}
        self._kept_lock = threading.Lock()
        self._closing = threading.Event()
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self.loop.run_forever, name="desk-temporal", daemon=True)
        self._thread.start()

    def close(self) -> None:
        """Stop the engine loop and return once its thread has ended (the loop's own stop, waited for)."""
        self._closing.set()
        if self.loop.is_closed():
            return
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join()
        self.loop.close()

    # ---- reads on the Temporal loop -----------------------------------------------------------------------------

    def _on_loop(self, settings: EngineSettings, coro: Coroutine[Any, Any, T]) -> T:
        """`coro` on the Temporal loop, to its end, or TimeoutError once it has gone unheard for the engine's liveness
        bound (heartbeat_timeout_seconds), as anything the engine waits on: a server that is up with its worker down
        or stuck keeps the connection alive and never answers an update. A refused connection fails at once, and a
        server gone silent is closed by the client's keep-alive."""
        future: Future[T] = asyncio.run_coroutine_threadsafe(coro, self.loop)
        try:
            return future.result(settings.heartbeat_timeout_seconds)
        except FutureTimeout:
            future.cancel()
            raise TimeoutError(f"the engine went unheard for {settings.heartbeat_timeout_seconds} s"
                               " (heartbeat_timeout_seconds, its liveness bound)") from None

    def on_engine(self, settings: EngineSettings, op: Callable[[Client], Coroutine[Any, Any, T]]) -> T:
        """A read or an action on the Temporal loop, to its end or the liveness bound (`_on_loop`); EngineDown when
        the server can't be reached."""
        async def run() -> T:
            try:
                client = await self._client(settings)
            except Exception as e:  # noqa: BLE001 — down or refusing: the error page says so
                raise EngineDown(f"the engine's Temporal server is not answering ({_short(e)})") from None
            return await op(client)
        return self._on_loop(settings, run())

    def _heard(self, settings: EngineSettings, run: Any) -> ops.Heard | None:
        """What the run's running activity was last heard doing, kept behind the page (`run.heard`) as every engine
        read is, its age counted on to now; None when the engine can't say (the page says the rest without it, and the
        next look asks again)."""
        if run is None:
            return None
        kept: Kept[ops.Heard | None] = self.readings.of("run.heard")
        got = kept.get(run.id, lambda: self.on_engine(settings, lambda c: ops.run_heard(c, run)))
        if got.error:
            kept.forget(run.id)
        if got.value is None or got.read_at is None:
            return None
        return replace(got.value, seconds=got.value.seconds + max(int(time.time() - got.read_at), 0))

    async def _client(self, settings: EngineSettings) -> Client:
        """The engine's client, its server asked to answer: a refused connection fails at once, and a server gone
        silent is closed by the client's keep-alive (temporalio KeepAliveConfig.default), never by a time of ours."""
        client = await get_client(settings.temporal)
        await client.service_client.check_health()
        return client

    async def _read(self, settings: EngineSettings) -> pages.Live:
        try:
            client = await self._client(settings)
        except Exception as e:  # noqa: BLE001 — down, refusing, or not there yet: the page says so
            return pages.Live(None, _short(e), reachable=False)
        try:
            snap = await ops.snapshot(client, settings)
        except Exception as e:  # noqa: BLE001 — the page says why there are no schedules
            return pages.Live(None, _short(e))
        # The rest is secondary: each read that fails shows as unknown with its reason, the snapshot stays.
        try:
            pollers: dict[str, Any] | None = await ops.pollers(client)
            pollers_error = ""
        except Exception as e:  # noqa: BLE001
            pollers, pollers_error = None, _short(e)
        return pages.Live(snap, pollers=pollers, pollers_error=pollers_error)

    def _live_read(self, settings: EngineSettings) -> Stamped[pages.Live]:
        try:
            live = self._on_loop(settings, self._read(settings))
        except TimeoutError as e:
            live = pages.Live(None, _short(e))
        return Stamped(live, time.time(), live.error if live.snap is None else "")

    def live(self, settings: EngineSettings) -> pages.Live:
        """What the engine is now, kept behind the pages (`engine.state`): a look takes the last answer at once and a
        refresh runs behind it. A down engine is kept too, with why, and asked again at its `fresh` (or Try again): a look
        never waits for a connect that is known to fail. One not read yet is being read behind the page: neither up nor
        down, and the page asks again when a read ends (readings.every, Readings.settle).
        Every answer carries the reading it came from: its age, and why it failed."""
        kept: Kept[pages.Live] = self.readings.of("engine.state")
        got = kept.get(settings.repos, partial(self._live_read, settings))
        if got.value is None and not got.error:
            return pages.Live(None, reading=True, read=got)
        return replace(got.value or pages.Live(None, got.error), read=got)  # the pages say how old it is (pages.as_of)

    def catalogue(self, settings: EngineSettings) -> tuple[ops.FlowsView, Reading[ops.FlowsView]]:
        """Every flow, read from each repo at its merged commit, kept behind the pages (`flows.catalogue`): local, so an
        action (a flow edited or published) makes the next look read it again. Read-only for the callers, who share it.
        With the reading, so the pages say how old it is and why a refresh failed (pages.as_of). A read that failed
        with nothing kept raises and is not kept, as `live` does: the next look asks again."""
        kept = self.readings.of("flows.catalogue")
        got = kept.get(settings.repos, partial(ops.flows_view, settings))
        if got.value is None:
            kept.forget(settings.repos)
            raise ops.OpError(got.error or "the flows were not read")
        return got.value, got

    def _feeds_read(self, settings: EngineSettings) -> list[Any]:
        return self.on_engine(settings, lambda c: ops.feed_views(c, settings))

    def feeds(self, settings: EngineSettings) -> Reading[list[Any]]:
        """Every running feed, kept behind the pages (`engine.feeds`), as `live` keeps the engine's state: the reading,
        so the page says how old it is. A read that failed is shown and not kept: its value None and its error the
        reason, which the page puts where the feeds would be; the next look asks again."""
        kept = self.readings.of("engine.feeds")
        got: Reading[list[Any]] = kept.get(settings.repos, partial(self._feeds_read, settings))
        if got.error or got.value is None:
            kept.forget(settings.repos)
            return replace(got, value=None, error=got.error or "the feeds were not read")
        return got

    def repo_reads(self, live: pages.Live) -> tuple[dict[str, repos.RepoGitHub], dict[str, tuple[str, ...] | None]]:
        roots = self.repo_roots(live)
        return self.github.repos(roots), {str(r): repos.factory_pins(r) for r in roots}

    @staticmethod
    def repo_roots(live: pages.Live) -> list[Path]:
        """The checkouts whose GitHub is read: a broken config still has its CI, PRs and pin to show."""
        return ([Path(r.root) for r in live.snap.repos if r.problem is None or r.problem.kind != "checkout"]
                if live.snap else [])

    @staticmethod
    def runs_behind_page(settings: EngineSettings, args: dict[str, str]) -> Response:
        """`/runs?process&figure[&step]` with `project` (a flow page's figure) or `home` (a Flows list row's): the runs
        the figure counts (`ops.runs_behind`); a figure that can't be read is a 404 with why."""
        process, step, project = args.get("process", ""), args.get("step", ""), args.get("project", "")
        home = args.get("home") if "home" in args else None
        try:
            metric, runs, times, step_name = ops.runs_behind(settings, process, args.get("figure", ""), step, project,
                                                             home, days=ui_list.window(args.get("days")))
        except ops.OpError as e:
            return Response(404, pages.error_page(settings, "Runs", str(e), "/runs"))
        every = pages.flow_url(project, process) if project else pages.base_flow_url(process, home or "")
        return Response(200, pages.runs_page(settings, runs, project, behind=(metric, times, step, step_name, every)))

    def flow(self, settings: EngineSettings, project_id: str, process: str, days: int | None = None) -> ops.FlowView:
        """A process as merged, with its draft, and its spend worked out from its kept usage, every run's or over the
        `days` the person picked: one read per project and window, shared by all its flows (only a flow's first page
        waits for its transcripts; a change to the draft never reads them again)."""
        got = self.readings.get("flow.usage", (project_id, days), lambda: ops.flow_usage(
            settings, project_id, days, self.usage_kept("flow.usage", (project_id, days))))
        if got.value is None:
            if got.error:
                raise ops.OpError(got.error)
            raise BeingRead("Flow", transcripts_read(), pages.flow_url(project_id, process))
        view = ops.flow_view(settings, project_id, process, usage=got.value, days=days)
        if not view.trigger_read:
            return view
        # what its reads at the trigger found, counted by the engine (`flow.reads`): a look within its freshness asks
        # nothing again; a read that fails leaves the figure out, and the next look asks again
        kept = self.readings.of("flow.reads")
        reads = kept.get((project_id, process, days), lambda: self.on_engine(
            settings, lambda c: ops.trigger_reads_figure(c, project_id, process, days)))
        if reads.error:
            kept.forget((project_id, process, days))
        return replace(view, trigger_reads=reads.value)

    def flows_figures(self, settings: EngineSettings, catalogue: ops.FlowsView,
                      days: int | None = None) -> ops.FlowsFigures:
        """The catalogue's figures over the window, with what its deciding flows' reads at the trigger found, counted by
        the engine (`ops.flows_with_reads`); the engine not answering leaves the reads out, and the next read asks
        again."""
        figures = ops.flows_figures(settings, catalogue, days=days, kept=self.usage_kept("flows.figures", days))
        if not figures.deciding:
            return figures
        try:
            return self.on_engine(settings, lambda c: ops.flows_with_reads(c, figures))
        except (EngineDown, TimeoutError, RPCError):
            return figures

    def fleet(self, settings: EngineSettings) -> list[Any]:
        """Every machine, kept behind the pages (`fleet`), so a live page's refresh does not read the registry again;
        a change the Desk makes reads it afresh (Readings.changed). OpError says why it couldn't be read."""
        got = self.readings.get("fleet", settings.repos, partial(ops.fleet, settings))
        if got.value is None:
            raise ops.OpError(got.error or "the machines were not read")
        return list(got.value)

    def costs(self, settings: EngineSettings, days: int | None) -> ops.CostsView:
        """Agent spend, every day or the person's window (`days`), kept and read again behind the pages."""
        got = self.readings.get("costs", days, lambda: ops.costs_view(settings, days=days, kept=self.usage_kept("costs", days)))
        if got.value is None:
            if got.error:
                raise ops.OpError(got.error)
            raise BeingRead("Costs", transcripts_read(), "/costs")
        return got.value

    def ci(self, settings: EngineSettings, project_id: str) -> Any:
        """A project's CI, kept and read again behind the pages."""
        return self.readings.get("ci.snapshot", project_id, partial(ops.ci_snapshot, settings, project_id))

    def ci_all(self, settings: EngineSettings) -> list[tuple[str, Any]]:
        """Every project's CI at once, so the page waits for the slowest project, not the sum."""
        names = [name for _, name in ops.ci_projects(settings)]
        return list(zip(names, atonce.run(lambda n: self.ci(settings, n), names, settings.at_once.remote)))

    def report_self(self) -> None:
        """The control plane reports on itself, as every joined machine does (sfactory/agent.py), each liveness beat: the
        Desk's process is its agent, so a machine that runs the Desk needs no other service."""
        def loop() -> None:
            while not self._closing.is_set():
                try:
                    settings = self.load_settings()
                    registry.machines(settings)  # registers itself the first time
                    registry.report(settings, settings.machine, factory_agent.observe())
                except Exception:  # noqa: BLE001 — a failed report shows as silence, never a dead Desk
                    pass
                self._closing.wait(factory_agent.every())
        threading.Thread(target=loop, name="desk-report", daemon=True).start()

    def warm(self) -> None:
        """Every slow read made once, behind the pages, as the desk starts: its first pages don't wait either."""
        try:
            settings = self.load_settings()
        except Exception:  # noqa: BLE001 — a broken engine.toml is the pages' to say
            return
        self.readings.of("costs").refresh(None, lambda: ops.costs_view(settings, kept=self.usage_kept("costs", None)))
        self.readings.of("costs").refresh(settings.retention_days, lambda: ops.costs_view(settings, days=settings.retention_days, kept=self.usage_kept("costs", settings.retention_days)))
        for _, name in ops.ci_projects(settings):
            self.readings.of("ci.snapshot").refresh(name, partial(ops.ci_snapshot, settings, name))
            self.readings.of("backlog.counts").refresh(name, partial(counted, settings, name))
            self.readings.of("flow.steps").refresh(name, partial(ops.flow_step_names, settings, name))
        self.readings.of("production").refresh("all", partial(self.production_read, settings))
        self.readings.of("engine.state").refresh(settings.repos, partial(self._live_read, settings))
        self.readings.of("inbox").refresh(settings.repos, partial(self._inbox_read, settings))
        self.readings.of("answered").refresh(1, lambda: ops.answered(settings, days=1))
        self.readings.of("answered").refresh(None, lambda: ops.answered(settings))
        self.readings.of("overview.runs").refresh(settings.repos, partial(self._runs_read, settings.retention_days))
        self.readings.of("fleet").refresh(settings.repos, partial(ops.fleet, settings))
        self.readings.of("overview.plan").refresh(settings.repos, partial(ops.deploy_plan, settings))
        self.readings.ask("flows.figures", None,  # the catalogue read behind the pages too: the start never waits
                          lambda: self.flows_figures(settings, self.catalogue(settings)[0]))
        for entry in settings.repos:
            repo = schedules.read_committed(Path(entry))  # a repo that can't be read: its card says why
            if repo.processes:  # one read per project, whatever its number of flows
                self.readings.of("flow.usage").refresh((repo.project, None),
                                                       partial(ops.flow_usage, settings, repo.project, None,
                                                               self.usage_kept("flow.usage", (repo.project, None))))



    def usage_kept(self, kind: str, key: Hashable) -> factory_usage.Kept:
        """What the reading `kind` read last for `key`, kept beside it: the readings run one read of a key at a time,
        so each is brought up to date by one read at once."""
        with self._kept_lock:
            return self._kept.setdefault((kind, key), factory_usage.Kept())

    def production_read(self, settings: EngineSettings) -> production.Production:
        """Every product's production with each environment's next release decided (delivery.decide), which needs
        its rollout runs from the engine: read behind the pages, never by a request."""
        return production.read(settings, self.readings, lambda project, env: self.on_engine(
            settings, lambda c: production.rollout_run(c, project, env)))

    def _runs_read(self, days: int) -> list[Any]:
        return list(runlog.started_since(overview.since_trend(days)))  # runlog is untyped here: its runs, as a list

    def answered(self, settings: EngineSettings, days: int | None) -> Reading[list[dict[str, Any]]]:
        """Decisions answered, every one or those in the last `days`, kept behind the pages (`answered`): with no value
        yet, a page says they are being read or why they couldn't be, never that nothing was answered."""
        return self.readings.ask("answered", days, lambda: ops.answered(settings, days=days))

    def overview_reads(self, settings: EngineSettings) -> overview.Reads:
        """Everything the Overview shows, each slow read kept behind the page (readings)."""
        live = self.live(settings)
        github = self.github.repos(self.repo_roots(live))  # not the pins: the Overview doesn't show them
        projects = [r.project for r in live.snap.repos if r.project] if live.snap else []
        runs = self.readings.ask("overview.runs", settings.repos, partial(self._runs_read, settings.retention_days))
        machines = self.readings.ask("fleet", settings.repos, partial(ops.fleet, settings))
        plan = self.readings.ask("overview.plan", settings.repos, partial(ops.deploy_plan, settings))
        answered = self.answered(settings, 1)
        inbox = self.inbox_reading(settings)
        return overview.Reads(  # the queue not read yet is `inbox`'s to say (overview.waits_unknown), never none
            live=live, github=github, waiting=list(inbox.value[0]) if inbox.value is not None else [], inbox=inbox,
            glance=settings.glance, days=settings.retention_days,
            runs_read=runs, machines_read=machines, plan_read=plan, answered=answered,
            answered_today=overview.answered_today(answered.value or [], settings),
            runs=runs.value or [],
            running={name: self.readings.ask("flow.runs", name, partial(ops.open_flow_runs, settings, name))
                     for name in projects},  # each project's open runs, named, as the production console reads them
            steps={name: self.readings.ask("flow.steps", name, partial(ops.flow_step_names, settings, name))
                   for name in projects},  # each flow's step names, read behind the page
            ci={name: self.readings.ask("ci.snapshot", name, partial(ops.ci_snapshot, settings, name))
                for name in projects},  # the engine's projects (ops.ci_projects, without reading each repo again)
            costs=self.readings.ask("costs", settings.retention_days, lambda: ops.costs_view(settings, days=settings.retention_days, kept=self.usage_kept("costs", settings.retention_days))),
            production=self.readings.ask("production", "all", partial(self.production_read, settings)),
            backlog={name: self.readings.ask("backlog.counts", name, partial(counted, settings, name))
                     for name in projects},
            machines=machines.value or [], plan=plan.value, now=time.time())

    def inbox(self, settings: EngineSettings, args: dict[str, str], form: str) -> str:
        open_ = args.get("open", "")
        items, boards, failed = self.inboxed(settings, (lambda i: inbox_pages.key_of(i) == open_) if open_ else None)
        # a kept queue whose refresh failed says so; never read, the page's finding says it can't be read
        notice = pages.notice("unknown", "Couldn’t read", f"what waits for you again: {failed}") if failed and items else ""
        if args.get("done") == "answer":
            still = any(i["run"] == args.get("run") and i["step"] == args.get("step") for i in items)
            notice += pages.answer_notice(args, recorded=not still)
        elif args.get("done") == "act":  # a support case closed from its row
            notice += pages.notice("running", "Started", f"{args.get('what', '')}: {args.get('flow_name', '')} runs now.")
        elif args.get("done") == "discuss":
            with self._flows_lock:
                said = self._discussed.get(args.get("run", ""))
            if said is not None:
                notice += pages.discuss_notice(bool(said.get("opened")), str(said.get("machine", "")),
                                              str(said.get("command", "")))
        chosen = {f: args[f] for f, _ in inbox_pages.FILTERS if args.get(f)}
        detail: dict[str, Any] = {}
        found = next((i for i in items if inbox_pages.key_of(i) == open_), None)
        if found is not None:
            try:
                detail = ops.inbox_detail(settings, found["run"], found["step"])
            except Exception as e:  # noqa: BLE001 — the files can't be read: the decision is still shown and answered
                notice += pages.notice("unknown", "Couldn’t read", f"the run’s files: {_short(e)}")
        titles: dict[tuple[str, str], str] = {}
        for name in {i["project"] for i in items if not i.get("title")}:
            read = self.readings.ask("backlog.counts", name, partial(counted, settings, name))
            if isinstance(read.value, overview.Tasks):
                titles |= {(name, k): t for k, t in read.value.titles.items()}
        days = ui_list.window(args.get("days"))  # what was answered: every one until the person picks a window
        return inbox_pages.inbox_page(settings, items, self.answered(settings, days), form, notice, chosen,
                                      open_, detail, titles, boards, "" if items else failed, answered_days=days)

    def support(self, settings: EngineSettings, waiting: list[dict[str, Any]]) -> list[support_service.Board]:
        """Every project's support; one that cannot be read says so on the page (service.board)."""
        asks = frozenset(i["run"] for i in waiting)
        return [support_service.board(settings, root, asks) for root in settings.repo_paths()]

    def decide(self, settings: EngineSettings, decision: dict[str, Any], form: str,
               typed: dict[str, str] | None = None, refused: str = "") -> str:
        """A decision's page, with whether it still waits and whether a discussion holds it (the inbox's reader)."""
        run_id, step = decision["run"], decision["step"]
        def asked(i: dict[str, Any]) -> bool:
            return bool(i["run"] == run_id and i["step"] == step)
        item = next((i for i in self.waiting(asked) if asked(i)), None)
        decision = decision | {"case": ops.decision_case(run_id, decision),
                               "discussion": (item or {}).get("discussion", "")}
        return inbox_pages.decide_page(settings, decision, form, item is not None, typed, refused)

    def _inbox_read(self, settings: EngineSettings) -> tuple[list[dict[str, Any]], list[support_service.Board]]:
        items = ops.inbox(settings)
        return items, self.support(settings, items)

    def inbox_reading(self, settings: EngineSettings,
                      want: Callable[[dict[str, Any]], bool] | None = None) -> Reading[Any]:
        """The kept read of what waits for a person and every project's support (`inbox`), as `Reading`: the value is
        (items, boards), the error says why the latest read failed. `want`: the one item a page opened; missing from
        what is kept (asked since the last read), it is read again."""
        kept, fetch = self.readings.of("inbox"), partial(self._inbox_read, settings)
        read = kept.get(settings.repos, fetch)
        if want is not None and read.value is not None and not any(want(i) for i in read.value[0]):
            read = kept.reread(settings.repos, fetch)
        return read

    def inboxed(self, settings: EngineSettings, want: Callable[[dict[str, Any]], bool] | None = None,
                boards: bool = True) -> tuple[list[dict[str, Any]], list[support_service.Board], str]:
        """What waits for a person and every project's support, kept behind the pages (`inbox_reading`): read-only for
        the callers, who share it; with why the latest read failed ("" when it didn't). Never read: nothing is kept as
        waiting, and with `boards` each project's support is read on its own (a board that can't be read says so)."""
        read = self.inbox_reading(settings, want)
        if read.value is None:
            return [], self.support(settings, []) if boards else [], read.error or "not read"
        return read.value[0], read.value[1], read.error

    def waiting(self, want: Callable[[dict[str, Any]], bool] | None = None) -> list[dict[str, Any]]:
        try:
            return self.inboxed(self.load_settings(), want, boards=False)[0]
        except Exception:  # noqa: BLE001 — the inbox never fails the overview
            return []

    # ---- the request path ---------------------------------------------------------------------------------------

    def handle(self, req: Request) -> Response:
        method, target, host, cookie, port = req.method, req.target, req.host, req.cookie, req.port
        try:
            settings = self.load_settings()
        except Exception as e:  # noqa: BLE001 — a broken engine.toml: say so, don't crash
            return refused(500, f"Solo Desk: engine.toml could not be read: {_short(e)}\n")
        # how fresh each reading is kept (engine.toml's, else its own), stale the liveness bound after
        self.readings.tune(settings.readings, settings.heartbeat_timeout_seconds)
        scheme = served_hosts(settings, port).get(host or "")
        if scheme is None:
            return refused(403, "Solo Desk: this host name is not served here; use the link `factory engine "
                                "desk` prints.\n")
        if (path := urlsplit(target).path) == API_ROOT or path.startswith(API_ROOT + "/"):
            return self.api(req, settings)  # its own auth: a bearer token, never the Desk's cookie
        token = install.read_desk_token()  # only read: a request never makes the token
        if token is None:
            return refused(403, "Solo Desk: there is no desk token yet; `factory engine desk` makes one.\n")
        parts = urlsplit(target)
        query = parse_qs(parts.query, keep_blank_values=True)
        name = f"factory_desk_{port}"
        if "token" in query:
            if not hmac.compare_digest(query["token"][-1].encode(), token.encode()):
                return refused(403, "Solo Desk: that link's token is not this desk's (desk.token has changed). "
                                    + REFUSED)
            rest = {k: v for k, v in query.items() if k != "token"}
            clean = parts.path + ("?" + urlencode(rest, doseq=True) if rest else "")
            return Response(303, "", headers={
                "Location": clean,
                "Set-Cookie": f"{name}={cookie_value(token)}; HttpOnly; SameSite=Strict; Path=/; "
                              f"Max-Age={COOKIE_MAX_AGE}" + ("; Secure" if scheme == "https" else ""),
            })
        sent = cookie_named(cookie, name)
        if sent is None or not hmac.compare_digest(sent.encode(), cookie_value(token).encode()):
            return refused(403, REFUSED)
        if method not in ("GET", "POST"):
            return Response(405, "", "text/plain; charset=utf-8", {"Allow": "GET, POST"})
        form: dict[str, str] = {}
        if method == "POST":
            # SameSite treats every localhost port as one site, so a change must also show it comes from the desk's
            # own page: its exact origin (scheme, host and port) and the form token only the desk's pages carry.
            if req.origin is None or req.origin != f"{scheme}://{host}":
                return refused(403, f"Solo Desk: a change is taken only from the desk's own pages (Origin "
                                    f"{scheme}://{host}); this request's Origin is {req.origin or 'missing'}.\n")
            form = {k: v[-1] for k, v in parse_qs(req.body.decode("utf-8", "replace"), keep_blank_values=True).items()}
            if not hmac.compare_digest(form.get("form", "").encode(), form_token(token).encode()):
                return refused(403, "Solo Desk: this form's token is missing or out of date; reload the page and "
                                    "try again.\n")
        if method == "POST":
            return self.post(parts.path, form, settings, came_from(req.referer, scheme, host), on_this_machine(
                settings, host or "", port))
        if parts.path == "/settled":  # a page showing a value being read asks again once a read ends (readings.settle)
            self.readings.settle()
            return Response(204, b"")
        args = {k: v[-1] for k, v in query.items()}
        framed = self.framed(settings, form_token(token))
        try:
            return self.page(parts.path, args, framed, form_token(token))
        except BeingRead as reading:  # a slow read's first answer is not in yet: said, and asked again when it is
            return Response(200, pages.reading_page(framed, reading.title, reading.what, reading.back))

    def _frame_health(self, settings: EngineSettings) -> tuple[str, str]:
        """The engine's health as the top bar shows it: (key, word). While its first read is under way there is no
        answer to keep: the reading says so (`Unanswered`) and the next look asks again."""
        key, word, _ = pages.health(self.live(settings))
        if key == engine_health.READING.key:
            raise Unanswered
        return key, word

    def framed(self, settings: EngineSettings, form: str = "") -> pages.DeskSettings:
        """The settings with what every page's sidebar and top bar show. A change expires the reading (it is local), so
        an answered decision leaves the count at once. A read that fails keeps the projects last read, so they can still
        be opened, and says the count is not read instead of showing the old one."""
        # no live region keeps the frame current, so a first read of it is waited for (the run log and the repos' files)
        read = self.readings.of("frame").get(settings.repos, partial(ops.frame_state, settings), until_read=True)
        # never waits: a page that reads the engine itself passes `live`, the others show what was last read
        health = self.readings.ask("frame.health", "engine", partial(self._frame_health, settings))
        reading = (engine_health.READING.key, engine_health.READING.word)  # neither up nor down: never "degraded"
        shell = read.value or ops.FrameState(read=False)
        if read.error:
            shell = replace(shell, waiting=(), read=False)
        return pages.framed(settings, replace(shell, health=health.value or reading), form)

    def page(self, path: str, args: dict[str, str], settings: pages.DeskSettings, form: str) -> Response:
        done = args.get("done", "")
        tab = next((key for key, _, at in pages.PROJECT_TABS if at == path), "")
        if args.get("project") in settings.shell.broken and tab in ("backlog", "ci", "production"):  # read from its setup
            return Response(200, pages.unreadable_page(settings, args["project"], tab))
        if path == "/desk.js":
            return Response(200, assets.SCRIPT, "text/javascript; charset=utf-8")
        if path == "/desk.css":
            return Response(200, assets.STYLE, "text/css; charset=utf-8")
        if path == "/design":
            return Response(200, pages.design_page(settings, args))
        if path == "/":
            notice = pages.spend_notice(settings) if done == "spend" else ""
            return Response(200, overview.page(settings, self.overview_reads(settings), form, notice))
        if path == pages.INBOX:
            return Response(200, self.inbox(settings, args, form))
        if path == "/projects":
            live = self.live(settings)
            notice = pages.repo_notice(done, args, settings, live) if done in ("add-repo", "remove-repo") else ""
            notice = pages.setup_notice(args) if done == "sdlc-init" else notice
            return Response(200, pages.projects(settings, live, *self.repo_reads(live), form, notice,
                                                only=args.get("project", ""), args=args))
        if path == "/line":
            project = args.get("project", "")
            if project not in {n for _, n in ops.ci_projects(settings)}:
                return Response(404, pages.message_page(settings, "Not found", "That is not one of the engine's repos."))
            since = args.get("since") or line_pages.RULER_WINDOWS[0]
            ctx = api.Ctx(settings, "desk", lambda op: self.on_engine(settings, op))
            reads: dict[str, tuple[Any, str]] = {}
            for name, asked in (("limits", {"project": project}), ("landing", {"project": project}),
                                ("places", {}), ("ruler", {"project": project, "since": since})):
                try:  # the API's reads, as the API and the CLI return them; one that can't be read says why
                    reads[name] = (api.perform(api.READS[name], ctx, asked), "")
                except api.Refused as e:
                    reads[name] = (None, str(e))
            return Response(200, line_pages.line_page(settings, project, since, reads))
        if path == "/settings":
            project = args.get("project", "")
            if project not in {n for _, n in ops.ci_projects(settings)}:
                return Response(404, pages.message_page(settings, "Not found", "That is not one of the engine's repos."))
            project_read: dict[str, Any] | None = None
            try:
                project_read, error = ops.project_settings(settings, project), ""
            except ops.OpError as e:
                error = str(e)
            return Response(200, settings_pages.settings_page(settings, project, project_read, error, form, done,
                                                              args.get("workflow", "")))
        if path == "/review":
            project = args.get("project", "")
            if project not in {n for _, n in ops.ci_projects(settings)}:
                return Response(404, pages.message_page(settings, "Not found", "That is not one of the engine's repos."))
            ctx = api.Ctx(settings, "desk", lambda op: self.on_engine(settings, op), None, self.readings)
            practices_read = lenses_read = None
            try:
                practices_read = api.perform(api.READS["practices"], ctx, {"project": project})
                lenses_read, error = api.perform(api.READS["lenses"], ctx, {"project": project}), ""
            except (ops.OpError, api.Refused) as e:
                error = str(e)
            return Response(200, review_pages.review_page(settings, project, practices_read, lenses_read, error, form,
                                                          done, args.get("workflow", "")))
        if path == "/rules":
            return Response(200, review_pages.rules_page(settings, api.perform(api.READS["rules"], api.Ctx(
                settings, "desk", lambda op: self.on_engine(settings, op), None, self.readings), {})))
        if path in ("/flows", "/flows/one"):
            try:
                catalogue, flows_read = self.catalogue(settings)
            except ops.OpError as e:
                return Response(500, pages.error_page(settings, "Flows", str(e), "/"))
            github = self.github.repos([Path(r) for r in catalogue.roots.values()])
            if path == "/flows":
                # never waits: the first read starts behind the page, an old one refreshes (as the Overview's costs)
                days = ui_list.window(args.get("days"))  # every run until the person picks a window
                figures = self.readings.ask("flows.figures", days,
                                            partial(self.flows_figures, settings, catalogue, days))
                return Response(200, flows_pages.flows_page(settings, catalogue, github, args, form, figures, flows_read))
            entry = next((x for x in catalogue.entries if x.id == args.get("id") and x.home == args.get("home", "")), None)
            if entry is None:
                return Response(404, pages.error_page(settings, "Flow", "no such flow", "/flows"))
            live = self.live(settings)
            scheduled = [f for r in live.snap.repos for f in r.flows] if live.snap else []
            try:
                flow, problem = ops.base_flow_view(settings, catalogue, entry), ""
            except ops.OpError as e:
                flow, problem = None, f"Its steps can't be drawn: {e}"
            return Response(200, flows_pages.flow_entry_page(settings, catalogue, entry, flow, problem, scheduled, github,
                                                             args, form, flows_read))
        if path == "/report":
            try:
                body = reports.page(settings, args.get("project", ""), args.get("subject", ""))
            except ops.OpError as e:
                return Response(404, pages.error_page(settings, "Report", str(e), pages.INBOX))
            # the page sets its own policy: the template's script runs in a locked frame inside it (reports/page.py)
            return Response(200, body, headers={"Content-Security-Policy": factory_report_page.HOST_CSP})
        if path == "/decide":
            run_id, step = args.get("run", ""), args.get("step", "")
            try:
                decision = ops.decision_brief(settings, run_id, step)
            except ops.OpError as e:
                return Response(404, pages.error_page(settings, "Decision", str(e), pages.INBOX))
            return Response(200, self.decide(settings, decision, form))
        if path in ("/templates", "/template"):
            project_id = args.get("project", "")
            try:
                found = ops.templates_view(settings, project_id)
            except ops.OpError as e:
                return Response(404, pages.error_page(settings, "Templates", str(e), "/projects"))
            if path == "/templates":
                note = pages.template_notice(args) if done == "template-override" else ""
                return Response(200, pages.templates_page(settings, project_id, found, form, note))
            t = next((x for x in found if x.name == args.get("name")), None)
            if t is None:
                return Response(404, pages.error_page(settings, "Template", "no such template",
                                                      pages.templates_url(project_id)))
            return Response(200, pages.template_page(settings, project_id, t))
        if path == "/setup":
            project_id = args.get("project", "")
            try:
                skills = ops.flow_skills(settings, project_id)
                scripts = ops.flow_scripts(settings, project_id)
            except ops.OpError as e:
                return Response(404, pages.error_page(settings, "Add a flow", str(e), "/projects"))
            values: dict[str, str] = {k: args[k] for k in ("process", "name", "steps") if k in args}
            return Response(200, pages.setup_page(settings, project_id, skills, scripts, form, values))
        if path == "/add-step":
            try:
                view = self.flow(settings, args.get("project", ""), args.get("process", ""))
                choices = ops.step_choices(settings, view.project_id, view.process)
            except ops.OpError as e:
                return Response(404, pages.error_page(settings, "Add a step", str(e), "/projects"))
            return Response(200, pages.add_step_page(settings, view, args.get("stage", ""), choices, form))
        if path == "/skill":
            try:
                view = self.flow(settings, args.get("project", ""), args.get("process", ""))
                skill, source, text = ops.skill_text(settings, view.project_id, view.process, args.get("step", ""))
            except ops.OpError as e:
                return Response(404, pages.error_page(settings, "Skill", str(e), "/projects"))
            return Response(200, pages.skill_page(settings, view, args.get("step", ""), skill, source, text))
        if path == "/run":
            try:
                view = self.flow(settings, args.get("project", ""), args.get("process", ""))
            except ops.OpError as e:
                return Response(404, pages.error_page(settings, "Run", str(e), "/projects"))
            run = next((r for r in view.spend.get("runs", []) if r["id"] == args.get("id")), None)
            if run is None:
                return Response(404, pages.error_page(settings, "Run", "no such run of this flow",
                                                      pages.flow_url(view.project_id, view.process)))
            # the events that woke its waits, from its workflows' history (`run.woke`): a failed read leaves them out
            kept, run_id = self.readings.of("run.woke"), str(run["id"])
            woke = kept.get(run_id, lambda: self.on_engine(
                settings, lambda c: ops.run_woke(c, run_id)))
            if woke.error:
                kept.forget(run_id)
            return Response(200, pages.run_page(settings, view, run, ops.run_actions(run["id"], woke.value or []),
                                                ops.run_plan(settings, runlog.get(run["id"])),
                                                ops.run_slept(settings, run["id"]),
                                                self._heard(settings, runlog.get(run["id"]))))
        if path == "/flow":
            try:
                view = self.flow(settings, args.get("project", ""), args.get("process", ""), ui_list.window(args.get("days")))
            except ops.OpError as e:
                return Response(404, pages.error_page(settings, "Flow", str(e), "/projects"))
            prs = self.github.repo(Path(view.root)).prs
            notice = (pages.flow_notice(args.get("pr", ""), args.get("step", ""), prs, view.process)
                      if done == "flow-change" else pages.untrust_notice(args.get("step", "")) if done == "trust-stop"
                      else "")
            live = self.live(settings)
            scheduled = [fs for r in (live.snap.repos if live.snap else ()) if r.project == view.project_id
                         for fs in r.flows if fs.process == view.process]
            if done == "draft":
                notice = pages.notice("active", "In the draft", "nothing is published until you review it")
            if done in ("pause", "resume"):
                notice = pages.notice("paused" if done == "pause" else "active",
                                      "Paused" if done == "pause" else "Resumed", "the flow's schedule")
            just_added = args.get("step", "") if done == "draft" else ""
            refused = ""
            if done == "refused":
                with self._flows_lock:
                    refused = self._refused.pop((view.project_id, view.process, args.get("step", "")), "")
                if refused and not args.get("step"):
                    notice = pages.notice("failed", "Not added", refused)
            read = self.readings.of("flow.usage").peek((view.project_id, view.days))
            return Response(200, pages.flow_page(settings, view, prs, form, notice, scheduled, just_added,
                                                 (args.get("step", ""), refused) if refused else None, read,
                                                 ops.flow_goals(settings, view)))
        if path in ("/production", "/production/project"):
            read = self.readings.get("production", "all", partial(self.production_read, settings))
            if read.value is None:
                return Response(500, pages.error_page(settings, "Production", read.error or "not read"))
            prod = read.value
            try:
                fleet = self.fleet(settings)
            except ops.OpError as e:
                return Response(500, pages.error_page(settings, "Production", str(e)))
            machines = {m.id: m.label for m in fleet}
            if path == "/production":
                return Response(200, pages.production_page(settings, prod, machines))
            chosen = next((p for p in prod.products if p.project == args.get("project", "")), None)
            if chosen is None:
                if args.get("project", "") in settings.shell.projects:
                    return Response(200, pages.no_production_page(settings, args["project"]))
                return Response(404, pages.message_page(settings, "Not found", "No such product declares [deploy]."))
            control = next((m.id for m in fleet if m.control_plane), settings.machine)
            said = {"production-deploy": "The rollout started; it goes wave by wave.",
                    "production-approve": "Yes given: the wave's instances are being asked for the release.",
                    "production-rollback": "Asked its deployer to roll back.",
                    "production-pause": "Paused: its deployer starts no rollout until it is resumed.",
                    "production-resume": "Resumed.",
                    "production-retire": "Retired: nothing ships to it again; its history stays.",
                    }.get(args.get("done", ""), "")
            costs = self.readings.ask("costs", settings.retention_days,  # never waits for it
                                      lambda: ops.costs_view(settings, days=settings.retention_days, kept=self.usage_kept("costs", settings.retention_days)))
            started = (pages.notice("running", "Started", f"{args.get('what', '')}: {args.get('flow_name', '')} runs "
                                    "now; Running now shows where it is.") if args.get("done") == "act" else "")
            if args.get("done") == "production-settings":  # its settings.change run opens the PR: not Done
                started = pages.change_started(workflow=args.get("workflow", ""))
            return Response(200, pages.product_production_page(
                settings, chosen, machines, control, form, pages.notice("done", "Done", said) if said else started,
                fleet=fleet, spend=costs,
                runs_now=self.readings.ask("flow.runs", chosen.project,
                                           partial(ops.open_flow_runs, settings, chosen.project))))
        if path == "/fleet":
            done = args.get("done", "")
            said = {"fleet-set": "The machine is changed.", "fleet-remove": "The machine left the fleet; its token "
                    "no longer works."}.get(done, "")
            try:
                every = self.fleet(settings)
            except ops.OpError as e:
                return Response(500, pages.error_page(settings, "Machines", str(e)))
            return Response(200, pages.fleet_page(settings, every, form, time.time(), None,
                                                  pages.notice("done", "Done", said) if said else "",
                                                  self.yours(settings, ("machine",), form, "fleet", done)))
        if path == "/costs":
            try:
                days = ui_list.window(args.get("days"))  # every day until the person picks a window
                spend = self.costs(settings, days)
            except BeingRead:
                raise
            except Exception as e:  # noqa: BLE001 — the reason, never a traceback
                return Response(500, pages.error_page(settings, "Costs", _short(e)))
            return Response(200, pages.costs_page(settings, spend, self.readings.of("costs").peek(days), args,
                                                  self.yours(settings, ("cost", "budgets", "org"), form, "costs",
                                                             args.get("done", ""))))
        if path in ("/ci", "/ci/project", "/ci/pipeline"):
            return self.ci_page(path, args, settings, form)
        if path.startswith("/backlog"):
            return self.backlog_page(path, args, settings, form)
        if path == "/runs":
            project = args.get("project", "")
            if "figure" in args:  # the runs behind one figure: a read, it changes nothing
                return self.runs_behind_page(settings, args)
            return Response(200, pages.runs_page(settings, runlog.recent(project=project), project, args))
        if path == "/engine":
            live = self.live(settings)
            running = self.feeds(settings)  # its value None: the page says why the feeds couldn't be read
            said = (pages.notice("done", "Changed", "How many run at once is changed: the engine takes it when it next "
                                 "starts its worker and Desk.") if args.get("done") == "at-once" else "")
            return Response(200, pages.engine_page(settings, live, ops.deploy_plan(settings),
                                                   ops.recent_deploys(settings), form, running.value, running,
                                                   readers=self.readings.overview(), changeable=api.ENGINE_SET,
                                                   notice_html=said))
        if path == "/deploy":
            run = ops.read_deploy(settings, args.get("id", ""))
            if run is None:
                return Response(404, pages.message_page(settings, "Not found", "No such deploy."))
            return Response(200, pages.deploy_page(settings, run))
        if path == "/confirm":
            return self.confirm(args, settings, form)
        if path == "/log":
            return self.log(args.get("run", ""), settings)
        if path == "/kept":
            return self.kept(args, settings)
        if path == "/changed":
            return self.changed(args, settings)
        return Response(404, pages.message_page(settings, "Not found", "The desk has no such page."))

    @staticmethod
    def project_backlog(settings: EngineSettings, project_id: str) -> backlog_pages.ProjectBacklog:
        try:
            return backlog_pages.ProjectBacklog(project_id, backlog.board_if_any(settings, project_id,
                                                                                 factory_board.Filters()))
        except Exception as err:  # noqa: BLE001 — one project that can't be read shows why; the others still show
            return backlog_pages.ProjectBacklog(project_id, None, str(err) or type(err).__name__)

    def backlogs(self, settings: EngineSettings, names: list[str]) -> list[backlog_pages.ProjectBacklog]:
        """Every project's backlog at once, so the page waits for the slowest project, not the sum."""
        found: list[backlog_pages.ProjectBacklog] = atonce.run(lambda n: self.project_backlog(settings, n), names,
                                                               settings.at_once.remote)
        return found

    def backlog_page(self, path: str, args: dict[str, str], settings: EngineSettings, form: str) -> Response:
        """A project's backlog (board, list, plan, a task's details), its new-task form, its Tasks settings; with no
        project, every project and whether it has a backlog."""
        project_id = args.get("project", "")
        known = [name for _, name in flow_acts.repo_refs(settings)]
        if path == "/backlog" and not project_id:
            return Response(200, backlog_pages.backlog_index(settings, self.backlogs(settings, known)))
        if project_id not in known:
            return Response(404, pages.message_page(settings, "Not found", "That is not one of the engine's repos."))
        if path == "/backlog" and not backlog.has_tracker(settings, project_id):
            return Response(200, backlog_pages.no_tracker_page(settings, project_id))
        try:
            if path == "/backlog/settings":
                view = backlog.settings_view(settings, project_id)
                board = None
                if view.settings is not None and not view.problems:
                    board = backlog.board(settings, project_id, factory_board.Filters())
                return Response(200, backlog_pages.settings_page(settings, view, board, form, args))
            if path == "/backlog/new":
                made = actions.plan(settings, project_id, "task.create", given={
                    k[3:]: v for k, v in args.items() if k.startswith("in.")})
                words = actions.plan(settings, project_id, "task.capture")
                return Response(200, backlog_pages.new_task_page(settings, made, form, words),
                                headers={"Content-Security-Policy": CSP_PICKED_IMAGES})
            if path == "/backlog":
                filters = factory_board.Filters.parse(backlog_pages.board_query(args))
                runs = factory_board.runs_of(project_id, filters.days, [args["task"]] if args.get("task") else [])
                # read once for the page's three builds: the whole board places a task closed before the window by
                # its open runs, and the card a link opens (`task`) is whole wherever it sits
                shown = backlog.board(settings, project_id, filters, runs)
                whole = backlog.board(settings, project_id, backlog_pages.whole_filters(filters), runs).board  # counts
                snap = self.live(settings).snap
                dispatch = backlog.dispatch_flow(settings, project_id)
                schedule = next((s for s in (snap.schedules if snap else []) if dispatch and s.project_id == project_id
                                 and s.name.startswith(f"flow-{dispatch}-")), None)
                over = backlog.dispatch_passed_over(project_id, dispatch) if dispatch else {}
                strip_html = backlog_pages.dispatch_strip(backlog.dispatch_queue(settings, project_id, runs), over, schedule,
                                                          snap is not None, settings.unattended, form)
                return Response(200, backlog_pages.backlog_page(settings, shown, project_id, args, form, strip_html,
                                                                whole))
        except ops.OpError as e:
            return Response(409, pages.error_page(settings, "Backlog", str(e), backlog_pages.settings_url(project_id)))
        return Response(404, pages.message_page(settings, "Not found", "The desk has no such page."))

    def ci_page(self, path: str, args: dict[str, str], settings: EngineSettings, form: str) -> Response:
        now = time.time()
        if path == "/ci":
            return Response(200, ci_pages.ci_page(settings, self.ci_all(settings), now))
        name = args.get("project", "")
        if name not in {n for _, n in ops.ci_projects(settings)}:
            return Response(404, pages.message_page(settings, "Not found", "That is not one of the engine's repos."))
        if path == "/ci/project":
            read = self.ci(settings, name)
            note = ci_pages.ci_notice(args.get("done", ""), read.value, args.get("workflow", ""))
            return Response(200, ci_pages.ci_project_page(settings, name, read, form, note, now))
        try:
            ci_settings, view = ops.ci_pipeline(settings, name, args.get("id", ""))
        except ops.OpError as e:
            return Response(404, pages.error_page(settings, "Pipeline", str(e), ci_pages.ci_url(name)))
        return Response(200, ci_pages.ci_pipeline_page(settings, name, ci_settings.gate, view, now))

    # ---- changes ------------------------------------------------------------------------------------------------

    def confirm(self, args: dict[str, str], settings: EngineSettings, form: str) -> Response:
        """The confirm page of a change that spends money, deploys or deletes schedules (nothing changes yet)."""
        action = args.get("action", "")
        if action == "spend-on":
            return Response(200, pages.confirm_spend_on(settings, form))
        if action == "resume":
            sid = args.get("schedule", "")
            owner = _schedule_owner(settings, sid)
            snap = self.live(settings).snap
            if not any(s.schedule_id == sid and s.coalesce for s in (snap.schedules if snap else [])):
                return Response(404, pages.message_page(settings, "Not found", "That schedule needs no confirming."))
            dispatch = backlog.dispatch_flow(settings, owner)
            if not dispatch or not sid.startswith(f"schedule/{owner}/flow-{dispatch}-"):
                return Response(200, pages.confirm_turn_on(settings, owner, sid, form))
            if not backlog.has_tracker(settings, owner):  # nothing it could start: what the Backlog itself says
                return Response(200, backlog_pages.no_tracker_page(settings, owner))
            try:
                queue = backlog.dispatch_queue(settings, owner)
            except ops.OpError as e:
                return Response(409, pages.error_page(settings, "Dispatch", str(e), backlog_pages.settings_url(owner)))
            return Response(200, backlog_pages.confirm_dispatch_on(settings, queue, owner, sid, form))
        if action == "flow-run":
            if "flow" in args:  # the Overview's picker: one value, <project>/<process> (a project id holds a slash)
                args = {**args, "project": args["flow"].rpartition("/")[0], "process": args["flow"].rpartition("/")[2]}
            try:
                view = self.flow(settings, args.get("project", ""), args.get("process", ""))
            except ops.OpError as e:
                return Response(404, pages.error_page(settings, "Run", str(e), "/projects"))
            return Response(200, pages.confirm_flow_run(settings, view.project_id, view.process, form,
                                                        args.get("schedule", "")))
        if action == "flow-stop":
            try:
                said = ops.stop_preview(settings, args.get("run", ""))
            except ops.OpError as e:
                return Response(409, pages.error_page(settings, "Stop", str(e), "/runs"))
            return Response(200, pages.confirm_stop_run(settings, said, form, pages.run_url_of(
                said["project"], said["flow"], said["run"])))
        if action == "flow-resume":
            try:
                said = ops.resume_preview(settings, args.get("run", ""))
            except ops.OpError as e:
                return Response(409, pages.error_page(settings, "Resume", str(e), "/runs"))
            return Response(200, pages.confirm_resume_run(settings, said, form, pages.run_url_of(
                said["project"], said["flow"], said["run"])))
        if action == "remove-repo":
            entry = args.get("entry", "")
            if entry not in settings.repos:
                return Response(404, pages.message_page(settings, "Not found", "That is not one of the engine's repos."))
            return Response(200, pages.confirm_remove_repo(settings, self.live(settings), entry, form))
        if action == "template-override":
            return Response(200, pages.confirm_template_override(settings, args.get("project", ""), args.get("name", ""),
                                                                 form))
        if action == "sdlc-init":
            project_id = args.get("project", "")
            values = {k: args.get(k, "").strip() for k in ("process", "name", "steps")}
            try:
                process = ops.preview_flow(settings, project_id, values["process"], values["name"], values["steps"])
            except ops.OpError as e:
                back = "/setup?" + urlencode({"project": project_id, **values})
                return Response(409, pages.error_page(settings, "Add a flow", str(e), back))
            return Response(200, pages.confirm_setup(settings, project_id, values, process, form))
        if action == "draft-publish":
            try:
                view = self.flow(settings, args.get("project", ""), args.get("process", ""))
                shown = ops.draft_preview(settings, view.project_id, view.process)
            except ops.OpError as e:
                return Response(409, pages.error_page(settings, "Review", str(e), "/projects"))
            fields = {"project": view.project_id, "process": view.process}
            return Response(200, pages.confirm_flow_change(settings, view, "", shown, fields, form, "draft-publish"))
        if action == "flow-change":
            try:
                view = self.flow(settings, args.get("project", ""), args.get("process", ""))
            except ops.OpError as e:
                return Response(404, pages.error_page(settings, "Change", str(e), "/projects"))
            step = args.get("step", "")
            back = pages.flow_url(view.project_id, view.process) + (f"#step-{step}" if step else "")
            try:
                shown = ops.preview_change(settings, view.project_id, view.process, step, args)
            except ops.OpError as e:
                return Response(409, pages.error_page(settings, "Change", str(e), back))
            fields = {k: v for k, v in args.items() if k not in ("action", "form", "confirmed")}
            return Response(200, pages.confirm_flow_change(settings, view, step, shown, fields, form))
        if action == "ci-settings":
            name = args.get("project", "")
            fields = {k: v for k, v in args.items() if k not in ("action", "project", "form", "confirmed")}
            back = ci_pages.ci_url(name) + "#settings"
            try:
                rows = ops.ci_settings_preview(settings, name, fields)
            except ops.OpError as e:
                return Response(409, pages.error_page(settings, "CI settings", str(e), back))
            if not rows:
                return Response(200, pages.message_page(settings, "Nothing to change",
                                                        "The form matches the project's [ci]; nothing was saved.", back))
            return Response(200, ci_pages.confirm_ci_settings(settings, name, rows, fields, form))
        if action == "ci-use":
            name = args.get("project", "")
            if name not in {n for _, n in ops.ci_projects(settings)}:
                return Response(404, pages.message_page(settings, "Not found", "That is not one of the engine's repos."))
            return Response(200, ci_pages.confirm_ci_use(settings, name, self.readings.of("ci.snapshot").peek(name).value,
                                                         args.get("order", ""), form))
        if action == "act":
            project_id = args.get("project", "")
            back = act_pages.default_back(project_id, args)  # the target's page (sfactory/targets.py), or where from
            try:
                made = actions.plan(settings, project_id, args.get("act", ""), api.subject_of(args),
                                    args.get("flow", ""), {k[3:]: v for k, v in args.items() if k.startswith("in.")})
            except (ops.OpError, api.Refused) as e:
                return Response(409, pages.error_page(settings, "Not possible", str(e), back))
            return Response(200, act_pages.confirm_act(settings, made, form, act_pages.act_back(made, back)))
        if action == "tasks-settings":
            project_id = args.get("project", "")
            fields = {k: v for k, v in args.items() if k not in ("action", "project", "form", "confirmed")}
            try:
                before, after, changes = backlog.settings_preview(settings, project_id, fields)
            except ops.OpError as e:
                return Response(409, pages.error_page(settings, "Tasks settings", str(e),
                                                      backlog_pages.settings_url(project_id)))
            return Response(200, backlog_pages.confirm_settings(settings, project_id, before, after, changes, fields,
                                                                 form))
        if action == "practice-set":
            fields = {k: v for k, v in args.items() if k not in ("action", "form", "confirmed")}
            back = review_pages.review_url(fields.get("project", ""))
            try:
                shown = api.perform(api.ACTIONS[action], api.Ctx(settings, "desk",
                                    lambda op: self.on_engine(settings, op), None, self.readings), fields, preview=True)
            except api.Refused as e:
                return Response(409, pages.error_page(settings, "Practice", str(e), back))
            return Response(200, pages.confirm_preview(settings, api.ACTIONS[action].says, action, shown, fields,
                                                       form, back))
        if action == "user-set":
            fields = {k: v for k, v in args.items() if k not in ("action", "form", "confirmed")}
            back = "/fleet#yours" if fields.get("page") == "fleet" else "/costs#yours"
            try:
                shown = api.perform(api.ACTIONS[action], api.Ctx(settings, "desk",
                                    lambda op: self.on_engine(settings, op), None, self.readings),
                                    {k: v for k, v in fields.items() if k != "page"}, preview=True)
            except api.Refused as e:
                return Response(409, pages.error_page(settings, "Your settings", str(e), back))
            return Response(200, pages.confirm_preview(settings, api.ACTIONS[action].says, action, shown, fields,
                                                       form, back))
        if action == "at-once-set":
            fields = {k: v for k, v in args.items() if k not in ("action", "form", "confirmed")}
            try:
                shown = api.perform(api.ACTIONS[action], api.Ctx(settings, "desk", lambda op: self.on_engine(settings, op),
                                                                 None, self.readings), fields, preview=True)
            except api.Refused as e:
                if e.code == "nothing":
                    return Response(200, pages.message_page(settings, "Nothing to change",
                                                            "Set a count, or empty one, first.", "/engine#at-once"))
                return Response(e.status, pages.error_page(settings, "How many at once", str(e), "/engine#at-once"))
            return Response(200, pages.confirm_preview(settings, api.ACTIONS[action].says, action, shown, fields, form,
                                                       "/engine#at-once"))
        if action in ("settings-set", "engine-set", "feed-set"):
            fields = {k: v for k, v in args.items() if k not in ("action", "form", "confirmed")}
            back = settings_pages.settings_url(fields.get("project", "")) if action == "settings-set" else "/engine"
            try:
                shown = api.perform(api.ACTIONS[action], api.Ctx(settings, "desk",
                                    lambda op: self.on_engine(settings, op), None, self.readings), fields, preview=True)
            except api.Refused as e:
                return Response(409, pages.error_page(settings, "Settings", str(e), back))
            return Response(200, pages.confirm_preview(settings, api.ACTIONS[action].says, action, shown, fields,
                                                       form, back))
        if action == "flow-projects":
            fields = {k: v for k, v in args.items() if k not in ("action", "form", "confirmed")}
            back = act_pages.default_back("", fields)
            try:
                shown = api.perform(api.ACTIONS[action], api.Ctx(settings, "desk",
                                    lambda op: self.on_engine(settings, op), None, self.readings), fields, preview=True)
            except api.Refused as e:
                if e.code == "nothing":  # the picker sent as it was read: said, as an unchanged settings form is
                    return Response(200, pages.message_page(settings, "Nothing to change",
                                                            "Tick, untick or set something first.", back))
                return Response(409, pages.error_page(settings, "Not possible", str(e), back))
            except ops.OpError as e:
                return Response(409, pages.error_page(settings, "Not possible", str(e), back))
            return Response(200, pages.confirm_preview(settings, api.ACTIONS[action].says, action, shown, fields,
                                                       form, back))
        if action.startswith("production-") or action == "deploy-source-set":  # its own preview, first
            prod_action = api.ACTIONS[action]
            fields = {k: v for k, v in args.items() if k not in ("action", "form", "confirmed")}
            back = pages.production_url(fields["project"]) if fields.get("project") else "/production"
            try:
                shown = api.perform(prod_action, api.Ctx(settings, "desk", lambda op: self.on_engine(settings, op),
                                                 None, self.readings), fields, preview=True)
            except api.Refused as e:
                return Response(e.status, pages.error_page(settings, "Production", str(e), back))
            for c in shown.get("changes", []) if isinstance(shown, dict) else []:  # what the yes was given to
                if isinstance(c, dict) and "field" in c:
                    fields[f"was.{c['field']}"] = c["was"]
            return Response(200, pages.confirm_preview(settings, prod_action.says, action, shown, fields, form, back))
        if action == "fleet-remove":
            machine = registry.get(settings, args.get("machine", ""))
            if machine is None or machine.control_plane:
                return Response(404, pages.message_page(settings, "Not found", "No such machine to remove."))
            body = (f"<p><strong>{pages.e(machine.label)}</strong> (<code>{pages.e(machine.id)}</code>) leaves the "
                    "fleet: its token stops working at once, and its reports stop being shown. It can join again "
                    "with a new code.</p>")
            return Response(200, pages.confirm_page(settings, f"Remove {machine.label}?", body, "fleet-remove",
                                                    {"machine": machine.id}, "Remove the machine", form, "/fleet"))
        if action == "deploy":
            plan = ops.deploy_plan(settings)
            reason = ("there is no deploy source to read yet (factory engine deploy-source)" if plan is None else plan.refusal)
            if plan is None or reason:
                return Response(409, pages.error_page(settings, "Deploy", reason, "/engine"))
            return Response(200, pages.confirm_deploy(settings, plan, form))
        return Response(404, pages.message_page(settings, "Not found", "The desk has no such change."))

    def post(self, path: str, form: dict[str, str], settings: EngineSettings, back: str = "/",
             local: bool = False) -> Response:
        """A change, then a redirect to the page that reads it back (post-redirect-get). A refusal or an engine that
        can't be reached is a page with the reason and a way back to the page it was sent from, never a
        traceback; an answer refused on a decision's page is that page again, with the words as they were typed.
        `local`: the request came from this machine (a discussion opens in front of the person)."""
        shown = self.framed(settings)
        action = path.removeprefix("/act/") if path.startswith("/act/") else ""
        if action not in pages.ACTIONS:
            return Response(404, pages.message_page(shown, "Not found", "The desk has no such change."))
        fields = {k: v for k, v in form.items() if k not in ("form", "confirmed")}
        if action in pages.CONFIRM and form.get("confirmed") != "yes":
            return Response(303, "", headers={"Location": pages.confirm_url(action, fields)})
        if action == "fleet-code":  # the code is shown once, on this page: never in a URL or the browser's history
            try:
                code = api.perform(api.ACTIONS["fleet-code"], api.Ctx(settings, "desk", lambda op: self.on_engine(settings, op)),
                                                     fields)
            except api.Refused as e:
                return Response(409, pages.error_page(shown, "Fleet", str(e), "/fleet"))
            return Response(200, pages.fleet_page(shown, ops.fleet(settings), form.get("form", ""), time.time(), code),
                            headers={"Cache-Control": "no-store"})
        try:
            location = self.act(action, fields, settings, local)
            if action == "reading-again":  # tried again where the person was
                location = back
        except ops.OpError as e:
            if action == "answer" and ("approve_note" in fields or back.startswith("/decide?")):
                try:
                    decision = ops.decision_brief(settings, fields.get("run", ""), fields.get("step", ""))
                except ops.OpError:
                    return Response(409, pages.error_page(shown, "Not done", str(e), back))
                typed = {k: fields.get(k, "") for k in ("note", "approve_note")}
                return Response(409, self.decide(shown, decision, form.get("form", ""), typed, str(e)))
            if action == "draft-add" and fields.get("project") and fields.get("process"):
                # back into the panel it came from, with the reason (kept here once, never read from a URL)
                key = (fields["project"], fields["process"], fields.get("step", ""))
                with self._flows_lock:
                    self._refused[key] = str(e)
                step = fields.get("step", "")
                return Response(303, "", headers={"Location": pages.flow_url(fields["project"], fields["process"]) + "&"
                                                  + urlencode({"done": "refused", "step": step})
                                                  + (f"#step-{step}" if step else "")})
            return Response(409, pages.error_page(shown, "Not done", str(e), back))
        except EngineDown as e:
            return Response(503, pages.error_page(shown, "Not done", str(e), back))
        except TimeoutError as e:
            return Response(504, pages.error_page(shown, "Not done", f"{_short(e)}; it may still finish — reload "
                                                                        "the page to see", back))
        except Exception as e:  # noqa: BLE001 — a bug or a broken file: the reason, never a traceback
            return Response(500, pages.error_page(shown, "Not done", _short(e), back))
        return Response(303, "", headers={"Location": location})

    def yours(self, settings: EngineSettings, sections: tuple[str, ...], form: str, page: str, done: str) -> str:
        """The person's own settings this page holds, from the `user-settings` read (the API's and the CLI's)."""
        said = pages.notice("done", "Done", "Your settings are changed.") if done == "user-set" else ""
        try:
            read = api.perform(api.READS["user-settings"], api.Ctx(settings, "desk",
                               lambda op: self.on_engine(settings, op), None, self.readings), {})
        except (ops.OpError, api.Refused) as e:
            return pages.part("Your settings", pages.alert("failed", "Not read", pages.e(str(e))))
        return said + user_pages.user_part(read, sections, form, page)

    def act(self, action: str, fields: dict[str, str], settings: EngineSettings, local: bool = False) -> str:
        """Make the change through the one table of actions (engine/api.py, as the API and the CLI do), logged as the
        desk's; where to go next. `local`: the request came from this machine."""
        entry = api.ACTIONS.get(action)
        if entry is None:
            raise ops.OpError(f"no such change: {action}")
        given = changed_only(fields) if action == "act" else dict(fields)
        then = given.pop("then", "") if action in ("answer", "discuss") else ""
        to = given.pop("to", "") if action in ("pause", "resume") else ""
        page = given.pop("page", "") if action == "user-set" else ""
        keep = dict(parse_qsl(given.pop("keep", ""))) if action in ("answer", "discuss") else {}
        if action == "answer":
            given = answer_words(given)
        ctx = api.Ctx(settings, "desk", lambda op: self.on_engine(settings, op), readings=self.readings.answering(),
                      local=local)
        try:
            result = api.perform(entry, ctx, given)
        except api.Refused as e:
            raise ops.OpError(str(e)) from e
        self.readings.changed()
        if to == "backlog":
            return backlog_pages.backlog_url(_schedule_owner(settings, given["schedule"]), {"done": action})
        if action == "user-set":
            return ("/fleet" if page == "fleet" else "/costs") + "?" + urlencode({"done": action}) + "#yours"
        where = self.after(action, given, result, settings)
        keep = {k: v for k, v in keep.items() if k in dict(inbox_pages.FILTERS)} | ({"open": then} if then else {})
        return where + "&" + urlencode(keep) if keep else where

    def after(self, action: str, f: dict[str, str], result: Any, settings: EngineSettings) -> str:
        """Where the Desk goes once a change is made, with what to read again behind the pages."""
        project, process, step = f.get("project", ""), f.get("process", ""), f.get("step", "")
        if action in ("spend-on", "spend-off"):
            return "/?done=spend"
        if action == "deploy-source-set":
            return "/production?" + urlencode({"done": "deploy-source"})
        if action == "at-once-set":
            return "/engine?" + urlencode({"done": "at-once"}) + "#at-once"
        if action in ("engine-set", "feed-set"):
            return "/engine?" + urlencode({"done": action})
        if action in ("pause", "resume"):
            sid = f.get("schedule", "")
            owner = _schedule_owner(settings, sid)
            flow = sid[len(f"schedule/{owner}/flow-"):].rpartition("-")[0]
            return pages.flow_url(owner, flow) + "&" + urlencode({"done": action})
        if action == "flow-run":
            return "/runs?" + urlencode({"done": "flow-run"})
        if action in ("flow-stop", "flow-resume"):
            return pages.run_url_of(result["project"], result["flow"], result["run"])
        if action == "add-repo":
            return "/projects?" + urlencode({"done": "add-repo", "about": result.project}) + "#" + pages.anchor(result.project)
        if action == "remove-repo":
            return "/projects?" + urlencode({"done": "remove-repo", "entry": result.entry, "about": result.project})
        if action == "settings-set":
            return settings_pages.settings_url(project, {"done": "settings-set", "workflow": result["workflow"]})
        if action == "practice-set":
            return review_pages.review_url(project, {"done": "practice-set", "workflow": result["workflow"]}) + \
                "#practices"
        if action == "ci-settings":
            return ci_pages.ci_url(project) + "&" + urlencode({"done": "ci-settings", "workflow": result["workflow"]}) \
                + "#settings"
        if action in ("ci-use", "ci-tick"):
            self.readings.of("ci.snapshot").reread(project, partial(ops.ci_snapshot, settings, project))
            return ci_pages.ci_url(project) + "&" + urlencode({"done": action})
        if action == "deploy":
            return pages.deploy_url(result.deploy_id)
        if action == "answer":
            return pages.INBOX + "?" + urlencode({"done": "answer", "run": f.get("run", ""), "step": step,
                                                  "outcome": f.get("outcome", "")})
        if action == "discuss":  # its notice is kept here (the command is never read back from a URL)
            with self._flows_lock:
                self._discussed[f.get("run", "")] = dict(result)
            return pages.INBOX + "?" + urlencode({"done": "discuss", "run": f.get("run", "")})
        if action == "sdlc-init":
            self.github.forget(ops.repo_root(settings, project))
            return "/projects?" + urlencode({"done": "sdlc-init", "project": project, "process": process.strip(),
                                             "pr": result["url"]}) + "#" + pages.anchor(project)
        if action == "template-override":
            self.github.forget(ops.repo_root(settings, project))
            return pages.templates_url(project) + "&" + urlencode({"done": "template-override", "name": f.get("name", ""),
                                                                   "workflow": result["workflow"]})
        if action == "trust-stop":
            return pages.flow_url(project, process) + "&" + urlencode({"done": "trust-stop", "step": step})
        if action == "flow-projects":
            for made in result:
                self.github.forget(ops.repo_root(settings, made.plan.project))
            what = f"{len(result)} project{'' if len(result) == 1 else 's'} to change"
            return act_pages.with_query(act_pages.default_back("", f), {"done": "act", "what": what})
        back = pages.flow_url(project, process)
        if action == "draft-add":
            return back + "&" + urlencode({"done": "draft", "step": step}) + (
                f"#step-{step}" if step and f.get("op") != "remove" else "")
        if action in ("draft-publish", "flow-change"):
            self.github.forget(ops.repo_root(settings, project))
            done = {"done": "flow-change", "pr": result["url"]} | ({"step": step} if action == "flow-change" else {})
            return back + "&" + urlencode(done)
        if action == "act":
            p = result.plan
            if p.action.startswith("flow."):
                self.github.forget(ops.repo_root(settings, p.project))
            where = result.destination  # what the action started; a form that asks to open it (`open=run`) goes there
            if where is not None and f.get("open") == "run":
                return pages.run_url_of(where["project"], where["flow"], where["run"])
            back = act_pages.act_back(p, f.get("back", ""))
            what = p.action_name + (f" {factory_targets.BY_KEY[p.target].display(p.subject)}" if p.subject else "")
            done = {"done": "act", "flow_name": p.flow_name, "what": what} | ({"asks": "1"} if p.spends else {})
            return act_pages.with_query(back, done)  # never waits on the run: the page shows it as it goes
        if action == "task-sync":
            back = backlog_pages.settings_url(project) if f.get("full") else backlog_pages.backlog_url(project)
            read = {} if ": reading " in str(result) else {"read": "1"}
            return back + "&" + urlencode({"done": "task-sync", **read})
        if action == "tasks-settings":
            self.github.forget(ops.repo_root(settings, project))
            return backlog_pages.settings_url(project) + "&" + urlencode({"done": "tasks-settings",
                                                                          "workflow": result["workflow"]})
        if action.startswith("production-"):
            for kind in ("deploy.record", "deploy.paused", "rollout.run"):
                for key in [k for k in self.readings.of(kind).keys() if isinstance(k, tuple) and k[0] == project]:
                    self.readings.of(kind).forget(key)  # read again: the next page shows what it did
            self.readings.of("production").forget("all")  # the next page composes the view again, from what it changed
            done = {"done": action} | ({"workflow": result["workflow"]} if action == "production-settings" else {})
            return pages.production_url(project) + "&" + urlencode(done)
        if action in ("fleet-set", "fleet-remove"):
            return "/fleet?" + urlencode({"done": action})
        return back

    def api(self, req: Request, settings: EngineSettings) -> Response:
        """/api/v1: the reads and actions of engine/api.py, JSON in and out, with a bearer token's scope."""
        def answer(status: int, text: str, headers: dict[str, str] | None = None) -> Response:
            return Response(status, text, "application/json; charset=utf-8", headers or {})

        def refused_json(e: api.Refused) -> Response:
            return answer(e.status, api.error_json(e))

        parts = urlsplit(req.target)
        if req.method == "GET" and parts.path.rstrip("/") == f"{API_ROOT}/health":  # what a probe reads: no token
            # read now, never the kept page read: a probe (production.down, a rollout's soak) must see a down engine
            doc = engine_health.document(engine_health.vitals(self._live_read(settings).value))  # facts, never data
            return answer(200, json.dumps(doc))
        if req.method == "POST" and parts.path.startswith(f"{API_ROOT}/hooks/"):  # the signature is its proof
            try:
                got = self.on_engine(settings, lambda client: hooks.receive(
                    client, settings, parts.path.removeprefix(f"{API_ROOT}/hooks/").strip("/"), req.headers, req.body))
            except (EngineDown, TimeoutError) as e:  # not an answer a provider should take as delivered: it retries
                return refused_json(api.Refused(str(e) or "the engine took too long to answer", 503, "engine-down"))
            if "data" in got.body:
                return answer(got.status, api.body_json(got.body["data"]))
            return refused_json(api.Refused(got.body["error"]["message"], got.status, got.body["error"]["code"]))
        if req.method == "POST" and parts.path.rstrip("/") == f"{API_ROOT}/machines/join":  # the code is its proof
            try:
                asked = json.loads(req.body or b"{}")
                if not isinstance(asked, dict):
                    raise ValueError
            except ValueError:
                return refused_json(api.Refused("the body must be a JSON object"))
            try:
                return answer(200, api.body_json(api.join(settings, asked)))
            except api.Refused as e:
                return refused_json(e)
        if req.method not in ("GET", "POST"):
            return answer(405, api.error_json(api.Refused("only GET (a read) and POST (an action)", 405,
                                                          "method-not-allowed")), {"Allow": "GET, POST"})
        auth = (req.authorization or "").strip()
        who = tokens.check(settings, auth[7:].strip()) if auth.lower().startswith("bearer ") else None
        if who is None and auth:
            return answer(401, api.error_json(api.Refused("this token is not taken: revoked, or not this control "
                                                          "plane's (factory engine token list)", 401, "unauthorized")),
                          {"WWW-Authenticate": "Bearer"})
        if who is None:
            return answer(401, api.error_json(api.Refused("a token is needed: Authorization: Bearer <token> "
                                                          "(factory engine token new NAME)", 401, "unauthorized")),
                          {"WWW-Authenticate": "Bearer"})
        parts = urlsplit(req.target)
        found = api.match(req.method, unquote(parts.path[len(API_ROOT):]) or "/")
        if found is None:
            return refused_json(api.Refused(f"no {req.method} {parts.path} here (GET {API_ROOT}/ lists them)", 404,
                                            "not-found"))
        entry, values, preview = found
        needs: api.Scope = "read" if preview or isinstance(entry, api.Read) else entry.scope
        if not api.allowed(who.scope, needs):  # type: ignore[arg-type]
            return refused_json(api.Refused(f"this token may {who.scope}; this needs {needs}", 403, "forbidden"))
        fields = {k: v[-1] for k, v in parse_qs(parts.query).items()} | values
        sent: dict[str, Any] = {}
        if req.method == "POST" and req.body:
            try:
                sent = json.loads(req.body)
            except ValueError:
                return refused_json(api.Refused("the body must be a JSON object"))
            if not isinstance(sent, dict):
                return refused_json(api.Refused("the body must be a JSON object"))
            try:
                fields = api.fields_of(sent) | values
            except api.Refused as e:
                return refused_json(e)
        key = (req.idempotency_key or "").strip()[:200]
        acting = isinstance(entry, api.Action) and not preview and entry.keeps_answer
        if acting and key:
            asked = hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()
            try:
                before = tokens.claim(settings, who.name, key, entry.name, asked)
            except tokens.InProgress as e:
                return refused_json(api.Refused(str(e), 409, "in-progress"))
            except tokens.TokenError as e:
                return refused_json(api.Refused(str(e), 409, "conflict"))
            if before is not None:
                return answer(before[0], before[1], {"Idempotent-Replay": "true"})
        ctx = api.Ctx(settings, f"token:{who.name}", lambda op: self.on_engine(settings, op), sent, self.readings.answering(),
                      person=who.person)
        try:
            status, text = 200, api.body_json(api.run(entry, ctx, fields, preview))
            if acting:
                self.readings.changed(wait=False)  # a flow's or an agent's change: a person's page doesn't wait for it
        except api.Refused as e:
            status, text = e.status, api.error_json(e)
        except EngineDown as e:
            status, text = 503, api.error_json(api.Refused(str(e), 503, "engine-down"))
        except TimeoutError:
            status, text = 504, api.error_json(api.Refused("the engine took too long to answer; try again", 504,
                                                           "timeout"))
        except Exception as e:  # noqa: BLE001 — a bug: said in words, never a traceback; the log has its kind
            sys.stderr.write(f"factory desk: api {entry.name} failed: {type(e).__name__}\n")
            status, text = 500, api.error_json(api.Refused("this failed in the Desk; see its log", 500, "failed"))
        if acting and key:
            tokens.settle(settings, who.name, key, status, text)
        return answer(status, text)

    def kept(self, args: dict[str, str], settings: EngineSettings) -> Response:
        """A file a step kept, found from its run's record (a name the record lists), never from a client path.
        Text shows as text; a page or a picture is served as it is, sandboxed: no script, no form, no network."""
        run = runlog.get(args.get("run", "")) if 0 < len(args.get("run", "")) <= 200 else None
        seq = args.get("seq", "")
        path = outputs.kept_file(run.id, int(seq), args.get("name", "")) if run and seq.isdigit() else None
        if run is None or path is None:
            return Response(404, pages.message_page(settings, "Not found", "No such kept file."))
        back = pages.run_url_of(run.project, run.process, run.id)
        return self.shown_file(settings, run, args.get("name", ""), path.read_bytes(), back, kept=path)

    def changed(self, args: dict[str, str], settings: EngineSettings) -> Response:
        """A document, page or picture a run wrote in the repo, as it is at the run's head commit, found from the run's
        record (a path it lists), never from a client path."""
        run = runlog.get(args.get("run", "")) if 0 < len(args.get("run", "")) <= 200 else None
        data = factory_brief.changed_file(run, args.get("path", "")) if run else None
        if run is None or data is None:
            return Response(404, pages.message_page(settings, "Not found", "No such file in this run's changes."))
        return self.shown_file(settings, run, args["path"], data, pages.decide_url(run.id, run.open_step.step)
                               if run.open_step else pages.run_url_of(run.project, run.process, run.id))

    @staticmethod
    def shown_file(settings: EngineSettings, run: Any, name: str, whole: bytes, back: str,
                   kept: Path | None = None) -> Response:
        """A file of a run as the Desk shows it: a page or a picture sandboxed (no script, no form, no network); text as
        a page of text with a way back. A page a step kept (`kept`: its file) has the pictures beside it inlined and
        may open its links."""
        suffix = Path(name).suffix.lower()
        kind = KEPT_TYPES.get(suffix)
        if kind and kept is not None and suffix in keptpage.PAGES:
            return Response(200, keptpage.shown(kept), kind, dict(keptpage.HEADERS))
        if kind:
            return Response(200, whole, kind, dict(keptpage.STRICT))
        return Response(200, pages.text_page(settings, f"{run.process} · {name}", back, whole.decode(errors="replace"),
                                             "", markdown=suffix == ".md"))

    def log(self, run_id: str, settings: EngineSettings) -> Response:
        """An engine flow run's agent log, found from its run in the run log, never from a client path."""
        run = runlog.get(run_id) if 0 < len(run_id) <= 200 else None
        if run is None or run.executor != "engine":
            return Response(404, pages.message_page(settings, "Not found", "No such engine run."))
        ref = FlowRef(repo=run.root, project_id=run.project, process=run.process)
        file, within = Path(flow_acts.flow_paths(settings, ref, run.id).log), settings.state / "logs"
        back = pages.run_url_of(run.project, run.process, run.id)
        heading = f"{run.project} · {run.process} · log of {run.subject or run.id}"
        # under the state's logs (a name from a repo's config could hold `..`), and no symlink leading out
        if not file.is_file() or not file.resolve().is_relative_to(within.resolve()):
            return Response(200, pages.text_page(settings, heading, back, "", "This run wrote no log: a run that "
                                                 "stops before its first agent session writes none."))
        return Response(200, pages.text_page(settings, heading, back, file.read_bytes().decode(errors="replace"), ""))


class Handler(BaseHTTPRequestHandler):
    desk: Desk
    server_version = "FactoryDesk"
    sys_version = ""
    # how long a connection's client may go silent, mid-request or idle between kept-alive requests, before its thread
    # is given back (StreamRequestHandler.timeout): a client that stopped sending says nothing to the server. The
    # engine's one liveness bound, heartbeat_timeout_seconds, set by make_server

    def _serve(self) -> None:
        port = cast(ThreadingHTTPServer, self.server).server_port
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= BODY_LIMIT:
            resp = refused(413, "Solo Desk: that request's body is not a form the desk takes.\n")
            self.close_connection = True
        else:
            body = self.rfile.read(length) if length else b""
            req = Request(self.command, self.path, self.headers.get("Host"), self.headers.get("Cookie"), port,
                          self.headers.get("Origin"), body, self.headers.get("Authorization"),
                          self.headers.get("Idempotency-Key"), self.headers.get("Referer"),
                          {k.lower(): v for k, v in self.headers.items()})
            try:
                resp = self.desk.handle(req)
            except Exception as e:  # noqa: BLE001 — a bug in a page: a short error, never a dead server
                resp = refused(500, f"Solo Desk: this page failed: {_short(e)}\n")
        body = resp.body if isinstance(resp.body, bytes) else resp.body.encode()
        if self.command == "GET" and resp.status == HTTPStatus.OK and resp.content_type.startswith("text/html"):
            tag = '"' + hashlib.sha256(body).hexdigest()[:20] + '"'  # a live region asks again: unchanged costs nothing
            resp.headers["ETag"] = tag
            if self.headers.get("If-None-Match") == tag:
                resp, body = Response(304, b"", resp.content_type, {"ETag": tag}), b""
        self.send_response(resp.status)
        sized = {} if resp.status == HTTPStatus.NOT_MODIFIED else {"Content-Type": resp.content_type,
                                                                   "Content-Length": str(len(body))}
        for key, value in {**HEADERS, **resp.headers, **sized}.items():
            self.send_header(key, value)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the browser went elsewhere before the page arrived: nothing to tell anyone

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _serve

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        """Only failures, and never the query (a first visit carries the token)."""
        if str(code).isdigit() and int(code) >= HTTPStatus.INTERNAL_SERVER_ERROR:
            sys.stderr.write(f"factory desk: {self.command} {urlsplit(self.path).path} {code}\n")

    def log_message(self, format: str, *args: Any) -> None:
        """Errors (log_error) only; anything that could quote the request line has its token blanked."""
        sys.stderr.write("factory desk: " + SECRET.sub(r"\1…", format % args) + "\n")


def make_server(desk: Desk, port: int, host: str = "127.0.0.1") -> ThreadingHTTPServer:
    handler = type("DeskHandler", (Handler,), {"desk": desk,
                                               "timeout": float(desk.load_settings().heartbeat_timeout_seconds)})
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server
