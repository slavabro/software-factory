"""What the desk shows about a repo beyond the engine: the factory commit it pins (local git, on its already-fetched
default branch), its default branch's CI and its open factory PRs (`gh`, cached per repo for ten minutes).

Reads are kept and refreshed behind the pages (kept.py): only a repo's first read is waited for. A `gh` read that fails
never fails a page: the page gets the last good value with its age and the reason, or "unknown" and the reason when
there is none yet; it is tried again after a minute.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

from engine.factory import atonce, config
from engine.factory import gh as factory_gh
from engine.factory import org as factory_org

from engine.readings import Reading, Readings

GIT_TIMEOUT = 10
FACTORY_BRANCH = "factory/"  # the branches factory runs push (sfactory/guard.py holds runs to them)
PIN_FILES = (".github", "*.txt", "*.toml", "*.lock", "*.cfg", "*.yml", "*.yaml")  # where a repo pins the factory
FAILING = {"failure", "timed_out", "startup_failure"}

T = TypeVar("T")


class GhError(Exception):
    """A `gh` read failed; the message is the reason in words."""


@dataclass(frozen=True)
class CI:
    state: str  # passing, failing, running, none (no runs on the branch)
    commit: str = ""
    url: str = ""  # the failing run, else the latest
    failing: tuple[str, ...] = ()  # names of the failing workflows


@dataclass(frozen=True)
class PR:
    number: int
    title: str
    url: str
    branch: str
    draft: bool
    created: str  # when it was opened (ISO 8601), for how long it has waited


@dataclass(frozen=True)
class RepoGitHub:
    ci: Reading[CI]
    prs: Reading[tuple[PR, ...]]


def run_gh(root: Path, *args: str) -> Any:
    """`gh <args>` in the repo, parsed JSON (sfactory/gh.py, the one GitHub runner); GhError with the reason."""
    try:
        return factory_gh.run(root, *args)
    except factory_gh.GhError as e:
        raise GhError(str(e)) from None


def default_branch(root: Path) -> str:
    branch: str = config.default_branch(root)
    return branch


def ci_from_runs(runs: list[dict[str, Any]]) -> CI:
    """The latest commit's CI from `gh run list` rows (newest first): failing if any workflow failed, running if any
    has not finished, else passing. Each workflow counts once, by its newest run."""
    if not runs:
        return CI("none")
    head = str(runs[0].get("headSha", ""))
    newest: dict[str, dict[str, Any]] = {}
    for run in runs:
        if run.get("headSha") == head:
            newest.setdefault(str(run.get("workflowName", "")), run)
    failing = tuple(sorted(name for name, r in newest.items() if r.get("conclusion") in FAILING))
    if failing:
        url = next(str(r.get("url", "")) for name, r in newest.items() if name == failing[0])
        return CI("failing", head, url, failing)
    state = "running" if any(r.get("status") != "completed" for r in newest.values()) else "passing"
    return CI(state, head, str(runs[0].get("url", "")))


def read_ci(root: Path) -> CI:
    """The default branch's latest commit's CI: its runs, newest first, read until the commit before it shows (every
    workflow of the latest commit is in, however many it has)."""
    branch = default_branch(root)

    def read(limit: int) -> list[Any]:
        rows = run_gh(root, "run", "list", "--branch", branch, "--limit", str(limit),
                      "--json", "headSha,status,conclusion,workflowName,url")
        if not isinstance(rows, list):
            raise GhError("gh returned no list of runs")
        return rows

    return ci_from_runs(factory_gh.every(read, until=lambda got: any(r.get("headSha") != got[0].get("headSha")
                                                                         for r in got)))


def read_prs(root: Path) -> tuple[PR, ...]:
    rows = factory_gh.every(lambda limit: run_gh(root, "pr", "list", "--state", "open", "--limit", str(limit),
                                             "--json", "number,title,url,headRefName,isDraft,createdAt") or [])
    if not isinstance(rows, list):
        raise GhError("gh returned no list of PRs")
    return tuple(PR(int(r["number"]), str(r.get("title", "")), str(r.get("url", "")), str(r["headRefName"]),
                    bool(r.get("isDraft")), str(r["createdAt"])) for r in rows if str(r.get("headRefName", "")).startswith(FACTORY_BRANCH))


def factory_pins(root: Path) -> tuple[str, ...] | None:
    """The factory commits the repo's default branch pins (its action and runtime pins should agree), read with local
    git from the already-fetched origin/<default>; () when it pins none, None when git can't tell."""
    name = factory_org.factory_repository().rstrip("/").removesuffix(".git").rsplit("/", 1)[-1]
    if not name:
        return None  # the factory's manifest names no repository: nothing to look for
    named = name.replace(".", r"\.")  # a repository name is letters, digits, dots, dashes and underscores
    sha = r"[0-9a-f]{7,40}"
    try:
        ref = f"origin/{default_branch(root)}"
        out = subprocess.run(["git", "grep", "-I", "-h", "-o", "-E", rf"{named}(\.git)?(@|/archive/){sha}", ref, "--",
                              *PIN_FILES], cwd=root,
                             capture_output=True, text=True, timeout=GIT_TIMEOUT)
    except Exception:  # noqa: BLE001 — a missing checkout or a broken config: the page says unknown
        return None
    if out.returncode not in (0, 1):  # 1: no match
        return None
    return tuple(sorted({m.group(1) for m in re.finditer(rf"{named}(?:\.git)?(?:@|/archive/)({sha})", out.stdout)}))


class GitHub:
    """The per-repo `gh` reads, kept and refreshed behind the pages (engine/readings.py: `github.ci`, `github.prs`),
    shared by the desk's request threads."""

    def __init__(self, readings: Readings | None = None, background: bool = True) -> None:
        self._readings = readings or Readings(background)
        self._fetchers: dict[tuple[str, str], Callable[[], Any]] = {}

    def _get(self, root: Path, kind: str, fetch: Callable[[Path], T]) -> Reading[T]:
        key = (str(root), kind)

        def read() -> T:
            try:
                return fetch(root)
            except GhError:
                raise
            except Exception as e:  # never fail the page over one repo's read
                raise GhError(f"could not read: {e}"[:200]) from e

        self._fetchers[key] = read
        got: Reading[T] = self._readings.get(f"github.{kind}", key, read)
        return got

    def forget(self, root: Path) -> None:
        """Read a repo's GitHub again behind the pages (after a change opened a PR there)."""
        for key, read in list(self._fetchers.items()):
            if key[0] == str(root):
                self._readings.of(f"github.{key[1]}").refresh(key, read)

    def repo(self, root: Path) -> RepoGitHub:
        return RepoGitHub(self._get(root, "ci", read_ci), self._get(root, "prs", read_prs))

    def repos(self, roots: list[Path]) -> dict[str, RepoGitHub]:
        """Every repo's reads at once, so a page waits for the slowest repo, not the sum."""
        return dict(zip((str(r) for r in roots), atonce.run(self.repo, roots, atonce.machine().remote)))
