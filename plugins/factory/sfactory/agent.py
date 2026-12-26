"""The factory agent: what a machine observes about itself, and how a machine joins the fleet and reports to the
control plane (docs/designs/fleet.md §3, §5). Standard library only: a machine that joins may run nothing else of
the factory (the mini PC that runs CI).

It speaks only to the control plane's API, at engine.toml's `control_plane_url`, with the machine's own token
(`~/.config/solo/machine.token`, mode 0600, scope `machine`): nothing ever connects in to a machine, and
how the URL is reached (a LAN, Tailscale, a VPN, a Cloudflare private network) is the network's business.

    factory fleet join URL --as ID --code CODE [--label LABEL]   join, keep the token, report once
    factory fleet report                                         report once now
    factory fleet agent                                          report each liveness beat (what its service runs)
    factory fleet login TOKEN                                    keep a person's API token for get and do
    factory fleet get PATH [key=value …]                         any read, from the control plane, as JSON
    factory fleet do ACTION [key=value …] [--preview]            any action, through the control plane
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from http import HTTPStatus
from pathlib import Path
from typing import Any

from . import engine as install
from . import hostos
from . import tls

TOKEN = install.CONFIG_DIR / "machine.token"
API_TOKEN = install.CONFIG_DIR / "api.token"  # a person's token (factory engine token new … on the control plane)
# A report each liveness bound's beat: the slowest pace that keeps every window of the bound (engine.toml's
# `heartbeat_timeout_seconds`) holding one, as a worker's heartbeats do, so a machine that reports is never read as
# silent (the Desk's `machine.report` reading goes stale only past the bound).
# source: temporalio 1.38.0 worker/_worker.py, `default_heartbeat_throttle_interval` (heartbeat timeout * 0.8)
THROTTLE = 0.8


def every() -> float:
    """Seconds between reports: the liveness bound's beat, read at each report (a change holds from the next)."""
    return install.shared().heartbeat_timeout_seconds * THROTTLE


class AgentError(Exception):
    pass


class Rejected(AgentError):
    """The control plane no longer takes this machine's token: it was removed from the fleet."""


def _loopback(host: str) -> bool:
    return host in ("localhost", "127.0.0.1", "::1") or host.startswith("127.")


def _check_url(url: str) -> None:
    """A token never crosses a network in clear text by accident: plain http only to this machine, or where
    engine.toml says the network between machines encrypts (`network_encrypts = true`: Tailscale, WireGuard)."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme == "https" or (parts.scheme == "http" and _loopback(parts.hostname or "")):
        return
    if parts.scheme == "http" and install.settings().get("network_encrypts") is True:
        return
    raise AgentError(f"{url}: plain http to another machine would carry the token in clear text; use https, or "
                     "set network_encrypts = true in engine.toml when the network encrypts (Tailscale, WireGuard)")


def observe() -> dict[str, Any]:
    """What this machine says about itself: its system, size and load now, and the factory version it runs."""
    try:
        load = round(os.getloadavg()[0], 2)
    except OSError:
        load = None
    return {"system": hostos.system(), "cores": os.cpu_count(), "memory_bytes": hostos.memory_bytes(),
            "load": load, "factory": factory_version()}


def factory_version() -> str | None:
    """The factory commit this code runs: an engine build's recorded COMMIT, else the checkout's HEAD."""
    recorded = install.FACTORY / install.COMMIT
    if recorded.is_file():
        return recorded.read_text().strip()[:12] or None
    try:
        got = subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=install.FACTORY, capture_output=True,
                             text=True, timeout=hostos._bound())
    except (OSError, subprocess.SubprocessError):
        return None
    return got.stdout.strip() if got.returncode == 0 else None


def _call(url: str, path: str, body: dict[str, Any] | None, token: str | None = None) -> Any:
    """One API call: POST with a JSON body, or GET when `body` is None; the answer's data, or AgentError in words
    (Rejected when the token is no longer taken)."""
    _check_url(url)
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url.rstrip("/") + "/api/v1" + path, data=data, method="GET" if body is None else "POST",
                                 headers={"Content-Type": "application/json",
                                          **({"Authorization": f"Bearer {token}"} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=hostos._bound(), context=tls.context()) as resp:
            return json.loads(resp.read())["data"]
    except urllib.error.HTTPError as e:
        try:
            why = json.loads(e.read())["error"]["message"]
        except (ValueError, KeyError, TypeError):
            why = f"HTTP {e.code}"
        raise (Rejected if e.code == HTTPStatus.UNAUTHORIZED and token else AgentError)(why) from None
    except (ValueError, KeyError, TypeError):
        raise AgentError(f"the control plane at {url} answered something that isn't its API") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise AgentError(f"the control plane at {url} can't be reached ({getattr(e, 'reason', e)})") from None


def join(url: str, machine: str, code: str, label: str = "") -> dict[str, Any]:
    """Join the fleet: the control plane registers this machine and gives it its token, kept here (0600); engine.toml
    remembers the machine's id and where the control plane is."""
    got = _call(url, "/machines/join", {"machine": machine, "code": code, "label": label or machine})
    TOKEN.parent.mkdir(parents=True, exist_ok=True)
    _keep(TOKEN, str(got["token"]))
    install.set_setting("machine", machine)
    install.set_setting("control_plane_url", url.rstrip("/"))
    return dict(got["machine"])


def report_once() -> None:
    """One report to the control plane, as this machine."""
    settings = install.settings()
    url, machine = settings.get("control_plane_url"), install.machine_id()
    if not url:
        raise AgentError("this machine has not joined a fleet (factory fleet join URL --as ID --code CODE)")
    try:
        token = TOKEN.read_text().strip()
    except OSError:
        raise AgentError(f"no machine token at {TOKEN}: join again") from None
    _call(str(url), f"/machines/{machine}/report", observe(), token)


def _keep(path: Path, secret: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(secret.strip() + "\n")


def remote(command: str, target: str, values: list[str], preview: bool = False) -> Any:
    """`get` or `do` against the control plane's API with the person's token: what `factory engine get|do` answers
    on the control plane itself."""
    url = install.settings().get("control_plane_url")
    if not url:
        raise AgentError("this machine has not joined a fleet; on the control plane use factory engine get|do")
    try:
        token = API_TOKEN.read_text().strip()
    except OSError:
        raise AgentError(f"no API token at {API_TOKEN}: factory fleet login TOKEN") from None
    pairs = dict(v.partition("=")[::2] for v in values)
    if command == "get":
        query = urllib.parse.urlencode(pairs)
        return _call(str(url), (target if target.startswith("/") else "/" + target) + (f"?{query}" if query else ""),
                     None, token)
    table = _call(str(url), "/", None, token)
    action = next((a for a in table["actions"] if a["name"] == target), None)
    if action is None:
        raise AgentError(f"no action {target} (factory fleet get / lists them)")
    path = action["path"].removeprefix("/api/v1")
    for key in list(pairs):
        if "{" + key + "}" in path:
            safe = "/" if key == "project" else ""  # a project id is owner/repo; anything else is one segment
            path = path.replace("{" + key + "}", urllib.parse.quote(pairs.pop(key), safe=safe))
    return _call(str(url), path + ("/preview" if preview else ""), pairs, token)


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="factory fleet", description="this machine in the factory's fleet")
    sub = p.add_subparsers(dest="cmd", required=True)
    j = sub.add_parser("join", help="join the fleet with a one-time code from the control plane")
    j.add_argument("url", help="the control plane's address (its public_url)")
    j.add_argument("--as", dest="machine", required=True, help="this machine's fleet id")
    j.add_argument("--code", required=True)
    j.add_argument("--label", default="")
    j.add_argument("--no-service", action="store_true", help="don't install the agent's service (report by hand)")
    sub.add_parser("report", help="report to the control plane once")
    sub.add_parser("agent", help="report each liveness beat (its service's command)")
    sub.add_parser("leave", help="stop this machine's agent and forget its token (remove it on the control plane)")
    lg = sub.add_parser("login", help="keep a person's API token (factory engine token new NAME --scope act --kind person)")
    lg.add_argument("token")
    gt = sub.add_parser("get", help="any read of the control plane, as JSON")
    gt.add_argument("path")
    gt.add_argument("values", nargs="*")
    do = sub.add_parser("do", help="any action, through the control plane")
    do.add_argument("action")
    do.add_argument("values", nargs="*")
    do.add_argument("--preview", action="store_true")
    a = p.parse_args(argv)
    try:
        if a.cmd == "join":
            joined = join(a.url, a.machine, a.code, a.label)
            report_once()
            service = "" if a.no_service else f" Its agent reports each liveness beat ({install.start_agent()})."
            print(f"joined as {joined['id']} ({joined['label']}), reporting to {a.url}.{service} Its roles are chosen "
                  "on the control plane (the Fleet page, or factory engine fleet set).")
            return 0
        if a.cmd == "login":
            _keep(API_TOKEN, a.token)
            print(f"kept at {API_TOKEN} (0600)")
            return 0
        if a.cmd in ("get", "do"):
            data = remote(a.cmd, a.path if a.cmd == "get" else a.action, a.values, getattr(a, "preview", False))
            print(json.dumps({"api": 1, "data": data}, indent=1, ensure_ascii=False))
            return 0
        if a.cmd == "report":
            report_once()
            print("reported")
            return 0
        if a.cmd == "leave":
            print(install.stop_agent())
            TOKEN.unlink(missing_ok=True)
            print("this machine's token is forgotten; remove it on the control plane (the Fleet page)")
            return 0
        while True:  # the agent: a failed report is said and tried again next beat; a removed machine stops
            try:
                report_once()
            except Rejected as e:
                print(f"factory fleet agent: the control plane no longer takes this machine's token ({e}); "
                      "stopping. Join again with a new code, or `factory fleet leave`.", file=sys.stderr, flush=True)
                return 0  # a clean stop: its service restarts it only after a failure
            except AgentError as e:
                print(f"factory fleet agent: {e}", file=sys.stderr, flush=True)
            time.sleep(every())
    except AgentError as e:
        print(f"factory fleet: {e}", file=sys.stderr)
        return 1
