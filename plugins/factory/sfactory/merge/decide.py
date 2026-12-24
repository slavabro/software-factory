"""The verdict: a pure function of a snapshot and the project's policy. No I/O, no clock but the `now` it is given."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from fnmatch import fnmatchcase

from .model import FAILED_CONCLUSIONS, WORLD_CONCLUSIONS, Check, Gate, PullRequest, Snapshot, Verdict

DOCS_SETTLE_SECONDS = 300  # a docs-only PR with no checks at all must be this old, so CI isn't simply late to appear

Review = Callable[[str, str], tuple[bool, str]]  # (the PR's body, its author) -> (ok, what is missing)


def glob_regex(pattern: str) -> re.Pattern[str]:
    """A path glob as a regex, as CI path filters mean it: `**` crosses `/`, `*` does not."""
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        elif pattern[i] == "*":
            out, i = out + "[^/]*", i + 1
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return re.compile(f"^{out}$")


@dataclass(frozen=True)
class Policy:
    """What a project says (`[merge]`), already compiled; the gate check's name is `[ci] gate`."""
    gate_check: str = ""  # the check the merge waits for; "" means every check must pass and none is singled out
    hold_label: str = "hold"
    docs_only: tuple[re.Pattern[str], ...] = ()
    protected: tuple[re.Pattern[str], ...] = ()  # the project's rules (skills, config, flows): a change to one is never docs-only
    risky: tuple[re.Pattern[str], ...] = ()
    light_check: str = ""  # a check whose success says "no review block needed" (a change of settings only)
    review: Review | None = None  # None: a pull request needs no review block
    review_exempt: tuple[str, ...] = ()  # authors whose pull requests need none (a dependency bot)
    non_gating: tuple[str, ...] = ()  # globs of the checks that never decide (CI's own plumbing)

    def gating(self, name: str) -> bool:
        """A check decides unless it only runs CI itself: a plumbing glob names a check, or a workflow, whose checks
        are shown as `<workflow> / <job>`."""
        workflow = name.split(" / ", 1)[0]
        return not any(fnmatchcase(name, glob) or fnmatchcase(workflow, glob) for glob in self.non_gating)

    def is_docs_only(self, paths: tuple[str, ...] | list[str]) -> bool:
        if any(p.match(path) for p in self.protected for path in paths):
            return False  # what judges the work is code to the gate, whatever `docs_only` says of its folder
        return bool(paths) and all(any(p.match(path) for p in self.docs_only) for path in paths)


def short(sha: str) -> str:
    return sha[:7]


def standing(checks: tuple[Check, ...] | list[Check]) -> list[Check]:
    """Each check once, as it stands over all its runs on one commit: the one rule every reader of CI judges by (the
    lane's candidate, the default branch's state, a release). A commit is tested more than once (as the lane's
    candidate, again once the default branch moves to it, on a re-run), so a check is its newest finished run when that
    passed; else a run of it that still goes; else its newest finished run, failed. A pass stands while the same commit
    is tested again, a later failure is never hidden by an earlier pass, and a failure being run again is going."""
    runs: dict[str, list[Check]] = {}
    for c in checks:
        runs.setdefault(c.name, []).append(c)
    out = []
    for mine in runs.values():
        newest = max((c for c in mine if c.completed), key=lambda c: c.started, default=None)
        going = next((c for c in mine if not c.completed), None)
        passed = newest is not None and newest.conclusion not in FAILED_CONCLUSIONS
        out.append(newest if passed or going is None else going)  # type: ignore[arg-type]
    return out


def gate_green(checks: tuple[Check, ...] | list[Check], policy: Policy) -> bool:
    """The gate check stands passed with a success; with no gate named, there is at least one check (a push CI has not
    seen yet has none)."""
    if not policy.gate_check:
        return bool(checks)
    return any(c.name == policy.gate_check and c.conclusion == "success" for c in standing(checks))


def world_failed(checks: tuple[Check, ...] | list[Check], policy: Policy = Policy()) -> bool:
    """Some gating check is red, and every red one ended the way the world ends a job, never `failure`. The gate over
    the rest is their consequence, not a cause, so it is not counted."""
    red = [c.conclusion for c in standing(checks) if policy.gating(c.name) and c.name != policy.gate_check
           and c.conclusion in FAILED_CONCLUSIONS]
    return bool(red) and all(r in WORLD_CONCLUSIONS for r in red)


def ci_words(checks: tuple[Check, ...] | list[Check], policy: Policy = Policy()) -> tuple[str, list[str], list[str]]:
    """(summary, failed names, pending names) over every gating check on the head, each as it stands (`standing`)."""
    checks = [c for c in standing(checks) if policy.gating(c.name)]
    failed = sorted({c.name for c in checks if c.conclusion in FAILED_CONCLUSIONS})
    pending = sorted({c.name for c in checks if not c.completed})
    if not checks:
        return "no checks yet", failed, pending
    if failed:
        return f"failed: {', '.join(failed)}", failed, pending
    if pending:
        return f"running ({len(checks) - len(pending)}/{len(checks)} finished)", failed, pending
    return f"passed ({len(checks)}/{len(checks)})", failed, pending


def _review(pr: PullRequest, docs_only: bool, policy: Policy) -> tuple[Check | None, bool, str | None]:
    """(the settings-only check, whether it passed, what the review block lacks: None when nothing is missing)."""
    light_seen = next((c for c in pr.checks if policy.light_check and c.name == policy.light_check), None)
    light = bool(light_seen) and light_seen.conclusion == "success"
    if policy.review is None or docs_only or light or pr.author in policy.review_exempt:
        return light_seen, light, None
    ok, message = policy.review(pr.body, pr.author)
    return light_seen, light, None if ok else message


def permits(pr: PullRequest, files: tuple[str, ...], policy: Policy) -> tuple[Verdict, str] | None:
    """Whether the rules a person or the project set let the pull request land, apart from its checks, its conflicts
    and its base, which the lane judges on the commit it tests: None when they do, else (the verdict, why). The gate
    (`decide`) and the lane ask the same rules, so may-this-land has one owner."""
    if pr.state != "OPEN":
        return Verdict.WAIT, f"the pull request is {pr.state.lower()}"
    if pr.draft:
        return Verdict.WAIT, "the pull request is a draft"
    if policy.hold_label in pr.labels:
        return Verdict.ASK, f"labelled '{policy.hold_label}': a person releases it"
    missing = _review(pr, policy.is_docs_only(files), policy)[2]
    if missing is not None:
        return Verdict.FIX, f"no review block in the PR body: {missing}"
    return None


def decide(snap: Snapshot, policy: Policy, now: float, fixes_base: bool = False) -> Gate:
    """The verdict from what the forge says. `fixes_base`: this PR repairs a red default branch, so it may land on it."""
    pr = snap.pr
    g = Gate(pr=pr.number, verdict=Verdict.WAIT, title=pr.title, url=pr.url, branch=pr.branch, head=pr.head,
             docs_only=policy.is_docs_only(snap.files), fork=pr.cross_repo)
    g.risky = sorted({f for f in snap.files if any(p.search(f) for p in policy.risky)})
    if g.risky:
        g.notes.append("touches " + ", ".join(g.risky[:4]) + (" …" if len(g.risky) > 4 else "") + ": deploy is watched")
    checks = [c for c in pr.checks if c.name]
    g.ci, failed, pending = ci_words(checks, policy)
    g.settled = not pending
    base = pr.base

    def wait(reason: str, retry: bool = True) -> Gate:
        g.verdict, g.retry = Verdict.WAIT, retry
        g.reasons.append(reason)
        return g

    def fix(reason: str, what: str) -> Gate:
        g.verdict, g.fix = Verdict.FIX, what
        g.reasons.append(reason)
        return g

    if pr.state != "OPEN":
        return wait(f"PR is {pr.state.lower()}", retry=False)
    if pr.draft:
        return wait("draft", retry=False)
    if policy.hold_label in pr.labels:
        g.verdict = Verdict.ASK
        g.ask.append(f"labelled '{policy.hold_label}': a person releases it")
        return g
    if snap.pushed and snap.pushed != pr.head:  # a push the forge has not filed on the PR yet: its checks are older
        return wait(f"the forge has not yet put the push ({short(snap.pushed)}) on the PR")
    if pr.mergeable == "CONFLICTING":  # the one FIX a flow may route (a failed branch update may be auth or network)
        g.outcome = "conflict"
        return fix(f"merge conflict with {base}",
                   f"Merge origin/{base} into the branch, resolve the conflicts, push.")
    light_seen, light, missing = _review(pr, g.docs_only, policy)
    if light:
        g.notes.append("settings-only change: no review block needed")
    if missing is not None:
        if (light_seen is None or not light_seen.completed) and pending and policy.light_check:
            return wait("CI has not yet said whether this is a settings-only change")
        return fix("no review block in the PR body", missing)
    if failed:
        g.world = world_failed(checks, policy)  # only when red CI is why it is FIX: a conflict is never "the world"
        return fix(f"CI {g.ci}", "Read the failing job's log, fix on this branch, push.")
    if snap.behind.count and (snap.behind.capped or not policy.is_docs_only(snap.behind.paths)) and not g.docs_only:
        g.update = True
        return wait(f"{snap.behind.count} commit(s) behind {base} in code: bringing it current")
    if pr.mergeable != "MERGEABLE":
        return wait("the forge is still computing mergeability")
    if pending:
        return wait(f"CI {g.ci}")
    if not g.docs_only and not gate_green(checks, policy):
        return wait(f"no green '{policy.gate_check}' on {short(pr.head)} yet")
    if g.docs_only and not checks:
        if now - pr.updated < DOCS_SETTLE_SECONDS:
            return wait("docs-only PR: giving its checks a moment to appear")
        g.ci = "docs-only, no checks"
    if snap.base_ci.red and not fixes_base:
        return wait(f"{base}'s CI is red ({snap.base_ci.url}): land nothing on top of it "
                    "(a PR that repairs it lands with --fixes-base)", retry=False)
    if snap.base_ci.red:
        g.notes.append(f"{base}'s CI is red ({snap.base_ci.url}): landing as its fix")
    g.verdict = Verdict.MERGE
    return g


def render(g: Gate) -> str:
    lines = [f"GATE #{g.pr} {g.verdict}  {g.title}"]
    if g.ci:
        lines.append(f"   ci:    {g.ci}")
    lines += [f"   wait:  {r}" for r in (g.reasons if g.verdict is Verdict.WAIT else [])]
    lines += [f"   ask:   {r}" for r in g.ask]
    if g.fix:
        lines += [f"   why:   {r}" for r in g.reasons]
        lines.append(f"   fix:   {g.fix}")
    lines += [f"   note:  {n}" for n in g.notes]
    if g.url:
        lines.append(f"   {g.url}")
    return "\n".join(lines)
