"""Events from GitHub for flows' `event:` triggers (docs/designs/sdlc.md section 2): read by polling with `gh` (the
home machine takes no inbound connections), each named as the catalog names it and fired once.

    read(root, default_branch, wanted, gh) -> list[Event]   what GitHub shows now, for the events a repo listens to
    new(events, seen) -> (to fire, seen)                      the ones not fired before; the first read only takes stock

Event ids are stable (`pr.merged:#12`, `ci.failed:<run id>`), so a poll that runs twice fires nothing twice. Only
names, numbers, branches, titles and links are read: never a body, a comment or a log.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

GITHUB_EVENTS = ("pr.opened", "pr.merged", "ci.failed", "ci.passed", "issue.opened", "issue.labeled")
# Production's changes, sent by the engine's delivery control as it sees them (engine/watch.py), once per change
PRODUCTION_EVENTS = ("production.down", "production.degraded", "rollout.failed", "release.paused")
SEEN_LIMIT = 2000  # event ids a repo remembers
FIRST_READ = "__read__"  # marks a repo that has been read once: its later reads fire what is new


@dataclass(frozen=True)
class Event:
    name: str
    id: str
    data: dict[str, str] = field(default_factory=dict)


class EventReadError(RuntimeError):
    pass


def _gh(root: Path, gh: str, *args: str) -> Any:
    done = subprocess.run([gh, *args], cwd=root, capture_output=True, text=True, timeout=60,
                          env={**__import__("os").environ, "GH_PROMPT_DISABLED": "1", "NO_COLOR": "1"})
    if done.returncode:
        raise EventReadError(f"gh {args[0]} {args[1]} failed: {(done.stderr or done.stdout).strip()[-200:]}")
    return json.loads(done.stdout or "[]")


def read(root: Path, default_branch: str, wanted: set[str], gh: str = "gh") -> list[Event]:
    """The GitHub events `wanted` names, as GitHub shows them now (the latest of each kind)."""
    out: list[Event] = []
    if wanted & {"pr.opened", "pr.merged"}:
        for pr in _gh(root, gh, "pr", "list", "--state", "all", "--limit", "30",
                      "--json", "number,state,headRefName,title,url,mergedAt"):
            data = {"pr": str(pr["number"]), "branch": str(pr.get("headRefName", "")), "title": str(pr.get("title", "")),
                    "url": str(pr.get("url", ""))}
            if "pr.opened" in wanted:
                out.append(Event("pr.opened", f"pr.opened:#{pr['number']}", data))
            if "pr.merged" in wanted and pr.get("mergedAt"):
                out.append(Event("pr.merged", f"pr.merged:#{pr['number']}", data))
    if wanted & {"ci.failed", "ci.passed"}:
        for run in _gh(root, gh, "run", "list", "--branch", default_branch, "--limit", "10",
                       "--json", "databaseId,status,conclusion,workflowName,headSha,url"):
            if run.get("status") != "completed":
                continue
            name = "ci.passed" if run.get("conclusion") == "success" else "ci.failed" if run.get("conclusion") in (
                "failure", "timed_out", "startup_failure") else ""
            if name in wanted:
                out.append(Event(name, f"{name}:{run['databaseId']}", {
                    "workflow": str(run.get("workflowName", "")), "commit": str(run.get("headSha", ""))[:12],
                    "url": str(run.get("url", ""))}))
    if wanted & {"issue.opened", "issue.labeled"}:
        for issue in _gh(root, gh, "issue", "list", "--state", "open", "--limit", "30",
                         "--json", "number,title,url,labels"):
            data = {"issue": str(issue["number"]), "title": str(issue.get("title", "")), "url": str(issue.get("url", ""))}
            if "issue.opened" in wanted:
                out.append(Event("issue.opened", f"issue.opened:#{issue['number']}", data))
            if "issue.labeled" in wanted:
                for label in issue.get("labels") or []:
                    name = str(label.get("name", ""))
                    out.append(Event("issue.labeled", f"issue.labeled:#{issue['number']}:{name}", {**data, "label": name}))
    return out


def new(events: list[Event], seen: list[str]) -> tuple[list[Event], list[str]]:
    """The events not fired before, and the seen list to keep. The first read of a repo fires nothing: what is
    already there is history, not news."""
    first = FIRST_READ not in seen
    known = set(seen)
    fresh = [] if first else [ev for ev in events if ev.id not in known]
    kept = [FIRST_READ] + [i for i in seen if i != FIRST_READ] + [ev.id for ev in events if ev.id not in known]
    return fresh, kept[:1] + kept[1:][-SEEN_LIMIT:]


def load_seen(path: Path) -> list[str]:
    try:
        data = json.loads(path.read_text())
        return [str(x) for x in data] if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def save_seen(path: Path, seen: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(seen))
    tmp.replace(path)
