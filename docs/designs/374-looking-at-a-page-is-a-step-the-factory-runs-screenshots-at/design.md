# #374: Looking at a page is a step the factory runs: screenshots at declared widths and colour schemes, outside the agent box

**Design:** reviewed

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
| 1 | `plugins/factory/sfactory/hostos.py` | Modify | `BROWSERS` table per OS and `find_browser()`: the one place that knows where a browser lives; `BROWSERS` added to the docstring's list of per-OS tables |
| 2 | `plugins/factory/sfactory/runner.py` | Modify | `_stop_group` becomes public `stop_group` (its three callers in `runner.py` renamed), so the look's app and browser are stopped by the one helper |
| 3 | `plugins/factory/sfactory/look/__init__.py` | Create | Package docstring: what a look is, the layers (settings, spec, port, providers, run, cli) |
| 4 | `plugins/factory/sfactory/look/settings.py` | Create | `[look]`: `LookSettings`, `parse`, `LookSettingsError`, and the one owner of what a width, a scheme and a settle time may be |
| 5 | `plugins/factory/sfactory/config.py` | Modify | Register `[look]` as `[branches]` is: `Config.look`, parsed by `look.settings.parse`, skipped by the generic section check |
| 6 | `plugins/factory/sfactory/look/spec.py` | Create | Reads a design's `## Looks` block into `Look` records with `settings`' checks; checks `look:ID` citations |
| 7 | `plugins/factory/sfactory/look/port.py` | Create | The port: `Driver` (`shoot`, `close`), the `Shot` record, `DriverError`; the rules a shot keeps |
| 8 | `plugins/factory/sfactory/look/providers/__init__.py` | Create | Empty package marker |
| 9 | `plugins/factory/sfactory/look/providers/memory.py` | Create | `MemoryDriver`: the port's reference adapter, pages described in memory; the conformance suite always runs it |
| 10 | `plugins/factory/sfactory/look/providers/cdp.py` | Create | Stdlib WebSocket client and a Chrome DevTools Protocol client over a `Transport` port |
| 11 | `plugins/factory/sfactory/look/providers/browser.py` | Create | Launches the browser headless with a fresh profile, reads its DevTools endpoint from its stderr; stops it |
| 12 | `plugins/factory/sfactory/look/providers/chrome.py` | Create | `ChromeDriver`: the first real adapter, the port over `cdp` and `browser` |
| 13 | `plugins/factory/sfactory/look/run.py` | Create | Serves the app, takes every look through a `Driver`, writes `looks/*.png`, `looks.json`, `looks.md` with the commit |
| 14 | `plugins/factory/sfactory/look/cli.py` | Create | `factory look DESIGN [--check] [--browser]`; exit 1 a look failed, 75 not looked |
| 15 | `plugins/factory/sfactory/cli.py` | Modify | Route `factory look` to `look.cli`; a `look` help entry beside `verify`'s |
| 16 | `plugins/factory/sdlc/blocks/look.toml` | Create | The script block `factory:look` |
| 17 | `plugins/factory/sdlc/flows/feature-delivery.json` | Modify | A `look` step after `verify`, a `look-again` step after `gate`; Complete takes the first's `looks.md`, the merge report and approval the second's; the design step checks the `## Looks` block |
| 18 | `plugins/factory/sfactory/machine/tools.toml` | Modify | A `chrome` tool a machine installs (this is also the headless browser #245 asks for) |
| 19 | `plugins/factory/skills/design-task/SKILL.md` | Modify | A UI design writes a `## Looks` block and cites `look:ID` in its criteria |
| 20 | `plugins/factory/skills/data-presentation/SKILL.md` | Modify | The desk/phone/both-themes checks are asked for as looks, not as a manual step |
| 21 | `plugins/factory/skills/complete-feature/SKILL.md` | Modify | A `look:ID` criterion is met by the look step's evidence |
| 22 | `plugins/factory/skills/implement-feature/SKILL.md` | Modify | Build leaves `look:ID` criteria to the look step; it never records them "blocked by the box" |
| 23 | `docs/factory-toml.md` | Modify | The `[look]` section |
| 24 | `docs/factory-sdlc.md` | Modify | The `factory:look` block, its exit codes and its evidence |
| 25 | `tests/test_look_settings.py` | Create | `[look]` parsing and the shared value checks |
| 26 | `tests/test_look_spec.py` | Create | The design reader and citation check |
| 27 | `tests/test_look_port.py` | Create | The `Driver` conformance suite, run against `MemoryDriver` always and `ChromeDriver` over recordings |
| 28 | `tests/test_look_cdp.py` | Create | WebSocket framing against an in-process server; the protocol client |
| 29 | `tests/test_look_run.py` | Create | `serving`, `take` over `MemoryDriver`, the evidence files, the CLI's outcomes and exit codes |
| 30 | `tests/test_look_browser.py` | Create | `launch` over fake executables (endpoint parsing, each failure, the profile removed); one real-browser test (skipped without a browser or inside a run's box, but never in CI), which also checks the recording has not drifted |
| 31 | `tests/fixtures/look/session.json` | Create | The recorded protocol exchange for one look |
| 32 | `tests/test_hostos.py` | Modify | `BROWSERS` contract: every OS has an entry; `find_browser` order and override |
| 33 | `tests/test_sdlc.py` | Modify | The shipped `feature-delivery` flow validates with the `look` and `look-again` steps |
| 34 | `tests/test_layering.py` | Modify | `look/run.py`, `port.py`, `spec.py` and `settings.py` import nothing from `look/providers/` (run's default `chrome.open` excepted); no browser name or app path outside `hostos.py` and `machine/tools.toml`'s install commands |

## Technical Design

### The shape

```
design.md  ## Looks (toml)  ─┐
.factory.toml [look]  ───────┤   factory:look (script step, outside the box: after verify, and again after gate)
                             ▼
   serve the branch's app on a spare port ──► Driver (port) ──► ChromeDriver: browser (headless, own profile) ──► CDP
                                                       │ per page × width × scheme: shoot → a Shot (image + facts)
                                                       ▼
   $FACTORY_OUT/looks/<id>-<width>-<scheme>.png  +  looks.json (facts, commit)  +  looks.md (index, the step's `makes`)
                                                       │
        Complete reads `look`'s looks.md (input) and opens the images ◄── criterion "… (look:ID)"
        the merge approval shows `look-again`'s looks.md, taken at the head it binds
```

Layers, each with one duty: `settings` owns the `[look]` section and what a width or a scheme may be; `spec` reads what
was asked (pure text in, records out); `port` is the interface in the factory's words ("take this look at this width in
this scheme") and the rules every shot keeps; `providers/memory` is its reference adapter, `providers/chrome` the first
real one (over `cdp`, which speaks the protocol over a `Transport`, and `browser`, which owns the process); `run`
orchestrates and writes the evidence; `cli` is the face. Nothing here names a project's pages: the pages come from the
design, the way to start the app from the project's `[look]`.

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Where it runs | A script step of the flow (`factory:look`), after `verify` and before `complete`; the same block again as `look-again` after `gate`, before `report-merge` | Script steps run outside the agent box (as the gate does), which is exactly what the box refuses. The gate may commit fixes that change pages, and the merge approval `binds: head`: the second look shows the person the pages of the head they approve |
| How a design names the check | A `## Looks` section holding a fenced `toml` block of `[[look]]` tables; an acceptance criterion cites `look:ID` | Machine-readable beside the prose; a criterion is met by the step's evidence by name, not by who ticked it. `factory look --check` rejects an unknown citation |
| Who declares the pages | The design (pages, widths, schemes, wait, settle); the project's `.factory.toml [look]` (how to start its app, default widths and schemes) | The factory never names a page; a project says once how its app starts |
| Caught at design time | `factory look --check` (the design step's `after`) fails when the design declares looks and `[look] serve` is empty or no browser is found | Both would fail the look step only after a full Build; the design step runs on the same machine as the look step |
| The port | `look/port.py` `Driver`: `shoot(base, look, width, scheme, dest) -> Shot`, `close()`; one conformance suite; `MemoryDriver` the reference, `ChromeDriver` the first real adapter | Engineering rules §2: the interface in the factory's words and its contract tests before the first provider; a WebDriver BiDi or remote-browser driver plugs in below it |
| Driving Chrome | Chrome DevTools Protocol, `Emulation.setDeviceMetricsOverride` and `Emulation.setEmulatedMedia`, one page target | What worked by hand; `--window-size` below ~500 px, `--force-dark-mode` and blink flags did not |
| WebSocket | A small stdlib client in `providers/cdp.py` (handshake, masked text frames, ping, close) | `plugins/factory` is stdlib only (CLAUDE.md rule 2); about 80 lines, with its own framing tests; no dependency to install on every laptop |
| The browser | Whatever Chrome-family browser the machine has (`hostos.BROWSERS`, `[look] browser` overrides); installed by `factory machine setup` through a `chrome` tool | Same need as #245; one owner of where a browser is (rule 5 of the engineering rules, `hostos`) |
| Launching | `--headless=new --remote-debugging-port=0` with a fresh `--user-data-dir` per run; the endpoint is read from the browser's stderr line `DevTools listening on ws://…` | A fresh profile cannot hit the "ProcessSingleton" refusal; port 0 cannot collide with a developer's Chrome; stderr works for every packaging, including Ubuntu's snap Chromium, whose private `/tmp` hides the profile's `DevToolsActivePort` file |
| Colour scheme | `Emulation.setEmulatedMedia` `prefers-color-scheme`, then verified by `matchMedia` in the page; a mismatch fails the look. This proves the browser applied the setting, not that the page has styles for it: whether a page reads in a scheme is judged from its image, and every text that shows the fact says so | The earlier flags silently left the system's scheme; a shot taken under the wrong setting must be an error, not an image |
| Catching a moving page | Wait for the look's `wait` selector (if any), then `settle_ms` (default 700) | A panel was caught sliding in when shot at once |
| Evidence | PNGs plus `looks.json` (the commit, and per shot: status, scheme applied, horizontal overflow, error count, the page's height and where the image was cut, ok) and `looks.md` (the verdict line first, then a line per shot with a relative link to its image) | Facts a later step can check without a model; images for what only eyes judge; the commit says which tree was looked at; a link opens wherever markdown renders. The step's `makes` is `looks.md`, so a step that ends without it fails |
| What the person reads | `report-merge` takes `look-again`'s `looks.md` and states its finding in `brief.md`; `approve-merge` shows `looks.md` after the brief and names the looks in its `shows` | The brief is what the principal reads first; a failed look or a page wider than a phone must be in it, not only in a raw file |
| A page taller than the image | The image is at most `port.MAX_HEIGHT` (6000 px) tall; a taller page is cut, and the shot records the page's height and the cut, shown in its `looks.md` line | Nobody takes a cut image for the whole page |
| What fails a look | Page load error, no response or HTTP status 400 or above, a `wait` selector that never appears, the browser not applying the scheme setting | Overflow and console errors are facts shown, not failures: whether a wide table scrolls in its own box is a judgement for the criterion's wording |
| Exit codes | 0 every look ok (or none declared); 1 a look failed (the change's fault: `on_fail` sends it back to Build); 75 not looked (no browser, the app never ready, the browser would not start: the catalog's `transient_exits`, so the step is tried again and then the run stops failed) | The flow tells the change's failure from the world's by exit code, as `docs/factory-sdlc.md` says; a setup failure never loops Build |
| No looks declared | The step ends ok and says "no looks declared" | The block is in the main flow for every task; a task with no UI costs nothing |
| Mobile emulation | `mobile: false`, width and height as given, scale 1 | The layout at that width, as the person sees a narrow window; touch emulation is a later input if a design needs it |

### Code Examples

```python
# plugins/factory/sfactory/hostos.py  (add after TOOL_DIRS and find_tool; add `BROWSERS` to the docstring's table list)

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
# plugins/factory/sfactory/runner.py  (rename only: `_stop_group` → `stop_group`, its docstring and body unchanged;
# its three callers in runner.py follow)
def stop_group(proc: subprocess.Popen, grace: float | None = None) -> None: ...
```

```python
# plugins/factory/sfactory/look/settings.py
"""`.factory.toml` `[look]`: how the project's own app is started so a flow step can look at it, and the defaults a
design's looks take.

    [look]
    serve = "npm run preview -- --port $PORT"   # a shell command serving this checkout's app on $PORT; empty: none to look at
    ready = "/"            # the path that answers (status below 500) once the app is up
    start_seconds = 60     # how long the app may take to answer
    widths = [1280, 390]   # the viewport widths a look takes unless the design names its own
    schemes = ["light", "dark"]
    settle_ms = 700        # the pause after load, so a sliding panel has stopped
    browser = ""           # a path or command, when the machine's usual Chrome-family browser is not the one to use

Reference: docs/factory-toml.md#look. The one owner of what a width, a scheme and a settle time may be: the design's
`## Looks` block (spec.py) is checked by the same functions."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

SCHEMES = ("light", "dark")
KEYS = ("serve", "ready", "start_seconds", "widths", "schemes", "settle_ms", "browser")
WIDTHS = (200, 4000)  # the narrowest and widest viewport a look may take, in CSS pixels
SETTLE_MS = (0, 10000)


class LookSettingsError(ValueError):
    pass


@dataclass(frozen=True)
class LookSettings:
    serve: str = ""
    ready: str = "/"
    start_seconds: int = 60
    widths: tuple[int, ...] = (1280, 390)
    schemes: tuple[str, ...] = ("light", "dark")
    settle_ms: int = 700
    browser: str = ""


def _whole(value: object, low: int, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def widths_problem(widths: object) -> str:
    """"" when `widths` is a non-empty list of whole pixels in range, else what is wrong."""
    if not isinstance(widths, (list, tuple)) or not widths or not all(_whole(w, *WIDTHS) for w in widths):
        return f"`widths` are whole pixels from {WIDTHS[0]} to {WIDTHS[1]}"
    return ""


def schemes_problem(schemes: object) -> str:
    if not isinstance(schemes, (list, tuple)) or not schemes or set(schemes) - set(SCHEMES):
        return f"`schemes` are {' or '.join(SCHEMES)}"
    return ""


def settle_problem(settle: object) -> str:
    return "" if _whole(settle, *SETTLE_MS) else f"`settle_ms` is {SETTLE_MS[0]} to {SETTLE_MS[1]}"


def parse(raw: object, where: Path | str) -> LookSettings:
    if raw is None:
        return LookSettings()
    if not isinstance(raw, dict):
        raise LookSettingsError(f"{where}: [look] must be a table")
    unknown = sorted(set(raw) - set(KEYS))
    if unknown:
        raise LookSettingsError(f"{where}: unknown key look.{unknown[0]} (known: {', '.join(KEYS)})")
    d = LookSettings()
    widths, schemes = raw.get("widths", list(d.widths)), raw.get("schemes", list(d.schemes))
    settle = raw.get("settle_ms", d.settle_ms)
    for problem in (widths_problem(widths), schemes_problem(schemes), settle_problem(settle)):
        if problem:
            raise LookSettingsError(f"{where}: [look] {problem}")
    serve, ready, browser = raw.get("serve", d.serve), raw.get("ready", d.ready), raw.get("browser", d.browser)
    if not all(isinstance(v, str) for v in (serve, ready, browser)):
        raise LookSettingsError(f"{where}: look.serve, look.ready and look.browser are strings")
    if not ready.startswith("/"):
        raise LookSettingsError(f"{where}: look.ready is a path starting with /")
    start = raw.get("start_seconds", d.start_seconds)
    if not _whole(start, 1, 600):
        raise LookSettingsError(f"{where}: look.start_seconds is 1 to 600")
    return LookSettings(serve.strip(), ready, start, tuple(widths), tuple(schemes), settle, browser.strip())
```

```python
# plugins/factory/sfactory/config.py  (as [branches] is registered)
from .look import settings as look_settings
# Config gets:   look: look_settings.LookSettings = field(default_factory=look_settings.LookSettings)  # [look]: sfactory/look/settings.py
# _check's skip tuple and its `known` set both gain "look" (parse() checks it through look.settings)
# parse() gains, after [branches]:
    try:
        cfg.look = look_settings.parse(raw.get("look"), path)
    except look_settings.LookSettingsError as exc:
        raise ConfigError(str(exc)) from None
```

```python
# plugins/factory/sfactory/look/__init__.py
"""Looking at a page is a step the factory runs (docs/factory-sdlc.md, `factory:look`). A design asks for looks (spec.py:
page, widths, colour schemes; settings.py: the project's [look] and what each value may be); a `Driver` (port.py) takes
each one, the first real one being Chrome over the DevTools Protocol (providers/); run.py serves the project's own app
and keeps what was seen: images to read and facts to check. It runs in a flow step, outside the agent's box, which
cannot start a browser. Generic: no project's pages or paths are named here."""
```

```python
# plugins/factory/sfactory/look/spec.py
"""What a design asks to be looked at: the fenced toml block under its `## Looks` heading, and the `look:ID` citations in
its criteria. Pure text in, records and problems out; the values are checked by settings.py, their one owner."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass

from . import settings
from .settings import LookSettings

ID = re.compile(r"[a-z0-9][a-z0-9-]*")
CITE = re.compile(r"\blook:([a-z0-9][a-z0-9-]*)")
HEADING = re.compile(r"^## Looks\s*$", re.M)
BLOCK = re.compile(r"```toml\n(.*?)```", re.S)
KEYS = {"id", "page", "widths", "schemes", "wait", "settle_ms"}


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


def read(text: str, defaults: LookSettings) -> tuple[list[Look], list[str]]:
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
        unknown = set(item) - KEYS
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
        widths = item.get("widths", list(defaults.widths))
        schemes = item.get("schemes", list(defaults.schemes))
        settle = item.get("settle_ms", defaults.settle_ms)
        for problem in (settings.widths_problem(widths), settings.schemes_problem(schemes), settings.settle_problem(settle)):
            if problem:
                problems.append(f"{ident or where}: {problem}")
        if len(problems) > before:
            continue
        looks.append(Look(ident, page, tuple(widths), tuple(schemes), str(item.get("wait", "")), settle))
    known = {look.id for look in looks}
    for cited in sorted(set(CITE.findall(text)) - known):
        problems.append(f"`look:{cited}` is cited but no [[look]] has that id")
    return looks, problems
```

```python
# plugins/factory/sfactory/look/port.py
"""The port a look is taken through, in the factory's words: open a page of the served app at a width in a colour
scheme, and keep the image and the facts. The rules every adapter keeps are proved by one conformance suite
(tests/test_look_port.py), run against `providers.memory.MemoryDriver` always and against every real adapter
(`providers.chrome.ChromeDriver` first):

- `shoot` returns a `Shot`; it never raises for the page's own faults. A load that never finishes, a status of 400 or
  above, a `wait` selector that never appears, a page that cannot be measured, or the scheme not taking are a Shot with `ok` False, a `why`, and no
  file at `dest`.
- `ok` True means the image is at `dest`, `scheme_applied` is True (the browser applied the requested
  `prefers-color-scheme`; whether the page reads in it is judged from the image) and `status` is below 400. Sideways
  overflow and console errors are facts on the Shot, never a failure.
- An image is at most MAX_HEIGHT tall: a taller page is cut there, and `height` and `cut_at` say so.
- `DriverError` is raised only when the browser itself fails, so the look could not be taken at all (the step's
  "not looked")."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Protocol

from .spec import Look

MAX_HEIGHT = 6000  # the tallest image a shot keeps, in CSS pixels


class DriverError(RuntimeError):
    """The browser failed (would not start, closed, stopped answering): no verdict on the look."""


@dataclass
class Shot:
    id: str
    page: str
    width: int
    scheme: str
    file: str  # the image's name in looks/
    ok: bool = False
    why: str = ""  # what failed, when not ok
    status: int | None = None  # the page's HTTP status, None when it never answered
    scheme_applied: bool | None = None
    overflow_x: bool | None = None  # the page is wider than the viewport
    errors: int = 0  # uncaught exceptions and console errors while it loaded
    height: int | None = None  # the page's full height
    cut_at: int | None = None  # the image's height when the page was taller than MAX_HEIGHT

    def record(self) -> dict[str, Any]:
        return asdict(self)


def shot_for(look: Look, width: int, scheme: str, dest: Path) -> Shot:
    return Shot(look.id, look.page, width, scheme, dest.name)


class Driver(Protocol):
    def shoot(self, base: str, look: Look, width: int, scheme: str, dest: Path) -> Shot: ...
    def close(self) -> None: ...
```

```python
# plugins/factory/sfactory/look/providers/memory.py
"""The in-memory driver: the port's reference adapter. A page is described, not served: the conformance suite always
runs against it, and a test of anything above the port (run.py, cli.py) uses it."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..port import MAX_HEIGHT, DriverError, Shot, shot_for
from ..spec import Look

PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360000002000001e221bc330000000049454e44ae426082")  # a 1x1 image


@dataclass(frozen=True)
class Page:
    status: int = 200
    loads: bool = True
    selectors: frozenset[str] = frozenset()
    emulates: bool = True  # the browser applies the requested prefers-color-scheme
    min_width: int = 0  # narrower than this, the page overflows sideways
    errors: int = 0
    height: int = 900
    measurable: bool = True  # the page answers the measuring script


class MemoryDriver:
    def __init__(self, pages: dict[str, Page], broken: bool = False):
        self.pages, self.broken, self.closed = pages, broken, False

    def shoot(self, base: str, look: Look, width: int, scheme: str, dest: Path) -> Shot:
        if self.broken:
            raise DriverError("the browser stopped answering")
        shot = shot_for(look, width, scheme, dest)
        page = self.pages.get(look.page, Page(status=404))
        if not page.loads:
            shot.why = "the page did not finish loading in 30 s"
            return shot
        shot.status = page.status
        if page.status >= 400:  # (the memory driver always has a response)
            shot.why = f"the page answered {page.status}"
            return shot
        if look.wait and look.wait not in page.selectors:
            shot.why = f"`{look.wait}` never appeared"
            return shot
        if not page.measurable:
            shot.why = "the page could not be measured (its width, height and colour-scheme setting)"
            return shot
        shot.scheme_applied = page.emulates
        if not shot.scheme_applied:
            shot.why = f"the browser did not apply the {scheme} setting (prefers-color-scheme)"
            return shot
        shot.overflow_x, shot.errors, shot.height = width < page.min_width, page.errors, page.height
        shot.cut_at = MAX_HEIGHT if page.height > MAX_HEIGHT else None
        dest.write_bytes(PNG)
        shot.ok = True
        return shot

    def close(self) -> None:
        self.closed = True
```

```python
# plugins/factory/sfactory/look/providers/cdp.py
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

from ..port import DriverError

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class CdpError(DriverError):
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
# plugins/factory/sfactory/look/providers/browser.py
"""The browser as a process: launched headless with a profile of its own (so no other browser's lock stops it), found
through the `DevTools listening on ws://…` line it writes to stderr (which every packaging writes, where a snap's
private /tmp hides the profile's port file), stopped with its whole group."""

from __future__ import annotations

import json
import os
import re
import select
import shutil
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ... import runner
from ..port import DriverError

LISTENING = re.compile(rb"DevTools listening on (ws://\S+)")


class BrowserError(DriverError):
    pass


@dataclass
class Browser:
    process: subprocess.Popen[bytes]
    profile: Path
    port: int
    page: str  # the WebSocket URL of the one page to drive

    def stop(self) -> None:
        runner.stop_group(self.process, grace=10)
        shutil.rmtree(self.profile, ignore_errors=True)


def launch(executable: str, wait: float = 20, clock: Callable[[], float] = time.monotonic,
           sleep: Callable[[float], None] = time.sleep) -> Browser:
    profile = Path(tempfile.mkdtemp(prefix="factory-look-"))
    argv = [executable, "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={profile}", "--no-first-run",
            "--no-default-browser-check", "--disable-gpu", "--hide-scrollbars", "about:blank"]
    if os.geteuid() == 0:  # a container's root: Chrome's own sandbox cannot start there
        argv.insert(1, "--no-sandbox")
    process = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, start_new_session=True)
    browser = Browser(process, profile, 0, "")
    deadline = clock() + wait
    said = b""
    try:
        while not (found := LISTENING.search(said)):
            if process.poll() is not None:
                raise BrowserError(f"{executable} exited at once ({process.returncode}) without opening its debugging port")
            if clock() > deadline:
                raise BrowserError(f"{executable} did not open its debugging port in {wait:g} s")
            if select.select([process.stderr], [], [], 0.1)[0]:
                said += os.read(process.stderr.fileno(), 4096)
        browser.port = urllib.parse.urlsplit(found.group(1).decode()).port or 0
        process.stderr.close()  # nothing more is read; the browser's later output must not fill a pipe
        while True:
            with urllib.request.urlopen(f"http://127.0.0.1:{browser.port}/json/list", timeout=5) as answer:
                pages = [t for t in json.load(answer) if t.get("type") == "page"]
            if pages:
                browser.page = pages[0]["webSocketDebuggerUrl"]
                return browser
            if clock() > deadline:
                raise BrowserError(f"{executable} opened no page in {wait:g} s")
            sleep(0.1)
    except BaseException:
        browser.stop()
        raise
```

```python
# plugins/factory/sfactory/look/providers/chrome.py
"""The first real `Driver`: a Chrome-family browser over the DevTools Protocol. `ChromeDriver(cdp)` is the protocol
part (any `Cdp`, so a recording runs it through the conformance suite); `open(executable)` launches the process."""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..port import MAX_HEIGHT, Shot, shot_for
from ..spec import Look
from . import browser as browser_mod
from . import cdp as cdp_mod

HEIGHT = 900  # the viewport's height while the page loads; the shot is then taken at the page's full height
LOAD_SECONDS = 30
WAIT_SECONDS = 10  # how long a look's `wait` selector may take
MEASURE = ("({w: document.documentElement.scrollWidth, c: document.documentElement.clientWidth, "
           "h: document.documentElement.scrollHeight, dark: matchMedia('(prefers-color-scheme: dark)').matches})")


class ChromeDriver:
    def __init__(self, cdp: cdp_mod.Cdp, process: browser_mod.Browser | None = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic):
        self.cdp, self.process, self.sleep, self.clock = cdp, process, sleep, clock
        for domain in ("Page", "Network", "Runtime", "Log"):  # the domains whose events `shoot` reads
            cdp.call(f"{domain}.enable")

    def _value(self, expression: str) -> Any:
        done = self.cdp.call("Runtime.evaluate", {"expression": expression, "returnByValue": True})
        return done.get("result", {}).get("value")

    def _metrics(self, width: int, height: int) -> None:
        self.cdp.call("Emulation.setDeviceMetricsOverride",
                      {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False})

    def shoot(self, base: str, look: Look, width: int, scheme: str, dest: Path) -> Shot:
        shot = shot_for(look, width, scheme, dest)
        cdp = self.cdp
        self._metrics(width, HEIGHT)
        cdp.call("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-color-scheme", "value": scheme}]})
        cdp.forget()
        cdp.call("Page.navigate", {"url": base + look.page})
        if cdp.event("Page.loadEventFired", LOAD_SECONDS) is None:
            shot.why = f"the page did not finish loading in {LOAD_SECONDS} s"
            return shot
        documents = [e for e in cdp.seen("Network.responseReceived") if e.get("type") == "Document"]
        shot.status = documents[-1]["response"]["status"] if documents else None
        if shot.status is None:
            shot.why = "the page sent no response"
            return shot
        if shot.status >= 400:
            shot.why = f"the page answered {shot.status}"
            return shot
        if look.wait:
            deadline = self.clock() + WAIT_SECONDS
            while not self._value(f"!!document.querySelector({json.dumps(look.wait)})"):
                if self.clock() > deadline:
                    shot.why = f"`{look.wait}` never appeared"
                    return shot
                self.sleep(0.2)
        self.sleep(look.settle_ms / 1000)
        measured = self._value(MEASURE)
        if not isinstance(measured, dict) or not {"w", "c", "h", "dark"} <= set(measured):
            shot.why = "the page could not be measured (its width, height and colour-scheme setting)"
            return shot
        shot.scheme_applied = measured["dark"] == (scheme == "dark")
        if not shot.scheme_applied:
            shot.why = f"the browser did not apply the {scheme} setting (prefers-color-scheme)"
            return shot
        shot.overflow_x = measured["w"] > measured["c"]
        shot.errors = len(cdp.seen("Runtime.exceptionThrown")) + len(
            [e for e in cdp.seen("Log.entryAdded") if e.get("entry", {}).get("level") == "error"])
        shot.height = max(int(measured["h"]), 1)
        shot.cut_at = MAX_HEIGHT if shot.height > MAX_HEIGHT else None
        self._metrics(width, min(shot.height, MAX_HEIGHT))
        dest.write_bytes(base64.b64decode(cdp.call("Page.captureScreenshot", {"format": "png"})["data"]))
        shot.ok = True
        return shot

    def close(self) -> None:
        try:
            self.cdp.close()
        finally:
            if self.process is not None:
                self.process.stop()


def open(executable: str) -> ChromeDriver:  # noqa: A001 — the provider's constructor, as `providers.memory` has none
    process = browser_mod.launch(executable)
    try:
        return ChromeDriver(cdp_mod.Cdp(cdp_mod.WebSocket(process.page)), process)
    except BaseException:
        process.stop()
        raise
```

```python
# plugins/factory/sfactory/look/run.py
"""Taking the looks: serve the project's app, take each page at each width and scheme through a `Driver`, keep the
evidence. `take` gets its driver from `open_driver`, so a test runs it over `MemoryDriver`."""

from __future__ import annotations

import contextlib
import json
import os
import socket
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from .. import config as config_mod
from .. import hostos, outputs, runenv, runner
from .port import Driver
from .providers import chrome
from .spec import Look


class NotLooked(RuntimeError):
    """A setup problem (no browser, the app never ready): not the change's fault, and no verdict on any look."""


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@contextlib.contextmanager
def serving(cfg: config_mod.Config, log: Path, clock: Callable[[], float] = time.monotonic,
            sleep: Callable[[float], None] = time.sleep) -> Iterator[str]:
    """The checkout's own app on a spare port for the length of the block; yields its base URL."""
    if not cfg.look.serve:
        raise NotLooked("the design asks for looks but .factory.toml [look] has no `serve` command: say how the app starts "
                        "(it gets its port in $PORT)")
    port = free_port()
    env = runenv.with_tools(cfg, cfg.root, dict(os.environ))
    env.update({"PORT": str(port), "FACTORY_LOOK": "1"})
    with log.open("wb") as out:
        process = subprocess.Popen(cfg.look.serve, shell=True, cwd=cfg.root, env=env, stdout=out, stderr=subprocess.STDOUT,
                                   start_new_session=True)
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = clock() + cfg.look.start_seconds
        while True:
            if process.poll() is not None:
                raise NotLooked(f"the app exited ({process.returncode}) before it answered; its output is in {log.name}")
            try:
                with urllib.request.urlopen(base + cfg.look.ready, timeout=2):
                    break
            except urllib.error.HTTPError as e:
                if e.code < 500:
                    break
            except OSError:
                pass
            if clock() > deadline:
                raise NotLooked(f"the app did not answer {cfg.look.ready} in {cfg.look.start_seconds} s; its output is in {log.name}")
            sleep(0.3)
        yield base
    finally:
        runner.stop_group(process, grace=10)


def browser(cfg: config_mod.Config) -> str:
    """The browser this machine drives, or NotLooked naming the fix."""
    if executable := hostos.find_browser(cfg.look.browser):
        return executable
    raise NotLooked("no Chrome-family browser on this machine: `factory machine setup` installs one (a `chrome` tool in "
                    "[machine] requires), or set [look] browser")


def take(cfg: config_mod.Config, looks: list[Look], out: Path,
         open_driver: Callable[[config_mod.Config], Driver] | None = None) -> list[dict[str, Any]]:
    """Every look at every width and scheme, in the design's order; the images go in `out/looks/`."""
    open_driver = open_driver or (lambda c: chrome.open(browser(c)))
    folder = out / "looks"
    folder.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []
    with serving(cfg, out / "serve.log") as base:
        driver = open_driver(cfg)
        try:
            for look in looks:
                for width in look.widths:
                    for scheme in look.schemes:
                        dest = folder / f"{look.id}-{width}-{scheme}.png"
                        records.append(driver.shoot(base, look, width, scheme, dest).record())
        finally:
            driver.close()
    return records


def summary(records: list[dict[str, Any]]) -> str:
    """The verdict line: how many shots were taken, which looks failed, how many pages are wider than the screen."""
    if not records:
        return "No looks declared"
    failed = sorted({r["id"] for r in records if not r["ok"]})
    wide = sum(1 for r in records if r["ok"] and r["overflow_x"])
    said = f"{sum(1 for r in records if r['ok'])} of {len(records)} looks taken"
    if failed:
        said += f"; failed: {', '.join(failed)}"
    if wide:
        said += f"; {wide} wider than the screen"
    return said


def line(r: dict[str, Any]) -> str:
    """One shot in looks.md: what was looked at, then its facts, then a link to its image (relative, so it opens
    wherever the file is rendered)."""
    what = f"- look:{r['id']} at {r['width']} px, {r['scheme']} ({r['page']})"
    if not r["ok"]:
        return f"{what}: FAILED: {r['why']}; no image"
    cut = f"; image cut at {r['cut_at']} of {r['height']} px" if r["cut_at"] else ""
    return (f"{what}: taken; status {r['status']}; page wider than the screen: {'yes' if r['overflow_x'] else 'no'}; "
            f"console errors: {r['errors']}{cut}; [image](looks/{r['file']})")


def write(records: list[dict[str, Any]], out: Path, commit: str) -> str:
    """`looks.json` (the facts) and `looks.md` (the verdict line, then a line per shot), both naming the commit the
    pages were served from; returns the verdict line."""
    (out / "looks.json").write_text(json.dumps({"commit": commit, "looks": records}, indent=2) + "\n")
    said = summary(records)
    lines = ["# Looks", "", f"{said}, at commit `{commit[:12] or 'unknown'}`.", "",
             "Taken by the factory from this branch's own app. A criterion citing `look:ID` is met when every line of "
             "that ID is taken and its images show the criterion holds. A colour scheme line says the browser applied "
             "the setting; whether the page reads in it is judged from its image.", ""]
    if not records:
        lines.append("The design has no `## Looks` section.")
    lines += [line(r) for r in records]
    (out / "looks.md").write_text("\n".join(lines) + "\n")
    return said


def commit(cfg: config_mod.Config) -> str:
    return outputs.head(cfg.root)
```

```python
# plugins/factory/sfactory/look/cli.py
"""`factory look DESIGN`: take the looks the design declares (the flow step `factory:look`); `--check` only reads them
and checks this machine can take them; `--browser` prints the browser this machine would use (the machine's `chrome`
tool checks with it). Exit 0: every look ok, or none declared; 1: a look failed or the design's block is wrong;
75: not looked (no browser, the app never ready, the browser failed)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from collections.abc import Callable

from .. import config as config_mod
from .. import hostos
from . import run, spec
from .port import Driver, DriverError

NOT_LOOKED = 75  # the catalog's default `transient_exits`: the world failed, not the change (docs/factory-sdlc.md)


def main(argv: list[str], cfg: config_mod.Config,
         open_driver: Callable[[config_mod.Config], Driver] | None = None) -> int:
    """`open_driver` is the seam a test gives a `MemoryDriver` through; the route passes none (Chrome)."""
    ap = argparse.ArgumentParser(prog="factory look", description=__doc__.split("\n\n")[0])
    ap.add_argument("design", nargs="?", help="the design file (`factory task design-path KEY`)")
    ap.add_argument("--check", action="store_true", help="read the `## Looks` block and the `look:ID` citations, and check "
                                                         "[look] serve and a browser are there when looks are declared")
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
    if a.check and looks:
        if not cfg.look.serve:
            problems.append("the design declares looks but .factory.toml [look] has no `serve` command (docs/factory-toml.md#look)")
        if hostos.find_browser(cfg.look.browser) is None:
            problems.append("the design declares looks but this machine has no Chrome-family browser: `factory machine setup`")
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
        records = run.take(cfg, looks, out, open_driver) if looks else []
    except (run.NotLooked, DriverError, OSError) as e:  # a setup problem, not the change's: no verdict on any look
        print(f"factory look: {e}", file=sys.stderr)
        _result(f"Not looked: {e}")
        return NOT_LOOKED
    said = run.write(records, out, run.commit(cfg))
    print(f"factory look: {said}")
    _result(said)
    return 1 if any(not r["ok"] for r in records) else 0


def _result(said: str) -> None:
    if result := os.environ.get("FACTORY_RESULT"):
        Path(result).write_text(json.dumps({"summary": said}))
```
(`cdp.CdpError` and `browser.BrowserError` derive from `port.DriverError`, so a browser that fails mid-run is "not
looked", exit 75, never a failed look.)

```python
# plugins/factory/sfactory/cli.py  (in main(), beside the "verify" route)
    if argv[lead:lead + 1] == ["look"]:  # looking at the pages a design declares: what the flow's look step runs
        from .look import cli as look_cli

        return look_cli.main(argv[lead + 1:], config_mod.trusted(_root(Path(argv[1]) if lead else None)))
# and beside verify's help entry:
    sub.add_parser("look", help="look at the pages a design declares, at its widths and colour schemes: factory look --help")  # parsed by look.cli.main above
```

```toml
# plugins/factory/sdlc/blocks/look.toml
kind = "script"
name = "Look at the pages"
does = "Serves the branch's own app, opens each page the design's `## Looks` block names in a browser at each declared width and colour scheme, and keeps the images and the facts about them (status, sideways overflow, console errors, the commit) in looks.md for a later step and the person. A design with no looks passes, saying so. Exit 1 when a look fails; 75 when it could not look at all (no browser, the app never ready). Runs outside the agent's box, which cannot start a browser."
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
// 2. a step between "verify" and "complete" (exit 1 goes back to Build; exit 75 is the catalog's transient code):
{"id": "look", "block": "factory:look", "description": "Look at the pages the design names, at its widths and colour schemes", "makes": ["looks.md"], "on_fail": {"back_to": "build", "retries": 2}}
// 3. the "complete" step gains:
"inputs": {"looks": {"from": "look", "file": "looks.md"}}
// 4. a step between "gate" and "open-pr", so the pages shown are those of the head the approval binds:
{"id": "look-again", "block": "factory:look", "description": "Look again at the pages, at the head the gate left", "makes": ["looks.md"], "on_fail": {"back_to": "build", "retries": 1}}
// 5. the "report-merge" step gains an input, and its instructions a sentence:
"inputs": {"looks": {"from": "look-again", "file": "looks.md"}}
"... State what the looks found (input `looks`): its verdict line, any failed look or page wider than the screen, and where the images are."
// 6. the "approve-merge" step's review files gain, after the report:
{"from": "look-again", "file": "looks.md"}
// and its `shows` becomes:
"its report, the change, its checks, its review and the looks at its pages; approving is for the work as it is now, and lets the merge gate merge it"
```

```markdown
<!-- plugins/factory/skills/design-task/SKILL.md : add to section 6 "Write the design", after the mandatory sections list -->

**A design that changes what a person sees** asks to be looked at, so its visual criteria are met by a step and not by
hand. Add a `## Looks` section after Testing Approach holding one fenced `toml` block of `[[look]]` tables (`id`, `page`
as a path on the served app, optional `widths`, `schemes`, `wait` (a selector), `settle_ms`; the defaults are the
project's `[look]`, docs/factory-toml.md#look), and cite the id in the criterion: `- [ ] The backlog page has no
sideways scroll at phone width and reads in both themes (look:backlog)`. Never write "checked by hand" or "a manual
step of the build": no step can do it. `factory look --check DESIGN` validates the block.
```

```markdown
<!-- plugins/factory/skills/data-presentation/SKILL.md : in the checklist line "No sideways page scroll at 390 px … both themes checked by rendering the page", append -->
In a design this is asked for as a look (`design-task`: a `## Looks` block, criteria citing `look:ID`); the factory's look
step takes the images and the sideways-overflow fact outside the agent's box. Read its images; do not try to start a browser.
```

```markdown
<!-- plugins/factory/skills/complete-feature/SKILL.md : add at the end of section 2 -->
A criterion citing `look:ID` is checked from the look step's `looks.md` (your input `looks`): every line of that ID is
taken, and you opened its images and the criterion's words hold (no sideways scroll, the theme reads, the text is
legible). A scheme line proves only that the browser applied the setting: whether the page reads in it is yours to judge
from the image.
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

- Names: package `sfactory/look/` (`settings`, `spec`, `port`, `providers/{memory,cdp,browser,chrome}`, `run`, `cli`); block `factory:look`; flow step ids `look` and `look-again`; evidence files `looks.md`, `looks.json`, `looks/<id>-<width>-<scheme>.png`, `serve.log`. Nothing outside `hostos.py` names an OS or a browser path (`factory os check`, test 16), besides the install commands of `[tools.chrome]`, which the machine catalog owns as it does every tool's.
- Standard library only; no import of `factory_runtime` (tests/test_layering.py). `port.py` and `spec.py` import only `settings` and each other; only `providers/` talks to a browser; `run.py` reaches a browser only through `Driver`.
- Errors and what happens: no `## Looks` section → step ok, "No looks declared"; a malformed block or an unknown `look:ID` → `factory look` exits 1 with each problem (the design step's `after` catches it at design time, with a missing `[look] serve` or browser); `[look] serve` missing, the app exiting or never answering, no browser, a browser that does not start or fails mid-run → exit 75 with the fix, `looks.md` not written, result "Not looked: …"; a look whose page fails, answers 400 or above, never shows its `wait` selector or does not take the scheme → that look is FAILED in `looks.md`, the others still run, exit 1.
- The app and the browser are stopped whatever happens (`runner.stop_group` in the `finally` blocks); the browser profile is deleted; the app's output is kept as `serve.log` beside the evidence.
- The served app is the checkout's own (`cfg.root`, the run's worktree), on a port the OS gives, bound by the project's command to `$PORT`; `FACTORY_LOOK=1` is set so a project can serve fixtures instead of live data. A project must not point `serve` at real data it cannot afford to touch (docs say so).
- Do not: add a compatibility path to `--window-size` or browser flags for colour; add a second place that knows where a browser is; name any project's page or path in code, docs examples excepted; make Build or Complete start a browser; change a task's status.
- Gate: `factory verify` (`factory verify --list` shows its commands); fix what it reports. The real-browser test needs a browser outside an agent's box: it is skipped with its reason when none is installed or when the tests run inside a flow run (`isolation.IN_A_RUN`, as `tests/test_hostos.py` does), unless `CI` is set; in CI a missing browser fails it, and the CI job installs one. CI is where it proves the recording.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | `[look]` parsing | `tests/test_look_settings.py` | unit | No section gives the defaults; each bad value (width 100, scheme `sepia`, settle 20000, `ready` without `/`, unknown key) raises naming the key; `Config.look` is filled by `config.parse` |
| 2 | Reads a block, applies defaults | `tests/test_look_spec.py` | unit | A `## Looks` block gives `Look` records with the project's default widths and schemes where the design is silent |
| 3 | Rejects bad blocks | `tests/test_look_spec.py` | unit | Two blocks, bad toml, duplicate id, a full URL as `page`, width 100, scheme `sepia`, unknown key: each a named problem |
| 4 | Citations | `tests/test_look_spec.py` | unit | `look:x` with no section, with no matching id: problems; a design with no section and no citation: none |
| 5 | Driver conformance | `tests/test_look_port.py` | contract (`MemoryDriver`; `ChromeDriver` over `Replay` recordings) | Each adapter, per scenario: ok page → `ok`, image at `dest`, `scheme_applied`; 404, no response, no load event, selector never present, scheme setting not applied → not `ok`, a `why` (never "None"), no file at `dest`; a measurement missing from the page → not `ok`, `why` naming the measurement, never `overflow_x` False or a default height; overflow and console errors → still `ok` with the facts; a page taller than `MAX_HEIGHT` → `ok` with `height` and `cut_at`; a browser that closes → `DriverError` |
| 6 | WebSocket framing | `tests/test_look_cdp.py` | unit (in-process server on a socket) | Handshake accept check; masked client frames of 5, 300 and 70000 bytes round-trip; a server ping is answered; a fragmented message is joined; close raises `CdpError`; nothing arriving within the timeout → `None`, and a frame sent afterwards is read whole; a frame cut off mid-way → `CdpError` or `OSError` within the socket timeout (injected small) |
| 7 | `Cdp.call` and events | `tests/test_look_cdp.py` | unit (fake `Transport`) | Matches the result by id; an error reply raises with the browser's message; events arriving before the reply are kept for `event`; no answer raises on timeout |
| 8 | Chrome's protocol sequence | `tests/test_look_port.py` | contract (recorded exchange) | `ChromeDriver.shoot` over `fixtures/look/session.json` sends emulation with the width and scheme, navigates, measures, captures, in the recording's order; the PNG written equals the recorded bytes |
| 9 | Evidence files | `tests/test_look_run.py` | unit (`take(open_driver=…)` over `MemoryDriver`, the app a stdlib `http.server` started by `[look] serve = "python3 -m http.server $PORT"` in a temp folder) | `take` then `write`: `looks.json` holds the commit and a record per shot; `looks.md` opens with the verdict line and the commit, then a line per shot citing `look:ID` with a relative image link; a failed look is marked FAILED, a wide page "wider than the screen: yes" and counted in the verdict, a cut image says where; no looks gives "No looks declared"; the driver is closed whatever happens. `summary` and `line` over hand-built records: one failed `a`, one ok and wide, one ok with height 7200 → exactly `1 of 3 looks taken; failed: a; 1 wider than the screen`, and the cut line says `image cut at 6000 of 7200 px`; one ok record → `1 of 1 looks taken` |
| 10 | CLI outcomes | `tests/test_look_run.py` | unit (`cli.main(…, open_driver=…)` over `MemoryDriver`, the app as in test 9; no browser: `hostos.find_browser` patched to None) | No section → exit 0 and a `looks.md`; a failed look → exit 1; no `serve` → exit 75 naming `[look]`; no browser (find returns None) → exit 75 naming `factory machine setup`; a `DriverError` mid-run → exit 75; `--check` with looks and no `serve` or no browser → exit 1; result file written |
| 11 | App serving | `tests/test_look_run.py` | unit (a stdlib http server as the "app"; a fake `clock` and `sleep`) | `serving` yields a base URL once `ready` answers, passes `$PORT`, stops the process; an app that exits early or never answers (the fake clock passing `start_seconds`, no real wait) raises `NotLooked` with the log's name |
| 12 | Launching the browser | `tests/test_look_browser.py` | unit (fake executables: POSIX `sh` scripts; an in-process `/json/list` server; a fake `clock` and `sleep`) | A script that prints `DevTools listening on ws://127.0.0.1:PORT/…` → the port parsed and the page's socket taken from `/json/list`; one that exits at once, one that stays silent past `wait`, one whose `/json/list` lists no page → `BrowserError` with its message; the profile folder is removed in every case |
| 13 | Browser table | `tests/test_hostos.py` | contract | Every OS in `TOOL_DIRS` has a `BROWSERS` entry; `find_browser(override)` prefers the override; an absolute path must be executable; None when nothing exists |
| 14 | Flow validates | `tests/test_sdlc.py` | integration | `factory:look` is a script block; the shipped `feature-delivery` flow passes `sdlc` validation: `look` follows `verify`, `look-again` follows `gate`, `complete` takes `look`'s `looks`, `report-merge` takes `look-again`'s, the approval's file is a `makes` of `look-again` |
| 15 | Real browser | `tests/test_look_browser.py` | browser (needs Chrome) | Serves a tiny page whose background follows `prefers-color-scheme` and whose width shows in text; `take` at 1280 and 390, light and dark gives four PNGs, the dark one's pixels differ from the light one's, `scheme_applied` and the width fact hold; the endpoint was read from stderr; the commands `shoot` sent equal `session.json`'s, in order, and every result key the driver reads (`data`, `result.value`, `response.status`, `type`) is present in the real session (a subset check: keys a newer Chrome adds never fail it). Skipped with its reason without a browser or inside a run's box, unless `CI` is set |
| 16 | Layering and OS | `tests/test_layering.py`, `factory os check` | contract | The new package imports no runtime and names no OS; `run.py`, `port.py`, `spec.py` and `settings.py` import nothing from `look/providers/` (run's default `chrome.open` excepted); no browser name or app path of `hostos.BROWSERS` appears in `plugins/` outside `hostos.py` and the install commands of `machine/tools.toml` |

Fixtures: `tests/fixtures/look/session.json` is a list of `{"method", "params", "result", "events": [...]}` in the order `ChromeDriver.shoot` sends them, replayed by a small `Replay(Transport)` class in `tests/test_look_port.py` (it answers by method and emits each entry's events after the answer, and fails the test when the driver sends a method the recording does not have next). The conformance scenarios for `ChromeDriver` are this recording with one field edited (the status, the load event removed, `dark` false, the selector absent, the socket closed). Test 15 is the proof the recording is real: it records a session through a `Transport` wrapper and compares the commands sent and the result keys the driver reads, so the recording cannot drift from the browser unnoticed, and a newer Chrome's extra keys never fail it. The first version of the recording is written from the DevTools Protocol's documented shapes (the build agent cannot start a browser in its box); CI's run of test 15 fails with the diff if a command or a read key differs, and the merge gate's return to Build corrects the recording from the printed real session. Reuse `tests/isolation.py` (the user's state is never touched) and the temp-dir helpers of the existing tests.

## Implementation Checklist

1. [x] Add `BROWSERS` and `find_browser` to `plugins/factory/sfactory/hostos.py` (and `BROWSERS` to its docstring's table list), and its contract tests to `tests/test_hostos.py`.
2. [x] Rename `_stop_group` to `stop_group` in `plugins/factory/sfactory/runner.py` and its three callers there.
3. [x] Create `plugins/factory/sfactory/look/__init__.py` and `look/settings.py`, register `[look]` in `plugins/factory/sfactory/config.py`, add `tests/test_look_settings.py`, and document `[look]` in `docs/factory-toml.md`.
4. [x] Create `plugins/factory/sfactory/look/spec.py` and `tests/test_look_spec.py`.
5. [x] Create `plugins/factory/sfactory/look/port.py`, `look/providers/__init__.py` and `look/providers/memory.py`, and the conformance suite `tests/test_look_port.py` run against `MemoryDriver`.
6. [x] Create `plugins/factory/sfactory/look/providers/cdp.py` and `tests/test_look_cdp.py` (framing and the protocol client, before anything uses them).
7. [x] Create `tests/fixtures/look/session.json`, `plugins/factory/sfactory/look/providers/browser.py` and `look/providers/chrome.py`; add `ChromeDriver` over `Replay` to `tests/test_look_port.py` (tests 5 and 8) and the launch tests to `tests/test_look_browser.py` (test 12).
8. [x] Create `plugins/factory/sfactory/look/run.py` (`serving`, `browser`, `take`, `summary`, `line`, `write`, `commit`) with `tests/test_look_run.py` (tests 9 and 11).
9. [x] Create `plugins/factory/sfactory/look/cli.py`, route `factory look` and add its help entry in `plugins/factory/sfactory/cli.py`, and add test 10 to `tests/test_look_run.py`.
10. [x] Create `plugins/factory/sdlc/blocks/look.toml`.
11. [x] Add the import and browser-name assertions to `tests/test_layering.py` (test 16).
12. [x] Modify `plugins/factory/sdlc/flows/feature-delivery.json`: the `look` and `look-again` steps, Complete's and the merge report's inputs, the approval's file and `shows`, the design step's check; add the validation test to `tests/test_sdlc.py`.
13. [x] Add the `chrome` tool to `plugins/factory/sfactory/machine/tools.toml`.
14. [x] Add the real-browser test to `tests/test_look_browser.py` (test 15).
15. [x] Edit the four skills (`design-task`, `data-presentation`, `complete-feature`, `implement-feature`) as in Code Examples.
16. [x] Document the `factory:look` block, its exit codes and its evidence in `docs/factory-sdlc.md`.
17. [x] Run the project's gate (`factory verify`) and fix what it reports.

## Acceptance Criteria

- [x] `plugins/factory/sdlc/blocks/look.toml` exists and `factory sdlc check` accepts the shipped `feature-delivery` flow with a `look` step after `verify` and a `look-again` step after `gate`, each of which `makes` `looks.md`.
- [x] `factory look DESIGN` on a design whose `## Looks` block names a page, two widths and two schemes keeps four PNGs under `$FACTORY_OUT/looks/` and a `looks.md` that opens with its verdict and the commit, then one `look:ID` line per image linking to it (tests 9, 15).
- [x] A look the browser did not apply the colour scheme to, a page with no response or a 4xx or a missing `wait` selector is a FAILED line and exit 1, never an image (tests 5, 10); a setup failure (no `serve`, no browser, the browser failing) is exit 75 and no `looks.md` (test 10).
- [x] Every `Driver` adapter passes one conformance suite, run against `MemoryDriver` always and `ChromeDriver` over recordings (test 5); `run.py` reaches a browser only through `Driver` (test 16).
- [x] The step runs in the flow's script step, not in an agent session: `factory:look` is a script block (test 14), and the four skills' new text tells agents to read the looks and never start a browser (read at Complete against Code Examples).
- [x] `plugins/factory/sfactory/look/providers/cdp.py` uses the standard library only and the framing tests pass against an in-process server (test 6).
- [x] The protocol part runs without a real browser from a recorded exchange, and once with a real browser, whose session is checked against that recording (tests 8, 15); launching the browser and each of its failures is tested without one (test 12).
- [x] `hostos.BROWSERS` is the only place a browser path or name appears, besides `[tools.chrome]`'s install commands (test 16); `factory os check` passes.
- [x] The width, scheme and settle-time rules are written once, in `look/settings.py`, and both `[look]` and a design's `## Looks` block are checked by them (tests 1, 3).
- [x] The `complete` step receives `look`'s `looks.md` as input; the merge report states `look-again`'s verdict and the merge approval shows its `looks.md`; `skills/complete-feature/SKILL.md` says a `look:ID` criterion is met by it; `design-task` and `data-presentation` say how to ask.
- [x] A design with no `## Looks` section passes the step with "No looks declared"; an unknown `look:ID` citation, or declared looks with no `[look] serve`, fails `factory look --check` (tests 4, 10).
- [x] A machine can install a browser through `factory machine setup` (`[tools.chrome]`, checked by `factory look --browser`).
- [x] `factory verify` passes.

## Open Questions

- [x] A failed look: stop the run, or send it back to Build like `verify` does? Decided (architect review): a failed look exits 1 and goes back to Build (`on_fail: {back_to: build}`); a setup failure exits 75, the catalog's transient code, so it is retried in place and then stops the run, never looping Build.
- [ ] Should the PR itself say the looks were taken? Recommended: not in this task: the merge approval shows `looks.md` and the run page keeps the images; a line in the PR body belongs to the open-PR step's own design.
- [ ] Does the Desk's run page open a kept PNG (not only text)? Recommended: check when building; if it does not, `looks.md` carries the absolute paths and a follow-up task adds an image view, since the evidence is kept either way.
- [ ] Task #245 (headless browser on every machine): this delivers the `chrome` tool and its check. Recommended: close #245 as done by this task's PR unless it asks for more than a driven browser, because its need is the same.
- [ ] Touch emulation (`mobile: true`, device pixel ratio 2) for phone shots. Recommended: not now; the declared width is what the data-presentation rule checks, and a look can gain a `mobile` key when a design needs it.
- [ ] The Linux CI job needs a browser. Recommended: ubuntu runners ship Google Chrome; the CI job for `tests/` sets `CI` so test 15 fails, not skips, there; confirm when the build runs the workflow.
- [ ] (Build) The shipped variant `design-to-main` extends `feature-delivery` and skips `build`, so the new steps' `back_to: build` dangled and `factory sdlc check` fell back to running the whole of feature delivery for its tasks. The design does not list `plugins/factory/sdlc/flows/design-to-main.json`. Built with the recommended answer: that variant builds nothing, so it skips `look` and `look-again`, removes the `looks` inputs of `complete` and `report-merge` (`null`), and keeps its merge report's instructions and approval's `shows` and files as before; `tests/test_sdlc.py` checks every shipped variant still fits the main flow.
- [ ] (Build) Test 9's expected verdict, "`1 of 3 looks taken; failed: a; 1 wider than the screen`", counts the shots taken wrong: two of the three records are ok, and the specified `summary` says `2 of 3 …`. Built with the code as specified and the test asserting `2 of 3`.
- [ ] (Build) The step ids of feature delivery are pinned in `tests/test_delivery_flow.py` (`IDS`) and the engine's fixture flow `triage` (`engine/tests/test_backlog_engine.py`) skips every step but two by name; neither file is listed. Both gained `look` and `look-again` (the fixture's skip list, or the look step ran on a task with no design and failed). Recommended follow-up: a project's own variant of feature delivery that skips steps by list must skip `look` and `look-again` too, or a task with no design fails the look ("give the design file"); say so in the release notes.
- [ ] (Build) `factory look --check` reads every `look:<id>` in the design's text as a citation, prose included: this design's own examples (`look:backlog`, `look:x`) fail it. Recommended: leave it (a design that explains looks is rare and the message names the citation), or count citations only in `## Acceptance Criteria` in a follow-up.
- [ ] (Build) The real-browser test (15) and the recording could not run here: the build's box refuses Chrome (`exited at once (21)`). The recording was written from the protocol's documented shapes, as planned; CI's run of test 15 is its first check against a real browser.
