"""A project's `[merge]` and `[ci]`, as the policy the decision reads."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import TypedDict

from .. import config as config_mod
from .. import runner
from ..config import Config
from .decide import Policy, Review, glob_regex


def heading_review(heading: str) -> Review:
    """A body passes when it has `heading` on a line of its own, followed by something."""
    level = len(heading) - len(heading.lstrip("#"))  # `##` is 2: a deeper heading stays inside the block

    def check(body: str, author: str) -> tuple[bool, str]:
        lines = [line.rstrip() for line in body.splitlines()]
        for i, line in enumerate(lines):
            if line.strip().lower() == heading.strip().lower():
                section = []  # the block ends at the next heading of its own level or a higher one
                for rest in lines[i + 1:]:
                    mark = len(rest) - len(rest.lstrip("#"))
                    if 0 < mark <= max(level, 1) and rest[mark:mark + 1] in (" ", "\t"):
                        break
                    section.append(rest)
                if any(r.strip() for r in section):
                    return True, ""
                return False, f"the `{heading}` block in the PR body is empty"
        return False, f"add a `{heading}` block to the PR body"
    return check


def command_review(command: str, cwd: Path) -> Review:
    """A body passes when the project's command, given the body on stdin, exits 0; its output says what is missing."""
    def check(body: str, author: str) -> tuple[bool, str]:
        import os
        try:
            done = subprocess.run(command, shell=True, cwd=cwd, input=body, capture_output=True, text=True,
                                  timeout=runner.liveness_bound(),
                                  env={**os.environ, "MERGE_AUTHOR": author})
        except subprocess.TimeoutExpired as e:
            return False, f"the review command went unanswered for {e.timeout:g} s (heartbeat_timeout_seconds)"
        return done.returncode == 0, (done.stdout or done.stderr).strip()[:400]
    return check


def command_hold(command: str, cwd: Path):
    """The project's word on a red CI that its CI system handles: the command is given the head (env MERGE_HEAD). Exit 0:
    the CI system is re-running it, wait; exit 2: it is the CI system's, not the code's, and it is not re-running it;
    anything else (or no answer in time): no word, the red stands. Its last line of output says why."""
    def hold(head: str) -> tuple[bool, str] | None:
        import os
        try:
            done = subprocess.run(command, shell=True, cwd=cwd, capture_output=True, text=True,
                                  timeout=runner.liveness_bound(), env={**os.environ, "MERGE_HEAD": head})
        except subprocess.TimeoutExpired:
            return None
        said = (done.stdout or "").strip().splitlines()
        words = said[-1] if said else "the CI system has it"
        return {0: (True, words), 2: (False, words)}.get(done.returncode)
    return hold


class CiFields(TypedDict):
    gate_check: str
    non_gating: tuple[str, ...]


def ci_fields(cfg: Config) -> CiFields:
    """The fields of the policy that CI's verdict on a commit depends on (`checks.judge`, `deploy_releases.ci`), from
    `[ci]`: the one mapping of them. `policy` builds on it, and the engine's rescue has the deploy source's own code run
    it for a repo the running build refuses (`install.READS_CODE`), so the two never judge CI by different policies."""
    return CiFields(gate_check=cfg.ci.gate, non_gating=tuple(cfg.ci.plumbing))


def policy(cfg: Config) -> Policy:
    m = cfg.merge
    review = command_review(m.review_check, cfg.root) if m.review_check else heading_review(m.review_block) if m.review_block else None
    return Policy(**ci_fields(cfg), hold_label=m.hold_label,
                  docs_only=tuple(glob_regex(g) for g in m.docs_only),
                  protected=tuple(glob_regex(g) for p in config_mod.protected_paths(cfg) for g in (p, f"{p}/**")),
                  light_check=m.light_check, review=review, review_exempt=tuple(m.review_exempt))
