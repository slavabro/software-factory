"""Where the Temporal test servers' executables live, and having them before a test needs them.

The SDK downloads two executables on first use (the dev server, the time-skipping test server), by default into the
system temp folder. A temp folder is not stable: another user, another session, and above all an agent's sandbox each
have their own, so every one of them starts empty and downloads again, and a box with no route to the download host
cannot run those tests at all. So they live in one folder per user, shared by every repo and by the engine
(`directory()`), which `servers.local_env` and `servers.time_skipping_env` give the SDK as its download folder: the SDK
finds the versioned file there and downloads only what is missing.

`provision()` is the one download, made ahead, where there is network (a project's worktree setup runs outside the box):
`python -m factory_runtime.testing.binaries provision`. `check()` is what a box probe runs: both executables for this SDK
version are there and can be executed from where the test runs. Standard library only, apart from the SDK it prepares for
and the runtime's one liveness bound (TemporalSettings).
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from importlib import metadata
from pathlib import Path

from factory_runtime.temporal.settings import TemporalSettings


def directory() -> Path:
    """The folder the SDK downloads into and finds its executables in: per user, not per temp folder."""
    return Path(os.environ.get("XDG_CACHE_HOME") or "~/.cache").expanduser() / "factory-runtime" / "temporal"


def expected() -> list[Path]:
    """The two executables the installed SDK uses, named as the SDK names them (its own version in the file name)."""
    version = metadata.version("temporalio")
    return [directory() / f"temporal-sdk-python-{version}", directory() / f"temporal-test-server-sdk-python-{version}"]


def check() -> list[str]:
    """What is wrong, in words; [] when both executables are there and run from here. Starting one is what proves the box lets
    it: a file that is present but cannot be executed is the failure a download-time check would never see."""
    problems = []
    for path in expected():
        if not path.is_file():
            problems.append(f"{path} is missing: run `python -m factory_runtime.testing.binaries provision` where there is network")
            continue
        try:
            # any exit status: it started; the liveness bound turns one that never answers into a failure
            subprocess.run([str(path), "--version"], capture_output=True, timeout=TemporalSettings.heartbeat_timeout_seconds)
        except (OSError, subprocess.SubprocessError) as e:
            problems.append(f"{path} cannot be run from here: {e}")
    return problems


def prune() -> list[Path]:
    """Remove the executables of other SDK versions (each is 60 to 120 MB, and the SDK never removes one): what stays is what the
    installed SDK uses. Returns what was removed."""
    keep = {p.name for p in expected()}
    gone = [p for p in directory().glob("temporal-*sdk-python-*") if p.is_file() and p.name not in keep]
    for path in gone:
        path.unlink(missing_ok=True)
    return gone


async def provision() -> list[Path]:
    """Have both executables in `directory()`, downloading only what is missing: start each missing one through the kit's own
    guarded starters (which give the SDK that folder to download into) and stop it. A machine that has them does nothing, not even
    start a server. Other versions are pruned."""
    from factory_runtime.testing import servers

    directory().mkdir(parents=True, exist_ok=True)
    dev, test_server = expected()
    if not dev.is_file():
        await (await servers.local_env()).shutdown()
    if not test_server.is_file():
        await (await servers.time_skipping_env()).shutdown()
    prune()
    return [p for p in expected() if p.is_file()]


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args == ["provision"]:
        for path in asyncio.run(provision()):
            print(path)
        problems = check()
    elif args == ["check"]:
        problems = check()
    else:
        print("usage: python -m factory_runtime.testing.binaries provision | check", file=sys.stderr)
        return 2
    for line in problems:
        print(f"factory-runtime: {line}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
