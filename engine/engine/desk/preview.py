"""`python -m engine.desk.preview --port N`: `/design` and `/inbox`, on loopback, with no engine, settings or token,
for `[look] serve`. It shows sample data only and takes no changes."""

from __future__ import annotations

import argparse
from typing import Any
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

from factory_runtime.support.core import model

from engine import ops
from engine.desk import assets, design_page, inbox_pages, pages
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


def _line(id: int, kind: str, summary: str, tried: str, data: dict[str, str], **kw: Any) -> service.Line:
    case = model.Case(id, "acme/shop", f"k{id}", kind, summary, AT, AT, data=data, **kw)
    return service.Line(case, tried, "ask" if case.waiting_on == model.PERSON else "", False, True, "")


SUPPORT = (service.Board("acme/shop", True, (), (
    _line(1, "run", "The run qa-9 of QA failed at its test step: the engine was restarted", "resume the run",
          {"run": "qa-9", "flow": "qa"}, state=model.HANDLING, run="support-3", count=2),
    _line(2, "ci", "CI failed on main: lint", "run CI again", {"url": "https://example.com/acme/shop/actions/5"},
          state=model.WAITING, waiting_on=model.VERIFY, since=AT, until="2026-11-18T14:01:00+00:00"),
    _line(3, "pr", "Pull request 41 on factory/flow-feature-delivery/feature-delivery-20261118-090000-abcd conflicts "
          "with main", "nothing yet", {"url": "https://example.com/acme/shop/pull/41"},
          state=model.WAITING, waiting_on=model.PERSON, run="support-4", since=AT)),
    tuple((o, o.default) for o in catalog.OPERATIONS)),)


def _inbox() -> str:
    """The Inbox with one decision and the open support cases in each state, the operations under them."""
    settings = pages.framed(EngineSettings(time_zone="UTC"), SAMPLES)
    return inbox_pages.inbox_page(settings, [DECISION], [], "preview", support=SUPPORT)


def answer(target: str) -> tuple[str, str] | None:
    """(body, content type) of an address, or None."""
    url = urlsplit(target)
    if url.path == "/desk.css":
        return assets.STYLE, "text/css"
    if url.path == "/desk.js":
        return assets.SCRIPT, "text/javascript"
    if url.path == "/inbox":
        return _inbox(), "text/html"
    if url.path not in ("/", "/design"):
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
        self.send_header("Content-Security-Policy", "default-src 'self'")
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
