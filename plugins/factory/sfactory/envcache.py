"""A run's dependencies (a venv, node_modules) built once per change of their inputs and shared by every run.

A run used to build them from scratch in its own worktree: minutes and a gigabyte or more each, for thousands of runs.
What the dependencies are is a function of a few files (a lockfile, a version pin), so the environment is keyed by their
contents: the first run that sees a new key builds it, every other run links it, in a few milliseconds and no disk.

    [worktree.env.python]
    link   = ".venv"                                   # where the worktree sees it
    inside = ""                                        # the folder inside $ENV_DIR the link points at (default: $ENV_DIR)
    inputs = ["requirements.txt", ".python-version"]    # files whose contents decide the key
    build  = "python3 -m venv $ENV_DIR && $ENV_DIR/bin/python -m pip install -q -r requirements.txt"
                                                       # a tool that finds its dependencies by the NAME of the folder
                                                       # they sit in (node: `node_modules`) needs `inside = "node_modules"`
                                                       # and a build that fills `$ENV_DIR/node_modules`: the stored folder
                                                       # is named by its key, and a link to it would hide the name
    private_for = ["upgrade"]                          # flows that change the environment get a build of their own

The build runs in the worktree and must leave the finished environment in `$ENV_DIR`: the folder it will always live
in, because a venv records its own path. It is shared read-only in spirit, never copied: a flow that installs into it
(an upgrade) lists itself in `private_for` and gets its own build in the worktree, the old way, off the same package
caches. Builds of one key never run twice at once, a failed build leaves nothing behind, and a key no worktree of
the repo links any more is removed (by state: a run's link is what says it is wanted, no count and no age).
"""

from __future__ import annotations

import fcntl
import hashlib
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import engine as install
from . import hostos

READY = ".factory-env-ready"
PRIVATE = Path(".factory-run") / "env"  # a flow that changes an environment builds its own here, in the run's folder


@dataclass
class Env:
    name: str
    link: str
    build: str
    inputs: list[str] = field(default_factory=list)
    private_for: list[str] = field(default_factory=list)
    inside: str = ""  # the folder in $ENV_DIR the worktree's link points at, when the tool needs the folder's own name


def key(env: Env, worktree: Path) -> str:
    """What the environment is: the contents of its input files, its build command and this machine's OS and CPU."""
    digest = hashlib.sha256()
    digest.update(f"{env.build}\0{env.inside}\0{hostos.platform_key()}\0".encode())
    for name in sorted(env.inputs):
        path = worktree / name
        digest.update(f"{name}\0".encode())
        digest.update(path.read_bytes() if path.is_file() else b"\0missing")
    return digest.hexdigest()[:16]


def folder(root: Path, env: Env, worktree: Path) -> Path:
    return root / env.name / key(env, worktree)


def _exclude(worktree: Path, links: list[str]) -> None:
    """A link is a file to git, not a folder, so a `.venv/` ignore line does not cover it: exclude it by name."""
    out = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-path", "info/exclude"],
                         cwd=worktree, capture_output=True, text=True)
    if out.returncode:
        return
    path = Path(out.stdout.strip())
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = path.read_text().splitlines() if path.is_file() else []
    add = [f"/{link.strip('/')}" for link in links if f"/{link.strip('/')}" not in lines]
    if add:
        path.write_text("\n".join([*lines, *add]) + "\n")


def build_limit() -> float:
    """Seconds a build may run before it is stopped as stuck: engine.toml's `env_build_minutes`, read at each build."""
    return install.shared().env_build_minutes * 60.0


def _run(command: str, worktree: Path, env: dict, log, env_dir: Path) -> int:
    """The build's exit code. Past `build_limit()`, or when what runs it is stopped, its whole group is stopped (the
    engine's stop: TERM, stop_grace, KILL, waited for) and nothing of it is left running."""
    from .runner import stop_group  # runner gives every run its environments (ensure) through this module

    log.write(f"$ {command}   (ENV_DIR={env_dir})\n")
    log.flush()
    proc = subprocess.Popen(command, shell=True, cwd=worktree, env={**env, "ENV_DIR": str(env_dir)},
                            stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    limit = build_limit()
    try:
        return proc.wait(timeout=limit)
    except subprocess.TimeoutExpired:
        stop_group(proc)
        log.write(f"the build ran past engine.toml's env_build_minutes ({limit / 60:g} min) and was stopped\n")
        return proc.returncode or 1
    except BaseException:
        stop_group(proc)
        raise


def _clear(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def _target(folder: Path, env: Env) -> Path:
    """What the worktree's link points at: the environment's folder, or the folder inside it the tool needs by name."""
    return folder / env.inside if env.inside else folder


def _place(link: Path, target: Path) -> None:
    _clear(link)
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target, target_is_directory=True)


def ensure(root: Path, envs: list[Env], worktree: Path, env: dict, log, process: str = "") -> bool:
    """Give the worktree each environment: linked from the shared store, built there first when its key is new.
    False (with the reason in the log) when a build fails."""
    root, worktree = root.resolve(), worktree.resolve()  # a build runs in the worktree: $ENV_DIR must not be relative
    shared = [e for e in envs if process not in e.private_for]
    for item in envs:
        if item in shared:
            continue
        log.write(f"environment {item.name}: a build of its own for `{process}`\n")
        own = worktree / PRIVATE / item.name
        shutil.rmtree(own, ignore_errors=True)
        own.parent.mkdir(parents=True, exist_ok=True)
        if _run(item.build, worktree, env, log, own) or not _target(own, item).exists():
            log.write(f"environment {item.name}: the build failed or left nothing in " + str(_target(own, item).name) + "\n")
            return False
        _place(worktree / item.link, _target(own, item))
    root.mkdir(parents=True, exist_ok=True)
    for item in shared:
        target = folder(root, item, worktree)
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target.parent / f".{target.name}.lock", "w") as held:
            fcntl.flock(held, fcntl.LOCK_SH)  # in use until its link is placed: a prune leaves a key held
            if not _ready_or_built(item, target, worktree, env, log, held):
                return False
            _place(worktree / item.link, _target(target, item))
    _exclude(worktree, [e.link for e in envs])
    for item in shared:
        prune(root / item.name, linked(root / item.name, item, worktree))
    return True


def _ready_or_built(item: Env, target: Path, worktree: Path, env: dict, log, held) -> bool:
    """The key ready, built first when it is new; False (said in the log) when its build fails. `held`: the key's lock,
    held shared by the caller; a build takes it whole, then gives it back shared."""
    if (target / READY).is_file():
        log.write(f"environment {item.name}: {target.name} is ready, linked\n")
        return True
    fcntl.flock(held, fcntl.LOCK_EX)  # one build per key; the others wait here, then find it ready
    try:
        if (target / READY).is_file():
            log.write(f"environment {item.name}: {target.name} is ready, linked\n")
            return True
        log.write(f"environment {item.name}: building {target.name} (once for these inputs)\n")
        shutil.rmtree(target, ignore_errors=True)
        started = time.time()
        try:
            code = _run(item.build, worktree, env, log, target)
        except BaseException:
            shutil.rmtree(target, ignore_errors=True)
            raise
        if code or not _target(target, item).is_dir():
            shutil.rmtree(target, ignore_errors=True)
            log.write(f"environment {item.name}: the build failed" + ("" if code else f" (it left no $ENV_DIR/{item.inside})" if item.inside else " (it left no $ENV_DIR)") + "\n")
            return False
        (target / READY).write_text(f"{int(started)}\n")
        return True
    finally:
        fcntl.flock(held, fcntl.LOCK_SH)  # built or not: held shared again until the caller's link is placed


def linked(store: Path, item: Env, worktree: Path) -> set[str] | None:
    """The keys of `store` (one environment's) that a worktree of the repo links now: what says a key is wanted.
    None when git can't list the repo's worktrees: then nothing is known unwanted."""
    listed = subprocess.run(["git", "worktree", "list", "--porcelain"], cwd=worktree, capture_output=True, text=True)
    if listed.returncode:
        return None
    store = store.resolve()
    keys: set[str] = set()
    for line in listed.stdout.splitlines():
        if not line.startswith("worktree "):
            continue
        try:
            got = (Path(line[len("worktree "):]) / item.link).resolve().relative_to(store)
        except (OSError, ValueError):
            continue  # no link there, or one to somewhere else (its own build)
        keys.add(got.parts[0])
    return keys


def prune(store: Path, wanted: set[str] | None) -> list[str]:
    """Remove each key of the environment no worktree links (`wanted`, from `linked`; None: unknown, nothing goes)
    and no run holds (its lock, held from before its link is placed). By state, never by a count or an age."""
    if wanted is None:
        return []
    gone = []
    for marker in sorted(store.glob(f"*/{READY}")):
        key = marker.parent.name
        if key in wanted:
            continue
        with open(store / f".{key}.lock", "w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                continue  # a run is linking it now
            shutil.rmtree(marker.parent, ignore_errors=True)
            gone.append(key)
    return gone
