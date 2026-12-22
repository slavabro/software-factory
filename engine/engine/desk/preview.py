"""`python -m engine.desk.preview --port N`: `/design` and the sample pages (`/sample/<page>`, desk/samples.py), on
loopback, with no engine, settings or token, for `[look] serve`. It shows sample data only and takes no changes."""

from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

from engine import ops
from engine.factory import report_page
from engine.desk import assets, design_page, pages, samples
from engine.desk.pages import mark

SAMPLES = ops.FrameState(("acme/shop", "acme/site"), (("acme/shop", 1),))  # so the frame is seen whole
STATUS = "".join(f'<a href="/design">{mark(k, w)}</a>' for k, w in (
    ("waiting", "1 waits for you"), ("paused", "Runs off"), ("degraded", "Degraded")))  # the fullest top bar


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
    if url.path == "/kept":  # the page a sample frames (the decide page's report): the sample report, whatever it names
        return samples.report(), "text/html"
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
