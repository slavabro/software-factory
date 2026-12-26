"""`factory engine …`: install, upgrade and run the factory engine (docs/designs/engine.md, sections 1 and 6).

The engine is its own program: a Docker Compose project (Temporal server, Postgres, UI) and a worker on the host.
Each Build ID gets a frozen snapshot of the code and its own virtualenv under
~/.local/share/solo/engine/builds/<build>, and its own worker service, so a worker can be restarted at
any time without ever running another build's code (Worker Versioning pins each run to the build it started on).
The Solo Desk (docs/designs/desk.md) is one more service, DESK_LABEL, always on the current build.

    factory engine install [--repo PATH …]   server up, deploy this checkout's build, schedules from config
    factory engine upgrade                    deploy this checkout's build if it is new; move the engine's upkeep
                                              onto it; retire drained builds and the server's records of them;
                                              delete old stores' files
    factory engine deploy-source [set K=V …]  where the engine's code comes from and when it ships by itself
                                              (enginesource.py): by default a clone of origin, never your checkout
    factory engine start | stop               the containers, the workers and the desk
    factory engine backup [--to DIR]          one archive: Temporal's databases, the state, engine.toml
    factory engine uninstall [--dry-run] [--to DIR] [--no-backup]
                                              leave this machine clean: a backup, then every service, container,
                                              volume, build, state and config file of the engine is removed (the
                                              machine record and your factory.toml stay)
    factory engine flow run|answer|untrust | inbox | emit | pause | resume | reconcile | status
                   | spend on|off | repo add|remove PATH | set-current | drained | build-id | desk [--open]
                                              the engine's own commands (engine/engine/cli.py, on engine/ops.py)

engine.toml has one writer, the functions under "settings" below (install, the engine's CLI and the desk call
them); its keys are documented in engine/engine/settings.py. One deploy, start or stop runs at a time (`deploy_lock`).

Standard library only: everything Temporal is in the engine's virtualenv.
"""

from __future__ import annotations

import fcntl
import functools
import hashlib
import importlib.util
import json
import os
import secrets
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
from collections.abc import Callable, Iterator
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import enginesource, hostos, locks, pin

FACTORY = Path(__file__).resolve().parents[3]  # the checkout this command runs from
CONFIG_DIR = Path(os.environ.get("FACTORY_ENGINE_CONFIG_DIR", "~/.config/solo")).expanduser()
SHARE = Path(os.environ.get("FACTORY_ENGINE_HOME", "~/.local/share/solo/engine")).expanduser()
BUILDS = SHARE / "builds"
CURRENT = SHARE / "current"
SOURCE = SHARE / "source"  # the checkout the current build was deployed from (`~/…`), the one the desk deploys
DEPLOY_SOURCE = SHARE / "deploy-source.toml"  # where the engine's code comes from and what ships (enginesource.py)
DEPLOY_CLONE = SHARE / "deploy-clone"  # the deploy-only clone of origin the default source deploys from
DEPLOY_LOCK = SHARE / "deploy.lock"  # held by whoever deploys, starts or stops: the desk runs upgrade
DEPLOY_GATE = SHARE / "deploy.gate"  # held for an instant by whoever takes or asks about DEPLOY_LOCK, one at a time
ENV_FILE = CONFIG_DIR / "engine.env"
DESK_TOKEN = CONFIG_DIR / "desk.token"  # the Solo Desk's access token (0600); `factory engine desk` prints the sign-in link
# engine.toml: the one owner of its path. FACTORY_ENGINE_CONFIG names the file (the worker and the engine's CLI get
# it from here); without it, the file is in CONFIG_DIR. engine/settings.py reads this name, never its own.
SETTINGS = Path(os.environ.get("FACTORY_ENGINE_CONFIG") or CONFIG_DIR / "engine.toml").expanduser()
COMPOSE = "engine/infra/docker-compose.yml"
LABEL = os.environ.get("FACTORY_ENGINE_LABEL", "com.solo.engine")
DESK = "desk"
DESK_LABEL = f"{LABEL}.{DESK}"  # the Solo Desk's service: one label, always on the current build
CODE_VAR = pin.VAR  # the factory code a process tree runs (pin.py)
# Passed on to every service when set, so the services find the files where this command put them.
SERVICE_ENV = {"FACTORY_ENGINE_STATE", "FACTORY_ENGINE_HOME", "FACTORY_ENGINE_CONFIG_DIR", "FACTORY_ENGINE_LABEL",
               "FACTORY_ENGINE_PROJECT", "SSH_AUTH_SOCK"}
PROJECT = os.environ.get("FACTORY_ENGINE_PROJECT", "solo")  # Docker Compose project
SNAPSHOT = ("engine", "runtime", "plugins/factory")  # what a build needs at run time
COMMIT = "COMMIT"  # in each build: the commit it was snapshotted from (not an input of the Build ID)

# Build ID: everything the build contains (docs/designs/engine.md, section 6). It is computed over the same paths the
# snapshot takes (SNAPSHOT), every file but caches and tests, so what the worker and the Desk read at run time (a report
# template, a flow, a document template, a skill, the server's compose file each deploy applies) can never change without
# a new build: a list of "the code" kept apart from what is shipped is how a changed template was once deployed as the old
# one, and how a changed compose file once rolled out as a success while the old image ran on.
SKIP_PARTS = {"__pycache__", "tests", ".venv", "build", ".git"}


def build_id(root: Path) -> str:
    """sha256 over every file of the snapshot's paths (path, then content); 12 hex characters."""
    digest = hashlib.sha256()
    for d in SNAPSHOT:
        for path in sorted((root / d).rglob("*")):
            rel = path.relative_to(root)
            if not path.is_file() or path.name == ".DS_Store":
                continue
            if any(p in SKIP_PARTS or p.endswith(".egg-info") for p in rel.parts):
                continue
            digest.update(str(rel).encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()[:12]


def state_dir() -> Path:
    """Logs, worktrees, team notebooks, deploy logs (FACTORY_ENGINE_STATE overrides, read at each call); the one
    owner of its default, engine/settings.py reads it here."""
    return Path(os.environ.get("FACTORY_ENGINE_STATE", "~/.local/state/solo")).expanduser()


@functools.cache
def default_machine() -> str:
    """This machine's fleet id when engine.toml names none (docs/designs/fleet.md): its host name as a fleet id
    (lowercase, hyphens). macOS's local host name first: its DHCP host name can be the network's, not the machine's."""
    name = ""
    try:
        got = subprocess.run(["scutil", "--get", "LocalHostName"], capture_output=True, text=True,
                             timeout=hostos._bound())
        name = got.stdout.strip() if got.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        pass
    name = name or hostos.hostname()
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-")
    return slug or "machine"


def machine_id(path: Path | None = None) -> str:
    """This machine's fleet id: engine.toml `machine`, else its default. What a page or record calls this machine."""
    value = settings(path).get("machine")
    return str(value) if value else default_machine()


def _run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, text=True, **kw)


# ---- settings: the one writer of engine.toml ----------------------------------------------------------------------

def settings(path: Path | None = None) -> dict:
    path = path or SETTINGS
    return tomllib.loads(path.read_text()) if path.is_file() else {}


@dataclass(frozen=True)
class Shared:
    """engine.toml's keys the factory's own processes read as well as the engine (a step's runner, a CLI run): each
    with its default here, which engine/settings.py's EngineSettings takes too."""

    # how long work being stopped gets to save what it holds (an agent CLI writes its session out on TERM) before what
    # is left is killed; the Desk, the API and `factory engine settings` change it
    # chosen: no process says how long its own clean exit takes, and a person decides what a stop may cost
    stop_grace: int = 30
    # how long a shared environment's build (envcache: `[worktree.env.<name>] build`, once per change of its inputs)
    # may run before it is stopped as stuck, and the run's setup fails saying so; the Desk, the API and `factory
    # engine settings` change it. Its tools build quietly (`pip -q`, `npm ci --silent`), so no output tells a slow
    # build from a stuck one, and a busy one is still the only build of its key every other run waits on
    # chosen: what a project's dependencies take to build is the project's, and a person decides when one is stuck
    env_build_minutes: int = 30
    # how long anything the factory waits on may go unheard before it is taken as gone: a running activity's worker
    # (Temporal's heartbeat timeout, factory_runtime/temporal/liveness.py), an engine call the Desk makes, a connection's silent client, a
    # browser a look drives, a page the look's app serves. A person weighs a loss noticed sooner against a busy
    # machine's pause taken for one; the Desk, the API and `factory engine settings` change it
    # chosen: a worker's death, a stuck server or a hung browser has no event anyone hears, only its silence
    heartbeat_timeout_seconds: int = 180
    # how long Temporal keeps a closed workflow's history, the namespace's retention (engine/ops.py ensure_namespace
    # sets it), and so how far back a reader of history looks: what a step, a check or a day usually takes is read from
    # this much of it (sfactory/ui/fmt.py spread); 30 days is what the namespace kept before it was a setting
    # chosen: how long Temporal keeps what it ran is the operator's policy, its disk against how far back it reads
    retention_days: int = 30
    # the host ports of the engine's own Temporal server and its UI (docker compose maps them; the container's stay
    # 7233 and 8080). Install refuses a port that is taken, naming the setting
    # chosen: a stable address a person bookmarks and other machines reach; only a person knows what else uses one
    server_port: int = 7243
    # chosen: as server_port: the UI's bookmarked address
    ui_port: int = 8243


def shared(path: Path | None = None) -> Shared:
    raw = settings(path)
    return Shared(**{k: raw[k] for k in Shared.__dataclass_fields__ if k in raw})


def checkout_of(project: str, cwd: Path) -> Path:
    """The project's checkout: where a step runs when that is one (a session, a run's worktree), else the engine's
    registered repo of that project (a light run has no checkout of its own). LookupError when there is neither."""
    from . import identity, outputs

    if outputs.is_repo(cwd):
        return cwd
    try:
        repos = settings().get("repos", [])  # the one reader of engine.toml
    except (OSError, tomllib.TOMLDecodeError):
        repos = []
    for entry in repos:
        path = Path(entry).expanduser()
        if path.is_dir() and identity.of(path) == project:
            return path
    raise LookupError(f"no checkout of {project} here or among the engine's repos")


DEFAULT_LISTEN = "127.0.0.1:8245"  # engine/settings.py's default `listen`: its one owner there; a test holds the two equal


def desk_url(path: Path | None = None) -> str:
    """The Desk's address as people and machines reach it: engine.toml's `public_url`, else http://localhost:<the port
    it listens on>, without a trailing slash. engine/settings.py `EngineSettings.desk_url` says the same of a loaded
    file (a test holds them equal); this is for what only reads the file (the engine's deploy record)."""
    raw = settings(path)
    return (str(raw.get("public_url") or "") or f"http://localhost:{str(raw.get('listen') or DEFAULT_LISTEN).rpartition(':')[2]}").rstrip("/")


def home_form(path: Path) -> str:
    """`~/…` for a path under the home directory, else absolute."""
    path = path.expanduser().resolve()
    try:
        return "~/" + str(path.relative_to(Path.home().resolve()))
    except ValueError:
        return str(path)


def repo_entry(repo: str) -> str:
    """How engine.toml keeps a repo: absolute (a relative path would mean a different repo from every directory the
    engine runs in), or `~/…` as typed."""
    return repo if repo.startswith("~") else str(Path(repo).resolve())


def same_repo(a: str, b: str) -> bool:
    return Path(a).expanduser().resolve() == Path(b).expanduser().resolve()


def write_atomic(path: Path, text: str, mode: int = 0o644) -> None:
    """Write through a temp file in the same directory, then rename: a reader sees the old file or the new, never a
    half-written one. An existing file keeps its permissions; a symlink is followed, so its target is replaced, not
    the link."""
    path = path.expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, path.stat().st_mode & 0o7777 if path.exists() else mode)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def dump_settings(data: dict) -> str:
    """engine.toml's text: `repos` first, then the other keys in their order, then each table (`[feeds."owner/repo"]`).
    Machine-written, so no comments (the keys' reference is engine/engine/settings.py)."""
    keys = (["repos"] if "repos" in data else []) + [k for k in data if k != "repos"]
    out = "".join(f"{k} = {repr_toml(data[k])}\n" for k in keys if not isinstance(data[k], dict))
    for k in keys:
        if isinstance(data[k], dict):
            out += _tables(k, data[k])
    return out


def _bare(key: str) -> str:
    """A key as TOML writes it: bare when it can be, else quoted."""
    return key if re.fullmatch(r"[A-Za-z0-9_-]+", key) else json.dumps(key)


def _tables(name: str, table: dict) -> str:
    """`[name]` with its plain values, then each nested table as `[name."sub"]`: a key may hold anything (a project id has
    slashes), so each sub-name is quoted."""
    out = ""
    plain = {k: v for k, v in table.items() if not isinstance(v, dict)}
    if plain:
        out += f"\n[{name}]\n" + "".join(f"{_bare(k)} = {repr_toml(v)}\n" for k, v in plain.items())
    for k, v in table.items():
        if isinstance(v, dict):
            out += _tables(f"{name}.{json.dumps(k)}", v)
    return out


def edit_settings(change: Callable[[dict], None], path: Path | None = None) -> tuple[dict, dict]:
    """Apply `change` to engine.toml's values and write the result atomically, under a lock so two writers (the CLI,
    the desk) never lose each other's change. Returns (before, after); an unchanged file is left alone."""
    path = path or SETTINGS
    with locks.held(path.with_name(path.name + ".lock")):
        before = settings(path)
        after = tomllib.loads(dump_settings(before))  # a deep copy
        change(after)
        if after != before:
            write_atomic(path, dump_settings(after))
    return before, after


def settings_problem(path: Path | None = None) -> str:
    """Why an installed engine has lost its settings, or "" (the one owner of that test): installing always writes
    engine.toml, so a build in use and no file means it was deleted, and what is read in its place (no
    projects, the spend switch on) is not the user's choice."""
    path = path or SETTINGS
    if path.is_file() or not (SHARE / "current").is_file():
        return ""
    return (f"The engine's settings file is gone ({path}), so it serves no project and runs as if newly installed. "
            "Add your checkouts again: factory engine repo add <path>.")


def add_repos(repos: list[str], path: Path | None = None) -> tuple[dict, dict]:
    """Add each repo that isn't there yet (see `repo_entry`); other keys untouched."""
    def change(data: dict) -> None:
        known = data.setdefault("repos", [])
        for repo in map(repo_entry, repos):
            if not any(same_repo(repo, k) for k in known):
                known.append(repo)
    return edit_settings(change, path)


def remove_repo(repo: str, path: Path | None = None) -> tuple[dict, dict]:
    """Drop the entries naming the same directory as `repo` (`~/x` and its absolute form alike); KeyError if none."""
    def change(data: dict) -> None:
        known = data.get("repos", [])
        kept = [k for k in known if not same_repo(k, repo)]
        if len(kept) == len(known):
            raise KeyError(f"{repo} is not one of the engine's repos")
        data["repos"] = kept
    return edit_settings(change, path)


def set_setting(key: str, value: bool | int | str, path: Path | None = None) -> tuple[dict, dict]:
    def change(data: dict) -> None:
        data[key] = value
    return edit_settings(change, path)


def repr_toml(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(repr_toml(v) for v in value) + "]"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)  # JSON's string escapes are valid in a TOML basic string
    raise TypeError(f"engine.toml holds no {type(value).__name__} values ({value!r})")


def ensure_env_file() -> None:
    """The database password, made once, readable only by the user (the database is never published)."""
    if ENV_FILE.is_file():
        return
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    fd = os.open(ENV_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(f"ENGINE_DB_PASSWORD={secrets.token_urlsafe(24)}\n")


def read_desk_token() -> str | None:
    """The Solo Desk's token as it is on disk (None when there is none yet); never makes one, so a desk request
    can't. A token file anyone but the user can read is made private again, and the repair is said on stderr."""
    try:
        mode = DESK_TOKEN.stat().st_mode & 0o777
        token = DESK_TOKEN.read_text().strip()
    except FileNotFoundError:
        return None
    if mode != 0o600:  # source: chmod(2), read and write for the owner alone
        os.chmod(DESK_TOKEN, 0o600)
        print(f"factory engine: {DESK_TOKEN} was mode {mode:o}; made it 0600 (if others could read it, delete it to "
              "get a new token)", file=sys.stderr)
    return token or None


def desk_token() -> str:
    """The Solo Desk's token, made once (random, readable only by the user). Only the desk's startup and
    `factory engine desk` call this; requests only read it (`read_desk_token`)."""
    token = read_desk_token()
    if token:
        return token
    DESK_TOKEN.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(DESK_TOKEN, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:  # made meanwhile by another caller (use it), or left empty (fill it)
        token = read_desk_token()
        if token:
            return token
        fd = os.open(DESK_TOKEN, os.O_WRONLY | os.O_TRUNC)
        os.fchmod(fd, 0o600)
    token = secrets.token_urlsafe(32)
    with os.fdopen(fd, "w") as f:
        f.write(token + "\n")
    return token


def compose_file() -> Path:
    """The current build's compose file (frozen with its code); this checkout's before the first build."""
    build = current_build()
    frozen = BUILDS / build / COMPOSE if build else None
    return frozen if frozen and frozen.is_file() else FACTORY / COMPOSE


def _compose_call(args: tuple[str, ...], file: Path | None) -> tuple[list[str], dict]:
    docker = hostos.find_tool("docker")
    if not docker:
        raise SystemExit("factory engine: Docker is required (the engine's Temporal runs in Docker)")
    ports = shared()
    env = dict(os.environ, ENGINE_SERVER_PORT=str(ports.server_port), ENGINE_UI_PORT=str(ports.ui_port),
               PATH=os.pathsep.join([str(Path(docker).parent), os.environ.get("PATH", "")]))  # its helpers live beside it
    return [docker, "compose", "-p", PROJECT, "--env-file", str(ENV_FILE), "-f", str(file or compose_file()), *args], env


def compose(*args: str, check: bool = True, file: Path | None = None) -> subprocess.CompletedProcess:
    cmd, env = _compose_call(args, file)
    proc = _run(cmd, env=env, capture_output=True)
    if check and proc.returncode:
        raise SystemExit(f"factory engine: `{' '.join(cmd[2:])}` failed:\n{(proc.stderr or proc.stdout).strip()[-2000:]}")
    return proc


def server_up(file: Path | None = None) -> None:
    """Containers up, and the one-shot setup (schema, namespace, search attributes) succeeded: the setup waits for
    a healthy server, so its success means the server is serving. (`up --wait` counts a one-shot that exited as a
    failure, so the one-shots are awaited by exit code instead.)"""
    compose("up", "-d", file=file)
    for one_shot in ("temporal-schema", "temporal-setup"):  # each exit waited for (a first start pulls images)
        said = compose("wait", one_shot, check=False, file=file).stdout.split()
        if said[-1:] != ["0"]:
            logs = compose("logs", "--no-color", "--tail", "20", one_shot, check=False, file=file).stdout
            raise SystemExit(f"factory engine: {one_shot} failed:\n{logs}")


def port_taken(port: int) -> bool:
    import socket

    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


# ---- builds ------------------------------------------------------------------------------------------------------

def _archive(source: Path, commit: str, into: Path) -> None:
    """The commit's files a build needs (SNAPSHOT) unpacked into `into`."""
    with tempfile.NamedTemporaryFile(suffix=".tar") as tar:
        archive = subprocess.run(["git", "-C", str(source), "archive", "--format=tar", "-o", tar.name, commit, *SNAPSHOT],
                                 capture_output=True, text=True)
        if archive.returncode:
            raise SystemExit(f"factory engine: git archive failed: {archive.stderr}")
        untar = subprocess.run(["tar", "-xf", tar.name, "-C", str(into)], capture_output=True, text=True)
        if untar.returncode:
            raise SystemExit(f"factory engine: unpacking the build failed: {untar.stderr}")


def commit_build_id(source: Path, commit: str) -> str:
    """The Build ID a commit of `source` would be deployed as, without deploying it."""
    with tempfile.TemporaryDirectory(prefix="build-id-") as tmp:
        _archive(source, commit, Path(tmp))
        return build_id(Path(tmp))


def snapshot(source: Path = FACTORY) -> tuple[str, Path]:
    """Copy the checkout's committed engine code (HEAD, not uncommitted edits) to a fresh build dir."""
    head = subprocess.run(["git", "-C", str(source), "rev-parse", "--verify", "HEAD^{commit}"], capture_output=True,
                          text=True)
    if head.returncode:
        raise SystemExit(f"factory engine: {source} has no commit to build: {head.stderr.strip()}")
    commit = head.stdout.strip()  # resolved once, so the archive and COMMIT are the same commit
    SHARE.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix="staging-", dir=SHARE))
    try:
        _archive(source, commit, staging)
    except SystemExit:
        shutil.rmtree(staging)
        raise
    build = build_id(staging)
    target = BUILDS / build
    # The latest commit this build was taken from: a later commit that changes no versioned file is the same build.
    # A new build has it before it is a build (written into staging, then renamed), so every build has one.
    if target.exists():
        shutil.rmtree(staging)
        write_atomic(target / COMMIT, commit + "\n")
    else:
        (staging / COMMIT).write_text(commit + "\n")
        BUILDS.mkdir(parents=True, exist_ok=True)
        staging.rename(target)
    return build, target


def main_worktree(checkout: Path) -> Path:
    """The repo's main worktree for any of its worktrees (a linked one, e.g. an agent's under .claude/worktrees, is
    temporary and must never be recorded as the source); the path itself when git can't tell."""
    common = subprocess.run(["git", "-C", str(checkout), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                            capture_output=True, text=True)
    if common.returncode:
        return checkout.resolve()
    git_dir = Path(common.stdout.strip())
    return git_dir.parent.resolve() if git_dir.name == ".git" else checkout.resolve()


def record_source(checkout: Path = FACTORY) -> None:
    """SOURCE: the checkout (its main worktree, `~/…`) the current build was deployed from. Kept next to `current`,
    not in engine.toml, so an older build's settings reader never meets a key it doesn't know."""
    write_atomic(SOURCE, home_form(main_worktree(checkout)) + "\n")


def recorded_source() -> str | None:
    return (SOURCE.read_text().strip() or None) if SOURCE.is_file() else None


def source_head() -> tuple[str, str | None, str | None] | None:
    """(the source checkout as recorded, its HEAD commit, its branch), read with local git only (never a fetch);
    None before a deploy recorded one. Commit or branch is None when git can't tell (a moved checkout, a detached
    HEAD)."""
    source = recorded_source()
    if source is None:
        return None
    path = Path(source).expanduser()

    def git(*args: str) -> str | None:
        try:
            from .runner import outside

            out = outside(["git", "-C", str(path), *args])
        except (OSError, subprocess.TimeoutExpired):
            return None
        return (out.stdout.strip() or None) if out.returncode == 0 else None

    return source, git("rev-parse", "--verify", "HEAD^{commit}"), git("symbolic-ref", "--short", "-q", "HEAD")


# What the source checkout's own code makes of a repo's committed settings and flows: run in a process of its own, so
# it never meets the running build's modules (the checkout's `sfactory` goes first on the path).
READS_CODE = """
import json, sys
sys.path.insert(0, sys.argv[1])
from sfactory import config, flow
cfg = config.load_ref(sys.argv[2], sys.argv[3])
with flow.at_ref(sys.argv[2], sys.argv[3]):
    pass
try:  # the exit code alone says whether the code reads the repo; what CI's verdict depends on is said after, or why not
    from sfactory.merge import settings
    said = {"ci": settings.ci_fields(cfg)}
except Exception as e:
    said = {"ci": None, "problem": f"{type(e).__name__}: {e}"[:300]}
print(json.dumps(said))
"""


def deploy_source_commit() -> str:
    """The newest commit of the deploy source, as last fetched ("" when it can't be read): what "newer code" is."""
    try:
        return deploy_source().head() or ""
    except enginesource.SourceError:
        return ""


@dataclass(frozen=True)
class SourceRead:
    """The deploy source's code reads a repo's settings that the running build refuses. `ci`: the fields of the policy
    CI's verdict on a commit depends on, as that code maps the repo's `[ci]` (`merge_settings.ci_fields`); None when it
    could not say them, and `ci_problem` says why. That the code reads the repo never rests on `ci`."""
    ci: dict[str, Any] | None = None
    ci_problem: str = ""


def _said_ci(stdout: str) -> SourceRead:
    """What READS_CODE printed after its read (its last line): the CI fields, or why there are none. Never raises."""
    try:
        got = json.loads(stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return SourceRead(None, "the deploy source's code printed no CI settings")
    ci = got.get("ci") if isinstance(got, dict) else None
    if isinstance(ci, dict):
        return SourceRead(ci)
    problem = got.get("problem") if isinstance(got, dict) else None
    return SourceRead(None, str(problem or "the deploy source's code printed no CI settings"))


def source_reads(root: Path, ref: str) -> SourceRead | None:
    """What the deploy source's code (what a deploy would build) reads of `ref` of the repo at `root`, when it reads it
    without a refusal while the running build does not: the repo moved ahead of the engine (a key, a section, a flow
    field this build predates), which is not the repo's mistake and is put right by a deploy. The one runner of the
    source's code. Whether it reads is its exit code alone (`load_ref` and `at_ref`): it asks the code, never reads the
    error's words, so it holds for any change the factory makes to what it reads; the CI fields it says after are
    optional (`SourceRead.ci`). None when nothing can be said (no deploy source, none on disk, a source already at this
    build's commit, the check failing). A read of our own code: the activity that asks it bounds how long."""
    try:
        source = deploy_source()
    except enginesource.SourceError:
        return None
    plugin = source.root / "plugins" / "factory"
    if not (plugin / "sfactory").is_dir():
        return None
    build = current_build()
    try:
        if build and build_commit(build) == source.head():
            return None  # the engine already runs that very commit: a refusal is the repo's own
    except OSError:
        pass
    try:
        done = subprocess.run([sys.executable, "-c", READS_CODE, str(plugin), str(root), ref],
                              capture_output=True, text=True)
    except OSError:
        return None
    if done.returncode != 0:
        return None
    return _said_ci(done.stdout)


def newer_reads(root: Path, ref: str) -> bool:
    """True when the deploy source's code reads `ref` of the repo at `root` and the running build does not: the repo
    moved ahead of the engine (`source_reads`)."""
    return source_reads(root, ref) is not None


def deploy_source_config() -> enginesource.Config:
    """The deploy source as `deploy-source.toml` sets it; SourceError (with the fix) when the file is refused."""
    return enginesource.load(DEPLOY_SOURCE)


def set_deploy_source(changes: dict[str, str]) -> tuple[enginesource.Config, enginesource.Config]:
    """(before, after) of the deploy source after setting the file's keys (`factory engine deploy-source set`)."""
    before = deploy_source_config()
    after = enginesource.with_changes(before, changes)
    text = enginesource.render(after)
    if text:
        write_atomic(DEPLOY_SOURCE, text)
    else:
        DEPLOY_SOURCE.unlink(missing_ok=True)
    return before, after


def deploy_source(cfg: enginesource.Config | None = None) -> enginesource.Source:
    """The place the engine's code comes from, as configured (enginesource.make); SourceError says what to set."""
    return enginesource.make(cfg or deploy_source_config(), Path(recorded_source() or FACTORY).expanduser(), DEPLOY_CLONE)


def build_commit(build: str) -> str:
    """The commit an installed build was last snapshotted from."""
    return (BUILDS / build / COMMIT).read_text().strip()


def ensure_venv(build_dir: Path) -> Path:
    """The build's virtualenv. It counts as installed only once every step succeeded (a `.complete` marker written
    last), so an interrupted install (^C, a sleep, a network error) is rebuilt next time, never used half done."""
    venv = build_dir / ".venv"
    python, done = venv / "bin" / "python", venv / ".complete"
    if done.is_file():
        return python
    shutil.rmtree(venv, ignore_errors=True)
    steps = [
        [sys.executable, "-m", "venv", str(venv)],
        [str(python), "-m", "pip", "install", "--quiet", "-r", "engine/requirements.lock", "-e", "runtime", "-e", "engine"],
    ]
    for step in steps:
        proc = _run(step, cwd=build_dir, capture_output=True)
        if proc.returncode:
            shutil.rmtree(venv, ignore_errors=True)
            raise SystemExit(f"factory engine: building the engine's environment failed:\n{proc.stderr[-2000:]}")
    done.write_text("")
    return python


def engine_cli(python: Path, *args: str, capture: bool = False) -> subprocess.CompletedProcess:
    env = dict(os.environ, FACTORY_ENGINE_CONFIG=str(SETTINGS))
    return _run([str(python), "-m", "engine.cli", *args], env=env, capture_output=capture)


def do(action: str, values: dict[str, str]) -> dict:
    """One action of the engine's one table (engine/api.py) on the current build, as the API answers it: {"data": …}
    or, when refused, {"error": {"code", "message"}}. A face's CLI reads what the action did from it."""
    build = current_build()
    if build is None:
        raise SystemExit("factory engine: not installed; run `factory engine install --repo PATH`")
    proc = engine_cli(BUILDS / build / ".venv" / "bin" / "python", "do", action,
                      *(f"{k}={v}" for k, v in values.items()), capture=True)
    try:
        answer = json.loads(proc.stdout)
    except json.JSONDecodeError:
        answer = None
    if not isinstance(answer, dict):
        said = (proc.stderr or proc.stdout or "").strip().splitlines()
        raise SystemExit(f"factory engine: {action}: {said[-1] if said else 'no answer'}")
    return answer


def current_build() -> str | None:
    return CURRENT.read_text().strip() if CURRENT.is_file() else None


def installed_builds() -> list[str]:
    """Each build on disk; never the desk (its service has a label of its own, not a build)."""
    if not BUILDS.is_dir():
        return []
    return sorted(p.name for p in BUILDS.iterdir() if p.is_dir() and p.name != DESK)


# ---- services: a worker per build, the desk and the fleet agent, kept up by this OS's service manager (hostos) -----

def service_label(build: str) -> str:
    """A build's worker service. `desk` is not a build: its label is the desk's (DESK_LABEL)."""
    if build == DESK:
        raise ValueError("`desk` is the desk's service, not a build")
    return f"{LABEL}.{build}"


def service_env() -> dict:
    """A service's environment: the agent CLIs, git and gh as the installing shell's PATH has them (a service
    manager's own PATH is bare), engine.toml's path, and the overrides of where the engine keeps its files."""
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "FACTORY_ENGINE_CONFIG": str(SETTINGS),
        **{k: v for k, v in os.environ.items() if k in SERVICE_ENV},
    }


def worker_log(build: str) -> Path:
    """A build's worker log: it lives with its build; retire keeps it in logs/retired/ (`keep_worker_log`)."""
    return SHARE / "logs" / f"worker-{build}.log"


def retired_logs() -> Path:
    return SHARE / "logs" / "retired"


def keep_worker_log(build: str) -> None:
    """A retired build's worker log moves to logs/retired/: the next stall can be read."""
    log = worker_log(build)
    if log.is_file():
        retired_logs().mkdir(parents=True, exist_ok=True)
        os.replace(log, retired_logs() / log.name)


def prune_retired_logs(retention_days: int) -> list[str]:
    """Remove retired worker logs older than the run-log retention (`EngineSettings.retention_days`, by the file's
    modification time); the upkeep pass calls it. The names removed."""
    folder = retired_logs()
    if not folder.is_dir():
        return []
    cutoff = time.time() - retention_days * 86400
    gone = []
    for old in sorted(folder.glob("worker-*.log")):
        if old.stat().st_mtime < cutoff:
            old.unlink(missing_ok=True)
            gone.append(old.name)
    return gone


def stop_allowance() -> int:
    """How long the service manager lets a stopping worker go before it kills it: the worker's own graceful shutdown
    (stop_grace, engine/worker.py), after which its activities are cancelled and each stops what it started, which
    gets stop_grace again (process.kill_group). The worker then exits by itself; the manager's kill is only the bound
    for a worker that hangs. Read when the service is written: a change holds from the next deploy."""
    return 2 * shared().stop_grace


def worker_service(build: str, build_dir: Path, python: Path) -> hostos.Service:
    # The stop signal goes to the worker alone, which cancels its sessions and kills their groups itself; only what
    # is left after the allowance is killed.
    return hostos.Service(
        label=service_label(build), description=f"Solo engine worker {build}",
        argv=[str(python), "-m", "engine.worker", "--build-id", build], cwd=build_dir, log=worker_log(build),
        env=service_env(), stop_timeout=stop_allowance(), stop_main_only=True,
    )  # fmt: skip


def desk_service(build_dir: Path, python: Path) -> hostos.Service:
    """The Solo Desk (`python -m engine.desk`) on the current build: one label whatever the build, the worker's
    environment (so `gh` is found), restarted when it stops, its log in the state dir. What it leaves behind is
    stopped with it; the upgrade it starts is not its child (hostos.spawn_detached)."""
    return hostos.Service(
        label=DESK_LABEL, description="Solo desk", argv=[str(python), "-m", "engine.desk"],
        cwd=build_dir, log=state_dir() / "desk.log", env=service_env(), stop_main_only=True,
    )  # fmt: skip


AGENT_LABEL = f"{LABEL}.agent"  # a joined machine's factory agent (sfactory/agent.py): reports each liveness beat (agent.every)


def agent_service() -> hostos.Service:
    """The factory agent on a joined machine: `factory fleet agent` from this checkout, restarted when it fails."""
    return hostos.Service(
        label=AGENT_LABEL, description="Solo agent",
        argv=[str(FACTORY / "home" / "bin" / "factory"), "fleet", "agent"], cwd=FACTORY, log=state_dir() / "agent.log",
        env=service_env(), restart=hostos.Restart.ON_FAILURE, background=True,
    )  # fmt: skip


def _ran(argv: list[str]) -> tuple[int, str]:
    """hostos's Runner through this module's one subprocess door (tests patch _run)."""
    try:
        proc = _run(argv, capture_output=True, stdin=subprocess.DEVNULL, timeout=hostos._bound())
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, str(exc)
    return proc.returncode, (proc.stderr or proc.stdout or "").strip()[-300:]


def start_agent() -> str:
    """Install and start the factory agent's service; what it is, in words."""
    try:
        return hostos.install(agent_service(), _ran) or f"{AGENT_LABEL} already runs"
    except RuntimeError as exc:
        raise SystemExit(f"factory fleet: the agent did not start: {exc}") from None


def stop_agent() -> str:
    """Stop and remove the factory agent's service; what was done, in words."""
    return hostos.remove(AGENT_LABEL, _ran)


def start_worker(build: str, build_dir: Path, python: Path) -> str:
    try:
        return hostos.install(worker_service(build, build_dir, python), _ran,
                              restart=False) or ""  # a running worker holds runs: never restarted from under them
    except RuntimeError as exc:
        raise SystemExit(f"factory engine: the worker for build {build} did not start: {exc}") from None


def stop_worker(build: str) -> None:
    hostos.remove(service_label(build), _ran)  # never the desk's


def start_desk(build: str) -> str | None:
    """(Re)start the desk on `build` when its service is missing or differs (a new build, a new PATH); None when it
    already runs exactly that. The upgrade the desk starts calls this too; it is not the desk's child, so the restart
    does not stop it. Never raises over the service manager: a desk that did not start is said in words, and the
    deploy goes on (retire, reconcile)."""
    build_dir = BUILDS / build
    svc = desk_service(build_dir, build_dir / ".venv" / "bin" / "python")
    try:
        how = hostos.install(svc, _ran, unchanged_ok=True)
    except RuntimeError as exc:
        return f"did not start on build {build}: {exc}; `factory engine start` tries again"
    return f"{how} on build {build}" if how else None


def stop_desk() -> None:
    hostos.remove(DESK_LABEL, _ran)


def spawn_detached(name: str, argv: list[str], cwd: Path, log: Path) -> hostos.Spawned:
    """Run `argv` so that it outlives whoever started it, even when that is a service being restarted (the desk
    starts the upgrade that restarts the desk), with the services' environment (hostos.spawn_detached). It runs the
    code `argv` names, so the starter's pin to its own build (CODE_VAR) does not go with it."""
    return hostos.spawn_detached(name, argv, cwd, log, {**service_env(), CODE_VAR: ""}, _ran)


# ---- commands -----------------------------------------------------------------------------------------------------

def deploy() -> list[str]:
    """This checkout's committed build: snapshot, venv, worker, current, the desk on it; then reconcile (which moves
    the engine's upkeep onto it), retire the builds nothing open is pinned to, delete the server's records of drained
    builds no longer installed, and delete the stores' files no installed build uses."""
    out = []
    build, build_dir = snapshot()
    server_up(build_dir / COMPOSE)  # from the build being deployed: a merged image change applies now, not an upgrade later
    python = ensure_venv(build_dir)
    previous = current_build()
    if previous != build or not _service_present(build):
        out.append(f"worker for build {build}: {start_worker(build, build_dir, python)}")
    # Temporal has the build once its worker has polled: asked until it does, for as long as that worker runs (one
    # that stopped never will). No event says it, so it is asked at the service manager's pace (hostos.until).
    said: list[subprocess.CompletedProcess] = []

    def current() -> bool:
        said.append(engine_cli(python, "set-current", "--build-id", build, capture=True))
        if said[-1].returncode and not hostos.running(service_label(build), _ran):
            raise SystemExit(f"factory engine: build {build} never became current: its worker stopped "
                             f"(its log: {worker_log(build)}):\n{said[-1].stderr[-1500:]}")
        return said[-1].returncode == 0
    hostos.until(None, current)
    write_atomic(CURRENT, build)
    record_source()  # the checkout this build came from, now that it is current
    out.append(f"current build: {build}" + (f" (was {previous})" if previous and previous != build else ""))
    desk = start_desk(build)  # onto the new build before retire, so no build is deleted from under the desk
    if desk:
        out.append(f"desk: {desk}")
    reconcile = engine_cli(python, "reconcile", capture=True)
    said = reconcile.stdout.strip() or reconcile.stderr.strip()
    if said:  # an unchanged schedule says nothing
        out.append(said)
    if reconcile.returncode != 0:
        out.append("reconcile failed, so the engine's upkeep was not moved: old builds it holds are kept")
    out += retire(python, keep=build)
    forget = engine_cli(python, "forget-versions", capture=True)  # the server's records of the builds gone
    if said := (forget.stdout.strip() or (forget.stderr.strip() if forget.returncode else "")):
        out.append(said)
    out += prune_stores(keep=build)
    return out


def _service_present(build: str) -> bool:
    return hostos.running(service_label(build), _ran)


def retire(python: Path, keep: str) -> list[str]:
    """Stop and delete builds other than `keep` that the server calls drained and nothing open is pinned to; their worker
    logs move to logs/retired/ (pruned at the run-log retention). Each is read once (`drained`): one not drained yet
    stays, idle, until an upgrade that finds it drained (`factory engine status` and the System page say which are
    kept)."""
    old = [b for b in installed_builds() if b != keep]
    if not old:
        return []
    args = [a for b in old for a in ("--build-id", b)]
    asked = engine_cli(python, "drained", *args, "--json", capture=True)
    try:
        verdicts = json.loads(asked.stdout)
    except ValueError:
        why = (asked.stderr or asked.stdout).strip()[-300:]
        return [f"builds {', '.join(old)} kept: whether they are drained could not be read ({why})"]
    out = []
    for build in old:
        verdict = verdicts.get(build) or {"may_stop": False, "said": "not asked"}
        if verdict["may_stop"]:
            stop_worker(build)
            shutil.rmtree(BUILDS / build, ignore_errors=True)
            keep_worker_log(build)
            out.append(f"retired build {build} (drained)")
        else:
            out.append(f"build {build} kept: {verdict['said']}; it is retired at an upgrade after that")
    return out


def _build_stores(build: str):
    """An installed build's own frozen copy of sfactory/stores.py, loaded by its path; None when it has none (a build
    older than that file) or it can't be loaded."""
    path = BUILDS / build / "plugins" / "factory" / "sfactory" / "stores.py"
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location(f"_stores_{build}", path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # a dataclass looks its module up while it is made
    try:
        spec.loader.exec_module(module)
        return module
    except Exception:  # noqa: BLE001 — another build's code: what can't be read is kept, never guessed
        return None
    finally:
        sys.modules.pop(spec.name, None)


def _service_env(label: str) -> dict[str, str]:
    """The environment an installed engine service runs with, from its service file ({} when it can't be read)."""
    return hostos.service_env(label)


def prune_stores(keep: str) -> list[str]:
    """Delete the state folder's older store files (sfactory/stores.py, `prune`, as the current build `keep` has
    it): older than its versions, used by no other installed build, named by no store's environment variable in
    this process or any engine service. What was deleted, in words. Whatever can't be told (a build older than
    stores.py, a copy that doesn't load or read) keeps everything and says so; the upgrade goes on."""
    current = _build_stores(keep)
    if current is None:
        return [f"store files kept: build {keep}'s stores can't be read"]
    used: set[str] = set()
    for build in installed_builds():
        module = _build_stores(build)
        try:
            used |= {str(s.file) for s in module.STORES}  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001 — none, or another build's shape: its files may be any of them
            return [f"store files kept: build {build} can't say which it uses"]
    try:
        protect = current.named([os.environ, *(_service_env(label) for label in _engine_labels())])
        gone = current.prune(state_dir(), used, protect)
        current.delete(gone)
    except Exception as e:  # noqa: BLE001 — the upgrade itself is done: say it, never fail it here
        return [f"store files kept: pruning them failed ({e})"]
    state = state_dir()
    return [f"deleted old store files: {', '.join(str(p.relative_to(state)) for p in gone)}"] if gone else []


@contextmanager
def deploy_lock(what: str) -> Iterator[None]:
    """One change to the engine's builds and services at a time on this machine (install, upgrade, start, stop; the
    desk runs upgrade): a second is refused, not queued. The lock goes with its process, so one that crashed never
    blocks the next. While held, the lock file names the holder (`deploy_running` reads it). It is tried once, inside
    the gate (DEPLOY_GATE), where no one asking about it can be: so it is refused only when a deploy holds it. The
    holder line is written and cleared inside the gate too: there, the lock is held exactly while it names someone."""
    taken = locks.held(DEPLOY_LOCK, blocking=False)
    with locks.held(DEPLOY_GATE):  # an instant: whoever is in it only tries or probes the lock
        try:
            fd = taken.__enter__()
        except BlockingIOError:
            raise SystemExit(f"factory engine: {_holder() or 'another engine change'} is running; "
                             "try again when it has finished") from None
        os.ftruncate(fd, 0)
        os.write(fd, f"{what} (pid {os.getpid()}) since {time.strftime('%Y-%m-%d %H:%M:%S')}\n".encode())
    try:
        yield
    finally:
        with locks.held(DEPLOY_GATE):
            os.ftruncate(fd, 0)
            taken.__exit__(None, None, None)


def deploy_running() -> str | None:
    """Who holds the deploy lock ("upgrade (pid N) since T"), or None. Decided by the lock itself, never by the line
    or its pid (a holder that died, a pid reused after a reboot): a shared lock that can't be had means an exclusive
    holder. Probed inside the gate (DEPLOY_GATE), so asking never makes a real deploy fail. Advisory: the deploy that is
    started still takes the lock itself."""
    with locks.held(DEPLOY_GATE):
        return _holder()


def holder_exit() -> hostos.Exit | None:
    """The exit of whoever holds the deploy lock, watched; None when no one does. Registered while it held the lock
    (asked again after), so the process watched is the holder: a pid is only reused once its process is gone."""
    while True:
        line = deploy_running()
        found = re.search(r"\(pid (\d+)\)", line or "")
        if not found:
            return None
        watch = hostos.watch_exit(int(found.group(1)))
        if watch is not None:
            if deploy_running() == line:
                return watch
            watch.close()
        # it let go meanwhile: ask again who holds it now


def _holder() -> str | None:
    """deploy_running, for one already in the gate."""
    try:
        fd = os.open(DEPLOY_LOCK, os.O_RDONLY)
    except OSError:
        return None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            line = os.read(fd, 4096).decode(errors="replace").strip()
            return line or "another engine change"
        fcntl.flock(fd, fcntl.LOCK_UN)
        return None
    finally:
        os.close(fd)


def install(repos: list[str]) -> int:
    if not hostos.find_tool("docker"):
        raise SystemExit("factory engine: Docker is required (the engine's Temporal runs in Docker)")
    add_repos(repos)
    ensure_env_file()
    ports = shared()
    for key in ("server_port", "ui_port"):
        port = int(getattr(ports, key))
        running = compose("ps", "--status", "running", "--quiet", check=False).stdout.strip()
        if port_taken(port) and not running:
            raise SystemExit(f"factory engine: port {port} ({key}) is taken; set {key} in {SETTINGS}")
    print("factory engine: starting the server (first start pulls images and creates the database)")
    for line in deploy():
        print(f"factory engine: {line}")
    print(f"factory engine: UI http://localhost:{ports.ui_port} (namespace factory)")
    return 0


# ---- leaving a machine: backup and uninstall --------------------------------------------------------------------

STATE_SKIP = {"worktrees"}  # a run's worktree is a checkout of its branch: its work lives in git, not in a backup
SQLITE = (".db", ".db-wal", ".db-shm")


def backups_dir() -> Path:
    """Where backups go by default: beside the engine's own directory, so `uninstall` (which removes that) keeps them."""
    return SHARE.parent / "backups"


def _copy_state(src: Path, dst: Path) -> None:
    """The state directory without worktrees; each SQLite store through SQLite's own backup, so a store the worker or
    the desk is writing is copied consistent."""
    shutil.copytree(src, dst, symlinks=True,
                    ignore=lambda d, names: [n for n in names if (Path(d) == src and n in STATE_SKIP) or n.endswith(SQLITE)])
    for db in src.rglob("*.db"):
        if STATE_SKIP & set(db.relative_to(src).parts):
            continue
        target = dst / db.relative_to(src)
        target.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as source, closing(sqlite3.connect(target)) as copy:
            source.backup(copy)


def _dump_temporal(out: Path) -> str:
    """Temporal's databases (pg_dumpall) into `out`; what was done, in words. Starts the database alone when it is
    stopped, and stops it again after."""
    if not hostos.find_tool("docker"):
        return "no Docker here: Temporal's databases not dumped"
    if not compose("ps", "-a", "--quiet", "db", check=False).stdout.strip():
        return "no engine database on this machine: nothing to dump"
    was_running = bool(compose("ps", "--status", "running", "--quiet", "db", check=False).stdout.strip())
    if not was_running:
        compose("up", "-d", "--wait", "db")
    try:
        cmd, env = _compose_call(("exec", "-T", "db", "pg_dumpall", "-U", "temporal", "--clean", "--if-exists"), None)
        with open(out, "w") as f:
            proc = subprocess.run(cmd, env=env, stdout=f, stderr=subprocess.PIPE, text=True)
        if proc.returncode:
            raise SystemExit(f"factory engine: dumping Temporal's databases failed:\n{proc.stderr.strip()[-2000:]}")
    finally:
        if not was_running:
            compose("stop", "db", check=False)
    return f"Temporal's databases ({out.stat().st_size // 1024} KiB)"


def backup(to: Path | None = None) -> tuple[Path, list[str]]:
    """One archive of what this machine's engine holds: Temporal's databases, the state directory (action log,
    registry, run log, readings; not worktrees), the workers' logs and engine.toml. Never a secret: engine.env, the
    desk token and machine or API tokens stay out (a new install makes its own). The archive and its directory are
    the owner's alone (0600, 0700). Returns the archive and what is in it, in words."""
    dest = (to or backups_dir()).expanduser()
    if not dest.is_dir():  # a folder it makes is the owner's alone; one that exists keeps its mode
        dest.mkdir(parents=True)
        dest.chmod(0o700)
    name = f"engine-{machine_id()}-{time.strftime('%Y%m%d-%H%M%S')}"
    said = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / name
        root.mkdir()
        said.append(_dump_temporal(root / "temporal.sql"))
        dump = root / "temporal.sql"
        if dump.exists() and not dump.stat().st_size:
            dump.unlink()
        if state_dir().is_dir():
            _copy_state(state_dir(), root / "state")
            said.append(f"the state directory {home_form(state_dir())} (without worktrees)")
        if (SHARE / "logs").is_dir():
            shutil.copytree(SHARE / "logs", root / "logs")
            said.append("the workers' logs")
        if SETTINGS.is_file():
            shutil.copy2(SETTINGS, root / "engine.toml")
            said.append("engine.toml")
        build = current_build()
        (root / "MANIFEST.txt").write_text(
            f"machine: {machine_id()}\ntaken: {time.strftime('%Y-%m-%d %H:%M:%S %z')}\n"
            f"build: {build or 'none'}\ncommit: {build_commit(build) if build else 'none'}\n"
            + "".join(f"- {line}\n" for line in said)
            + "restore Temporal: docker compose -p solo exec -T db psql -U temporal -d postgres < temporal.sql\n")
        archive = dest / f"{name}.tar.gz"
        fd = os.open(archive, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as raw, tarfile.open(fileobj=raw, mode="w:gz") as tar:
            tar.add(root, arcname=name)
    return archive, said


def unsaved_worktrees() -> list[str]:
    """The engine's worktrees with work that exists nowhere else: uncommitted changes, or commits on no remote. A
    directory git no longer knows as a worktree (its repository moved or pruned it) has nothing git could keep."""
    root = state_dir() / "worktrees"
    found = []
    for git_file in sorted(root.glob("**/.git")) if root.is_dir() else []:
        tree = git_file.parent
        status = _run(["git", "-C", str(tree), "status", "--porcelain"], capture_output=True)
        if status.returncode:
            continue
        ahead = _run(["git", "-C", str(tree), "rev-list", "--count", "HEAD", "--not", "--remotes"], capture_output=True)
        if status.stdout.strip() or ahead.stdout.strip() not in ("", "0"):
            found.append(home_form(tree))
    return found


def _engine_labels() -> list[str]:
    """Every engine service installed here (workers of any build, the desk, the agent), from the service files."""
    return hostos.installed(f"{LABEL}.")


def _remove_service(label: str) -> None:
    hostos.remove(label, _ran)


def _uninstall_plan() -> list[tuple[str, Path | None]]:
    """What uninstall removes, in words, with the path it deletes (None for services and containers)."""
    plan: list[tuple[str, Path | None]] = [(f"service {label}", None) for label in _engine_labels()]
    if hostos.find_tool("docker") and compose("ps", "-a", "--quiet", check=False).stdout.strip():
        plan.append((f"Docker Compose project {PROJECT}: its containers and volumes (Temporal's history)", None))
    for path, what in ((SHARE, "builds, their virtualenvs and logs"), (state_dir(), "state: action log, registry, "
                       "runs, readings, worktrees")):
        if path.exists():
            plan.append((f"{home_form(path)} ({what})", path))
    # Only the engine's own files: the config folder also holds this machine's record (machine.toml), the person's
    # settings (factory.toml) and a member's fleet tokens, which belong to the parts it still hosts.
    for path in engine_config_files():
        plan.append((f"{home_form(path)} (the engine's {'secret' if path in (ENV_FILE, DESK_TOKEN) else 'settings'})",
                     path))
    return plan


def engine_config_files() -> list[Path]:
    """The engine's own files in the config folder, as they are here."""
    return [p for p in (SETTINGS, SETTINGS.with_name(SETTINGS.name + ".lock"), ENV_FILE, DESK_TOKEN) if p.exists()]


def uninstall(dry_run: bool, to: Path | None, no_backup: bool) -> int:
    """Leave this machine with no engine: a backup first (unless `no_backup`), then every engine service, the
    Compose project with its volumes (the backup holds their history), the builds, the state and its own config files
    (never the machine's record, the person's settings or a fleet token kept beside them).
    Refused while a worktree holds work that exists nowhere else. `dry_run` says what it would do and does nothing."""
    unsaved = unsaved_worktrees()
    if unsaved:
        raise SystemExit("factory engine: these worktrees hold work that is on no remote; push or remove it first:\n"
                         + "\n".join(f"  {t}" for t in unsaved))
    plan = _uninstall_plan()
    if not plan:
        print("factory engine: nothing of the engine is installed here")
        return 0
    if dry_run:
        print("factory engine uninstall would " + ("remove" if no_backup else
              f"back up to {home_form((to or backups_dir()).expanduser())}, then remove") + ":")
        for what, _ in plan:
            print(f"  {what}")
        return 0
    if not no_backup:
        archive, said = backup(to)
        print(f"factory engine: backup {home_form(archive)}: " + "; ".join(said))
    for label in _engine_labels():
        _remove_service(label)
        print(f"factory engine: removed service {label}")
    if hostos.find_tool("docker") and compose("ps", "-a", "--quiet", check=False).stdout.strip():
        compose("down", "--volumes", "--remove-orphans")
        print(f"factory engine: removed Docker Compose project {PROJECT} and its volumes")
    for what, path in plan:
        if path is None:
            continue
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)
        print(f"factory engine: removed {what}")
    if CONFIG_DIR.is_dir() and not any(CONFIG_DIR.iterdir()):
        CONFIG_DIR.rmdir()  # nothing else lived there
    print("factory engine: uninstalled; `git worktree prune` in each repo forgets the engine's worktrees")
    return 0


def _options(cmd: str, rest: list[str]) -> dict[str, list[str]]:
    """A host command's options: `--name value` for the valued ones, `--flag` for the others; anything else refused."""
    valued = {"install": {"--repo"}, "backup": {"--to"}, "uninstall": {"--to"}}.get(cmd, set())
    flags = {"uninstall": {"--dry-run", "--no-backup"}}.get(cmd, set())
    got: dict[str, list[str]] = {}
    i = 0
    while i < len(rest):
        a = rest[i]
        if a in valued and i + 1 < len(rest):
            got.setdefault(a, []).append(rest[i + 1])
            i += 2
        elif a in flags:
            got.setdefault(a, [])
            i += 1
        else:
            raise SystemExit(f"factory engine {cmd} doesn't take {' '.join(rest[i:])} (factory engine --help)")
    return got


RUN_PYTHON = "FACTORY_ENGINE_PYTHON"  # set in an engine run's environment: the interpreter of its own build
HOST_COMMANDS = ("install", "upgrade", "start", "stop", "backup", "uninstall", "build-id")


def main(argv: list[str]) -> int:
    if not argv or argv[0] in {"-h", "--help"}:
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]
    if cmd in HOST_COMMANDS:  # the engine's own CLI parses the rest; these act on the host, so they check first
        if {"-h", "--help"} & set(rest):
            print(__doc__)
            return 0
        opts = _options(cmd, rest)
    if cmd == "install":
        with deploy_lock("install"):
            return install(opts.get("--repo", []))
    if cmd == "backup":
        to = opts.get("--to")
        archive, said = backup(Path(to[-1]) if to else None)
        print(f"factory engine: backup {home_form(archive)}: " + "; ".join(said))
        return 0
    if cmd == "uninstall":
        to = Path(opts["--to"][-1]) if "--to" in opts else None
        if "--dry-run" in opts:  # it only reads: never waits on, nor blocks, a deploy
            return uninstall(True, to, "--no-backup" in opts)
        with deploy_lock("uninstall"):
            return uninstall(False, to, "--no-backup" in opts)
    if cmd == "upgrade":
        with deploy_lock("upgrade"):
            for line in deploy():
                print(f"factory engine: {line}")
        return 0
    if cmd == "start":
        with deploy_lock("start"):
            server_up()
            for build in installed_builds():
                if not _service_present(build):  # restarting a running worker would cancel its runs
                    start_worker(build, BUILDS / build, BUILDS / build / ".venv" / "bin" / "python")
            current = current_build()
            said = start_desk(current) if current else None  # None: it already runs the current build
            if said:
                print(f"factory engine: desk: {said}")
        print("factory engine: started")
        return 0
    if cmd == "stop":
        with deploy_lock("stop"):
            stop_desk()
            for build in installed_builds():
                stop_worker(build)
            compose("stop")
        print("factory engine: stopped (history kept)")
        return 0
    if cmd == "build-id":
        print(build_id(FACTORY))
        return 0
    if own := os.environ.get(RUN_PYTHON):  # a step of a run: the engine of the build that run is pinned to
        return engine_cli(Path(own), *argv).returncode
    build = current_build()
    if build is None:
        raise SystemExit("factory engine: not installed; run `factory engine install --repo PATH`")
    return engine_cli(BUILDS / build / ".venv" / "bin" / "python", *argv).returncode
