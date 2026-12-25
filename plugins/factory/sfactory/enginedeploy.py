"""A deploy of the engine's own code: started, followed and read (docs/designs/engine.md §6, "The deploy source").

`factory engine upgrade` run from the deploy source's tree at the commit, detached so it outlives whoever started it
(the upgrade restarts the desk and the workers), with its output in `<state>/deploys/<ID>.log` and what it was started
with in `<ID>.json`. Three things start one: a person's Deploy on the Desk, `factory engine`, and the engine's deploy
record (deploy/records.py `EngineBuilds`), which is how delivery control ships the factory's own release like any
product's. They share this module, so a deploy is the same wherever it came from. Standard library only: a record lives
in `sfactory`, which never imports the engine.
"""

from __future__ import annotations

import json
import itertools
import os
import re
import subprocess
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from . import enginesource, hostos
from . import engine as install

DEPLOYS = "deploys"  # <state>/deploys/<ID>.log, and <ID>.json for what it was started with
DEPLOY_ID = re.compile(r"\d{8}T\d{6}Z")  # its UTC start time; the desk serves a deploy's log by this, never a path
EXIT_MARK = "factory desk: the upgrade exited with "  # the log's last line once the upgrade has ended
# The upgrade runs under sh so its log ends with its exit status although nothing waits for it (the desk restarts).
# Its end, done or failed, asks the delivery feed (engine/feedkinds.py, `machine/delivery`) for a full read now, which
# reads everything it keeps again: the rollout that asked for it reads what that feed holds, and looks when it changes
# (engine/watch.py).
TELL_DELIVERY = "feed-read feed=machine/delivery full=yes"
DEPLOY_SCRIPT = (f'"$1" engine upgrade; code=$?; printf "\\n{EXIT_MARK}%s\\n" "$code"; '
                 f'"$1" engine do {TELL_DELIVERY} >/dev/null 2>&1; exit "$code"')
_starting = threading.Lock()  # one start at a time in this process (the desk's request threads, the worker's activities)


class DeployError(Exception):
    """A deploy that can't be started or read; the message says why and what to do."""


@dataclass(frozen=True)
class Plan:
    """What a deploy would do: the deploy source's newest commit over the running build's commit."""

    source: str  # where the code comes from (`~/…`): the deploy-only clone, or the checkout
    head: str | None  # its newest commit (the branch as last fetched, or the checkout's HEAD); None when git can't tell
    branch: str | None
    build: str | None  # the running (current) build
    commit: str | None  # the commit it was made from
    busy: str | None  # a deploy, start or stop running now, in words

    @property
    def refusal(self) -> str:
        """Why it can't deploy now ("" when it can)."""
        if self.busy:
            return f"{self.busy} is running; deploy when it has finished"
        if self.head is None:
            return f"git can't read the deploy source {self.source}'s newest commit"
        if self.head == self.commit:
            return "the running build is already the deploy source's newest commit"
        return ""


@dataclass(frozen=True)
class Run:
    deploy_id: str
    log: str
    state: Literal["running", "done", "failed", "unknown"]
    exit_code: int | None
    meta: dict[str, Any]  # source, head, branch, build, commit, started (epoch s) and how it was started

    @property
    def commit(self) -> str:
        """The commit it deploys."""
        return str(self.meta.get("head") or "")

    @property
    def started_at(self) -> str:
        """When it started, ISO (UTC); the id's own time when its meta is gone."""
        started = self.meta.get("started")
        if isinstance(started, (int, float)):
            return datetime.fromtimestamp(started, timezone.utc).isoformat()
        return datetime.strptime(self.deploy_id, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).isoformat()

    @property
    def says(self) -> str:
        """Its words for a page: the line that says which build it made, else the log's last line (never the exit mark)."""
        lines = [x for x in self.log.rstrip("\n").splitlines() if x.strip() and not x.startswith(EXIT_MARK)]
        made = next((x for x in lines if "current build:" in x), "")  # what it did, rather than its tidying after
        return (made or (lines[-1] if lines else "")).removeprefix("factory engine: ")[:200]


def folder(state: Path) -> Path:
    return state / DEPLOYS


def ids(state: Path) -> list[str]:
    """The deploys, newest first."""
    return sorted((p.stem for p in folder(state).glob("*.log") if DEPLOY_ID.fullmatch(p.stem)), reverse=True)


def read(state: Path, deploy_id: str) -> Run | None:
    """A deploy by its ID (None for anything that isn't one): its log and whether it has ended."""
    if DEPLOY_ID.fullmatch(deploy_id) is None:
        return None
    try:
        text = (folder(state) / f"{deploy_id}.log").read_text(errors="replace")
    except OSError:
        return None
    try:
        meta = json.loads((folder(state) / f"{deploy_id}.json").read_text())
    except (OSError, ValueError):
        meta = {}
    meta = meta if isinstance(meta, dict) else {}
    last = text.rstrip("\n").rpartition("\n")[2]
    code = last[len(EXIT_MARK):].strip() if last.startswith(EXIT_MARK) else ""
    if code.isdigit():
        return Run(deploy_id, text, "done" if code == "0" else "failed", int(code), meta)
    # No exit status yet. The newest deploy runs while what was started for it does (its unit, or its process in
    # the boot it started in: hostos.spawned_pid), or the deploy lock is held. Anything else ended without saying how
    # (killed, or the machine went down). No time decides it.
    newest = ids(state)[:1] == [deploy_id]
    running = newest and (bool(hostos.spawned_pid(hostos.Spawned.from_json(meta.get("spawned"))))
                          or install.deploy_running() is not None)
    return Run(deploy_id, text, "running" if running else "unknown", None, meta)


def newest(state: Path) -> Iterator[Run]:
    """The deploys, newest first, each read as it is reached: a reader that stops early reads what it looked at."""
    for deploy_id in ids(state):
        if (d := read(state, deploy_id)) is not None:
            yield d


def plan(state: Path) -> Plan | None:
    """None when the deploy source can't be had (the file is refused, no origin to clone) or, for a checkout, before a
    deploy recorded one. Local reads only (git without a fetch, files): whoever deploys refreshes first."""
    try:
        source = install.deploy_source()
    except enginesource.SourceError:
        return None
    if isinstance(source, enginesource.Checkout):
        recorded = install.source_head()  # the checkout as it is: its HEAD and the branch it is on
        if recorded is None:
            return None
        where, head, branch = recorded
    else:
        where, head, branch = install.home_form(source.root), source.head(), source.branch()
    build = install.current_build()
    busy = install.deploy_running()
    if busy is None:  # one that was started and does not hold the lock yet
        busy = next((f"the deploy started {d.deploy_id}" for d in itertools.islice(newest(state), 1)
                     if d.state == "running"), None)
    return Plan(where, head, branch, build, install.build_commit(build) if build else None, busy)


def start(state: Path, commit: str | None = None, wait: bool = False) -> Run:
    """Deploy the deploy source's `commit` (its newest when none is named). A deploy-only clone is fetched first and
    put at the commit; a person's checkout only deploys its own HEAD. With `wait` (a release asked for while another
    deploys), a deploy that runs now is waited for until it ends, by its process's exit; else it is refused at once.
    DeployError says why not. One at a time in this process, so two requests at once can't both pass the check; the
    upgrade also takes the deploy lock itself."""
    with _starting:
        while wait and (running := _end_of_running(state)) is not None:
            running.wait()
        return _start(state, commit)


def _end_of_running(state: Path) -> hostos.Exit | None:
    """The exit of what keeps a deploy running now, watched: the newest deploy's own process (until its upgrade ends),
    else the deploy lock's holder (a person's own upgrade); None when none runs."""
    for run in itertools.islice(newest(state), 1):
        spawned = hostos.Spawned.from_json(run.meta.get("spawned"))
        if run.exit_code is None and (pid := hostos.spawned_pid(spawned)):
            watch = hostos.watch_exit(pid)
            if watch is not None:
                if hostos.spawned_pid(spawned) == pid:  # registered while it ran: its exit
                    return watch
                watch.close()
    return install.holder_exit()


def _start(state: Path, commit: str | None) -> Run:
    busy = plan(state)
    if busy is not None and busy.busy:
        raise DeployError(busy.refusal)  # before anything touches the clone's tree
    try:
        source = install.deploy_source()
        source.refresh()
    except enginesource.SourceError as e:
        raise DeployError(str(e)) from None
    now = plan(state)
    if now is None:
        raise DeployError("no deploy has recorded the source checkout yet: run `factory engine upgrade` in it once")
    if now.busy:
        raise DeployError(now.refusal)
    if commit is None and now.refusal:  # a commit asked for by name is a person's or a release's choice
        raise DeployError(now.refusal)
    commit = commit or now.head or ""
    try:
        checkout = source.place(commit)
    except enginesource.SourceError as e:
        raise DeployError(str(e)) from None
    factory = checkout / "home" / "bin" / "factory"
    if not os.access(factory, os.X_OK):
        raise DeployError(f"{factory} is missing or not executable")
    where = folder(state)
    where.mkdir(parents=True, exist_ok=True)
    deploy_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    log = where / f"{deploy_id}.log"
    try:
        fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise DeployError("a deploy started this very second; reload the engine page to see it") from None
    with os.fdopen(fd, "w") as out:
        out.write(f"factory desk: deploying {now.source} at {commit} (branch {now.branch or 'detached'}) over "
                  f"build {now.build or 'none'} from commit {now.commit or 'unknown'}\n")
    meta: dict[str, Any] = {"source": now.source, "head": commit, "branch": now.branch, "build": now.build,
                            "commit": now.commit, "started": time.time()}
    install.write_atomic(where / f"{deploy_id}.json", json.dumps(meta) + "\n", mode=0o600)
    argv = ["sh", "-c", DEPLOY_SCRIPT, "factory-deploy", str(factory)]
    try:
        spawned = install.spawn_detached(f"factory-deploy-{deploy_id}", argv, checkout, log)
        meta["how"], meta["spawned"] = spawned.how, spawned.to_json()
    except (OSError, RuntimeError, subprocess.SubprocessError) as e:
        with open(log, "a") as out:
            out.write(f"\n{EXIT_MARK}127\n")  # it never ran: the page says failed, not running
        raise DeployError(f"the upgrade could not be started: {e}") from None
    install.write_atomic(where / f"{deploy_id}.json", json.dumps(meta) + "\n", mode=0o600)
    return Run(deploy_id, "", "running", None, meta)
