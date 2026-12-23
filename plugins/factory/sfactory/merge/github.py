"""The merge gate's forge on GitHub, over `gh` in a checkout (sfactory/gh.py, the one way factory code reaches GitHub)."""

from __future__ import annotations

import calendar
import json
import os
import subprocess
import time
from pathlib import Path
from urllib.parse import quote

from .. import gh
from .forge import ForgeError
from .model import FAILED_CONCLUSIONS, WORLD_CONCLUSIONS, BaseCi, Check, Compare, PullRequest

PR_FIELDS = ("number,title,url,state,isDraft,isCrossRepository,mergeable,headRefName,headRefOid,baseRefName,body,"
             "author,labels,statusCheckRollup,updatedAt,mergeCommit")
READ, WRITE = 60, 120  # seconds a read, and a merge or a branch update, may take (gh.run's default is for small reads)
BASE_COMMITS_LOOKED_AT = 5  # the base's newest commits searched for a finished run of the gate check
REPO = "repos/{owner}/{repo}"  # gh fills it in from the checkout's remote


def _epoch(stamp: str) -> float:
    try:
        return float(calendar.timegm(time.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")))
    except (TypeError, ValueError):
        return 0.0


def _check(raw: dict) -> Check:
    return Check(name=raw["name"], completed=(raw.get("status") or "").upper() == "COMPLETED",
                 conclusion=(raw.get("conclusion") or "").lower())


class GitHubForge:
    def __init__(self, root: Path, runner: gh.Run | None = None, gate_check: str = "") -> None:
        self.root, self.runner, self.gate_check = root, runner, gate_check

    def _run(self, *args: str):
        """`gh <args>` whose answer is JSON."""
        try:
            return gh.run(self.root, *args, runner=self.runner, timeout=READ)
        except gh.GhError as e:
            raise ForgeError(str(e)) from None

    def _api(self, path: str, *flags: str, timeout: int = READ, **kw):
        try:
            return gh.api(self.root, *flags, path, run_=self.runner, timeout=timeout, **kw)
        except gh.GhError as e:
            raise ForgeError(str(e)) from None

    def _text(self, *args: str, cwd: Path | None = None) -> tuple[bool, str]:
        """A command whose answer is not JSON: (it worked, what it said)."""
        env = dict(os.environ, GH_PROMPT_DISABLED="1", NO_COLOR="1")
        try:
            done = (self.runner or subprocess.run)(list(args), cwd=cwd or self.root, capture_output=True, text=True,
                                                   timeout=120, env=env, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired) as e:
            return False, str(e)
        return done.returncode == 0, (done.stderr or done.stdout or "").strip()

    def pull_request(self, number: int) -> PullRequest:
        raw = self._run("pr", "view", str(number), "--json", PR_FIELDS)
        if not isinstance(raw, dict):
            raise ForgeError(f"no pull request #{number}")
        return PullRequest(
            number=raw["number"], title=raw.get("title", ""), url=raw.get("url", ""), state=raw.get("state", "OPEN"),
            draft=bool(raw.get("isDraft")), mergeable=(raw.get("mergeable") or "UNKNOWN").upper(),
            head=raw.get("headRefOid", ""), base=raw.get("baseRefName", ""), branch=raw.get("headRefName", ""),
            body=raw.get("body") or "", author=(raw.get("author") or {}).get("login", ""),
            labels=tuple(label.get("name", "") for label in raw.get("labels") or []),
            cross_repo=bool(raw.get("isCrossRepository")), merge_commit=(raw.get("mergeCommit") or {}).get("oid", ""), updated=_epoch(raw.get("updatedAt", "")),
            checks=tuple(_check(c) for c in raw.get("statusCheckRollup") or [] if c.get("name")))

    def files(self, number: int) -> tuple[str, ...]:
        pages = self._api(f"{REPO}/pulls/{number}/files?per_page=100", "--paginate", "--slurp")
        # a file moved out of a folder is a change to that folder too: the old name counts beside the new
        return tuple(dict.fromkeys(n for page in pages or [] for f in page
                                   for n in (f["filename"], f.get("previous_filename")) if n))

    def compare(self, head: str, base: str) -> Compare:
        raw = self._api(f"{REPO}/compare/{head}...{base}") or {}
        files = raw.get("files") or []
        return Compare(count=raw.get("ahead_by", 0), paths=tuple(dict.fromkeys(n for f in files for n in (f["filename"], f.get("previous_filename")) if n)), capped=len(files) >= 300)

    def base_ci(self, base: str) -> BaseCi:
        if not self.gate_check:
            return BaseCi(red=False)
        commits = self._api(f"{REPO}/commits?sha={quote(base, safe='')}&per_page={BASE_COMMITS_LOOKED_AT}") or []
        for commit in commits:
            found = self._api(f"{REPO}/commits/{commit['sha']}/check-runs?check_name={quote(self.gate_check)}&per_page=10")
            runs = (found or {}).get("check_runs", [])  # only the gate check's own runs: never past a page of others
            done = next((r for r in runs if r.get("name") == self.gate_check and r.get("status") == "completed"), None)
            if done:
                return BaseCi(red=(done.get("conclusion") or "") in FAILED_CONCLUSIONS, url=done.get("html_url", ""))
        return BaseCi(red=False)

    def pushed(self, branch: str) -> str | None:
        try:
            ref = self._api(f"{REPO}/git/ref/heads/{quote(branch, safe='/')}")
        except ForgeError:
            return None  # a fork's branch, or gone: nothing to compare with
        return (ref or {}).get("object", {}).get("sha") if isinstance(ref, dict) else None

    def update_branch(self, number: int) -> str:
        ok, said = self._text("gh", "pr", "update-branch", str(number))
        return "" if ok else said[:200]

    def noted(self, number: int, marker: str) -> bool:
        raw = self._run("pr", "view", str(number), "--json", "comments") or {}
        return any(marker in (c.get("body") or "") for c in raw.get("comments", []))

    def comment(self, number: int, body: str) -> None:
        self._text("gh", "pr", "comment", str(number), "--body", body)

    def number_for(self, branch: str) -> int | None:
        raw = self._run("pr", "list", "--head", branch, "--state", "open", "--json", "number", "--limit", "1")
        return int(raw[0]["number"]) if isinstance(raw, list) and raw else None

    def set_label(self, number: int, label: str, on: bool) -> None:
        if on:  # a repository with no such label gets it; one that has it refuses, which is the answer wanted
            self._text("gh", "label", "create", label, "--description", "set by the factory", "--color", "BFD4F2")
        ok, said = self._text("gh", "pr", "edit", str(number), "--add-label" if on else "--remove-label", label)
        if not ok:
            raise ForgeError(f"could not {'put' if on else 'take'} the `{label}` label {'on' if on else 'off'} #{number}: {said[:200]}")

    def merge(self, number: int, head: str, method: str) -> str:
        done = self._api(f"{REPO}/pulls/{number}/merge", timeout=WRITE, method="PUT",
                         fields={"merge_method": method, "sha": head})
        sha = (done or {}).get("sha") if isinstance(done, dict) else None
        if not sha:
            raise ForgeError("the forge did not say which commit it made")
        return sha

    def delete_branch(self, branch: str) -> str:
        try:
            self._api(f"{REPO}/git/refs/heads/{quote(branch, safe='/')}", timeout=WRITE, method="DELETE")
        except ForgeError as e:
            return f"the remote branch stays ({e})"
        ok, _ = self._text("git", "branch", "-d", branch)  # -d, not -D: commits that never reached the PR stay
        return "branch deleted" if ok else "remote branch deleted; local branch kept (held by a worktree or unmerged)"

    def _rerun(self, head: str, conclusions: frozenset[str]) -> bool:
        runs = self._run("run", "list", "--commit", head, "--limit", "20", "--json", "databaseId,conclusion,status")
        asked = False
        for r in runs or []:
            if r.get("status") == "completed" and r.get("conclusion") in conclusions:
                asked |= self._text("gh", "run", "rerun", str(r["databaseId"]), "--failed")[0]
        return asked

    def rerun_world_failures(self, head: str) -> bool:
        return self._rerun(head, WORLD_CONCLUSIONS)

    def rerun_failed(self, head: str) -> bool:
        return self._rerun(head, FAILED_CONCLUSIONS)

    def commit_checks(self, sha: str) -> tuple[Check, ...]:
        found = self._api(f"{REPO}/commits/{sha}/check-runs?per_page=100") or {}  # the latest run of each check
        return tuple(_check({"name": r.get("name"), "status": r.get("status"), "conclusion": r.get("conclusion")})
                     for r in found.get("check_runs", []) if r.get("name"))

    def labelled(self, label: str) -> tuple[int, ...]:
        raw = self._run("pr", "list", "--label", label, "--state", "open", "--json", "number", "--limit", "100")
        return tuple(sorted(int(r["number"]) for r in raw or []))
