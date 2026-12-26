"""The engine's rescue: a repo merged ahead of the engine is one this build refuses, so delivery cannot say what to
ship, though the deploy source's code can. `judge` ships the deploy source's newest commit whose checks passed by the
repo's own CI gate, or says the one reason it does not (`Reason`). The reason is the delivery feed's message (the feed's
result, which every face reads); `explain` puts it on the finding that says the engine is older. Nothing here is
silent: every exit is a reason."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

from engine import schedules
from engine.factory import deploy_releases, enginedeploy, enginesource, install, merge_settings
from engine.settings import EngineSettings


class Reason(StrEnum):
    LEVEL = "level"
    SOURCE = "source"
    REPO = "repo"
    NOHEAD = "nohead"
    CURRENT = "current"
    GATE = "gate"
    GITHUB = "github"
    UNPASSED = "unpassed"
    TRIED = "tried"
    HISTORY = "history"
    BUSY = "busy"
    SHIPPING = "shipping"


@dataclass(frozen=True)
class Verdict:
    reason: Reason
    commit: str = ""  # the commit the reason is about, when it has one
    detail: str = ""  # the reason in words, with the facts it rests on

    @property
    def line(self) -> str:
        """The feed's sentence: empty only when nothing is ahead of the engine."""
        return "" if self.reason is Reason.LEVEL else f"engine rescue {self.reason.value}: {self.detail}"


def judge(settings: EngineSettings) -> Verdict:
    """Decide, and start the deploy when it ships. One pass, from facts. A cause it knows is a `Reason`; anything else
    is the feed's own failure, recorded by the feed, never swallowed."""
    if not schedules.desired(settings).unreadable:
        return Verdict(Reason.LEVEL, detail="every repo reads: nothing is ahead of the engine")
    try:
        source = install.deploy_source()
        source.refresh()  # a repo refused because it is ahead is only seen as such by a source that has the newer code
    except enginesource.SourceError as e:
        return Verdict(Reason.SOURCE, detail=f"the deploy source could not be fetched: {str(e)[:300]}")
    want = schedules.desired(settings)  # judged again against what the source has now (a read is kept per source commit)
    behind = sorted(project for project, problem in want.unreadable.values() if problem.kind == schedules.BEHIND)
    if not behind:
        return Verdict(Reason.REPO, detail="the deploy source's code refuses the repo too: its own settings are at fault")
    head, build = source.head(), install.current_build()
    running = install.build_commit(build) if build else None
    if head is None:
        return Verdict(Reason.NOHEAD, detail="the deploy source has no commit")
    if head == running:
        return Verdict(Reason.CURRENT, head, f"the engine runs the deploy source's newest commit {head[:7]}")
    own = schedules.read_committed(source.root)  # the source's own settings: kept per commit, read by its code when this build can't
    policy = _policy(own)
    if isinstance(policy, str):
        return Verdict(Reason.GATE, detail=f"the deploy source's own CI settings cannot be read: {policy}")
    gate, plumbing = policy.gate_check, policy.non_gating
    try:
        found = deploy_releases.merges(source.root, source.branch(), policy, running=(running,) if running else ())
    except Exception as e:  # noqa: BLE001 — GitHub unreachable or `gh` missing: said, and read again at the next read
        return Verdict(Reason.GITHUB, detail=f"GitHub could not be read: {str(e)[:300]}")
    passed = next((r.version for r in found if r.ci == deploy_releases.PASSED), None)  # down to what runs: never back
    if passed is None or passed == running:
        newest = ", ".join(f"{r.version[:7]} {r.ci}" for r in found[:3]) or "none"
        return Verdict(Reason.UNPASSED, detail=f"no commit past {(running or 'none')[:7]} has passed its checks "
                                               f"(gate {gate or 'every check'}, {len(plumbing)} plumbing; newest first: {newest})")
    tried = next((d for d in enginedeploy.newest(settings.state) if d.commit == passed), None)
    if tried is not None and tried.state == "running":  # the deploy goes as planned: nothing for a person yet
        return Verdict(Reason.BUSY, passed, f"a deploy of {passed[:7]} is under way ({tried.deploy_id})")
    if tried is not None:
        return Verdict(Reason.TRIED, passed, f"{passed[:7]} was already deployed once ({tried.deploy_id}, {tried.state}): "
                                             f"a person decides what comes of it")
    if running and enginesource.git(source.root, "merge-base", "--is-ancestor", running, passed).returncode:
        return Verdict(Reason.HISTORY, passed, f"the running commit {running[:7]} is not in {passed[:7]}'s history")
    try:
        run = enginedeploy.start(settings.state, passed)
    except enginedeploy.DeployError as e:
        return Verdict(Reason.BUSY, passed, f"a deploy of {passed[:7]} cannot start: {str(e)[:300]}")
    from engine import ops  # ops builds the snapshot with this module: imported here, as the file does for its other cycles

    ops.log_action(settings, "engine", "deploy", str(run.meta.get("source", "")), run.meta.get("commit"), passed)
    return Verdict(Reason.SHIPPING, passed,
                   f"{', '.join(behind)} is ahead of the engine: deploying {passed[:7]} ({run.deploy_id})")


def _policy(own: schedules.Committed) -> deploy_releases.Policy | str:
    """The policy CI's verdict is judged by, the one delivery compiles from the repo's settings (`merge_settings.policy`):
    from the settings when this build reads them, else from the fields the deploy source's code mapped them to
    (`merge_settings.ci_fields`, run by that code); else why it cannot be had (`gate`, never a default policy)."""
    if own.cfg is not None:
        return merge_settings.policy(own.cfg)
    if own.source_ci is None:
        return str(own.problem.detail if own.problem else "no read of its settings")
    if own.source_ci.ci is None:
        return own.source_ci.ci_problem or "the deploy source's code did not say them"
    try:  # through JSON a tuple is a list; a field this build's policy predates is said, never dropped
        return deploy_releases.Policy(**{k: tuple(v) if isinstance(v, list) else v for k, v in own.source_ci.ci.items()})
    except TypeError as e:
        return f"the deploy source's CI policy has a field this build cannot judge by: {e}"


def explain(problem: schedules.Problem | None, verdict: str) -> schedules.Problem | None:
    """An "engine behind" finding with the rescue's last verdict (`Verdict.line`, kept by the delivery feed apart from
    its news: `FeedResult.verdict`); any other finding, and no verdict, are unchanged."""
    if problem is None or problem.kind != schedules.BEHIND or not verdict:
        return problem
    return replace(problem, detail=f"{problem.detail} | {verdict}", fix=f"{problem.fix} Why it has not shipped: {verdict}")
