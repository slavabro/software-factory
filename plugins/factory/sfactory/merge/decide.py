"""The rules a pull request must meet to land, and how its checks read: pure functions of what the forge said and the
project's policy. No I/O."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from fnmatch import fnmatchcase

from .model import FAILED_CONCLUSIONS, WORLD_CONCLUSIONS, Check, PullRequest, Verdict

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
    and its base, which the lane judges on the commit it tests: None when they do, else (the verdict, why). The lane
    and `unasked` ask the same rules, so may-this-land has one owner."""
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
