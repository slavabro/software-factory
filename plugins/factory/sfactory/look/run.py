"""Taking the looks: serve the project's app, take each page at each width and scheme through a `Driver`, keep the
evidence. `take` gets its driver from `open_driver`, so a test runs it over `MemoryDriver`."""

from __future__ import annotations

import contextlib
import json
import os
import socket
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from http import HTTPStatus
from pathlib import Path
from typing import Any, NamedTuple

from .. import config as config_mod
from .. import hostos, outputs, runenv, runner
from .port import Driver, landing_fault
from .providers import chrome
from .spec import Look


class NotLooked(RuntimeError):
    """A setup problem (no browser, the app never ready): not the change's fault, and no verdict on any look."""


class Reply(NamedTuple):
    status: int
    url: str  # the address the answer came from, after redirects


def request(url: str, timeout: float) -> Reply:
    """What the app answers `url` with (after redirects); OSError when it does not answer within `timeout`. The one
    place a page is requested: `serving` asks it for the ready path, `unservable` for each declared page."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return Reply(int(response.status), response.url)
    except urllib.error.HTTPError as e:
        e.close()
        return Reply(e.code, e.url or url)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@contextlib.contextmanager
def serving(cfg: config_mod.Config, log: Path, clock: Callable[[], float] = time.monotonic,
            sleep: Callable[[float], None] = time.sleep) -> Iterator[str]:
    """The checkout's own app on a spare port for the length of the block; yields its base URL."""
    if not cfg.look.serve:
        raise NotLooked("the design asks for looks but .factory.toml [look] has no `serve` command: say how the app starts "
                        "(it gets its port in $PORT)")
    port = free_port()
    env = runenv.with_tools(cfg, cfg.root, dict(os.environ))
    env.update({"PORT": str(port), "FACTORY_LOOK": "1"})
    with log.open("wb") as out:
        process = subprocess.Popen(cfg.look.serve, shell=True, cwd=cfg.root, env=env, stdout=out, stderr=subprocess.STDOUT,
                                   start_new_session=True)
    base = f"http://127.0.0.1:{port}"
    bound = runner.liveness_bound()
    heard = {"size": -1, "at": clock()}  # its output is its sign of life while it starts

    def answered() -> bool:
        """Whether the app answers its ready path; NotLooked once it has exited, or once it has neither answered nor
        written anything for the liveness bound (stuck). No event says an app listens, so it is asked at the pace of
        such answers (hostos.until); a slow start that keeps saying something is waited for."""
        if process.poll() is not None:
            raise NotLooked(f"the app exited ({process.returncode}) before it answered; its output is in {log.name}")
        size = log.stat().st_size if log.exists() else 0
        if size != heard["size"]:
            heard["size"], heard["at"] = size, clock()
        try:
            if request(base + cfg.look.ready, bound).status < HTTPStatus.INTERNAL_SERVER_ERROR:
                return True
        except OSError:
            pass
        if clock() - heard["at"] >= bound:
            raise NotLooked(f"the app neither answered {cfg.look.ready} nor wrote anything for {bound:g} s (the "
                            f"liveness bound): stuck; its output is in {log.name}")
        return False

    try:
        hostos.until(None, answered, clock, sleep)
        yield base
    finally:
        runner.stop_group(process)  # the project's app: the engine's stop_grace, as any work it stops


def unservable(cfg: config_mod.Config, looks: list[Look], log: Path, fetch: Callable[[str, float], Reply] = request) -> list[str]:
    """Serve the app as `take` does and request each look's page; a line for each page that does not answer with a
    success status (2xx), or ends on another path. A page's answer is waited for, the app unheard for the liveness
    bound (engine.toml `heartbeat_timeout_seconds`) at most. No browser is opened and nothing is photographed.
    NotLooked when the app will not start."""
    found: list[str] = []
    unheard = runner.liveness_bound()
    with serving(cfg, log) as base:
        for look in looks:
            try:
                reply = fetch(base + look.page, unheard)
            except OSError:
                found.append(f"look:{look.id} page {look.page} did not answer in {unheard:g} s"
                             f" (heartbeat_timeout_seconds); {RULE}")
                continue
            if not HTTPStatus.OK <= reply.status < HTTPStatus.MULTIPLE_CHOICES:
                found.append(f"look:{look.id} page {look.page} answered {reply.status}; {RULE}")
            elif fault := landing_fault(reply.url, look):
                found.append(f"look:{look.id} page {look.page}: {fault}; {RULE}")
    return found


RULE = "a look names a page the look server serves (`[look] serve`; `factory doc show factory-toml`, its [look] section)"


def browser(cfg: config_mod.Config) -> str:
    """The browser this machine drives, or NotLooked naming the fix."""
    if executable := hostos.find_browser(cfg.look.browser):
        return executable
    raise NotLooked("no Chrome-family browser on this machine: `factory machine setup` installs one (a `chrome` tool in "
                    "[machine] requires), or set [look] browser")


def take(cfg: config_mod.Config, looks: list[Look], out: Path,
         open_driver: Callable[[config_mod.Config], Driver] | None = None) -> list[dict[str, Any]]:
    """Every look at every width and scheme, in the design's order; the images go in `out/looks/`."""
    open_driver = open_driver or (lambda c: chrome.open(browser(c)))
    folder = out / "looks"
    folder.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []
    with serving(cfg, out / "serve.log") as base:
        driver = open_driver(cfg)
        try:
            for look in looks:
                for width in look.widths:
                    for scheme in look.schemes:
                        dest = folder / f"{look.id}-{width}-{scheme}.png"
                        records.append(driver.shoot(base, look, width, scheme, dest).record())
        finally:
            driver.close()
    return records


def summary(records: list[dict[str, Any]]) -> str:
    """The verdict line: how many shots were taken, which looks failed, how many pages are wider than the screen."""
    if not records:
        return "No looks declared"
    failed = sorted({r["id"] for r in records if not r["ok"]})
    wide = sum(1 for r in records if r["ok"] and r["overflow_x"])
    said = f"{sum(1 for r in records if r['ok'])} of {len(records)} looks taken"
    if failed:
        said += f"; failed: {', '.join(failed)}"
    if wide:
        said += f"; {wide} wider than the screen"
    return said


def line(r: dict[str, Any]) -> str:
    """One shot in looks.md: what was looked at, then its facts, then a link to its image (relative, so it opens
    wherever the file is rendered)."""
    what = f"- look:{r['id']} at {r['width']} px, {r['scheme']} ({r['page']})"
    if not r["ok"]:
        return f"{what}: FAILED: {r['why']}; no image"
    cut = f"; image cut at {r['cut_at']} of {r['height']} px" if r["cut_at"] else ""
    said = r.get("messages") or []
    errors = f"{r['errors']}" + (f" ({'; '.join(json.dumps(m, ensure_ascii=False) for m in said)}"
                                 + (f"; and {r['errors'] - len(said)} more" if r["errors"] > len(said) else "") + ")"
                                 if said else "")
    return (f"{what}: taken; status {r['status']}; page wider than the screen: {'yes' if r['overflow_x'] else 'no'}; "
            f"colour scheme applied: {'yes' if r['scheme_applied'] else 'no'}; console errors: {errors}{cut}; "
            f"[image](looks/{r['file']})")


def write(records: list[dict[str, Any]], out: Path, commit: str) -> str:
    """`looks.json` (the facts) and `looks.md` (the verdict line, then a line per shot), both naming the commit the
    pages were served from; returns the verdict line."""
    (out / "looks.json").write_text(json.dumps({"commit": commit, "looks": records}, indent=2) + "\n")
    said = summary(records)
    lines = ["# Looks", "", f"{said}, at commit `{commit[:12] or 'unknown'}`.", "",
             "Taken by the factory from this branch's own app. A look fails only when its page does not draw. How a "
             "page looks is for the person approving the merge to judge from its images: a criterion citing `look:ID` "
             "holds when every line of that ID is taken and its images show it.", ""]
    if not records:
        lines.append("The design has no `## Looks` section.")
    lines += [line(r) for r in records]
    (out / "looks.md").write_text("\n".join(lines) + "\n")
    return said


NOT_TAKEN = "Not taken: no [look] serve"


def write_not_taken(cited: list[tuple[Look, list[str]]], out: Path, commit: str) -> str:
    """`looks.json` and `looks.md` for declared looks this project cannot take; returns the verdict line."""
    unverified = len({item for _, items in cited for item in items})
    said = f"{NOT_TAKEN} (looks declared: {len(cited)}; criteria unverified: {unverified})"
    facts = {"commit": commit, "looks": [], "not_taken": "no [look] serve",
             "unverified": [{"id": look.id, "page": look.page, "criteria": items} for look, items in cited]}
    (out / "looks.json").write_text(json.dumps(facts, indent=2) + "\n")
    lines = ["# Looks", "", f"{said}.", "",
             "No page was looked at, so nothing below is verified (`factory doc show factory-toml`, its [look] section).", ""]
    for look, items in cited:
        what = f"- look:{look.id} ({look.page}): not taken"
        lines += [f"{what}; unverified: {item}" for item in items] or [f"{what}; no criterion cites it"]
    (out / "looks.md").write_text("\n".join(lines) + "\n")
    return said


def write_planned(looks: list[Look], out: Path) -> str:
    """`looks.md` before anything is built, in a project that can be looked at; returns the verdict line."""
    said = f"Looks declared: {len(looks)}; taken after the build"
    lines = ["# Looks", "", f"{said}.", ""] + [f"- look:{look.id} ({look.page}): planned" for look in looks]
    (out / "looks.md").write_text("\n".join(lines) + "\n")
    return said


def commit(cfg: config_mod.Config) -> str:
    return outputs.head(cfg.root)
