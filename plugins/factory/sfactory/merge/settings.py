"""A project's `[merge]` and `[ci]`, as the policy the decision reads."""

from __future__ import annotations

import subprocess
from pathlib import Path

from ..config import Config
from .decide import Policy, Review, glob_regex


def heading_review(heading: str) -> Review:
    """A body passes when it has `heading` on a line of its own, followed by something."""
    def check(body: str, author: str) -> tuple[bool, str]:
        lines = [line.rstrip() for line in body.splitlines()]
        for i, line in enumerate(lines):
            if line.strip().lower() == heading.strip().lower():
                section = []  # the block ends at the next heading
                for rest in lines[i + 1:]:
                    if rest.lstrip().startswith("#"):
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
            done = subprocess.run(command, shell=True, cwd=cwd, input=body, capture_output=True, text=True, timeout=60,
                                  env={**os.environ, "MERGE_AUTHOR": author})
        except subprocess.TimeoutExpired:
            return False, "the review command took longer than 60 s"
        return done.returncode == 0, (done.stdout or done.stderr).strip()[:400]
    return check


def policy(cfg: Config) -> Policy:
    m = cfg.merge
    review = command_review(m.review_check, cfg.root) if m.review_check else heading_review(m.review_block) if m.review_block else None
    return Policy(gate_check=cfg.ci.gate, hold_label=m.hold_label,
                  docs_only=tuple(glob_regex(g) for g in m.docs_only), risky=tuple(glob_regex(g) for g in m.risky),
                  light_check=m.light_check, review=review, review_exempt=tuple(m.review_exempt),
                  non_gating=tuple(cfg.ci.plumbing))
