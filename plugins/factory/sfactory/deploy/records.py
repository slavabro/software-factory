"""Where rollouts are read from (docs/designs/deployments.md §4): the record a product's deployer reports to.

A record is a provider behind one port: `rollouts(root, record_name, until) -> list[Rollout]`, newest first, read
until `until` says the read has what it needs (model.through_running: down to the one that runs; through_previous: to
the release before it, what a rollback goes back to); a pause;
and the live inventory of instances (`entries`, `entry`, `put`: docs/designs/instances.md, inventory.py).
GitHub Deployments is the first (any deployer can write it, and it keeps history). The factory's own engine is a
record too (EngineBuilds): its deploys are the factory's releases, and a request starts one.

Capabilities, not assumptions: each record declares what it can do in `can` (CAPABILITIES), as the tracker port does;
the faces and an action's `needs` read it, and offer nothing it can't.

GitHub Deployments, as read here: a deployment is a rollout of its commit; its statuses say how it went. A status
`in_progress` whose description names a step ("Build", "Replay check") is that step starting; the step ends at the
next status. The last status decides the outcome: success → deployed, failure or error → failed, inactive →
superseded (deployed once, replaced since), anything else → running.
"""

from __future__ import annotations

import urllib.parse
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from .. import atonce, gh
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


Merged = tuple[tuple[int, str, str], ...]  # (number, title, the commit it merged as) of each merged PR holding a commit
_PRS: dict[tuple[str, str], Merged] = {}  # (checkout, commit) → its merged PRs: a merged commit never changes


def merged_prs(root: str, sha: str) -> Merged | None:
    """The merged PRs that hold a commit, the one it is the merge of first; None when GitHub could not say (tried
    again next time: only answers with a merged PR are kept)."""
    if (root, sha) in _PRS:
        return _PRS[(root, sha)]
    try:
        pulls = gh.api(Path(root), f"repos/{{owner}}/{{repo}}/commits/{sha}/pulls") or []
    except gh.GhError:
        return None
    merged = tuple(sorted(((int(p["number"]), str(p["title"]), str(p.get("merge_commit_sha") or ""))
                           for p in pulls if p.get("merged_at")), key=lambda p: p[2] != sha))
    if merged:
        _PRS[(root, sha)] = merged
    return merged


def pr_of(root: str, sha: str) -> tuple[int, str] | None:
    """The merged PR a commit came from (the one it merged as, when it is a PR's merge); None when none is known."""
    merged = merged_prs(root, sha)
    return merged[0][:2] if merged else None


def landed_as(root: str, sha: str) -> bool:
    """The commit is one the default branch moved to: a PR merged as it (a merge, a fast-forward to the PR's head, a
    squash), or no merged PR holds it (pushed by hand). A PR's own commits before its last are not, though a
    fast-forward puts them on the branch's first-parent line. GitHub unread: it is (shown rather than lost)."""
    merged = merged_prs(root, sha)
    return not merged or merged[0][2] == sha


Until = Callable[[Sequence[Rollout]], bool] | None  # the rollouts read so far, newest first → whether that is enough


def github_deployments(root: Path, record_name: str, until: Until = None) -> list[Rollout]:
    """One environment's rollouts in GitHub Deployments, newest first, in whole pages until `until` says the read
    has what it needs (None: every one); GhError when GitHub can't be read. Each deployment's statuses and PR are read
    side by side: a page waits for the slowest, not the sum."""
    env = urllib.parse.quote(record_name, safe="")

    def one(d: dict[str, Any]) -> Rollout:
        statuses = gh.api(root, f"repos/{{owner}}/{{repo}}/deployments/{d['id']}/statuses?per_page=100") or []
        return rollout_of(d, statuses, pr_of(str(root), str(d.get("sha", ""))))

    out: list[Rollout] = []
    for page in gh.pages(root, f"repos/{{owner}}/{{repo}}/deployments?environment={env}"):
        out += atonce.run(one, page, atonce.machine().remote)
        if until is not None and until(out):
            break
    return out


CAPABILITIES = {
    "request": "take a deploy request",
    "pause": "pause and resume an environment's deploys",
    "join": "keep instances that machines join and retire",
    "address": "give each instance its own address, where its health answers",
}
PAUSED = "FACTORY_DEPLOY_PAUSED"  # an environment variable in the record: set (to the reason) while it is paused
INSTANCE = "FACTORY_INSTANCE"  # an instance's entry (inventory.Entry, as JSON) on its own environment in the record
SEEN = "FACTORY_INSTANCE_SEEN"  # when its deployer last checked in (ISO, UTC): written by the deployer every tick


class Record(Protocol):
    """Where a product's rollouts are kept and asked for (docs/designs/deployments.md §4). `can` holds what it does
    besides being read (CAPABILITIES); a record that can do neither is read only: its product deploys some other
    way."""

    can: frozenset[str]

    def rollouts(self, root: Path, record_name: str, until: Until = None) -> list[Rollout]: ...

    def rollout(self, root: Path, record_name: str, rollout_id: str) -> Rollout | None:
        """One rollout of the environment by its id (what `request` returned), however many came after it; None when
        the record has none such there."""
        ...

    def request(self, root: Path, record_name: str, version: str, rollback: bool, by: str,
                wait: bool = False) -> dict[str, str]: ...  # wait: a rollout's, for a deploy already running to end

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

    def rollouts(self, root: Path, record_name: str, until: Until = None) -> list[Rollout]:
        return github_deployments(root, record_name, until)

    def rollout(self, root: Path, record_name: str, rollout_id: str) -> Rollout | None:
        if not rollout_id.isdigit():
            return None
        try:
            d = gh.api(root, f"repos/{{owner}}/{{repo}}/deployments/{rollout_id}") or {}
        except gh.GhError as e:
            if gh.missing(e):
                return None
            raise
        if d.get("environment") != record_name:
            return None
        statuses = gh.api(root, f"repos/{{owner}}/{{repo}}/deployments/{rollout_id}/statuses?per_page=100") or []
        return rollout_of(d, statuses, pr_of(str(root), str(d.get("sha", ""))))

    def request(self, root: Path, record_name: str, version: str, rollback: bool, by: str,
                wait: bool = False) -> dict[str, str]:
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
        found = atonce.run(lambda n: self.entry(root, n), names, atonce.machine().remote)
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
    """The factory engine's own deploys as rollouts, newest first: the record of the factory's release (D-4, D-35). A
    request starts `factory engine upgrade` of that commit from the deploy source (enginedeploy.py), the same deploy a
    person's button starts, so delivery control ships the engine like any product: its gate, its soak, one rollout at
    a time, what failed held, a rollback by asking for an older release. Each deploy is a rollout with the deploy's id;
    it is `deployed` while its commit is the build that runs, `superseded` once another replaced it, `failed` when its
    upgrade failed or never said how it ended. Builds that no deploy started (a person's own `factory engine upgrade`)
    are rollouts too, so what runs is always known. The engine is one instance on the machine it runs on, and it has no
    pause: a deploy a person doesn't want is a gate set to ask."""

    name: str = "factory-engine"
    can: frozenset[str] = frozenset({"request", "address"})

    def request(self, root: Path, record_name: str, version: str, rollback: bool, by: str,
                wait: bool = False) -> dict[str, str]:
        """Start the deploy of `version`; the deploy's id is the rollout's. With `wait` (a rollout's request, whose
        activity beats meanwhile), one that runs now is waited for until it ends; else it is refused at once.
        enginedeploy.DeployError says why it could not."""
        from .. import engine as install
        from .. import enginedeploy

        run = enginedeploy.start(install.state_dir(), version, wait=wait)
        return {"id": run.deploy_id, "commit": run.commit, "url": ""}

    def paused(self, root: Path, record_name: str) -> str | None:
        return None

    def set_paused(self, root: Path, record_name: str, reason: str | None) -> None:
        raise NotImplementedError("the engine has no pause: set its release gate to ask")

    def entries(self, root: Path, environment: str) -> list[Entry]:
        """The engine is one instance, on the machine it runs on, at the Desk's own address (where its health answers):
        computed, never stored."""
        from .. import engine as install

        here = install.machine_id()
        return [Entry(environment, "engine", Place("machine", {"machine": here}), url=install.desk_url(), holder=here,
                      generation=1, seen=datetime.now(timezone.utc).isoformat())]  # it answers: it is what reads this

    def entry(self, root: Path, record_name: str) -> Entry | None:
        env, _, name = record_name.partition("/")
        return next((e for e in self.entries(root, env) if e.instance == name), None)

    def put(self, root: Path, entry: Entry) -> None:
        raise NotImplementedError("the engine runs where it is installed: factory engine install")

    def rollout(self, root: Path, record_name: str, rollout_id: str) -> Rollout | None:
        """A deploy by its id, read as `rollouts` reads it: only the deploys after it are read to tell whether it is
        still what runs, never the whole history."""
        from .. import engine as install
        from .. import enginedeploy

        state = install.state_dir()
        run = enginedeploy.read(state, rollout_id)
        if run is None:
            return None
        outcome = "running" if run.state == "running" else "failed"
        if run.state == "done":
            current = install.current_build()
            try:
                running_commit = install.build_commit(current) if current else None
            except OSError:
                running_commit = None
            newer = (enginedeploy.read(state, i) for i in enginedeploy.ids(state) if i > rollout_id)
            again = any(r is not None and r.state == "done" and r.commit == running_commit for r in newer)
            outcome = "deployed" if run.commit == running_commit and not again else "superseded"
        return self._rollout(root, state, run, outcome)

    def _rollout(self, root: Path, state: Path, run: Any, outcome: str) -> Rollout:
        from .. import enginedeploy

        try:
            ended = datetime.fromtimestamp((enginedeploy.folder(state) / f"{run.deploy_id}.log").stat().st_mtime,
                                           timezone.utc).isoformat()
        except OSError:
            ended = run.started_at
        pr = pr_of(str(root), run.commit) if run.commit else None
        return Rollout(version=run.commit, started=run.started_at, outcome=outcome,
                       ended=None if outcome == "running" else ended, says=run.says, id=run.deploy_id,
                       pr=pr[0] if pr else None, title=pr[1] if pr else "")

    def rollouts(self, root: Path, record_name: str, until: Until = None) -> list[Rollout]:
        from .. import engine as install
        from .. import enginedeploy

        state = install.state_dir()
        current = install.current_build()
        try:
            running_commit = install.build_commit(current) if current else None
        except OSError:
            running_commit = None
        # The builds are read before the deploys: a deploy writes its log and meta before its upgrade makes the build,
        # so a build listed here has its deploy read below. The other way round, a deploy starting during the read
        # showed its build a second time, as one no deploy started.
        builds: list[tuple[str, str, str]] = []
        for build in install.installed_builds():
            try:
                builds.append((build, install.build_commit(build), datetime.fromtimestamp(
                    (install.BUILDS / build).stat().st_mtime, timezone.utc).isoformat()))
            except OSError:
                continue
        out: list[Rollout] = []
        seen: set[str] = set()
        deployed = False
        stopped = False
        for deploy_id in enginedeploy.ids(state):  # newest first, each read only when the read still needs it
            if until is not None and until(out):
                stopped = True
                break
            run = enginedeploy.read(state, deploy_id)
            if run is None:
                continue
            seen.add(run.commit)
            if run.state == "done":
                outcome = "deployed" if not deployed and run.commit == running_commit else "superseded"
                deployed = deployed or outcome == "deployed"
            else:
                outcome = "running" if run.state == "running" else "failed"
            out.append(self._rollout(root, state, run, outcome))
        read_back_to = min((datetime.fromisoformat(r.started) for r in out), default=None) if stopped else None
        for build, commit, made in builds:  # builds no deploy of ours started: still what runs, or ran
            if commit in seen:
                continue
            if read_back_to is not None and build != current and datetime.fromisoformat(made) < read_back_to:
                continue  # older than the deploys read: its deploy may be one not read, so it is not said as none
            outcome = "deployed" if build == current and not deployed else "superseded"
            deployed = deployed or outcome == "deployed"
            out.append(Rollout(version=commit, started=made, ended=made, outcome=outcome,
                               says=f"engine build {build}", id=build))
        return sorted(out, key=lambda r: r.started, reverse=True)


RECORDS: dict[str, Record] = {"github-deployments": GitHubDeployments(), "factory-engine": EngineBuilds()}
