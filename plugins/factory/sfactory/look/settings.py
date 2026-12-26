"""`.factory.toml` `[look]`: how the project's own app is started so a flow step can look at it, and the defaults a
design's looks take.

    [look]
    serve = "npm run preview -- --port $PORT"   # a shell command serving this checkout's app on $PORT; empty: none to look at
    ready = "/"            # the path that answers (status below 500) once the app is up: waited for until it does,
                           # or the app exits, or it neither answers nor writes for the liveness bound
    widths = [1280, 390]   # the viewport widths a look takes unless the design names its own
    schemes = ["light", "dark"]
    settle_ms = 0          # an extra pause once the page has settled (its fonts loaded, its finite animations ended),
                           # for motion a script drives with no event; none by default
    browser = ""           # a path or command, when the machine's usual Chrome-family browser is not the one to use

Reference: docs/factory-toml.md#look. The one owner of what a width, a scheme and a settle time may be: the design's
`## Looks` block (spec.py) is checked by the same functions."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

SCHEMES = ("light", "dark")
KEYS = ("serve", "ready", "widths", "schemes", "settle_ms", "browser")


class LookSettingsError(ValueError):
    pass


@dataclass(frozen=True)
class LookSettings:
    serve: str = ""
    ready: str = "/"
    # chosen: the widths the principal reads on, a laptop and a phone; a design names its own
    widths: tuple[int, ...] = (1280, 390)
    schemes: tuple[str, ...] = ("light", "dark")
    settle_ms: int = 0  # the page's own events say it settled (providers/chrome.py SETTLED): no pause by default
    browser: str = ""


def _whole(value: object, low: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= low


def widths_problem(widths: object) -> str:
    """"" when `widths` is a non-empty list of whole pixels in range, else what is wrong."""
    if not isinstance(widths, (list, tuple)) or not widths or not all(_whole(w, 1) for w in widths):
        return "`widths` are whole pixels, at least 1"
    return ""


def schemes_problem(schemes: object) -> str:
    if not isinstance(schemes, (list, tuple)) or not schemes or set(schemes) - set(SCHEMES):
        return f"`schemes` are {' or '.join(SCHEMES)}"
    return ""


def settle_problem(settle: object) -> str:
    return "" if _whole(settle, 0) else "`settle_ms` is whole milliseconds, 0 or more"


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
    return LookSettings(serve.strip(), ready, tuple(widths), tuple(schemes), settle, browser.strip())
