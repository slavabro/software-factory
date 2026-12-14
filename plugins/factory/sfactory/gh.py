"""`gh api` in a checkout: the one way factory code reads and writes GitHub (CI's provider, the deploy record).
gh fills in {owner}/{repo} from the checkout's remote; its auth is the user's own `gh auth`."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

TIMEOUT = 20  # seconds a call may take
Run = Callable[..., subprocess.CompletedProcess[str]]


class GhError(Exception):
    """GitHub couldn't be asked or refused, in words."""


def run(root: Path, *args: str, runner: Run | None = None, stdin: str | None = None, timeout: int = TIMEOUT) -> Any:
    """`gh <args>` in the checkout at `root`: the parsed JSON, None for an empty answer; GhError otherwise."""
    env = dict(os.environ, GH_PROMPT_DISABLED="1", NO_COLOR="1")
    try:
        out = (runner or subprocess.run)(["gh", *args], cwd=root, capture_output=True, text=True, timeout=timeout,
                                         env=env, **({"input": stdin} if stdin is not None else
                                                     {"stdin": subprocess.DEVNULL}))
    except FileNotFoundError:
        raise GhError("gh is not installed or not on PATH") from None
    except subprocess.TimeoutExpired:
        raise GhError(f"GitHub took longer than {timeout} s") from None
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
        run_: Run | None = None, body: dict[str, Any] | None = None, timeout: int = TIMEOUT) -> Any:
    """`gh api` in the checkout at `root` (see run); `body` is sent as the request's JSON (arrays, booleans)."""
    extra: list[str] = []
    for key, value in (fields or {}).items():
        extra += ["-f", f"{key}={value}"]
    if body is not None:
        extra += ["--input", "-"]
    return run(root, "api", "-X", method, *args, *extra, runner=run_, timeout=timeout,
               stdin=json.dumps(body) if body is not None else None)


def missing(e: GhError) -> bool:
    """Whether GitHub said the thing asked for isn't there (a 404), as opposed to failing."""
    return "Not Found" in str(e) or "HTTP 404" in str(e)
