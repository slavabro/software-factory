"""What a project is: its repository, the same id on every machine (docs/designs/fleet.md §2).

A project's id is its repository's path on its forge: `owner/repo` on GitHub, `host/group/repo` anywhere else, read
from the checkout's `origin` remote. A checkout without a remote is `local/<folder>`: it exists only on the machine
that has it, and the id says so. Paths, folder names and `[repo] name` are never identities.

Ids name Temporal ids and URLs as they are, and files and folders as their slug (`owner~repo`: `~` is never in an id,
so the slug reads back), so every segment is checked: letters, digits, `.`, `_` and `-`, never `.` or `..` alone.
"""

from __future__ import annotations

import re
import subprocess
from collections import Counter
from pathlib import Path

LOCAL = "local"
GITHUB = "github.com"
GITHUB_HOSTS = {GITHUB, "www.github.com", "ssh.github.com"}  # GitHub's other names for itself (ssh over 443)
_SEGMENT = re.compile(r"[A-Za-z0-9._-]+")
_SCP = re.compile(r"^(?:[^@/]+@)?(?P<host>[^:/]+):(?P<path>.+)$")  # git@github.com:owner/repo.git
_URL = re.compile(r"^[a-z][a-z0-9+.-]*://(?:[^@/]+@)?(?P<host>[^/:]+)(?::\d+)?/(?P<path>.+)$")


class IdentityError(ValueError):
    pass


def check(project: str) -> str:
    """`project` when it is a well-formed id, else IdentityError saying why."""
    parts = project.split("/")
    if len(parts) < 2 or any(not _SEGMENT.fullmatch(p) or p in (".", "..") for p in parts):
        raise IdentityError(f"{project!r} is not a project id (owner/repo: letters, digits, '.', '_' and '-')")
    return project


def from_remote(url: str) -> str | None:
    """The project id a remote URL names, or None when it names none (a local path, a bundle)."""
    url = url.strip()
    m = _URL.match(url) or (None if "://" in url else _SCP.match(url))
    if not m:
        return None
    path = m["path"].strip("/").removesuffix(".git").strip("/")
    host = m["host"].lower()
    project = path if host in GITHUB_HOSTS else f"{host}/{path}"
    try:
        return check(project)
    except IdentityError:
        return None


def of(root: Path) -> str:
    """The project id of the checkout at `root` (a worktree's id is its repository's). Read each time (one quick git
    call): a remote that changes, or a folder cloned again, is never seen as it was. IdentityError when `root` is not
    there: a checkout that is gone has no id to read, so whoever keeps it must know its id another way."""
    root = root.expanduser().resolve()
    if not root.is_dir():
        raise IdentityError(f"{root} is not a folder, so its repository can't be read")
    got = subprocess.run(["git", "remote", "get-url", "origin"], cwd=root, capture_output=True, text=True)
    if got.returncode == 0 and (project := from_remote(got.stdout)):
        return project
    return check(f"{LOCAL}/{_safe(_main_folder(root).name)}")


def _main_folder(root: Path) -> Path:
    """The folder of the checkout whose repository `root` is: `root` itself, or for a worktree (a run's) the main
    checkout's, so a local project keeps one id in all its worktrees."""
    got = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=root,
                         capture_output=True, text=True)
    common = Path(got.stdout.strip()) if got.returncode == 0 and got.stdout.strip() else None
    return common.parent if common is not None and common.name == ".git" else root


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "-", name).strip(".") or "repo"


def label(project: str) -> str:
    """How a page names the project in running text: its repository's own name (`my-app` for `acme/my-app`); anything that is not
    an id ("home", a folder) as it is."""
    return project.rsplit("/", 1)[-1]


def is_id(name: str) -> bool:
    try:
        check(name)
        return True
    except IdentityError:
        return False


def canonical(names: set[str]) -> dict[str, str]:
    """Each name that is not an id → the one id among `names` whose repository has exactly that name, when
    exactly one has: a folder that is gone (a removed worktree) was named after its repository, so its sessions are
    that repository's. Names matching no id, or several, stay as they are."""
    by_label: dict[str, set[str]] = {}
    for project in names:
        if is_id(project):  # a local id counts too: a folder named like it and like a remote one stays unmerged
            by_label.setdefault(label(project), set()).add(project)
    return {n: next(iter(by_label[n])) for n in names
            if not is_id(n) and len(by_label.get(n, ())) == 1 and not is_local(next(iter(by_label[n])))}


def labels(projects: set[str]) -> dict[str, str]:
    """How a page names each of several projects side by side: its repository's name, or its whole id where two of
    them share a name (two owners' `app`)."""
    counts = Counter(label(p) for p in projects)
    return {p: label(p) if counts[label(p)] == 1 else p for p in projects}


def is_local(project: str) -> bool:
    return project.startswith(f"{LOCAL}/")


def web(project: str, pr: int | None = None, commit: str = "", file: str = "", ref: str = "HEAD") -> str:
    """Where a person reads the project's pull request `pr`, its commit `commit`, or its `file` at `ref` (by default
    HEAD: the forge's default branch, whatever it is called), on its forge; "" where the id names no forge page the
    factory knows (a local checkout, a forge other than GitHub)."""
    if is_local(project) or project.count("/") != 1 or not is_id(project):
        return ""
    base = f"https://{GITHUB}/{project}"
    if pr:
        return f"{base}/pull/{pr}"
    if commit:
        return f"{base}/commit/{commit}"
    return f"{base}/blob/{ref}/{file}" if file else base


def slug(project: str) -> str:
    """The id as one file or folder name: `owner~repo`."""
    return check(project).replace("/", "~")


def from_slug(name: str) -> str | None:
    """The id a slug names, or None when `name` is not one."""
    try:
        return check(name.replace("~", "/"))
    except IdentityError:
        return None
