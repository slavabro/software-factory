"""`gh` in a checkout: the one way factory code reads and writes GitHub (CI's provider, the deploy record, pull
requests). gh fills in {owner}/{repo} from the checkout's remote; its auth is the user's own `gh auth`.

gh prints hints for people on stderr (`hint: …` and its indented lines, e.g. how to wait with `gh event listen`).
They are not what GitHub said: `call` drops them from what it captures, and `without_hints` drops them from any
output that holds gh's, such as a flow step's command, so a reader (an agent told why its step runs again, an error
message) gets what broke and not advice for a terminal."""

from __future__ import annotations

import itertools
import json
import os
import re
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

Run = Callable[..., subprocess.CompletedProcess[str]]
# gh's hint: a `hint: ` line and the indented lines under it (git's hints differ: every line of theirs says `hint:`)
HINT = re.compile(r"^hint: [^\n]*(?:\n[ \t]+[^\n]*)+\n?", re.M)
# The most characters an issue's or a pull request's body may have.
BODY_CHARS = 65_536  # source: GitHub, which refuses a longer one: "body is too long (maximum is 65536 characters)"
PER_PAGE = 100  # source: GitHub's REST API, the most a list endpoint gives in one page (`per_page` "max 100")
SEARCH_RESULTS = 1000  # source: GitHub's search API, "up to 1,000 results for each search"
ENV = {"GH_PROMPT_DISABLED": "1", "NO_COLOR": "1"}  # never a prompt, never a colour code in captured text


def without_hints(text: str) -> str:
    """`text` without gh's hints for people; everything else as it was."""
    return HINT.sub("", text) if "hint: " in text else text


def unheard() -> float:
    """How long a gh call may go unanswered before it is taken as gone: the factory's one liveness bound (engine.toml
    `heartbeat_timeout_seconds`, runner.liveness_bound). A call is one answer; no call names a time of its own."""
    from .runner import liveness_bound

    return liveness_bound()


def call(root: Path | None, *args: str, gh: str = "gh", runner: Run | None = None,
         stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    """`gh <args>` in the checkout at `root` (None: the current folder), captured, its hints dropped (`without_hints`). Raises what
    subprocess.run raises (gh missing; TimeoutExpired, unanswered for the liveness bound)."""
    done = (runner or subprocess.run)([gh, *args], cwd=root, capture_output=True, text=True, timeout=unheard(),
                                      env=dict(os.environ, **ENV),
                                      **({"input": stdin} if stdin is not None else {"stdin": subprocess.DEVNULL}))
    return subprocess.CompletedProcess(done.args, done.returncode, without_hints(done.stdout or ""),
                                       without_hints(done.stderr or ""))


class GhError(Exception):
    """GitHub couldn't be asked or refused, in words."""


def run(root: Path, *args: str, runner: Run | None = None, stdin: str | None = None) -> Any:
    """`gh <args>` in the checkout at `root`: the parsed JSON, None for an empty answer; GhError otherwise."""
    try:
        out = call(root, *args, runner=runner, stdin=stdin)
    except FileNotFoundError:
        raise GhError("gh is not installed or not on PATH") from None
    except subprocess.TimeoutExpired as e:
        raise GhError(f"GitHub went unanswered for {e.timeout:g} s (heartbeat_timeout_seconds)") from None
    except OSError as e:
        raise GhError(f"gh could not run: {e}") from None
    if out.returncode:
        lines = (out.stderr or out.stdout or "").strip().splitlines()
        raise GhError(f"GitHub said: {lines[-1][:200] if lines else f'exit {out.returncode}'}")
    text = (out.stdout or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        raise GhError("GitHub returned something that isn't JSON") from None


def api(root: Path, *args: str, method: str = "GET", fields: dict[str, str] | None = None,
        run_: Run | None = None, body: dict[str, Any] | None = None) -> Any:
    """`gh api` in the checkout at `root` (see run); `body` is sent as the request's JSON (arrays, booleans)."""
    extra: list[str] = []
    for key, value in (fields or {}).items():
        extra += ["-f", f"{key}={value}"]
    if body is not None:
        extra += ["--input", "-"]
    return run(root, "api", "-X", method, *args, *extra, runner=run_,
               stdin=json.dumps(body) if body is not None else None)


def every(read: Callable[[int], list[Any]], until: Callable[[list[Any]], bool] | None = None) -> list[Any]:
    """All of a list a `gh … list --limit N` reads (`read(N)`): asked again for twice as many while it comes back full,
    so nothing is left out however long the list is; with `until`, no further once it says the list reached past what
    is wanted (a list sorted newest first)."""
    limit = PER_PAGE
    while len(got := read(limit)) >= limit and not (until is not None and until(got)):
        # Asking for twice as many each time reads at most twice the list, plus a page, in all.
        # source: the doubling of a dynamic table (Cormen et al., Introduction to Algorithms, 17.4)
        limit *= 2
    return got


def pages(root: Path, path: str, key: str = "", run_: Run | None = None,
          get: Callable[[str], Any] | None = None) -> Iterator[list[Any]]:
    """A REST list (`path`, its items under `key` when the answer is an object), a page at a time to the last: the
    reader stops when it has what it wants, and nothing past that is asked for. `get`: a reader of its own (a path in,
    the JSON out) for one that calls GitHub another way; by default `api` in the checkout at `root`."""
    read = get or (lambda asked: api(root, asked, run_=run_))
    for page in itertools.count(1):
        got = read(f"{path}{'&' if '?' in path else '?'}per_page={PER_PAGE}&page={page}") or []
        items = list(got.get(key, []) if key else got)
        yield items
        if len(items) < PER_PAGE:
            return


def api_all(root: Path, path: str, key: str = "", until: Callable[[list[Any]], bool] | None = None,
            run_: Run | None = None, get: Callable[[str], Any] | None = None) -> list[Any]:
    """Every item of a REST list (`pages`); with `until`, up to the first page `until` says is past what is wanted
    (a list sorted newest first)."""
    out: list[Any] = []
    for items in pages(root, path, key, run_=run_, get=get):
        out += items
        if until is not None and until(items):
            break
    return out


def missing(e: GhError) -> bool:
    """Whether GitHub said the thing asked for isn't there (a 404), as opposed to failing."""
    return "Not Found" in str(e) or "HTTP 404" in str(e)
