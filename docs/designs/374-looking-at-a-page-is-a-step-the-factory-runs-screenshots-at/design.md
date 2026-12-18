# #374: Looking at a page is a step the factory runs: screenshots at declared widths and colour schemes, outside the agent box

**Design:** awaiting review

## Description

A design can ask for "viewed at desk and phone width, in light and dark", but no step of a run can do it: headless Chrome
refuses to start in the agent's box, so Build records the criterion as "not met: blocked by the box" and Complete, which
counts what it cannot verify as not met, stops a run that Build and Verify had passed (found on #367). Every UI design
carries this criterion, so each would stall or be ticked on trust. This adds one generic flow step, `factory:look`, that
runs outside the box: it serves the branch's own app, drives a browser at the design's declared pages, widths and colour
schemes, and keeps the images and the facts about them as the step's output, which Complete reads and the person opens.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/hostos.py` | Modify | `BROWSERS` table per OS and `find_browser()`: the one place that knows where a browser lives |
| 2 | `plugins/factory/sfactory/config.py` | Modify | `Look` dataclass, `[look]` section (serve command, ready path, defaults) |
| 3 | `plugins/factory/sfactory/look/__init__.py` | Create | Package docstring: what a look is, the layers (spec, protocol, browser, run) |
| 4 | `plugins/factory/sfactory/look/spec.py` | Create | Reads a design's `## Looks` block into `Look` records; checks `look:ID` citations |
| 5 | `plugins/factory/sfactory/look/cdp.py` | Create | Stdlib WebSocket client and a Chrome DevTools Protocol client over a `Transport` port |
| 6 | `plugins/factory/sfactory/look/browser.py` | Create | Launches the browser headless with a fresh profile, returns its page's socket; stops it |
| 7 | `plugins/factory/sfactory/look/run.py` | Create | Serves the app, takes each look (`shoot`), writes `looks/*.png`, `looks.json`, `looks.md` |
| 8 | `plugins/factory/sfactory/look/cli.py` | Create | `factory look DESIGN [--check] [--browser]` |
| 9 | `plugins/factory/sfactory/cli.py` | Modify | Route `factory look` to `look.cli` |
| 10 | `plugins/factory/sdlc/blocks/look.toml` | Create | The script block `factory:look` |
| 11 | `plugins/factory/sdlc/flows/feature-delivery.json` | Modify | A `look` step after `verify`; Complete takes its `looks.md`; the merge approval shows it; the design step checks the `## Looks` block |
| 12 | `plugins/factory/sfactory/machine/tools.toml` | Modify | A `chrome` tool a machine installs (this is also the headless browser #245 asks for) |
| 13 | `plugins/factory/skills/design-task/SKILL.md` | Modify | A UI design writes a `## Looks` block and cites `look:ID` in its criteria |
| 14 | `plugins/factory/skills/data-presentation/SKILL.md` | Modify | The desk/phone/both-themes checks are asked for as looks, not as a manual step |
| 15 | `plugins/factory/skills/complete-feature/SKILL.md` | Modify | A `look:ID` criterion is met by the look step's evidence |
| 16 | `plugins/factory/skills/implement-feature/SKILL.md` | Modify | Build leaves `look:ID` criteria to the look step; it never records them "blocked by the box" |
| 17 | `docs/factory-toml.md` | Modify | The `[look]` section |
| 18 | `docs/factory-sdlc.md` | Modify | The `factory:look` block and its evidence |
| 19 | `tests/test_look_spec.py` | Create | The design reader and citation check |
| 20 | `tests/test_look_cdp.py` | Create | WebSocket framing against an in-process server; the protocol client |
| 21 | `tests/test_look_run.py` | Create | `shoot` and the run against a recorded exchange; outputs; failures |
| 22 | `tests/test_look_browser.py` | Create | One real-browser test (skipped without a browser), which also checks the recording has not drifted |
| 23 | `tests/fixtures/look/session.json` | Create | The recorded protocol exchange for one look |
| 24 | `tests/test_hostos.py` | Modify | `BROWSERS` contract: every OS has an entry; `find_browser` order and override |
| 25 | `tests/test_sdlc.py` | Modify | The shipped `feature-delivery` flow validates with the `look` step |

## Technical Design

### The shape

```
design.md  ## Looks (toml)  ─┐
.factory.toml [look]  ───────┤   factory:look (script step, outside the box, after verify)
                             ▼
   serve the branch's app on a spare port ──► browser (headless, own profile) ──► CDP over WebSocket
                                                       │ per page × width × scheme: emulate, navigate, wait, settle, measure, capture
                                                       ▼
   $FACTORY_OUT/looks/<id>-<width>-<scheme>.png  +  looks.json (facts)  +  looks.md (index, the step's `makes`)
                                                       │
        Complete reads looks.md (input) and opens the images ◄── criterion "… (look:ID)"
        the person opens the same files from the run page and in the merge approval
```

Layers, each with one duty: `spec` reads what was asked (pure text in, records out); `cdp` speaks the protocol over a
`Transport` port (the generic base: the same client runs over a socket in production and over a recording in tests);
`browser` owns the process; `run` orchestrates and writes the evidence; `cli` is the face. Nothing here names a project's
pages: the pages come from the design, the way to start the app from the project's `[look]`.

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Where it runs | A script step of the flow (`factory:look`), after `verify`, before `complete` | Script steps run outside the agent box (as the gate does), which is exactly what the box refuses; one mechanism, in every flow that takes the block |
| How a design names the check | A `## Looks` section holding a fenced `toml` block of `[[look]]` tables; an acceptance criterion cites `look:ID` | Machine-readable beside the prose; a criterion is met by the step's evidence by name, not by who ticked it. `factory look --check` rejects an unknown citation |
| Who declares the pages | The design (pages, widths, schemes, wait, settle); the project's `.factory.toml [look]` (how to start its app, default widths and schemes) | The factory never names a page; a project says once how its app starts |
| Driving the browser | Chrome DevTools Protocol, `Emulation.setDeviceMetricsOverride` and `Emulation.setEmulatedMedia`, one page target | What worked by hand; `--window-size` below ~500 px, `--force-dark-mode` and blink flags did not |
| WebSocket | A small stdlib client in `look/cdp.py` (handshake, masked text frames, ping, close) | `plugins/factory` is stdlib only (CLAUDE.md rule 2); about 80 lines, with its own framing tests; no dependency to install on every laptop |
| The browser | Whatever Chrome-family browser the machine has (`hostos.BROWSERS`, `[look] browser` overrides); installed by `factory machine setup` through a `chrome` tool | Same need as #245; one owner of where a browser is (rule 5 of the engineering rules, `hostos`) |
| Launching | `--headless=new --remote-debugging-port=0` with a fresh `--user-data-dir` per run; the port is read from `DevToolsActivePort` | A fresh profile cannot hit the "ProcessSingleton" refusal; port 0 cannot collide with a developer's Chrome |
| Colour scheme | `Emulation.setEmulatedMedia` `prefers-color-scheme`, then verified by `matchMedia` in the page; a mismatch fails the look | The earlier flags silently left the system's scheme; a shot in the wrong scheme must be an error, not an image |
| Catching a moving page | Wait for the look's `wait` selector (if any), then `settle_ms` (default 700) | A panel was caught sliding in when shot at once |
| Evidence | PNGs plus `looks.json` (per look: status, scheme applied, horizontal overflow, error count, ok) and `looks.md` (the index and a line per fact) | Facts a later step can check without a model; images for what only eyes judge. The step's `makes` is `looks.md`, so a step that ends without it fails |
| What fails a look | Page load error, HTTP status 400 or above, a `wait` selector that never appears, the scheme not applied | Overflow and console errors are facts shown, not failures: whether a wide table scrolls in its own box is a judgement for the criterion's wording |
| No looks declared | The step ends ok and says "no looks declared" | The block is in the main flow for every task; a task with no UI costs nothing |
| Setup problem (no browser, app never ready) | The step fails, naming the fix (`factory machine setup`, or the `[look] serve` line) | It is not the change's fault and not a pass |
| Mobile emulation | `mobile: false`, width and height as given, scale 1 | The layout at that width, as the person sees a narrow window; touch emulation is a later input if a design needs it |

### Code Examples

```python
# plugins/factory/sfactory/hostos.py  (add after TOOL_DIRS and find_tool)

# Where a Chrome-family browser lives: absolute paths (macOS apps) and command names (searched on PATH, then TOOL_DIRS),
# in the order tried. A new OS is one more entry. Looks (sfactory/look) and the machine's `chrome` tool use this.
BROWSERS: dict[str, list[str]] = {
    "darwin": ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
               "/Applications/Chromium.app/Contents/MacOS/Chromium",
               "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"],
    "linux": ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"],
}


def find_browser(override: str = "") -> str | None:
    """The browser to drive: `override` (a path or a command) when given, else the first of this OS's BROWSERS that exists;
    None when there is none."""
    for name in [override] if override else BROWSERS.get(PLATFORM, []):
        if os.path.isabs(name):
            if os.access(name, os.X_OK):
                return name
        elif found := find_tool(name):
            return found
    return None
```

```python
# plugins/factory/sfactory/config.py  (add beside Specs; register in SECTIONS, in the typed-section tuple of _check, and in parse)

@dataclass
class Look:
    """Looking at a page (docs/factory-toml.md [look]): how the project's own app is started so a flow step can look at it."""

    serve: str = ""  # a shell command that serves the checkout's app on the port in $PORT; empty: the project has none to look at
    ready: str = "/"  # the path that answers (status below 500) once the app is up
    start_seconds: int = 60  # how long the app may take to answer
    widths: list = field(default_factory=lambda: [1280, 390])  # the viewport widths a look takes unless the design names its own
    schemes: list = field(default_factory=lambda: ["light", "dark"])  # prefers-color-scheme values likewise
    settle_ms: int = 700  # the pause after load, so a sliding panel has stopped
    browser: str = ""  # a path or command, when the machine's usual Chrome-family browser is not the one to use


# SECTIONS gets:  "look": {f.name for f in fields(Look)},
# the typed-section tuple in _check gets:  ("look", Look()),
# Config gets:  look: Look = field(default_factory=Look)
# parse() copies raw.get("look", {}) onto cfg.look as it does for "specs" (setattr per key), after this check in _check:
#     look = raw.get("look", {})
#     bad = [w for w in look.get("widths", []) if not isinstance(w, int) or isinstance(w, bool) or not 200 <= w <= 4000]
#     if bad or not look.get("widths", [1]): raise ConfigError(f"{path}: look.widths must be whole pixels from 200 to 4000")
#     if set(look.get("schemes", ["light"])) - {"light", "dark"}: raise ConfigError(f"{path}: look.schemes are light or dark")
#     if not str(look.get("ready", "/")).startswith("/"): raise ConfigError(f"{path}: look.ready is a path starting with /")
```

```python
# plugins/factory/sfactory/look/__init__.py
"""Looking at a page is a step the factory runs (docs/factory-sdlc.md, `factory:look`). A design asks for looks (spec.py:
page, widths, colour schemes); this serves the project's own app, drives a browser over the DevTools Protocol (cdp.py,
browser.py) and keeps what it saw (run.py): images to read and facts to check. It runs in a flow step, outside the agent's
box, which cannot start a browser. Generic: no project's pages or paths are named here."""
```

```python
# plugins/factory/sfactory/look/spec.py
"""What a design asks to be looked at: the fenced toml block under its `## Looks` heading, and the `look:ID` citations in
its criteria. Pure text in, records and problems out."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass

from ..config import Look as Defaults

ID = re.compile(r"[a-z0-9][a-z0-9-]*")
CITE = re.compile(r"\blook:([a-z0-9][a-z0-9-]*)")
HEADING = re.compile(r"^## Looks\s*$", re.M)
BLOCK = re.compile(r"```toml\n(.*?)```", re.S)
SCHEMES = ("light", "dark")


@dataclass(frozen=True)
class Look:
    id: str
    page: str  # a path on the served app, starting with "/"
    widths: tuple[int, ...]
    schemes: tuple[str, ...]
    wait: str  # a CSS selector that must be present before the shot; "" for none
    settle_ms: int


def section(text: str) -> str:
    """The body of the `## Looks` section, "" when the design has none."""
    found = HEADING.search(text)
    if not found:
        return ""
    rest = text[found.end():]
    after = re.search(r"^## ", rest, re.M)
    return rest[:after.start()] if after else rest


def read(text: str, defaults: Defaults) -> tuple[list[Look], list[str]]:
    """(the looks, the problems) of a design's text. No `## Looks` section: no looks and no problems."""
    body = section(text)
    problems: list[str] = []
    looks: list[Look] = []
    if not body.strip():
        return looks, [f"`look:{c}` is cited but the design has no `## Looks` section" for c in sorted(set(CITE.findall(text)))]
    blocks = BLOCK.findall(body)
    if len(blocks) != 1:
        return looks, ["the `## Looks` section holds exactly one ```toml block of [[look]] tables"]
    try:
        raw = tomllib.loads(blocks[0])
    except tomllib.TOMLDecodeError as e:
        return looks, [f"the `## Looks` block is not valid toml: {e}"]
    for key in raw:
        if key != "look":
            problems.append(f"`## Looks`: unknown key `{key}` (only [[look]] tables)")
    for n, item in enumerate(raw.get("look", []), 1):
        where = f"look {n}"
        before = len(problems)
        unknown = set(item) - {"id", "page", "widths", "schemes", "wait", "settle_ms"}
        if unknown:
            problems.append(f"{where}: unknown keys {', '.join(sorted(unknown))}")
        ident = str(item.get("id", ""))
        if not ID.fullmatch(ident):
            problems.append(f"{where}: `id` is lowercase letters, digits and dashes")
        elif any(ident == other.id for other in looks):
            problems.append(f"{where}: id `{ident}` is used twice")
        page = str(item.get("page", ""))
        if not page.startswith("/") or "://" in page or page.startswith("//"):
            problems.append(f"{ident or where}: `page` is a path on the served app, starting with /")
        widths = item.get("widths", defaults.widths)
        if not widths or any(not isinstance(w, int) or isinstance(w, bool) or not 200 <= w <= 4000 for w in widths):
            problems.append(f"{ident or where}: `widths` are whole pixels from 200 to 4000")
        schemes = item.get("schemes", defaults.schemes)
        if not schemes or set(schemes) - set(SCHEMES):
            problems.append(f"{ident or where}: `schemes` are light or dark")
        settle = item.get("settle_ms", defaults.settle_ms)
        if not isinstance(settle, int) or isinstance(settle, bool) or not 0 <= settle <= 10000:
            problems.append(f"{ident or where}: `settle_ms` is 0 to 10000")
        if len(problems) > before:
            continue
        looks.append(Look(ident, page, tuple(widths), tuple(schemes), str(item.get("wait", "")), settle))
    known = {look.id for look in looks}
    for cited in sorted(set(CITE.findall(text)) - known):
        problems.append(f"`look:{cited}` is cited but no [[look]] has that id")
    return looks, problems
```

```python
# plugins/factory/sfactory/look/cdp.py
"""The DevTools Protocol over a WebSocket, standard library only. `Transport` is the port: a socket in production
(`WebSocket`), a recording in tests. `Cdp` is one command at a time with the events it saw on the way kept for `event`."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import struct
import time
import urllib.parse
from collections import deque
from typing import Any, Protocol

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class CdpError(RuntimeError):
    """The browser refused a command, closed, or did not answer in time."""


class Transport(Protocol):
    def send(self, text: str) -> None: ...
    def recv(self, timeout: float) -> str | None: ...  # one message, None when none came within `timeout`
    def close(self) -> None: ...


class WebSocket:
    """A client of RFC 6455: the handshake, masked text frames out, text frames (continued ones joined) in, ping answered."""

    def __init__(self, url: str, timeout: float = 30):
        parts = urllib.parse.urlsplit(url)
        self.timeout = timeout
        self.buffer = b""
        self.sock = socket.create_connection((parts.hostname or "127.0.0.1", parts.port or 80), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        path = parts.path + (f"?{parts.query}" if parts.query else "")
        self.sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {parts.hostname}:{parts.port}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise CdpError("the browser closed the connection during the handshake")
            head += chunk
        header, _, self.buffer = head.partition(b"\r\n\r\n")
        lines = header.decode("latin-1").split("\r\n")
        fields = {k.strip().lower(): v.strip() for k, _, v in (line.partition(":") for line in lines[1:])}
        want = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
        if " 101" not in lines[0] or fields.get("sec-websocket-accept") != want:
            raise CdpError(f"the browser did not accept the WebSocket: {lines[0]}")

    def _take(self, n: int) -> bytes:
        while len(self.buffer) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise CdpError("the browser closed the connection")
            self.buffer += chunk
        out, self.buffer = self.buffer[:n], self.buffer[n:]
        return out

    def _frame(self, opcode: int, payload: bytes) -> None:
        n = len(payload)
        head = bytes([0x80 | opcode])
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def send(self, text: str) -> None:
        self._frame(1, text.encode())

    def recv(self, timeout: float) -> str | None:
        if not self.buffer:  # only the wait for a first byte is bounded by `timeout`: a frame that began is read whole
            self.sock.settimeout(max(timeout, 0.001))
            try:
                chunk = self.sock.recv(65536)
            except TimeoutError:
                return None
            finally:
                self.sock.settimeout(self.timeout)
            if not chunk:
                raise CdpError("the browser closed the connection")
            self.buffer = chunk
        message = b""
        while True:
            first, second = self._take(2)
            size = second & 0x7F
            if size == 126:
                size = struct.unpack(">H", self._take(2))[0]
            elif size == 127:
                size = struct.unpack(">Q", self._take(8))[0]
            payload = self._take(size)  # a server's frames are not masked
            opcode = first & 0x0F
            if opcode == 9:
                self._frame(10, payload)
            elif opcode == 8:
                raise CdpError("the browser closed the connection")
            elif opcode in (0, 1, 2):
                message += payload
                if first & 0x80:
                    return message.decode()

    def close(self) -> None:
        try:
            self._frame(8, b"")
        except OSError:
            pass
        self.sock.close()


class Cdp:
    def __init__(self, transport: Transport):
        self.transport = transport
        self.last = 0
        self.events: deque[dict[str, Any]] = deque()

    def _read(self, deadline: float) -> dict[str, Any] | None:
        text = self.transport.recv(max(deadline - time.monotonic(), 0))
        return None if text is None else json.loads(text)

    def call(self, method: str, params: dict[str, Any] | None = None, timeout: float = 30) -> dict[str, Any]:
        """Send one command and return its result; events that arrive first are kept."""
        self.last += 1
        self.transport.send(json.dumps({"id": self.last, "method": method, "params": params or {}}))
        deadline = time.monotonic() + timeout
        while True:
            message = self._read(deadline)
            if message is None:
                raise CdpError(f"{method}: no answer in {timeout:g} s")
            if message.get("id") == self.last:
                if "error" in message:
                    raise CdpError(f"{method}: {message['error'].get('message', message['error'])}")
                return message.get("result", {})
            if "method" in message:
                self.events.append(message)

    def event(self, name: str, timeout: float = 30) -> dict[str, Any] | None:
        """The params of the next event called `name` (one already kept counts), None when it does not come in `timeout`."""
        deadline = time.monotonic() + timeout
        while True:
            for kept in self.events:
                if kept["method"] == name:
                    self.events.remove(kept)
                    return kept.get("params", {})
            message = self._read(deadline)
            if message is None:
                return None
            if "method" in message:
                self.events.append(message)

    def seen(self, name: str) -> list[dict[str, Any]]:
        """The params of every kept event called `name` (drains the transport's pending messages first)."""
        while (message := self._read(time.monotonic())) is not None:
            if "method" in message:
                self.events.append(message)
        return [e.get("params", {}) for e in self.events if e["method"] == name]

    def forget(self) -> None:
        self.events.clear()

    def close(self) -> None:
        self.transport.close()
```

```python
# plugins/factory/sfactory/look/browser.py
"""The browser as a process: launched headless with a profile of its own (so no other browser's lock stops it), found
through the DevTools port it writes, stopped with its whole group."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import tempfile
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path


class BrowserError(RuntimeError):
    pass


@dataclass
class Browser:
    process: subprocess.Popen[bytes]
    profile: Path
    port: int
    page: str  # the WebSocket URL of the one page to drive

    def stop(self) -> None:
        try:
            os.killpg(self.process.pid, signal.SIGTERM)
            self.process.wait(timeout=10)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        shutil.rmtree(self.profile, ignore_errors=True)


def launch(executable: str, wait: float = 20) -> Browser:
    profile = Path(tempfile.mkdtemp(prefix="factory-look-"))
    argv = [executable, "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={profile}", "--no-first-run",
            "--no-default-browser-check", "--disable-gpu", "--hide-scrollbars", "about:blank"]
    if os.geteuid() == 0:  # a container's root: Chrome's own sandbox cannot start there
        argv.insert(1, "--no-sandbox")
    process = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    browser = Browser(process, profile, 0, "")
    port_file = profile / "DevToolsActivePort"
    deadline = time.monotonic() + wait
    try:
        while not port_file.is_file() or not port_file.read_text().strip():
            if process.poll() is not None:
                raise BrowserError(f"{executable} exited at once ({process.returncode}) without opening its debugging port")
            if time.monotonic() > deadline:
                raise BrowserError(f"{executable} did not open its debugging port in {wait:g} s")
            time.sleep(0.1)
        browser.port = int(port_file.read_text().split()[0])
        while True:
            with urllib.request.urlopen(f"http://127.0.0.1:{browser.port}/json/list", timeout=5) as answer:
                pages = [t for t in json.load(answer) if t.get("type") == "page"]
            if pages:
                browser.page = pages[0]["webSocketDebuggerUrl"]
                return browser
            if time.monotonic() > deadline:
                raise BrowserError(f"{executable} opened no page in {wait:g} s")
            time.sleep(0.1)
    except BaseException:
        browser.stop()
        raise
```

```python
# plugins/factory/sfactory/look/run.py
"""Taking the looks: serve the project's app, drive the browser through each page, width and scheme, keep the evidence.
`shoot` is the protocol part (any Cdp, so a recording runs it); `take` is the process part."""

from __future__ import annotations

import base64
import contextlib
import json
import os
import signal
import socket
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from .. import config as config_mod
from .. import hostos, runenv
from . import browser as browser_mod
from . import cdp as cdp_mod
from .spec import Look

HEIGHT = 900  # the viewport's height while the page loads; the shot is then taken at the page's full height
MAX_HEIGHT = 6000
WAIT_SECONDS = 10  # how long a look's `wait` selector may take
MEASURE = ("({w: document.documentElement.scrollWidth, c: document.documentElement.clientWidth, "
           "h: document.documentElement.scrollHeight, dark: matchMedia('(prefers-color-scheme: dark)').matches})")


def prepare(cdp: cdp_mod.Cdp) -> None:
    """Switch on the domains whose events `shoot` reads."""
    for domain in ("Page", "Network", "Runtime", "Log"):
        cdp.call(f"{domain}.enable")


def _value(cdp: cdp_mod.Cdp, expression: str) -> Any:
    done = cdp.call("Runtime.evaluate", {"expression": expression, "returnByValue": True})
    return done.get("result", {}).get("value")


def shoot(cdp: cdp_mod.Cdp, base: str, look: Look, width: int, scheme: str, dest: Path,
          sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """One page at one width in one scheme: the image at `dest` and the facts about it (the look's record)."""
    record: dict[str, Any] = {"id": look.id, "page": look.page, "width": width, "scheme": scheme,
                              "file": dest.name, "ok": False, "why": ""}
    cdp.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": HEIGHT, "deviceScaleFactor": 1, "mobile": False})
    cdp.call("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-color-scheme", "value": scheme}]})
    cdp.forget()
    cdp.call("Page.navigate", {"url": base + look.page})
    if cdp.event("Page.loadEventFired", 30) is None:
        record["why"] = "the page did not finish loading in 30 s"
        return record
    documents = [e for e in cdp.seen("Network.responseReceived") if e.get("type") == "Document"]
    record["status"] = documents[-1]["response"]["status"] if documents else None
    if record["status"] is None or record["status"] >= 400:
        record["why"] = f"the page answered {record['status']}"
        return record
    if look.wait:
        deadline = time.monotonic() + WAIT_SECONDS
        while not _value(cdp, f"!!document.querySelector({json.dumps(look.wait)})"):
            if time.monotonic() > deadline:
                record["why"] = f"`{look.wait}` never appeared"
                return record
            sleep(0.2)
    sleep(look.settle_ms / 1000)
    measured = _value(cdp, MEASURE) or {}
    record["overflow_x"] = measured.get("w", 0) > measured.get("c", 0)
    record["scheme_applied"] = measured.get("dark") == (scheme == "dark")
    if not record["scheme_applied"]:
        record["why"] = f"the page did not take the {scheme} colour scheme"
        return record
    record["errors"] = len(cdp.seen("Runtime.exceptionThrown")) + len([e for e in cdp.seen("Log.entryAdded")
                                                                       if e.get("entry", {}).get("level") == "error"])
    height = min(int(measured.get("h", HEIGHT)), MAX_HEIGHT)
    cdp.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": max(height, 1), "deviceScaleFactor": 1, "mobile": False})
    shot = cdp.call("Page.captureScreenshot", {"format": "png"})
    dest.write_bytes(base64.b64decode(shot["data"]))
    record["ok"] = True
    return record


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@contextlib.contextmanager
def serving(cfg: config_mod.Config, log: Path) -> Iterator[str]:
    """The checkout's own app on a spare port for the length of the block; yields its base URL."""
    if not cfg.look.serve:
        raise RuntimeError("the design asks for looks but .factory.toml [look] has no `serve` command: say how the app starts "
                           "(it gets its port in $PORT)")
    port = free_port()
    env = runenv.with_tools(cfg, cfg.root, dict(os.environ))
    env.update({"PORT": str(port), "FACTORY_LOOK": "1"})
    with log.open("wb") as out:
        process = subprocess.Popen(cfg.look.serve, shell=True, cwd=cfg.root, env=env, stdout=out, stderr=subprocess.STDOUT,
                                   start_new_session=True)
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + cfg.look.start_seconds
        while True:
            if process.poll() is not None:
                raise RuntimeError(f"the app exited ({process.returncode}) before it answered; its output is in {log.name}")
            try:
                with urllib.request.urlopen(base + cfg.look.ready, timeout=2):
                    break
            except urllib.error.HTTPError as e:
                if e.code < 500:
                    break
            except OSError:
                pass
            if time.monotonic() > deadline:
                raise RuntimeError(f"the app did not answer {cfg.look.ready} in {cfg.look.start_seconds} s; its output is in {log.name}")
            time.sleep(0.3)
        yield base
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGTERM)
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=10)
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)


def take(cfg: config_mod.Config, looks: list[Look], out: Path) -> list[dict[str, Any]]:
    """Every look at every width and scheme, in the design's order; the images go in `out/looks/`."""
    executable = hostos.find_browser(cfg.look.browser)
    if executable is None:
        raise RuntimeError("no Chrome-family browser on this machine: `factory machine setup` installs one (a `chrome` tool in "
                           "[machine] requires), or set [look] browser")
    folder = out / "looks"
    folder.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []
    with serving(cfg, out / "serve.log") as base:
        browser = browser_mod.launch(executable)
        try:
            cdp = cdp_mod.Cdp(cdp_mod.WebSocket(browser.page))
            try:
                prepare(cdp)
                for look in looks:
                    for width in look.widths:
                        for scheme in look.schemes:
                            records.append(shoot(cdp, base, look, width, scheme, folder / f"{look.id}-{width}-{scheme}.png"))
            finally:
                cdp.close()
        finally:
            browser.stop()
    return records


def write(records: list[dict[str, Any]], out: Path) -> str:
    """`looks.json` (the facts) and `looks.md` (the index a later step and the person read); returns the one-line summary."""
    (out / "looks.json").write_text(json.dumps(records, indent=2) + "\n")
    failed = [r for r in records if not r["ok"]]
    lines = ["# Looks", "",
             "Each image was taken by the factory outside the agent's box, from this branch's own app. A criterion citing "
             "`look:ID` is met by the lines of that ID below, and by reading its images.", ""]
    if not records:
        lines.append("No looks declared: the design has no `## Looks` section.")
    for r in records:
        facts = "ok" if r["ok"] else f"FAILED: {r['why']}"
        extra = ""
        if r["ok"]:
            extra = (f"; status {r['status']}; sideways overflow {'yes' if r['overflow_x'] else 'no'}; "
                     f"console errors {r['errors']}")
        image = f"`{(out / 'looks' / r['file'])}`" if r["ok"] else "no image"
        lines.append(f"- look:{r['id']} at {r['width']} px, {r['scheme']} ({r['page']}): {facts}{extra}; {image}")
    (out / "looks.md").write_text("\n".join(lines) + "\n")
    if not records:
        return "No looks declared"
    return f"{len(records) - len(failed)} of {len(records)} looks taken" + (f"; failed: {', '.join(sorted({r['id'] for r in failed}))}" if failed else "")
```

```python
# plugins/factory/sfactory/look/cli.py
"""`factory look DESIGN`: take the looks the design declares (the flow step `factory:look`); `--check` only reads them;
`--browser` prints the browser this machine would use (the machine's `chrome` tool checks with it)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .. import config as config_mod
from .. import hostos
from . import run, spec


def main(argv: list[str], cfg: config_mod.Config) -> int:
    ap = argparse.ArgumentParser(prog="factory look", description=__doc__.split("\n\n")[0])
    ap.add_argument("design", nargs="?", help="the design file (`factory task design-path KEY`)")
    ap.add_argument("--check", action="store_true", help="only read the `## Looks` block and the `look:ID` citations")
    ap.add_argument("--browser", action="store_true", help="print the browser this machine would drive; exit 1 when none")
    ap.add_argument("--out", default=os.environ.get("FACTORY_OUT", ""), help="where the evidence goes (default $FACTORY_OUT)")
    a = ap.parse_args(argv)
    if a.browser:
        found = hostos.find_browser(cfg.look.browser)
        print(found or "no browser")
        return 0 if found else 1
    path = Path(a.design) if a.design else None
    if path is None or not path.is_file():
        print("factory look: give the design file (it has none yet?)", file=sys.stderr)
        return 1
    looks, problems = spec.read(path.read_text(), cfg.look)
    for problem in problems:
        print(f"factory look: {problem}", file=sys.stderr)
    if problems:
        return 1
    if a.check:
        print(f"factory look: {len(looks)} look{'s' if len(looks) != 1 else ''} declared")
        return 0
    if not a.out:
        print("factory look: no --out and no $FACTORY_OUT", file=sys.stderr)
        return 1
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    try:
        records = run.take(cfg, looks, out) if looks else []
    except (RuntimeError, OSError) as e:  # a setup problem, not the change's: no verdict on any look
        print(f"factory look: {e}", file=sys.stderr)
        _result(f"Not looked: {e}")
        return 1
    said = run.write(records, out)
    print(f"factory look: {said}")
    _result(said)
    return 1 if any(not r["ok"] for r in records) else 0


def _result(said: str) -> None:
    if result := os.environ.get("FACTORY_RESULT"):
        Path(result).write_text(json.dumps({"summary": said}))
```
(`cdp.CdpError` and `browser.BrowserError` derive from `RuntimeError`, so `take`'s failures reach the handler above.)

```python
# plugins/factory/sfactory/cli.py  (in main(), beside the "verify" route)
    if argv[lead:lead + 1] == ["look"]:  # looking at the pages a design declares: what the flow's look step runs
        from .look import cli as look_cli

        return look_cli.main(argv[lead + 1:], config_mod.trusted(_root(Path(argv[1]) if lead else None)))
```

```toml
# plugins/factory/sdlc/blocks/look.toml
kind = "script"
name = "Look at the pages"
does = "Serves the branch's own app, opens each page the design's `## Looks` block names in a browser at each declared width and colour scheme, and keeps the images and the facts about them (status, sideways overflow, console errors) in looks.md for a later step and the person. A design with no looks passes, saying so. Runs outside the agent's box, which cannot start a browser."
run = ["factory look \"$(factory task design-path \"$FACTORY_SUBJECT\")\""]
runs_in = ["session", "engine"]
reads = ["look.serve", "look.browser"]
```

```toml
# plugins/factory/sfactory/machine/tools.toml  (add after [tools.bw])
[tools.chrome]  # a Chrome-family browser a flow step drives (`factory:look`); the check asks the one owner of where browsers live
check = "factory look --browser"
brew = "brew install --cask google-chrome"
apt = "sudo apt-get update -qq && (sudo apt-get install -y chromium || sudo apt-get install -y chromium-browser)"
default = "echo 'install Google Chrome or Chromium from your distribution, then run setup again' >&2; exit 1"
hint = "install Chrome or Chromium, or set [look] browser in .factory.toml to the one you have"
```

```json
// plugins/factory/sdlc/flows/feature-delivery.json  (the changes)
// 1. the design step's `after` gains a second entry:
{"name": "the looks are declared and cited right", "run": "factory look --check \"$(factory task design-path \"$FACTORY_SUBJECT\")\""}
// 2. a step between "verify" and "complete":
{"id": "look", "block": "factory:look", "description": "Look at the pages the design names, at its widths and colour schemes", "makes": ["looks.md"]}
// 3. the "complete" step gains:
"inputs": {"looks": {"from": "look", "file": "looks.md"}}
// 4. the "report-merge" step's `makes` is unchanged; the "approve-merge" step's review files gain, after the report:
{"from": "look", "file": "looks.md"}
```

```markdown
<!-- plugins/factory/skills/design-task/SKILL.md : add to section 6 "Write the design", after the mandatory sections list -->

**A design that changes what a person sees** asks to be looked at, so its visual criteria are met by a step and not by
hand. Add a `## Looks` section after Testing Approach holding one fenced `toml` block of `[[look]]` tables (`id`, `page`
as a path on the served app, optional `widths`, `schemes`, `wait` (a selector), `settle_ms`; the project's `[look]`
supplies the defaults, desk 1280 and phone 390, light and dark), and cite the id in the criterion: `- [ ] The backlog
page has no sideways scroll at 390 px and reads in both themes (look:backlog)`. Never write "checked by hand" or
"a manual step of the build": no step can do it. `factory look --check DESIGN` validates the block.
```

```markdown
<!-- plugins/factory/skills/data-presentation/SKILL.md : in the checklist line "No sideways page scroll at 390 px … both themes checked by rendering the page", append -->
In a design this is asked for as a look (`design-task`: a `## Looks` block, criteria citing `look:ID`); the factory's look
step takes the images and the sideways-overflow fact outside the agent's box. Read its images; do not try to start a browser.
```

```markdown
<!-- plugins/factory/skills/complete-feature/SKILL.md : add at the end of section 2 -->
A criterion citing `look:ID` is checked from the look step's `looks.md` (your input `looks`): every line of that ID is
`ok`, and you opened its images and the criterion's words hold (no sideways scroll, the theme reads, the text is legible).
A line marked FAILED, or an ID with no line, is not met: say which. Never mark one "not met: blocked by the box" and
never start a browser: the step ran it.
```

```markdown
<!-- plugins/factory/skills/implement-feature/SKILL.md : add to the section on acceptance criteria -->
A criterion citing `look:ID` is met by the flow's look step, which runs after you. Build the page so the look can pass
(the design's `## Looks` block names the pages, widths and schemes), and leave the criterion unticked; do not record it as
"blocked by the box".
```

### Constraints & Verification

- Names: package `sfactory/look/` (`spec`, `cdp`, `browser`, `run`, `cli`); block `factory:look`; flow step id `look`; evidence files `looks.md`, `looks.json`, `looks/<id>-<width>-<scheme>.png`. Nothing outside `hostos.py` names an OS or a browser path (`factory os check`).
- Standard library only; no import of `factory_runtime` (tests/test_layering.py). `cdp.py` imports nothing from the factory; `spec.py` only `config.Look` for defaults.
- Errors and what happens: no `## Looks` section → step ok, "No looks declared"; a malformed block or an unknown `look:ID` → `factory look` exits 1 with each problem (the design step's `after` catches it at design time); `[look] serve` missing, the app exiting or never answering, no browser, a browser that does not open its port → exit 1 with the fix, `looks.md` not written, result "Not looked: …"; a look whose page fails, answers 400 or above, never shows its `wait` selector or does not take the scheme → that look is FAILED in `looks.md`, the others still run, exit 1.
- The app and the browser are stopped whatever happens (the `finally` blocks); the browser profile is deleted; the app's output is kept as `serve.log` beside the evidence.
- The served app is the checkout's own (`cfg.root`, the run's worktree), on a port the OS gives, bound by the project's command to `$PORT`; `FACTORY_LOOK=1` is set so a project can serve fixtures instead of live data. A project must not point `serve` at real data it cannot afford to touch (docs say so).
- Do not: add a compatibility path to `--window-size` or browser flags for colour; add a second place that knows where a browser is; name any project's page or path in code, docs examples excepted; make Build or Complete start a browser; change a task's status.
- Gate: `factory verify` (`factory verify --list` shows its commands); fix what it reports. The real-browser test needs a browser and so runs in the gate, outside the box; it is skipped when none is installed, unless `CI` is set (then a missing browser fails it, and the CI job installs one).

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | Reads a block, applies defaults | `tests/test_look_spec.py` | unit | A `## Looks` block gives `Look` records with the project's default widths and schemes where the design is silent |
| 2 | Rejects bad blocks | `tests/test_look_spec.py` | unit | Two blocks, bad toml, duplicate id, a full URL as `page`, width 100, scheme `sepia`, unknown key: each a named problem |
| 3 | Citations | `tests/test_look_spec.py` | unit | `look:x` with no section, with no matching id: problems; a design with no section and no citation: none |
| 4 | WebSocket framing | `tests/test_look_cdp.py` | unit (in-process server on a socket) | Handshake accept check; masked client frames of 5, 300 and 70000 bytes round-trip; a server ping is answered; a fragmented message is joined; close raises `CdpError`; `recv` times out to `None` without losing a half-read frame |
| 5 | `Cdp.call` and events | `tests/test_look_cdp.py` | unit (fake `Transport`) | Matches the result by id; an error reply raises with the browser's message; events arriving before the reply are kept for `event`; no answer raises on timeout |
| 6 | One look from a recording | `tests/test_look_run.py` | contract (recorded exchange) | `shoot` over `fixtures/look/session.json` sends emulation with the width and scheme, navigates, measures, captures; the PNG written equals the recorded bytes; record `ok` |
| 7 | Failures are looks, not crashes | `tests/test_look_run.py` | unit (replay with edits) | Status 404, load event missing, selector never present (injected `sleep`), scheme not applied: each a FAILED record with its reason and no image |
| 8 | Evidence files | `tests/test_look_run.py` | unit | `write` makes `looks.json` and `looks.md`; every look has a line citing `look:ID`; a failed look is marked FAILED; no looks gives "No looks declared" |
| 9 | CLI outcomes | `tests/test_look_run.py` | unit | No section → exit 0 and a `looks.md`; no `serve` → exit 1 naming `[look]`; no browser (find returns None) → exit 1 naming `factory machine setup`; result file written |
| 10 | App serving | `tests/test_look_run.py` | unit (a stdlib http server as the "app") | `serving` yields a base URL once `ready` answers, passes `$PORT`, stops the process; an app that exits early or never answers raises with the log's name |
| 11 | Browser table | `tests/test_hostos.py` | contract | Every OS in `TOOL_DIRS` has a `BROWSERS` entry; `find_browser(override)` prefers the override; an absolute path must be executable; None when nothing exists |
| 12 | Flow validates | `tests/test_sdlc.py` | integration | The shipped `feature-delivery` flow passes `sdlc` validation: `look` follows `verify`, `complete` takes `looks`, the approval's file is a `makes` of `look` |
| 13 | Real browser | `tests/test_look_browser.py` | browser (needs Chrome) | Serves a tiny page whose background follows `prefers-color-scheme` and whose width shows in text; `take` at 1280 and 390, light and dark gives four PNGs, the dark one's pixels differ from the light one's, `scheme_applied` and the width fact hold; the method sequence and result keys the real session produced equal `session.json`'s |
| 14 | Layering and OS | existing `tests/test_layering.py`, `factory os check` | existing | The new package imports no runtime and names no OS |

Fixtures: `tests/fixtures/look/session.json` is a list of `{"method", "params", "result", "events": [...]}` in the order `shoot` sends them, replayed by a small `Replay(Transport)` class in `tests/test_look_run.py` (it answers by method and emits each entry's events after the answer, and fails the test when the driver sends a method the recording does not have next). Test 13 is the proof the recording is real: it records a session through a `Transport` wrapper and compares methods and result keys, so the recording cannot drift from the browser unnoticed. The first version of the recording is written from the DevTools Protocol's documented shapes (the build agent cannot start a browser in its box); the gate's run of test 13 fails with the diff if a field differs, and the fixer corrects the recording from the printed real session. Reuse `tests/isolation.py` (the user's state is never touched) and the temp-dir helpers of the existing tests.

## Implementation Checklist

1. Add `BROWSERS` and `find_browser` to `plugins/factory/sfactory/hostos.py`, and its contract tests to `tests/test_hostos.py`.
2. Add the `Look` dataclass, its section registration and its value checks to `plugins/factory/sfactory/config.py`; document `[look]` in `docs/factory-toml.md`.
3. Create `plugins/factory/sfactory/look/__init__.py` and `spec.py`, and `tests/test_look_spec.py`.
4. Create `plugins/factory/sfactory/look/cdp.py` and `tests/test_look_cdp.py` (framing and the protocol client, before anything uses them).
5. Create `tests/fixtures/look/session.json` and `plugins/factory/sfactory/look/run.py` (`prepare`, `shoot`, `serving`, `take`, `write`), with `tests/test_look_run.py` (tests 6 to 10).
6. Create `plugins/factory/sfactory/look/browser.py`.
7. Create `plugins/factory/sfactory/look/cli.py` and route `factory look` in `plugins/factory/sfactory/cli.py`.
8. Create `plugins/factory/sdlc/blocks/look.toml`.
9. Modify `plugins/factory/sdlc/flows/feature-delivery.json`: the `look` step, Complete's input, the approval's file, the design step's check; add the validation test to `tests/test_sdlc.py`.
10. Add the `chrome` tool to `plugins/factory/sfactory/machine/tools.toml`.
11. Create `tests/test_look_browser.py` (test 13).
12. Edit the four skills (`design-task`, `data-presentation`, `complete-feature`, `implement-feature`) as in Code Examples.
13. Document the `factory:look` block and its evidence in `docs/factory-sdlc.md`.
14. Run the project's gate (`factory verify`) and fix what it reports.

## Acceptance Criteria

- [ ] `plugins/factory/sdlc/blocks/look.toml` exists and `factory sdlc check` accepts the shipped `feature-delivery` flow with a `look` step after `verify` that `makes` `looks.md`.
- [ ] `factory look DESIGN` on a design whose `## Looks` block names a page, two widths and two schemes keeps four PNGs under `$FACTORY_OUT/looks/` and a `looks.md` with one `look:ID` line per image (tests 6, 8, 13).
- [ ] A look in the wrong colour scheme, a 4xx page or a missing `wait` selector is a FAILED line and a non-zero exit, never an image (test 7).
- [ ] The step runs in the flow's script step, not in an agent session: nothing in `skills/` or the flow asks an agent to start a browser.
- [ ] `plugins/factory/sfactory/look/cdp.py` uses the standard library only and the framing tests pass against an in-process server (test 4).
- [ ] The protocol part runs without a real browser from a recorded exchange, and once with a real browser, whose session is checked against that recording (tests 6, 13).
- [ ] `hostos.BROWSERS` is the only place a browser path or name appears; `factory os check` passes.
- [ ] The `complete` step receives `looks.md` as input, and `skills/complete-feature/SKILL.md` says a `look:ID` criterion is met by it; `design-task` and `data-presentation` say how to ask.
- [ ] A design with no `## Looks` section passes the step with "No looks declared"; an unknown `look:ID` citation fails `factory look --check`.
- [ ] A machine can install a browser through `factory machine setup` (`[tools.chrome]`, checked by `factory look --browser`).
- [ ] `factory verify` passes.

## Open Questions

- [ ] A failed look: stop the run, or send it back to Build like `verify` does? Recommended: stop (the default), because a setup failure (no browser, app not starting) would otherwise loop Build for nothing; revisit with `on_fail: {back_to: build}` once setup failures are told apart by exit code.
- [ ] Should the PR itself say the looks were taken? Recommended: not in this task: the merge approval shows `looks.md` and the run page keeps the images; a line in the PR body belongs to the open-PR step's own design.
- [ ] Does the Desk's run page open a kept PNG (not only text)? Recommended: check when building; if it does not, `looks.md` carries the absolute paths and a follow-up task adds an image view, since the evidence is kept either way.
- [ ] Task #245 (headless browser on every machine): this delivers the `chrome` tool and its check. Recommended: close #245 as done by this task's PR unless it asks for more than a driven browser, because its need is the same.
- [ ] Touch emulation (`mobile: true`, device pixel ratio 2) for phone shots. Recommended: not now; the declared width is what the data-presentation rule checks, and a look can gain a `mobile` key when a design needs it.
- [ ] The Linux CI job needs a browser. Recommended: ubuntu runners ship Google Chrome; the CI job for `tests/` sets `CI` so test 13 fails, not skips, there; confirm when the build runs the workflow.
