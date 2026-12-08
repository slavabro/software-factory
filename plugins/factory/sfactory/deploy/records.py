"""Where rollouts are read from (docs/designs/deployments.md §4): the record a product's deployer reports to.

A record is a provider behind one port: `rollouts(root, record_name, limit) -> list[Rollout]`, newest first; a pause;
and the live inventory of instances (`entries`, `entry`, `put`: docs/designs/instances.md, inventory.py).
GitHub Deployments is the first (any deployer can write it, and it keeps history). The factory's own engine is a
record too (EngineBuilds): its builds are the factory's releases, and it takes no requests.

Capabilities, not assumptions: each record declares what it can do in `can` (CAPABILITIES), as the tracker port does;
the faces and an action's `needs` read it, and offer nothing it can't.

GitHub Deployments, as read here: a deployment is a rollout of its commit; its statuses say how it went. A status
`in_progress` whose description names a step ("Build", "Replay check") is that step starting; the step ends at the
next status. The last status decides the outcome: success → deployed, failure or error → failed, inactive →
superseded (deployed once, replaced since), anything else → running.
"""

from __future__ import annotations

import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from .. import gh
from .inventory import Entry
from .model import Rollout, Step
from .settings import Place

OUTCOMES = {"success": "deployed", "failure": "failed", "error": "failed", "inactive": "superseded"}


def _seconds(a: str, b: str) -> float:
    return (datetime.fromisoformat(b.replace("Z", "+00:00")) - datetime.fromisoformat(a.replace("Z", "+00:00"))).total_seconds()


def _iso(stamp: str) -> str:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).isoformat()


def rollout_of(deployment: dict[str, Any], statuses: list[dict[str, Any]], pr: tuple[int, str] | None) -> Rollout:
    """One deployment and its statuses (as GitHub lists them, newest first) as a rollout."""
    oldest_first = list(reversed(statuses))
    steps: list[Step] = []
    for i, s in enumerate(oldest_first):
        if s.get("state") == "in_progress" and s.get("description"):
            nxt = oldest_first[i + 1] if i + 1 < len(oldest_first) else None
            state = "running" if nxt is None else "failed" if nxt.get("state") in ("failure", "error") else "passed"
            steps.append(Step(str(s["description"]), state,
                              _seconds(s["created_at"], nxt["created_at"]) if nxt else None))
    last = statuses[0] if statuses else {}
    outcome = OUTCOMES.get(str(last.get("state")), "running")
    ended = _iso(last["created_at"]) if outcome in ("deployed", "failed", "superseded") and last else None
    if outcome == "superseded":  # when it stopped serving is not when it was deployed: the success before says that
        done = next((s for s in statuses if s.get("state") == "success"), None)
        ended = _iso(done["created_at"]) if done else None
    return Rollout(version=str(deployment.get("sha", "")), started=_iso(deployment["created_at"]),
                   outcome=outcome, ended=ended, says=str(last.get("description") or ""),
                   pr=pr[0] if pr else None, title=pr[1] if pr else "", steps=tuple(steps),
                   url=str(last.get("log_url") or ""), id=str(deployment.get("id", "")))


_PRS: dict[tuple[str, str], tuple[int, str]] = {}  # (checkout, commit) → its merged PR: a merged commit never changes


def pr_of(root: str, sha: str) -> tuple[int, str] | None:
    """The merged PR a commit came from; a failed lookup is tried again next time (only answers are kept)."""
    if (root, sha) in _PRS:
        return _PRS[(root, sha)]
    try:
        pulls = gh.api(Path(root), f"repos/{{owner}}/{{repo}}/commits/{sha}/pulls") or []
    except gh.GhError:
        return None
    merged = [p for p in pulls if p.get("merged_at")]
    if merged:
        _PRS[(root, sha)] = (int(merged[0]["number"]), str(merged[0]["title"]))
    return _PRS.get((root, sha))


def github_deployments(root: Path, record_name: str, limit: int = 8) -> list[Rollout]:
    """The newest `limit` rollouts of one environment in GitHub Deployments; GhError when GitHub can't be read.
    Each deployment's statuses and PR are read side by side: a page waits for the slowest, not the sum."""
    env = urllib.parse.quote(record_name, safe="")
    deployments = gh.api(root, f"repos/{{owner}}/{{repo}}/deployments?environment={env}&per_page={limit}") or []

    def one(d: dict[str, Any]) -> Rollout:
        statuses = gh.api(root, f"repos/{{owner}}/{{repo}}/deployments/{d['id']}/statuses?per_page=100") or []
        return rollout_of(d, statuses, pr_of(str(root), str(d.get("sha", ""))))

    if not deployments:
        return []
    with ThreadPoolExecutor(max_workers=min(8, len(deployments))) as pool:
        return list(pool.map(one, deployments))


CAPABILITIES = {
    "request": "take a deploy request",
    "pause": "pause and resume an environment's deploys",
    "join": "keep instances that machines join and retire",
}
PAUSED = "FACTORY_DEPLOY_PAUSED"  # an environment variable in the record: set (to the reason) while it is paused
INSTANCE = "FACTORY_INSTANCE"  # an instance's entry (inventory.Entry, as JSON) on its own environment in the record
SEEN = "FACTORY_INSTANCE_SEEN"  # when its deployer last checked in (ISO, UTC): written by the deployer every tick


class Record(Protocol):
    """Where a product's rollouts are kept and asked for (docs/designs/deployments.md §4). `can` holds what it does
    besides being read (CAPABILITIES); a record that can do neither is read only: its product deploys some other
    way."""

    can: frozenset[str]

    def rollouts(self, root: Path, record_name: str, limit: int) -> list[Rollout]: ...

    def request(self, root: Path, record_name: str, version: str, rollback: bool, by: str) -> dict[str, str]: ...

    def paused(self, root: Path, record_name: str) -> str | None: ...

    def set_paused(self, root: Path, record_name: str, reason: str | None) -> None: ...

    def entries(self, root: Path, environment: str) -> list[Entry]:
        """Every instance entry of the environment, retired ones too (docs/designs/instances.md)."""
        ...

    def entry(self, root: Path, record_name: str) -> Entry | None: ...

    def put(self, root: Path, entry: Entry) -> None:
        """Write an instance's entry (only a record that can `join`)."""
        ...


def _variable(root: Path, record_name: str, name: str) -> str | None:
    env = urllib.parse.quote(record_name, safe="")
    try:
        got = gh.api(root, f"repos/{{owner}}/{{repo}}/environments/{env}/variables/{name}")
    except gh.GhError as e:
        if gh.missing(e):
            return None
        raise
    return str((got or {}).get("value") or "") or None


def _set_variable(root: Path, record_name: str, name: str, value: str | None) -> None:
    env = urllib.parse.quote(record_name, safe="")
    base = f"repos/{{owner}}/{{repo}}/environments/{env}/variables"
    if value is None:
        try:
            gh.api(root, f"{base}/{name}", method="DELETE")
        except gh.GhError as e:
            if not gh.missing(e):
                raise
        return
    if _variable(root, record_name, name) is None:
        gh.api(root, base, method="POST", body={"name": name, "value": value})
    else:
        gh.api(root, f"{base}/{name}", method="PATCH", body={"name": name, "value": value})


@dataclass(frozen=True)
class GitHubDeployments:
    """GitHub Deployments: a request is a deployment the product's deployer acts on (one that takes requests); its
    paused state is a variable on the record's environment, which a deployer reads before every rollout."""

    name: str = "github-deployments"
    can: frozenset[str] = frozenset({"request", "pause", "join"})

    def rollouts(self, root: Path, record_name: str, limit: int) -> list[Rollout]:
        return github_deployments(root, record_name, limit)

    def request(self, root: Path, record_name: str, version: str, rollback: bool, by: str) -> dict[str, str]:
        """Ask for `version` on the environment: a deployment of that commit or tag, with who asked and whether it
        rolls back. The deployer does the rest and reports in its statuses. Returns the deployment's id (its rollout's
        `id`, which its progress is read by), its commit and its URL."""
        made = gh.api(root, "repos/{owner}/{repo}/deployments", method="POST", body={
            "ref": version, "environment": record_name, "task": "deploy", "auto_merge": False,
            "required_contexts": [], "payload": {"requested_by": by, "rollback": rollback},
            "description": ("roll back" if rollback else "deploy") + f", asked by {by} through the factory"})
        made = made or {}
        return {"id": str(made.get("id", "")), "commit": str(made.get("sha", "")), "url": str(made.get("url", ""))}

    def paused(self, root: Path, record_name: str) -> str | None:
        return _variable(root, record_name, PAUSED)

    def set_paused(self, root: Path, record_name: str, reason: str | None) -> None:
        _set_variable(root, record_name, PAUSED, reason)

    def entries(self, root: Path, environment: str) -> list[Entry]:
        """Each GitHub environment `<environment>/<instance>` that holds an entry: one listing, then their entries side
        by side."""
        names, page = [], 1
        while True:
            got = gh.api(root, f"repos/{{owner}}/{{repo}}/environments?per_page=100&page={page}") or {}
            batch = [str(e.get("name", "")) for e in got.get("environments", [])]
            names += [n for n in batch if n.startswith(f"{environment}/")]
            if len(batch) < 100:
                break
            page += 1
        if not names:
            return []
        with ThreadPoolExecutor(max_workers=min(8, len(names))) as pool:
            found = list(pool.map(lambda n: self.entry(root, n), names))
        return [e for e in found if e is not None and e.environment == environment]

    def entry(self, root: Path, record_name: str) -> Entry | None:
        text = _variable(root, record_name, INSTANCE)
        got = Entry.from_json(text) if text else None
        return replace(got, seen=_variable(root, record_name, SEEN) or "") if got else None

    def put(self, root: Path, entry: Entry) -> None:
        """The environment is made when it isn't there (GitHub keeps one per instance), then the entry is written."""
        gh.api(root, f"repos/{{owner}}/{{repo}}/environments/{urllib.parse.quote(entry.record_name, safe='')}",
               method="PUT", body={})
        _set_variable(root, entry.record_name, INSTANCE, entry.to_json())


@dataclass(frozen=True)
class EngineBuilds:
    """The factory engine's builds as rollouts, newest first: the current one deployed; one made before it, replaced
    since (still draining, or kept); one made after it that is not current, rolled back. A build keeps its commit and
    when it was made, not how long its deploy took. It takes no requests and has no pause: the factory deploys itself
    from the Engine page (`factory engine upgrade`)."""

    name: str = "factory-engine"
    can: frozenset[str] = frozenset()

    def request(self, root: Path, record_name: str, version: str, rollback: bool, by: str) -> dict[str, str]:
        raise NotImplementedError("the engine deploys from its Engine page")

    def paused(self, root: Path, record_name: str) -> str | None:
        return None

    def set_paused(self, root: Path, record_name: str, reason: str | None) -> None:
        raise NotImplementedError("the engine deploys from its Engine page")

    def entries(self, root: Path, environment: str) -> list[Entry]:
        """The engine is one instance, on the machine it runs on: computed, never stored."""
        from .. import engine as install

        here = install.machine_id()
        return [Entry(environment, "engine", Place("machine", {"machine": here}), holder=here, generation=1,
                      seen=datetime.now(timezone.utc).isoformat())]  # it answers: it is what reads this

    def entry(self, root: Path, record_name: str) -> Entry | None:
        env, _, name = record_name.partition("/")
        return next((e for e in self.entries(root, env) if e.instance == name), None)

    def put(self, root: Path, entry: Entry) -> None:
        raise NotImplementedError("the engine runs where it is installed: factory engine install")

    def rollouts(self, root: Path, record_name: str, limit: int = 8) -> list[Rollout]:
        from .. import engine as install

        current = install.current_build()
        made = {b: (install.BUILDS / b).stat().st_mtime for b in install.installed_builds()}
        out = []
        for build, at in sorted(made.items(), key=lambda x: x[1], reverse=True):
            commit_file = install.BUILDS / build / install.COMMIT
            commit = commit_file.read_text().strip() if commit_file.is_file() else build
            when = datetime.fromtimestamp(at, timezone.utc).isoformat()
            outcome = ("deployed" if build == current else
                       "rolled-back" if current in made and at > made[current] else "superseded")
            out.append(Rollout(version=commit, started=when, ended=when, outcome=outcome,
                               says=f"engine build {build}", id=build))
        return out[:limit]


RECORDS: dict[str, Record] = {"github-deployments": GitHubDeployments(), "factory-engine": EngineBuilds()}
