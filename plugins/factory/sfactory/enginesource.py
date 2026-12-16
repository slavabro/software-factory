"""Where the code a deploy of the engine is built from comes from (docs/designs/engine.md §6, "The deploy source").

Which commit ships is not decided here: the engine is a product like any other (D-35, D-48), so delivery control
decides it with the product's own gate (docs/designs/deployments.md §4), and the engine's deploy record asks for it
(deploy/records.py, enginedeploy.py). This module is only where that commit is built *from*: by default a deploy-only
clone of origin that nobody edits, the way a product's production box deploys from one, so what the person has checked
out, edited or committed while working never decides what the engine runs and a merge goes live without anyone pulling
it.

One machine-wide file beside the builds (`deploy-source.toml`, `engine.DEPLOY_SOURCE`; not a key of engine.toml, which
an older build still draining would refuse). It names no project: the engine serves every repo it is given, so where its
code comes from is one machine setting. Absent: every default. Each setting is declared once in `SETTINGS`, with its
words, and the file, the CLI, the API and the Desk's form all take it from there.

A new way to get the code is one more class in `SOURCES`; the contract every one keeps is `tests/test_enginesource.py`.
Standard library only (the engine's workers and the CLI both load it).
"""

from __future__ import annotations

import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol



@dataclass(frozen=True)
class Option:
    value: str
    label: str  # as a person names it
    means: str  # what it does, as a sentence's end


@dataclass(frozen=True)
class Setting:
    """One key of deploy-source.toml, declared once with its words: the reader, the CLI's help, the API's fields and the
    Desk's form all take it from here (as deploy/policy.py does for the delivery policy)."""

    key: str  # in the file
    field: str  # on Config
    label: str
    question: str  # what it decides; for free text, what to give and what empty means
    options: tuple[Option, ...] = ()  # a choice; none: free text
    default: str = ""

    def option(self, value: str) -> Option | None:
        return next((o for o in self.options if o.value == value), None)


SETTINGS = (
    Setting("from", "source", "Where the code comes from", "Which code does the engine run?", (
        Option("origin", "A deploy-only clone of origin", "the engine keeps its own clone and fetches it: what you "
               "have checked out or edited never decides what runs"),
        Option("checkout", "A checkout, as it is", "the checkout at `path` (default: the one the engine was last "
               "deployed from) is deployed as it stands, and only while it is the default branch's merged code")),
        "origin"),
    Setting("url", "url", "Clone from", "What to clone; empty: the origin of the checkout the engine was installed from"),
    Setting("path", "path", "Folder", "The clone's folder, or the checkout to deploy; empty: "
            "<share>/deploy-clone, or the checkout the engine was last deployed from"),
)
FROM = tuple(o.value for o in SETTINGS[0].options)
FETCH_TIMEOUT = 60  # seconds a fetch may take: the desk's button waits on it
CLONE_TIMEOUT = 240  # the first clone: inside the upkeep activity's five minutes, so a kill never lands mid-clone


class SourceError(Exception):
    """The deploy source can't be read or reached; the message says what to do."""


@dataclass(frozen=True)
class Config:
    """The deploy source as the file sets it (every key has its default)."""

    source: str = "origin"  # the file's `from`
    url: str = ""
    path: str = ""

    def words(self) -> str:
        """One line for a page or the CLI."""
        if self.source == "origin":
            return "a deploy-only clone of " + (self.url or "the install's origin")
        return "the checkout " + (self.path or "the engine was installed from") + ", as it is"


def parse(text: str) -> Config:
    """The config from the file's text; SourceError naming the key and what it may be."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise SourceError(f"deploy-source.toml is not valid TOML: {e}") from e
    known = {s.key: s for s in SETTINGS}
    for key in data:
        if key not in known:
            raise SourceError(f"deploy-source.toml: {key!r} is not a setting; the settings are {', '.join(sorted(known))}")
    out: dict[str, str] = {}
    for key, value in data.items():
        if not isinstance(value, str):
            raise SourceError(f"deploy-source.toml: {key} must be text")
        if known[key].options and known[key].option(value) is None:
            raise SourceError(f"deploy-source.toml: {key} = {value!r}: one of "
                              f"{', '.join(o.value for o in known[key].options)}")
        out[known[key].field] = value
    return Config(**out)


def load(path: Path) -> Config:
    return parse(path.read_text()) if path.is_file() else Config()


def render(cfg: Config) -> str:
    """The file's text for `cfg`: only what differs from the defaults, so a new default reaches whoever kept it."""
    base, lines = Config(), []
    for st in SETTINGS:
        if getattr(cfg, st.field) != getattr(base, st.field):
            lines.append(f'{st.key} = "{getattr(cfg, st.field)}"')
    return "\n".join(lines) + "\n" if lines else ""


def with_changes(cfg: Config, changes: dict[str, str]) -> Config:
    """`cfg` with the file's keys set; an empty value puts a key back to its default. SourceError when a key or its value
    is not allowed: the one writer's check."""
    current = {}
    for line in render(cfg).splitlines():
        key, _, value = line.partition(" = ")
        current[key] = value.strip('"')
    current.update(changes)
    return parse("".join(f'{k} = "{v}"\n' for k, v in current.items() if v != ""))


def git(root: Path, *args: str, timeout: float = 30) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=timeout)


def _out(root: Path, *args: str) -> str | None:
    try:
        done = git(root, *args, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return (done.stdout.strip() or None) if done.returncode == 0 else None


def default_branch(root: Path) -> str:
    head = _out(root, "symbolic-ref", "--short", "-q", "refs/remotes/origin/HEAD")
    return head.removeprefix("origin/") if head else "main"


class Source(Protocol):
    """A place the engine's code comes from. Local reads never touch the network; only `refresh` does."""

    root: Path  # the git repository the releases are read from

    def refresh(self) -> None:
        """Bring the branch up to date (the network); SourceError when it can't."""

    def branch(self) -> str: ...

    def head(self) -> str | None:
        """The commit the branch is at, as last refreshed; None when git can't tell."""

    def unfit(self) -> str:
        """Why it must not be deployed unasked ("" when it may)."""

    def place(self, commit: str) -> Path:
        """A tree at exactly `commit`, ready to run its `home/bin/factory engine upgrade`; SourceError when it can't."""

    def follow(self) -> None:
        """Leave the tree at the branch's newest commit, so what reads the tree as "newer code" sees it."""


@dataclass
class OriginClone:
    """A clone nobody edits: fetched from `url`, its tree always a detached checkout of a commit of the branch.
    Nothing a person has checked out, edited or committed on their own machine reaches it."""

    root: Path
    url: str

    @classmethod
    def build(cls, cfg: Config, installed: Path, clone: Path) -> "OriginClone":
        """From the config: `url` or else the origin of the checkout the engine was installed from."""
        url = cfg.url
        for where in () if url else (installed,):
            url = _out(where, "remote", "get-url", "origin") or ""
        if not url:
            raise SourceError("no origin to clone: set `url` in deploy-source.toml "
                              "(`factory engine deploy-source set url=…`)")
        return cls(Path(cfg.path).expanduser() if cfg.path else clone, url)

    def _prepare(self) -> None:
        if (self.root / ".git").exists():
            have = _out(self.root, "remote", "get-url", "origin")
            if have != self.url:
                raise SourceError(f"the deploy clone {self.root} comes from {have}, not {self.url}: remove the folder "
                                  "or set `path` to another one in deploy-source.toml")
            return
        if self.root.exists() and any(self.root.iterdir()):
            raise SourceError(f"{self.root} is not empty and not a clone: remove it or set `path` to another folder "
                              "in deploy-source.toml")
        # Cloned beside it and renamed in one step, so a clone that is killed or fails leaves no half-made folder.
        part = self.root.with_name(self.root.name + ".partial")
        self.root.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["rm", "-rf", str(part)], capture_output=True)
        try:
            done = subprocess.run(["git", "clone", "--quiet", "--no-checkout", self.url, str(part)],
                                  capture_output=True, text=True, timeout=CLONE_TIMEOUT)
        except (OSError, subprocess.TimeoutExpired) as e:
            subprocess.run(["rm", "-rf", str(part)], capture_output=True)
            raise SourceError(f"cloning {self.url} failed: {e}") from e
        if done.returncode:
            subprocess.run(["rm", "-rf", str(part)], capture_output=True)
            raise SourceError(f"cloning {self.url} failed: {done.stderr.strip()[:300]}")
        if self.root.exists():
            self.root.rmdir()  # empty (checked above)
        part.rename(self.root)

    def branch(self) -> str:
        return default_branch(self.root) if self.root.exists() else "main"

    def refresh(self) -> None:
        self._prepare()
        try:
            done = git(self.root, "fetch", "--quiet", "origin", self.branch(), timeout=FETCH_TIMEOUT)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise SourceError(f"fetching {self.url} failed: {e}") from e
        if done.returncode:
            raise SourceError(f"fetching {self.url} failed: {done.stderr.strip()[:300]}")
        self.follow()

    def head(self) -> str | None:
        return _out(self.root, "rev-parse", "--verify", f"origin/{self.branch()}^{{commit}}") if self.root.is_dir() else None

    def unfit(self) -> str:
        return ""  # only fetched code is ever here

    def place(self, commit: str) -> Path:
        self._prepare()
        if git(self.root, "merge-base", "--is-ancestor", commit, f"origin/{self.branch()}").returncode:
            raise SourceError(f"{commit[:12]} is not in origin/{self.branch()}'s history: only merged code is deployed")
        for args in (("checkout", "--quiet", "--force", "--detach", commit), ("clean", "--quiet", "-fdx")):
            done = git(self.root, *args)
            if done.returncode:
                raise SourceError(f"the deploy clone can't be put at {commit[:12]}: {done.stderr.strip()[:300]}")
        return self.root

    def follow(self) -> None:
        if head := self.head():
            self.place(head)


@dataclass
class Checkout:
    """The checkout the engine was installed from, as it is: today's way. Its HEAD ships, and only while it is the
    default branch's merged code (an edit or a branch in it must not go live unasked)."""

    root: Path

    @classmethod
    def build(cls, cfg: Config, installed: Path, clone: Path) -> "Checkout":
        return cls(Path(cfg.path).expanduser() if cfg.path else installed)

    def branch(self) -> str:
        return default_branch(self.root)

    def refresh(self) -> None:
        return None  # a person's checkout is theirs: it is never fetched or moved

    def head(self) -> str | None:
        return _out(self.root, "rev-parse", "--verify", "HEAD^{commit}")

    def unfit(self) -> str:
        try:
            default, now = self.branch(), _out(self.root, "symbolic-ref", "--short", "-q", "HEAD") or ""
            if now != default:
                return f"the source checkout is on {now or 'a detached HEAD'}, not {default}"
            if git(self.root, "merge-base", "--is-ancestor", "HEAD", f"origin/{default}", timeout=10).returncode:
                return f"the source checkout has commits origin/{default} does not"
        except (OSError, subprocess.TimeoutExpired):
            return "git can't read the source checkout"
        return ""

    def place(self, commit: str) -> Path:
        if self.head() != commit:
            raise SourceError(f"the source checkout is not at {commit[:12]} (it moved since it was read)")
        return self.root

    def follow(self) -> None:
        return None


SOURCES: dict[str, type[OriginClone] | type[Checkout]] = {"origin": OriginClone, "checkout": Checkout}  # one per FROM


def make(cfg: Config, installed: Path, clone: Path) -> Source:
    """The source `cfg` names. `installed` is the checkout the engine was last deployed from, `clone` the folder a
    deploy-only clone defaults to; SourceError (saying what to set) when it can't be made."""
    return SOURCES[cfg.source].build(cfg, installed, clone)
