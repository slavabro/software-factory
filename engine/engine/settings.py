"""The engine's settings: `~/.config/solo/engine.toml`, defaults below. Its path has one owner,
`sfactory/engine.py` `SETTINGS` (FACTORY_ENGINE_CONFIG names the file, else it is in FACTORY_ENGINE_CONFIG_DIR).

```toml
repos = ["~/Dev/my-app", "~/Dev/solo"]   # repos whose flows the engine runs
server_port = 7243        # host port of the engine's own Temporal server (container port stays 7233)
ui_port = 8243
unattended = true         # false: no flow starts an agent session (the spend switch)
max_parallel = 10         # run places: task runs working at once on this machine, over every project; default: its
                          # cores. Each holds a worktree, an agent session and the project's environment ([dispatch]
                          # max_parallel: a project's own)
world_pause_seconds = 60  # how long a step the outside world failed waits before its one rerun (its own Retry-After wins)
heartbeat_timeout_seconds = 180  # how long a running step's worker may go unheard before Temporal takes it as lost
                          # (engine/liveness.py): the one bound on any activity. A step itself takes what it takes.
time_zone = "Asia/Jerusalem"  # the company's zone: flows' cron schedules, "today" on the Desk; default: the system's
machine = "home-mbp"      # this machine's fleet id (docs/designs/fleet.md); default: from its host name
listen = "127.0.0.1:8245" # where the Desk and its API listen; loopback by default (only this machine)
public_url = "https://desk.example.ts.net"  # the Desk's address as people and machines reach it; default
                          # http://localhost:<listen port>. Host and Origin checks accept exactly this.
network_encrypts = false  # true: the network between devices encrypts (Tailscale, WireGuard), so plain http beyond
                          # loopback is allowed. How devices reach this machine is the network's business.
discuss_in = "terminal"   # where a discussion with a step's agent opens on this machine (sfactory/terminals.py
                          # OPENERS): "terminal" (a new window of the system's terminal) or "orca"

[at_once]                 # how many of each kind of work run at once on this machine (sfactory/atonce.py: each
local = 10                # key, and the default it is derived from)

[feeds."owner/repo/tasks"]  # a feed's intervals (docs/designs/platform.md §5): "<subject>/<kind>", e.g. machine/delivery;
pull_seconds = 60         # "<subject>" alone sets all of that subject's feeds. Read what changed this often (at least 1)
reconcile_seconds = 3600  # read everything this often (at least 1)
```

The file is machine-written (`sfactory/engine.py`'s settings writer: install, the CLI and the desk), so it keeps no
comments: this docstring is its reference. Every build reads it and refuses keys it doesn't know, and old builds keep
running while their runs drain, so nothing the factory writes by itself adds a new key: a new key (like `listen`)
is set by hand, and only once every build still installed knows it. Machine state that isn't a setting (the current
build, the checkout it came from) lives next to the builds in the share dir instead.
"""

from __future__ import annotations

import ipaddress
import os
import re
import tomllib
from urllib.parse import urlsplit
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from factory_runtime.temporal import TemporalSettings
from engine.factory import atonce, install, terminals



def config_path() -> Path:
    """engine.toml's path, read from its one owner each time (tests and the CLI point it elsewhere)."""
    path: Path = install.SETTINGS
    return path


def default_state() -> Path:
    """Logs and worktrees (FACTORY_ENGINE_STATE overrides, read when settings are built); its one
    owner is `sfactory/engine.py`, which the desk's service writes its log under too."""
    path: Path = install.state_dir()
    return path


NAMESPACE = "factory"
TASK_QUEUE = "factory"
DEPLOYMENT = "factory-engine"
KEYS = {
    "repos", "server_host", "server_port", "ui_port", "unattended", "time_zone", "machine", "listen", "public_url",
    "network_encrypts", "feeds", "control_plane_url", "max_parallel", "discuss_in", "world_pause_seconds", "at_once",
    "heartbeat_timeout_seconds",
}
FEED_KEYS = {"pull_seconds", "reconcile_seconds"}
OWN_ACTIONS = {"repos": "add-repo and remove-repo", "unattended": "spend-on and spend-off", "feeds": "feed-set",
               "max_parallel": "at-once-set", "at_once": "at-once-set"}
# read once, when the engine's processes start
AT_START = frozenset({"listen", "server_host", "server_port", "ui_port", "heartbeat_timeout_seconds"})
MACHINE_ID = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?")


def _loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def local_time_zone() -> str:
    """This machine's IANA time zone (TZ, else /etc/localtime's target), or UTC when it can't be told."""
    tz = os.environ.get("TZ", "").lstrip(":")
    if "/" in tz:
        return tz
    try:
        target = os.path.realpath("/etc/localtime")
    except OSError:
        return "UTC"
    return target.split("zoneinfo/", 1)[1] if "zoneinfo/" in target else "UTC"


@dataclass(frozen=True)
class EngineSettings:
    repos: tuple[str, ...] = ()
    server_host: str = "localhost"
    server_port: int = 7243
    ui_port: int = 8243
    unattended: bool = True
    max_parallel: int = field(default_factory=atonce.cores)  # run places on this machine, over every project
    at_once: atonce.AtOnce = field(default_factory=atonce.AtOnce)  # how many of each kind of work (sfactory/atonce.py)
    # how long a step the outside world failed waits before its one rerun, when its failure gives no later Retry-After
    # chosen: how soon a service, a network or a tool outside the factory comes back can't be seen from here
    world_pause_seconds: int = 60
    # how long a running activity's worker may go unheard before Temporal takes it as lost and its run goes on without
    # it (engine/liveness.py: the one bound on any activity; what a step takes is its own). A person weighs a lost
    # worker noticed sooner against a busy machine's pause taken for one.
    # chosen: a worker's death has no event Temporal hears, only its silence
    heartbeat_timeout_seconds: int = 180
    time_zone: str = field(default_factory=local_time_zone)  # what flows' cron schedules mean
    machine: str = field(default_factory=install.default_machine)
    listen: str = "127.0.0.1:8245"
    public_url: str = ""
    network_encrypts: bool = False
    feeds: dict[str, dict[str, int]] = field(default_factory=dict)  # project id -> its feed's intervals
    control_plane_url: str = ""  # a joined machine: where the control plane's API is (fleet.md §4); "" on it
    discuss_in: str = "terminal"  # where a discussion opens on this machine: a key of terminals.OPENERS
    state: Path = field(default_factory=default_state)

    @property
    def zone(self) -> ZoneInfo:
        """The engine's time zone, where "today" and a day begin on its pages (UTC when time_zone names none)."""
        try:
            return ZoneInfo(self.time_zone)
        except (ZoneInfoNotFoundError, ValueError):
            return ZoneInfo("UTC")

    @property
    def listen_host(self) -> str:
        return self.listen.rpartition(":")[0].strip("[]") or "127.0.0.1"

    @property
    def listen_port(self) -> int:
        return int(self.listen.rpartition(":")[2])

    @property
    def desk_url(self) -> str:
        """The Desk's address as people and machines reach it, without a trailing slash."""
        return (self.public_url or f"http://localhost:{self.listen_port}").rstrip("/")

    def address_problem(self) -> str | None:
        """Why the Desk must not listen as set, or None: beyond loopback over plain http, the token would cross the
        network in clear text unless the network encrypts."""
        if _loopback(self.listen_host):
            return None
        if not self.public_url:
            return (f"listen = {self.listen!r} is reachable beyond this machine: set public_url to the address people "
                    "and machines reach the Desk at (the only host it answers besides loopback)")
        if self.desk_url.startswith("https://") or self.network_encrypts:
            return None
        return (f"listen = {self.listen!r} is reachable beyond this machine but public_url is plain http: set an https "
                "public_url, or network_encrypts = true when the network between devices encrypts (Tailscale, "
                "WireGuard)")

    @property
    def temporal(self) -> TemporalSettings:
        return TemporalSettings(task_queue=TASK_QUEUE, server_url=f"{self.server_host}:{self.server_port}", namespace=NAMESPACE)

    def repo_paths(self) -> list[Path]:
        return [Path(r).expanduser().resolve() for r in self.repos]


def public_url(raw: str, path: Path | str = "engine.toml") -> str:
    """The Desk's public address as a browser sends it back: scheme and host lowercase, no default port, no path, no
    user, never a loopback name (loopback is always served)."""
    parts = urlsplit(raw.strip())
    try:
        port_given = parts.port
    except ValueError:
        port_given = -1
    bad = (parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password
           or parts.path not in ("", "/") or parts.query or parts.fragment or port_given == -1)
    if bad:
        raise ValueError(f"{path}: public_url = {raw!r}: give the Desk's address, e.g. https://desk.example.ts.net "
                         "(no path, no user)")
    host = str(parts.hostname)
    if _loopback(host):
        raise ValueError(f"{path}: public_url = {raw!r}: loopback is always served; public_url is the address "
                         "other devices use")
    default = {"http": 80, "https": 443}[parts.scheme]
    port = f":{port_given}" if port_given and port_given != default else ""
    return f"{parts.scheme}://{host}{port}"


def load(path: Path | None = None) -> EngineSettings:
    path = path or config_path()
    if not path.is_file():
        return EngineSettings()
    return parse(tomllib.loads(path.read_text()), path)


def parse(raw: dict[str, Any], path: Path | str = "engine.toml") -> EngineSettings:
    """engine.toml's values, checked: what `load` reads, and what a change is checked by before it is written."""
    raw = dict(raw)
    unknown = set(raw) - KEYS
    if unknown:
        raise ValueError(f"{path}: unknown key(s) {', '.join(sorted(unknown))} (known: {', '.join(sorted(KEYS))})")
    if "repos" in raw:
        raw["repos"] = tuple(str(r) for r in raw["repos"])
    for project, feed in raw.get("feeds", {}).items():
        if not isinstance(feed, dict) or set(feed) - FEED_KEYS or not all(
                isinstance(v, int) and not isinstance(v, bool) and v >= 1 for v in feed.values()):
            raise ValueError(f"{path}: [feeds.\"{project}\"]: pull_seconds and reconcile_seconds, whole seconds of at "
                             "least 1")
    if "machine" in raw and not MACHINE_ID.fullmatch(str(raw["machine"])):
        raise ValueError(f"{path}: machine = {raw['machine']!r}: a fleet id is lowercase letters, digits and hyphens")
    if "listen" in raw:
        host, sep, port = str(raw["listen"]).rpartition(":")
        # source: RFC 793, 3.1: a TCP port is 16 bits
        if not sep or not host or ":" in host or "[" in host or not port.isdigit() or not 0 < int(port) < 65536:
            raise ValueError(f"{path}: listen = {raw['listen']!r}: give an IPv4 host:port, e.g. 127.0.0.1:8245")
    if "public_url" in raw:
        raw["public_url"] = public_url(str(raw["public_url"]), path)
    if "discuss_in" in raw and raw["discuss_in"] not in terminals.OPENERS:
        raise ValueError(f"{path}: discuss_in = {raw['discuss_in']!r}: one of {', '.join(terminals.OPENERS)}")
    if "max_parallel" in raw and (type(raw["max_parallel"]) is not int or raw["max_parallel"] < 1):
        raise ValueError(f"{path}: max_parallel is a whole number of at least 1")
    raw["at_once"] = atonce.parse(raw.get("at_once"), str(path))
    if "world_pause_seconds" in raw and (type(raw["world_pause_seconds"]) is not int or raw["world_pause_seconds"] < 0):
        raise ValueError(f"{path}: world_pause_seconds is a whole number of seconds, 0 or more")
    if "heartbeat_timeout_seconds" in raw and (type(raw["heartbeat_timeout_seconds"]) is not int
                                               or raw["heartbeat_timeout_seconds"] < 1):
        raise ValueError(f"{path}: heartbeat_timeout_seconds is a whole number of seconds, at least 1")
    return EngineSettings(**raw)
