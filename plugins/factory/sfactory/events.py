"""Events from GitHub for flows' `event:` triggers (docs/designs/sdlc.md section 2): read by polling with `gh` (the
home machine takes no inbound connections), each named as the catalog names it and fired once.

    read(root, default_branch, wanted, gh) -> list[Event]   what GitHub shows now, for the events a repo listens to
    new(events, seen, wanted) -> (to fire, seen)              the ones not fired before; the first read of an event's
                                                              name only takes stock

Each list is read from where the last read of it reached (`since`, kept with the seen ids), to its end: what changed
between two polls is read however much it is, and what did not is not read again. Event ids are stable (`pr.merged:#12`,
`ci.failed:<run id>`), so a poll that runs twice fires nothing twice. How a pull
request stands against the default branch (PR_STATES) is a state, not a happening: it fires when it or the head differs
from the last one seen, so a second conflict on the same head is news and an unchanged one is not. Only names,
numbers, branches, titles and links are read: never a body, a comment or a log.
"""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable, Iterable, MutableMapping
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
FIRST_READ = "__read__:"  # + an event's name: it has been read once, so its later reads fire what is new
SINCE = "__since__:"  # + a list's name, "=", and where its last read reached (GitHub's own time): read from there on
OPEN = "pr.open"  # what the open pull requests' list, read whole, last showed: the factory's ones, "#<n>,…"


CI_FIELDS = "databaseId,status,conclusion,workflowName,headSha,headBranch,url,attempt,updatedAt,createdAt"


@dataclass(frozen=True)
class Event:
    name: str
    id: str
    data: dict[str, str] = field(default_factory=dict)
    at: str = ""  # when it happened (ISO, UTC): the source's last update, else when it was read


class EventReadError(RuntimeError):
    pass


def _gh(root: Path, gh: str, *args: str) -> Any:
    done = gh_mod.call(root, *args, gh=gh)
    if done.returncode:
        raise EventReadError(f"gh {args[0]} {args[1]} failed: {(done.stderr or done.stdout).strip()[-200:]}")
    return json.loads(done.stdout or "[]")


def commit_of(sha: str) -> str:
    """A commit as a CI event's data names it: what a step waiting for CI on it matches."""
    return sha[:12]


def _ci(runs: list[dict[str, Any]], names: tuple[str, str], branch: str, wanted: set[str], read_at: str,
        ended_since: str = "") -> list[Event]:
    """The finished CI runs as the (failed, passed) events `names`. `branch`: the one they ran on ("": each its own,
    only the factory's runs' and the lane's candidates'). A run tried again is news again. `ended_since`: where the
    last read's finished runs reached (GitHub's own time); a run that finished before it was told then, and is not
    an event again however often its list shows it."""
    out = []
    for run in runs:
        head = branch or str(run.get("headBranch", ""))
        if run.get("status") != "completed" or not (branch or head.startswith(CI_HEADS)):
            continue
        if ended_since and str(run.get("updatedAt") or "") < ended_since:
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


PR_FIELDS = "number,state,headRefName,headRefOid,title,url,mergedAt,closedAt,updatedAt"
PR_ENDS = ("pr.merged", "pr.closed")  # how a pull request ends: merged, or closed without


def _pr_data(pr: dict[str, Any]) -> dict[str, str]:
    return {"pr": str(pr["number"]), "branch": str(pr.get("headRefName", "")), "title": str(pr.get("title", "")),
            "url": str(pr.get("url", ""))}


def _pr_ended(pr: dict[str, Any], wanted: set[str], read_at: str, since: str = "") -> list[Event]:
    """`pr.merged` or `pr.closed` when the pull request ended so and the name is wanted; nothing while it is open.
    `since`: where the last read of the list reached; one that ended before it was told then, however often the list
    shows it again (a comment on it, a label)."""
    name = "pr.merged" if pr.get("mergedAt") else "pr.closed" if pr.get("state") == "CLOSED" else ""
    if name not in wanted:
        return []
    ended = str(pr.get("mergedAt") or pr.get("closedAt") or pr.get("updatedAt") or "")
    if since and ended < since:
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


def _runner(gh: str) -> gh_mod.Run | None:
    """How gh_mod runs `gh` when this module was given another one (a test's fake): None for the real one."""
    if gh == "gh":
        return None
    return lambda argv, **kw: subprocess.run([gh, *argv[1:]], **kw)


def _rest(root: Path, gh: str, path: str, since: str, stamp: str) -> list[dict[str, Any]]:
    """A REST list sorted newest change first, from its newest to `since` (its `stamp` at `since` or later), a page at
    a time: every item that changed since, however many. No `since` (the list's first read): its newest page."""
    def past(items: list[Any]) -> bool:
        return not since or str(items[-1].get(stamp, "")) < since
    try:
        got = gh_mod.api_all(root, path, until=past, run_=_runner(gh))
    except gh_mod.GhError as e:
        raise EventReadError(f"gh api {path.partition('?')[0]} failed: {e}") from None
    return [x for x in got if isinstance(x, dict) and (not since or str(x.get(stamp, "")) >= since)]


def _runs(root: Path, gh: str, since: str, *args: str) -> list[dict[str, Any]]:
    """A `gh run list`, newest made first, back to the run made at `since` (gh.every), and never less than its newest
    page: a run tried again keeps when it was made, so a recent one's new try is read too. No `since`: its newest
    page."""
    return gh_mod.every(lambda n: _gh(root, gh, *args, "--limit", str(n)),
                        until=lambda got: not since or str(got[-1].get("createdAt", "")) < since)


def _pr_of(pr: dict[str, Any]) -> dict[str, Any]:
    """A pull request as the REST list gives it, in the words `gh pr` uses (what _pr_data and _pr_ended read)."""
    state = "MERGED" if pr.get("merged_at") else str(pr.get("state", "")).upper()
    return {"number": pr["number"], "state": state, "headRefName": (pr.get("head") or {}).get("ref", ""),
            "title": pr.get("title", ""), "url": pr.get("html_url", ""), "mergedAt": pr.get("merged_at"),
            "closedAt": pr.get("closed_at"), "updatedAt": pr.get("updated_at"), "createdAt": pr.get("created_at")}


def _reached(items: list[dict[str, Any]], stamp: str, before: str) -> str:
    """Where a list's read reached: its newest `stamp`, else where it was."""
    return max((str(x[stamp]) for x in items if x.get(stamp)), default=before)


def _runs_reached(runs: list[dict[str, Any]], before: str) -> str:
    """Where a CI list's read reached: the oldest run still going was made then, so the next read finds it again when
    it ends; with none going, the newest run's making."""
    going = [str(r["createdAt"]) for r in runs if r.get("status") != "completed" and r.get("createdAt")]
    return min(going) if going else _reached(runs, "createdAt", before)


def _ended_reached(runs: list[dict[str, Any]], before: str) -> str:
    """Where a CI list's finished runs reached: the newest finish read, else where it was."""
    return _reached([r for r in runs if r.get("status") == "completed"], "updatedAt", before)


def _labeled(root: Path, gh: str, issue: dict[str, Any], since: str) -> list[str]:
    """The issue's labels added at or after `since` and on it still, from its own timeline (GitHub's "labeled" events,
    each with when it happened): a label it has had since before is not news however often the issue changes."""
    on = {str(label.get("name", "")) for label in issue.get("labels") or []}
    try:
        timeline = gh_mod.api_all(root, f"repos/{{owner}}/{{repo}}/issues/{issue['number']}/events", run_=_runner(gh))
    except gh_mod.GhError as e:
        raise EventReadError(f"gh api issues/{issue['number']}/events failed: {e}") from None
    added = {str((e.get("label") or {}).get("name", "")) for e in timeline
             if isinstance(e, dict) and e.get("event") == "labeled" and str(e.get("created_at", "")) >= since}
    return sorted(on & added)


def read(root: Path, default_branch: str, wanted: set[str], gh: str = "gh",
         conflicts: Conflicts | None = None, since: MutableMapping[str, str] | None = None) -> list[Event]:
    """The GitHub events `wanted` names, as GitHub shows them now. A pull request the forge says conflicts is
    `pr.conflicted` only once git says so too (`conflicts`, default: git in `root`): one git merges clean is behind,
    and one git cannot be asked about yet fires nothing. `since` (since_of: where each list's last read reached) is
    where each list is read from, to its end, and is moved to where this read reached; none for a list: its newest
    page, as its first read takes stock. What stands now (the open pull requests) is read whole each time.

    An item a list shows again (a pull request or an issue changed since, a CI run read again while an older one
    goes on) is news only for what happened to it since the last read reached: a pull request merged or closed, a
    run finished (`<list>.ended`: where its finished runs reached), a label added (the issue's own timeline). So the
    reader needs no memory of what it sent besides where each list reached."""
    out: list[Event] = []
    read_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    since = {} if since is None else since
    if wanted & {"pr.opened", *PR_ENDS}:
        prs = _rest(root, gh, "repos/{owner}/{repo}/pulls?state=all&sort=updated&direction=desc", since.get("pr", ""),
                    "updated_at")
        for pr in map(_pr_of, prs):
            if "pr.opened" in wanted and str(pr.get("createdAt") or "") >= since.get("pr", ""):  # opened since
                out.append(Event("pr.opened", f"pr.opened:#{pr['number']}", _pr_data(pr),
                                 str(pr.get("updatedAt") or read_at)))
            out += _pr_ended(pr, wanted, read_at, since.get("pr", ""))
        since["pr"] = _reached(prs, "updated_at", since.get("pr", ""))
    if wanted & set(CI_MAIN):
        runs = _runs(root, gh, since.get("ci.main", ""), "run", "list", "--branch", default_branch, "--json",
                       CI_FIELDS)
        out += _ci(runs, CI_MAIN, default_branch, wanted, read_at, since.get("ci.main.ended", ""))
        since["ci.main"] = _runs_reached(runs, since.get("ci.main", ""))
        since["ci.main.ended"] = _ended_reached(runs, since.get("ci.main.ended", ""))
    if wanted & set(CI_BRANCH):
        runs = _runs(root, gh, since.get("ci.branch", ""), "run", "list", "--json", CI_FIELDS)
        out += _ci(runs, CI_BRANCH, "", wanted, read_at, since.get("ci.branch.ended", ""))
        since["ci.branch"] = _runs_reached(runs, since.get("ci.branch", ""))
        since["ci.branch.ended"] = _ended_reached(runs, since.get("ci.branch.ended", ""))
    if wanted & set(PR_STATES):
        open_ = []
        for pr in gh_mod.every(lambda n: _gh(root, gh, "pr", "list", "--state", "open", "--limit", str(n), "--json",
                                             "number,url,headRefName,headRefOid,baseRefOid,mergeable,mergeStateStatus")):
            name, branch, head = _pr_state(pr), str(pr.get("headRefName", "")), str(pr.get("headRefOid", ""))
            if branch.startswith(FACTORY_HEADS):
                open_.append(f"#{pr['number']}")
            if name == "pr.conflicted" and branch.startswith(FACTORY_HEADS):
                said = (conflicts or git_conflicts(root))(str(pr.get("baseRefOid", "")), head)
                name = "" if said is None else name if said else "pr.behind"
            if name in wanted and branch.startswith(FACTORY_HEADS):
                out.append(Event(name, f"{name}:#{pr['number']}:{head}:{pr.get('baseRefOid', '')}", {
                    "pr": str(pr["number"]), "branch": branch, "head": head, "url": str(pr.get("url", ""))}, read_at))
        since[OPEN] = ",".join(open_) or "-"  # "-": none open (an empty value is not kept)
    if wanted & {"issue.opened", "issue.labeled"}:
        issues = [i for i in _rest(root, gh, "repos/{owner}/{repo}/issues?state=open&sort=updated&direction=desc",
                                   since.get("issue", ""), "updated_at") if "pull_request" not in i]
        for issue in issues:
            data = {"issue": str(issue["number"]), "title": str(issue.get("title", "")),
                    "url": str(issue.get("html_url", ""))}
            at = str(issue.get("updated_at") or read_at)
            if "issue.opened" in wanted and str(issue.get("created_at") or "") >= since.get("issue", ""):
                out.append(Event("issue.opened", f"issue.opened:#{issue['number']}", data, at))
            if "issue.labeled" in wanted:
                names = (_labeled(root, gh, issue, since["issue"]) if since.get("issue")
                         else [str(label.get("name", "")) for label in issue.get("labels") or []])  # first: stock
                for name in names:
                    out.append(Event("issue.labeled", f"issue.labeled:#{issue['number']}:{name}", {**data, "label": name},
                                     at))
        since["issue"] = _reached(issues, "updated_at", since.get("issue", ""))
    return out


def since_of(seen: list[str]) -> dict[str, str]:
    """Where each list's last read reached, as the seen ids keep it (`new`)."""
    return dict(i.removeprefix(SINCE).partition("=")[::2] for i in seen if i.startswith(SINCE))


def _stands(event_id: str) -> tuple[str, str]:
    """(its pull request, what it says of it: the event and the head) of a PR_STATES id; ("", "") of any other."""
    name, _, rest = event_id.partition(":")
    if name not in PR_STATES:
        return "", ""
    number, _, commits = rest.partition(":")
    return number, f"{name}:{commits.partition(':')[0]}"


def new(events: list[Event], seen: list[str], wanted: set[str],
        since: MutableMapping[str, str] | None = None) -> tuple[list[Event], list[str]]:
    """The events not fired before, and the seen list to keep, with where each list's read reached (`since`, as `read`
    moved it; None: as `seen` kept it). The first read of an event's name (`wanted`: the names read) fires nothing:
    what is already there is history, not news. A name one of whose ids is kept has been read.

    The ids kept are this read's own: `read` gives an item's event again only while it lies where the last read
    reached (the same second), so those are all a later read can repeat. The seen list holds what one read gives,
    however long the repo's history is."""
    reached = since_of(seen) if since is None else since
    seen = [i for i in seen if not i.startswith(SINCE)]
    names = {i.partition(":")[0] for i in seen if not i.startswith(FIRST_READ)}
    read_before = names | {i.removeprefix(FIRST_READ) for i in seen if i.startswith(FIRST_READ)}
    before = {i for i in seen if ":" in i and not i.startswith(FIRST_READ)}
    last = {pr: i for i in before if (pr := _stands(i)[0])}  # how each open pull request stood when last read
    still_open = set(reached.get(OPEN, "").split(","))
    told = {_stands(ev.id)[0] for ev in events}
    # one still open whose stand GitHub has not worked out this read (no event) keeps how it stood: the same stand
    # once worked out is not news again; one no longer open is forgotten
    ids: dict[str, None] = {i: None for pr, i in last.items() if pr in still_open and pr not in told}
    fresh = []
    for ev in events:
        pr, says = _stands(ev.id)
        known = (pr in last and _stands(last[pr])[1] == says) if pr else ev.id in before
        ids[ev.id] = None  # how a pull request stands is read whole each time: kept as this read says it
        if not known and ev.name in read_before:
            fresh.append(ev)
    return fresh, ([FIRST_READ + name for name in sorted(read_before | wanted)]
                   + [f"{SINCE}{k}={v}" for k, v in sorted(reached.items()) if v] + list(ids))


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
