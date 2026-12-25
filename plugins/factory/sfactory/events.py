"""Events from GitHub for flows' `event:` triggers (docs/designs/sdlc.md section 2): read by polling with `gh` (the
home machine takes no inbound connections), each named as the catalog names it and fired once.

    read(root, default_branch, wanted, gh) -> list[Event]   what GitHub shows now, for the events a repo listens to
    new(events, seen, wanted) -> (to fire, seen)              the ones not fired before; the first read of an event's
                                                              name only takes stock

Event ids are stable (`pr.merged:#12`, `ci.failed:<run id>`), so a poll that runs twice fires nothing twice. How a pull
request stands against the default branch (PR_STATES) is a state, not a happening: it fires when it or the head differs
from the last one seen, so a second conflict on the same head is news and an unchanged one is not. Only names,
numbers, branches, titles and links are read: never a body, a comment or a log.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import gh as gh_mod
from .merge.model import WORLD_CONCLUSIONS

CI_MAIN, CI_BRANCH = ("ci.failed", "ci.passed"), ("ci.branch_failed", "ci.branch_passed")
PR_STATES = ("pr.conflicted", "pr.behind", "pr.clean")  # how an open factory pull request stands against its base
GITHUB_EVENTS = ("pr.opened", "pr.merged", "pr.closed", *CI_MAIN, "issue.opened", "issue.labeled", *CI_BRANCH, *PR_STATES)
FACTORY_HEADS = "factory/"  # the branches the factory's own runs push: the only ones PR_STATES are about
LANE_HEADS = "lane/"  # the lane's candidates (merge/lane.py BRANCH): CI_BRANCH is about these too, the lane waits on them
CI_HEADS = (FACTORY_HEADS, LANE_HEADS)  # the branches CI_BRANCH is about
# Production's changes, sent by the engine's delivery control as it sees them (engine/watch.py), once per change
PRODUCTION_EVENTS = ("production.down", "production.degraded", "production.recovered", "rollout.failed",
                     "rollout.succeeded", "release.paused")
SEEN_LIMIT = 2000  # event ids a repo remembers
FIRST_READ = "__read__:"  # + an event's name: it has been read once, so its later reads fire what is new


CI_FIELDS = "databaseId,status,conclusion,workflowName,headSha,headBranch,url,attempt,updatedAt"


@dataclass(frozen=True)
class Event:
    name: str
    id: str
    data: dict[str, str] = field(default_factory=dict)
    at: str = ""  # when it happened (ISO, UTC): the source's last update, else when it was read


class EventReadError(RuntimeError):
    pass


def _gh(root: Path, gh: str, *args: str) -> Any:
    done = gh_mod.call(root, *args, gh=gh, timeout=60)
    if done.returncode:
        raise EventReadError(f"gh {args[0]} {args[1]} failed: {(done.stderr or done.stdout).strip()[-200:]}")
    return json.loads(done.stdout or "[]")


def commit_of(sha: str) -> str:
    """A commit as a CI event's data names it: what a step waiting for CI on it matches."""
    return sha[:12]


def _ci(runs: list[dict[str, Any]], names: tuple[str, str], branch: str, wanted: set[str], read_at: str) -> list[Event]:
    """The finished CI runs as the (failed, passed) events `names`. `branch`: the one they ran on ("": each its own,
    only the factory's runs' and the lane's candidates'). A run tried again is news again."""
    out = []
    for run in runs:
        head = branch or str(run.get("headBranch", ""))
        if run.get("status") != "completed" or not (branch or head.startswith(CI_HEADS)):
            continue
        ended = str(run.get("conclusion", ""))
        name = names[1] if ended == "success" else names[0] if ended in (
            "failure", "timed_out", "startup_failure") else ""
        if name not in wanted:
            continue
        data = {"workflow": str(run.get("workflowName", "")), "commit": commit_of(str(run.get("headSha", ""))),
                "url": str(run.get("url", "")), "branch": head, "run": str(run["databaseId"])}
        if name == names[0]:
            data["cause"] = "world" if ended in WORLD_CONCLUSIONS else "work"
        attempt = int(run.get("attempt") or 1)
        out.append(Event(name, f"{name}:{run['databaseId']}" + (f"/{attempt}" if attempt > 1 else ""), data,
                         str(run.get("updatedAt") or read_at)))
    return out


def _pr_state(pr: dict[str, Any]) -> str:
    """How an open pull request stands against its base; "" while GitHub has not worked it out."""
    if pr.get("mergeable") == "CONFLICTING":
        return "pr.conflicted"
    if pr.get("mergeStateStatus") == "BEHIND":
        return "pr.behind"
    return "pr.clean" if pr.get("mergeable") == "MERGEABLE" else ""


Conflicts = Callable[[str, str], bool | None]  # (the base's commit, the head) -> do they conflict; None: not known yet


def git_conflicts(root: Path) -> Conflicts:
    """Whether git conflicts merging the head into the base, asked in the checkout at `root`: the fact a repair is
    sent on, never the forge's stored flag, which can lag after a push. None when git cannot be asked."""
    from .merge.gitrepo import GitError, PlainGit

    def ask(base: str, head: str) -> bool | None:
        try:
            return bool(PlainGit(root).conflicts(base, head))
        except GitError:
            return None
    return ask


PR_FIELDS = "number,state,headRefName,headRefOid,title,url,mergedAt,updatedAt"
PR_ENDS = ("pr.merged", "pr.closed")  # how a pull request ends: merged, or closed without


def _pr_data(pr: dict[str, Any]) -> dict[str, str]:
    return {"pr": str(pr["number"]), "branch": str(pr.get("headRefName", "")), "title": str(pr.get("title", "")),
            "url": str(pr.get("url", ""))}


def _pr_ended(pr: dict[str, Any], wanted: set[str], read_at: str) -> list[Event]:
    """`pr.merged` or `pr.closed` when the pull request ended so and the name is wanted; nothing while it is open."""
    name = "pr.merged" if pr.get("mergedAt") else "pr.closed" if pr.get("state") == "CLOSED" else ""
    if name not in wanted:
        return []
    return [Event(name, f"{name}:#{pr['number']}", _pr_data(pr), str(pr.get("updatedAt") or read_at))]


def pr_numbers(abouts: Iterable[str]) -> list[int]:
    """The pull requests among what runs wait on (runlog.listened: a pull request's url, `.../pull/<n>`), by number."""
    return sorted({int(m.group(1)) for a in abouts if (m := re.search(r"/pull/(\d+)/?$", a))})


def read_pr(root: Path, number: int, wanted: set[str], gh: str = "gh") -> list[Event]:
    """The events `wanted` names about one pull request, as GitHub shows them now: the CI runs on its head and how it
    ended. The same events, under the same ids, as `read` gives for it, so a word read here and by the poll starts
    nothing twice. What a stream on the pull request (engine/prlisten.py) reads on each attach and each event."""
    read_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    pr = _gh(root, gh, "pr", "view", str(number), "--json", PR_FIELDS)
    out = _pr_ended(pr, wanted, read_at)
    if wanted & set(CI_BRANCH) and pr.get("headRefOid"):
        runs = _gh(root, gh, "run", "list", "--commit", str(pr["headRefOid"]), "--json", CI_FIELDS)
        out = _ci(runs, CI_BRANCH, "", wanted, read_at) + out
    return out


def read(root: Path, default_branch: str, wanted: set[str], gh: str = "gh",
         conflicts: Conflicts | None = None, waited: Iterable[int] = ()) -> list[Event]:
    """The GitHub events `wanted` names, as GitHub shows them now (the latest of each kind). A pull request the forge
    says conflicts is `pr.conflicted` only once git says so too (`conflicts`, default: git in `root`): one git merges
    clean is behind, and one git cannot be asked about yet fires nothing. The lists show the newest; each pull request
    a run waits on (`waited`, by number) is read by itself too (`read_pr`), so it is heard however far back it is."""
    out: list[Event] = []
    read_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if wanted & {"pr.opened", *PR_ENDS}:
        for pr in _gh(root, gh, "pr", "list", "--state", "all", "--limit", "30", "--json", PR_FIELDS):
            if "pr.opened" in wanted:
                out.append(Event("pr.opened", f"pr.opened:#{pr['number']}", _pr_data(pr),
                                 str(pr.get("updatedAt") or read_at)))
            out += _pr_ended(pr, wanted, read_at)
    if wanted & set(CI_MAIN):
        runs = _gh(root, gh, "run", "list", "--branch", default_branch, "--limit", "10", "--json", CI_FIELDS)
        out += _ci(runs, CI_MAIN, default_branch, wanted, read_at)
    if wanted & set(CI_BRANCH):
        runs = _gh(root, gh, "run", "list", "--limit", "30", "--json", CI_FIELDS)
        out += _ci(runs, CI_BRANCH, "", wanted, read_at)
    if wanted & set(PR_STATES):
        for pr in _gh(root, gh, "pr", "list", "--state", "open", "--json",
                      "number,url,headRefName,headRefOid,baseRefOid,mergeable,mergeStateStatus"):
            name, branch, head = _pr_state(pr), str(pr.get("headRefName", "")), str(pr.get("headRefOid", ""))
            if name == "pr.conflicted" and branch.startswith(FACTORY_HEADS):
                said = (conflicts or git_conflicts(root))(str(pr.get("baseRefOid", "")), head)
                name = "" if said is None else name if said else "pr.behind"
            if name in wanted and branch.startswith(FACTORY_HEADS):
                out.append(Event(name, f"{name}:#{pr['number']}:{head}:{pr.get('baseRefOid', '')}", {
                    "pr": str(pr["number"]), "branch": branch, "head": head, "url": str(pr.get("url", ""))}, read_at))
    if wanted & {"issue.opened", "issue.labeled"}:
        for issue in _gh(root, gh, "issue", "list", "--state", "open", "--limit", "30",
                         "--json", "number,title,url,labels,updatedAt"):
            data = {"issue": str(issue["number"]), "title": str(issue.get("title", "")), "url": str(issue.get("url", ""))}
            at = str(issue.get("updatedAt") or read_at)
            if "issue.opened" in wanted:
                out.append(Event("issue.opened", f"issue.opened:#{issue['number']}", data, at))
            if "issue.labeled" in wanted:
                for label in issue.get("labels") or []:
                    name = str(label.get("name", ""))
                    out.append(Event("issue.labeled", f"issue.labeled:#{issue['number']}:{name}", {**data, "label": name},
                                     at))
    have = {e.id for e in out}
    for number in sorted(set(waited)):
        for e in read_pr(root, number, wanted, gh):
            if e.id not in have:  # the lists showed it already: the same event under the same id
                have.add(e.id)
                out.append(e)
    return out


def _stands(event_id: str) -> tuple[str, str]:
    """(its pull request, what it says of it: the event and the head) of a PR_STATES id; ("", "") of any other."""
    name, _, rest = event_id.partition(":")
    if name not in PR_STATES:
        return "", ""
    number, _, commits = rest.partition(":")
    return number, f"{name}:{commits.partition(':')[0]}"


def new(events: list[Event], seen: list[str], wanted: set[str]) -> tuple[list[Event], list[str]]:
    """The events not fired before, and the seen list to keep. The first read of an event's name (`wanted`: the names
    read) fires nothing: what is already there is history, not news. A name one of whose ids is kept has been read."""
    names = {i.partition(":")[0] for i in seen if not i.startswith(FIRST_READ)}
    read_before = names | {i.removeprefix(FIRST_READ) for i in seen if i.startswith(FIRST_READ)}
    ids = dict.fromkeys(i for i in seen if ":" in i and not i.startswith(FIRST_READ))
    last = {pr: i for i in ids if (pr := _stands(i)[0])}  # the newest of each pull request's
    fresh = []
    for ev in events:
        pr, says = _stands(ev.id)
        if pr:
            known = pr in last and _stands(last[pr])[1] == says
            ids.pop(last.get(pr, ""), None)  # one per pull request, the newest at the end: it outlives the limit
            last[pr] = ev.id
            ids.pop(ev.id, None)
        else:
            known = ev.id in ids
        ids.setdefault(ev.id)
        if not known and ev.name in read_before:
            fresh.append(ev)
    return fresh, [FIRST_READ + name for name in sorted(read_before | wanted)] + list(ids)[-SEEN_LIMIT:]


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
