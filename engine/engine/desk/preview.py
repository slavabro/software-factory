"""`python -m engine.desk.preview --port N`: `/design`, `/inbox`, the sample pages (`/sample/<page>`, desk/samples.py) and
each at the Desk's own path where it needs no query (`samples.ROUTES`, so `/` is the Overview), on
loopback, with no engine, settings or token, for `[look] serve`. It shows sample data only and takes no changes."""

from __future__ import annotations

import argparse
from typing import Any
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

from factory_runtime.support.core import model

from engine import ops
from engine.factory import report_page
from engine.desk import assets, design_page, inbox_pages, pages, samples
from engine.desk.pages import mark
from engine.settings import EngineSettings
from engine.support import catalog, service

SAMPLES = ops.FrameState(("acme/shop", "acme/site"), (("acme/shop", 1),))  # so the frame is seen whole
STATUS = "".join(f'<a href="/design">{mark(k, w)}</a>' for k, w in (
    ("waiting", "1 waits for you"), ("paused", "Runs off"), ("degraded", "Degraded")))  # the fullest top bar

AT = "2026-11-18T13:31:00+00:00"
DECISION = {"run": "feature-delivery-1", "project": "acme/shop", "process": "feature-delivery", "name": "Feature delivery",
            "target": "task", "subject": "12", "step": "approve", "step_name": "Approve the design",
            "outcomes": ["approved", "rejected"], "since": AT, "executor": "engine"}


def _line(id: int, kind: str, event: str, data: dict[str, str], tried: tuple[str, ...], **kw: Any) -> service.Line:
    """A sample case in the words the real code gives it: the catalog's sentence for its event, and how far support got
    by the operations `tried` in this round."""
    case = model.Case(id, "acme/shop", f"k{id}", kind, catalog.READS[kind]["says"](event, data), AT, AT, data=data, **kw)
    attempts = [model.Attempt(id, 0, model.L1, op, f"support-{id}", AT, model.DONE) for op in tried]
    return service.Line(case, model.handled(case, attempts), "ask" if case.waiting_on == model.PERSON else "", False,
                        True, "")


SUPPORT = (service.Board("acme/shop", True, (), (
    _line(1, "run", "run.failed", {"run": "qa-9", "flow": "qa", "subject": "9", "cause": "world"}, ("resume-run",),
          state=model.HANDLING, run="support-3", count=2),
    _line(2, "ci", "ci.failed", {"workflow": "lint", "branch": "main", "url": "https://example.com/acme/shop/actions/5"},
          ("rerun-ci",), state=model.WAITING, waiting_on=model.VERIFY, since=AT, until="2026-11-18T14:01:00+00:00"),
    _line(3, "pr", "pr.conflicted", {"pr": "41", "branch": "factory/flow-feature-delivery/feature-delivery-20261118-0900",
                                     "url": "https://example.com/acme/shop/pull/41"}, (),
          state=model.WAITING, waiting_on=model.PERSON, run="support-4", since=AT)),
    tuple((o, o.default) for o in catalog.OPERATIONS)),)


def _inbox() -> str:
    """The Inbox with one decision and the open support cases in each state, the operations under them."""
    settings = pages.framed(EngineSettings(time_zone="UTC"), SAMPLES)
    return inbox_pages.inbox_page(settings, [DECISION], [], "preview", support=SUPPORT)


def policy(target: str) -> str:
    """The Content-Security-Policy an address is sent with: the report page and the page it frames set their own (the
    template's script runs in a locked frame), as the Desk's `/report` and `/kept` do (server.py)."""
    path = urlsplit(target).path
    return report_page.HOST_CSP if path in ("/sample/report", "/kept") else "default-src 'self'"


def answer(target: str) -> tuple[str, str] | None:
    """(body, content type) of an address, or None."""
    url = urlsplit(target)
    if url.path == "/desk.css":
        return assets.STYLE, "text/css"
    if url.path == "/desk.js":
        return assets.SCRIPT, "text/javascript"
    if url.path.startswith("/sample/") and (page := samples.PAGES.get(url.path.removeprefix("/sample/"))):
        return page(), "text/html"
    if url.path in samples.ROUTES:
        return samples.PAGES[samples.ROUTES[url.path]](), "text/html"
    if url.path == "/kept":  # the page a sample frames (the decide page's report): the sample report, whatever it names
        return samples.report(), "text/html"
    if url.path == "/inbox":
        return _inbox(), "text/html"
    if url.path != "/design":
        return None
    args = dict(parse_qsl(url.query))
    main = design_page.head("Sample runs") + design_page.body(args)
    return pages.document("Sample runs", "", main, pages.sections(SAMPLES), STATUS), "text/html"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        found = answer(self.path)
        body = found[0].encode() if found else b"not found\n"
        self.send_response(200 if found else 404)
        self.send_header("Content-Type", f"{found[1] if found else 'text/plain'}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", policy(self.path))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


def server(port: int) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, required=True)
    server(ap.parse_args().port).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
