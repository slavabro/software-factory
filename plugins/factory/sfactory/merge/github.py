"""The lane's forge on GitHub, over `gh` in a checkout (sfactory/gh.py, the one way factory code reaches GitHub)."""

from __future__ import annotations

import calendar
import subprocess
import time
from pathlib import Path
from urllib.parse import quote

from .. import gh, runner
from .checks import State, judge
from .decide import Policy, standing
from .forge import ForgeError
from .model import FAILED_CONCLUSIONS, WORLD_CONCLUSIONS, BaseCi, Check, PullRequest

PR_FIELDS = ("number,title,url,state,isDraft,isCrossRepository,headRefName,headRefOid,baseRefName,body,author,labels,"
             "statusCheckRollup,updatedAt,mergeCommit")
# source: `gh event listen --help`: pull requests on github.com only, not GitHub Enterprise Server or GHE.com
LISTENED = "https://github.com/"
PR_EVENTS = tuple(f"com.github.pull_request.{change}.v1"  # its checks finishing, merged or closed, pushed to
                  for change in ("check_suite.status.changed", "state.changed", "head.changed"))
REPO = "repos/{owner}/{repo}"  # gh fills it in from the checkout's remote


def _epoch(stamp: str) -> float:
    try:
        return float(calendar.timegm(time.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")))
    except (TypeError, ValueError):
        return 0.0


def _check(raw: dict) -> Check:
    """A check run, as a pull request's rollup (camelCase) or a commit's check-runs list (snake_case) gives it."""
    return Check(name=raw["name"], completed=(raw.get("status") or "").upper() == "COMPLETED",
                 conclusion=(raw.get("conclusion") or "").lower(), started=raw.get("startedAt") or raw.get("started_at") or "",
                 url=raw.get("detailsUrl") or raw.get("html_url") or "")


class GitHubForge:
    def __init__(self, root: Path, runner: gh.Run | None = None, policy: Policy = Policy()) -> None:
        self.root, self.runner, self.policy = root, runner, policy

    def _run(self, *args: str):
        """`gh <args>` whose answer is JSON."""
        try:
            return gh.run(self.root, *args, runner=self.runner)
        except gh.GhError as e:
            raise ForgeError(str(e)) from None

    def _api(self, path: str, *flags: str, **kw):
        try:
            return gh.api(self.root, *flags, path, run_=self.runner, **kw)
        except gh.GhError as e:
            raise ForgeError(str(e)) from None

    def _text(self, *args: str) -> tuple[bool, str]:
        """`gh <args>` whose answer is not JSON: (it worked, what it said)."""
        try:
            done = gh.call(self.root, *args, runner=self.runner)
        except (OSError, subprocess.TimeoutExpired) as e:
            return False, str(e)
        return done.returncode == 0, (done.stderr or done.stdout or "").strip()

    def pull_request(self, number: int) -> PullRequest:
        raw = self._run("pr", "view", str(number), "--json", PR_FIELDS)
        if not isinstance(raw, dict):
            raise ForgeError(f"no pull request #{number}")
        return PullRequest(
            number=raw["number"], title=raw.get("title", ""), url=raw.get("url", ""), state=raw.get("state", "OPEN"),
            draft=bool(raw.get("isDraft")),
            head=raw.get("headRefOid", ""), base=raw.get("baseRefName", ""), branch=raw.get("headRefName", ""),
            body=raw.get("body") or "", author=(raw.get("author") or {}).get("login", ""),
            labels=tuple(label.get("name", "") for label in raw.get("labels") or []),
            cross_repo=bool(raw.get("isCrossRepository")), updated=_epoch(raw.get("updatedAt", "")),
            merge_commit=(raw.get("mergeCommit") or {}).get("oid", ""),
            checks=tuple(_check(c) for c in raw.get("statusCheckRollup") or [] if c.get("name")))

    def files(self, number: int) -> tuple[str, ...]:
        pages = self._api(f"{REPO}/pulls/{number}/files?per_page=100", "--paginate", "--slurp")
        # a file moved out of a folder is a change to that folder too: the old name counts beside the new
        return tuple(dict.fromkeys(n for page in pages or [] for f in page
                                   for n in (f["filename"], f.get("previous_filename")) if n))

    def base_ci(self, base: str) -> BaseCi:
        """The newest of the base's commits CI has a verdict on, judged by the one verdict (checks.judge): red names
        its first failed check. One CI still runs on, skipped, or whose every red check the world ended (cancelled,
        timed out: a newer push replaced it, or a person stopped it) says nothing of the code, and the one before it
        is read: the base's commits are paged down to the first with a verdict."""
        try:
            for page in gh.pages(self.root, f"{REPO}/commits?sha={quote(base, safe='')}", run_=self.runner):
                for commit in page:  # newest first, down to the first CI has a verdict on
                    found = self.commit_checks(commit["sha"])
                    seen = judge(found, self.policy)
                    if seen.state is State.RED:
                        return BaseCi(red=True, url=next((c.url for c in standing(found) if self.policy.gating(c.name)
                                                          and c.conclusion in FAILED_CONCLUSIONS), ""))
                    if seen.state is State.PASSED:
                        return BaseCi(red=False)
        except gh.GhError as e:
            raise ForgeError(str(e)) from None
        return BaseCi(red=False)

    def pushed(self, branch: str) -> str | None:
        try:
            ref = self._api(f"{REPO}/git/ref/heads/{quote(branch, safe='/')}")
        except ForgeError:
            return None  # a fork's branch, or gone: nothing to compare with
        return (ref or {}).get("object", {}).get("sha") if isinstance(ref, dict) else None

    def comment(self, number: int, body: str) -> None:
        self._text("pr", "comment", str(number), "--body", body)

    def set_label(self, number: int, label: str, on: bool) -> None:
        if on:  # a repository with no such label gets it; one that has it refuses, which is the answer wanted
            self._text("label", "create", label, "--description", "set by the factory", "--color", "BFD4F2")
        ok, said = self._text("pr", "edit", str(number), "--add-label" if on else "--remove-label", label)
        if not ok:
            raise ForgeError(f"could not {'put' if on else 'take'} the `{label}` label {'on' if on else 'off'} #{number}: {said[:200]}")

    def delete_branch(self, branch: str) -> str:
        try:
            self._api(f"{REPO}/git/refs/heads/{quote(branch, safe='/')}", method="DELETE")
        except ForgeError as e:
            return f"the remote branch stays ({e})"
        try:  # -d, not -D: commits that never reached the PR stay
            argv = ["git", "branch", "-d", branch]
            done = (self.runner(argv, cwd=self.root, capture_output=True, text=True, stdin=subprocess.DEVNULL)
                    if self.runner else runner.outside(argv, cwd=self.root))
            ok = done.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            ok = False
        return "branch deleted" if ok else "remote branch deleted; local branch kept (held by a worktree or unmerged)"

    def _rerun(self, head: str, conclusions: frozenset[str]) -> bool:
        runs = gh.every(lambda limit: self._run("run", "list", "--commit", head, "--limit", str(limit), "--json",
                                                    "databaseId,conclusion,status") or [])
        asked = False
        for r in runs or []:
            if r.get("status") == "completed" and r.get("conclusion") in conclusions:
                asked |= self._text("run", "rerun", str(r["databaseId"]), "--failed")[0]
        return asked

    def rerun_world_failures(self, head: str) -> bool:
        return self._rerun(head, WORLD_CONCLUSIONS)

    def rerun_failed(self, head: str) -> bool:
        return self._rerun(head, FAILED_CONCLUSIONS)

    def reran(self, head: str) -> frozenset[str] | None:
        runs = gh.every(lambda limit: self._run("run", "list", "--commit", head, "--limit", str(limit), "--json",
                                                    "databaseId,attempt,status") or [])
        again = [r for r in runs or [] if int(r.get("attempt") or 1) > 1]
        if any(r.get("status") != "completed" for r in again):
            return None
        ended = {str((self._run("run", "view", str(r["databaseId"]), "--attempt", str(n), "--json", "conclusion")
                      or {}).get("conclusion") or "").lower()
                 for r in again for n in range(1, int(r["attempt"]))}  # each attempt CI ran again: how it had ended
        return frozenset(ended - {""})

    def listen(self, url: str) -> list[str] | None:
        if not url.startswith(LISTENED):
            return None
        return ["gh", "event", "listen", "--resource", url, "--follow", "--event", ",".join(PR_EVENTS)]

    def commit_checks(self, sha: str) -> tuple[Check, ...]:
        try:  # each run's latest attempt, every one
            found = gh.api_all(self.root, f"{REPO}/commits/{sha}/check-runs", "check_runs", run_=self.runner)
        except gh.GhError as e:
            raise ForgeError(str(e)) from None
        return tuple(_check(r) for r in found if r.get("name"))

    def labelled(self, label: str) -> tuple[int, ...]:
        raw = gh.every(lambda limit: self._run("pr", "list", "--label", label, "--state", "open", "--json", "number",
                                                   "--limit", str(limit)) or [])
        return tuple(sorted(int(r["number"]) for r in raw or []))
