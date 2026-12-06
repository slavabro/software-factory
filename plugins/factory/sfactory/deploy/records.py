"""Where rollouts are read from (docs/designs/deployments.md §4): the record a product's deployer reports to.

A record is a provider behind one function: `rollouts(root, record_name, limit) -> list[Rollout]`, newest first.
GitHub Deployments is the first (any deployer can write it, and it keeps history). The factory's own engine is a
record too (engine/production.py adds it): its builds are the factory's releases.

GitHub Deployments, as read here: a deployment is a rollout of its commit; its statuses say how it went. A status
`in_progress` whose description names a step ("Build", "Replay check") is that step starting; the step ends at the
next status. The last status decides the outcome: success → deployed, failure or error → failed, inactive →
superseded (deployed once, replaced since), anything else → running.
"""

from __future__ import annotations

import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from .. import gh
from .model import Rollout, Step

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


PAUSED = "FACTORY_DEPLOY_PAUSED"  # an environment variable in the record: set (to the reason) while it is paused


class Record(Protocol):
    """Where a product's rollouts are kept and asked for (docs/designs/deployments.md §4). A record that takes no
    requests (`takes_requests` False) is read only: its product deploys some other way."""

    takes_requests: bool

    def rollouts(self, root: Path, record_name: str, limit: int) -> list[Rollout]: ...

    def request(self, root: Path, record_name: str, version: str, rollback: bool, by: str) -> dict[str, str]: ...

    def paused(self, root: Path, record_name: str) -> str | None: ...

    def set_paused(self, root: Path, record_name: str, reason: str | None) -> None: ...


@dataclass(frozen=True)
class GitHubDeployments:
    """GitHub Deployments: a request is a deployment the product's deployer acts on (one that takes requests); its
    paused state is a variable on the record's environment, which a deployer reads before every rollout."""

    name: str = "github-deployments"
    takes_requests: bool = True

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
        env = urllib.parse.quote(record_name, safe="")
        try:
            got = gh.api(root, f"repos/{{owner}}/{{repo}}/environments/{env}/variables/{PAUSED}")
        except gh.GhError as e:
            if gh.missing(e):
                return None
            raise
        return str((got or {}).get("value") or "") or None

    def set_paused(self, root: Path, record_name: str, reason: str | None) -> None:
        env = urllib.parse.quote(record_name, safe="")
        base = f"repos/{{owner}}/{{repo}}/environments/{env}/variables"
        if reason is None:
            try:
                gh.api(root, f"{base}/{PAUSED}", method="DELETE")
            except gh.GhError as e:
                if not gh.missing(e):
                    raise
            return
        if self.paused(root, record_name) is None:
            gh.api(root, base, method="POST", body={"name": PAUSED, "value": reason})
        else:
            gh.api(root, f"{base}/{PAUSED}", method="PATCH", body={"name": PAUSED, "value": reason})


RECORDS: dict[str, Record] = {"github-deployments": GitHubDeployments()}  # the engine adds its own (production.py)
