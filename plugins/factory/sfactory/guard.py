"""PreToolUse guard for an agent's work inside a factory run: refuse the few actions it must never take, whatever the
permission mode or allowlist says. The git and GitHub rules hold in unattended runs (the runner set FACTORY_RUN), which
fail closed (any error blocks). The full test suite (suite.py) is refused in any agent step, unattended or driven by a
chat that has the step open. A no-op in every other session, which the guard's own failure never stops.

Blocked: merging a PR (CLI, REST or GraphQL), pushing / force-pushing / deleting the default branch, pushing
HEAD from anything but a factory/* branch, write calls through `gh api`, repo and secret changes, `find -exec`.
Exit 2 with a reason blocks the tool call (Claude Code hook contract).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from . import suite

# git's global options may sit between `git` and the subcommand: `git -C dir push`, `git -c k=v push`.
GIT = r"\bgit(?:\s+(?:-C\s+\S+|-c\s+\S+|--git-dir[= ]\S+|--work-tree[= ]\S+|--no-pager|-P|--bare))*\s+"
GH = r"\bgh(?:\s+(?:-R\s+\S+|--repo[= ]\S+))*\s+"


def rules(default_branch: str) -> list[tuple[re.Pattern, str]]:
    b = re.escape(default_branch)
    return [
        (re.compile(GH + r"pr\s+merge\b"), "merging is the repo's gate's job, never a factory run's"),
        (re.compile(GH + r"api\b[^|;&]*(-X|--method)\s*['\"]?(POST|PUT|PATCH|DELETE)", re.I), "gh api is read-only in a factory run"),
        (re.compile(GH + r"api\b[^|;&]*/(merges?|pulls/\d+/merge)\b"), "merging is the repo's gate's job"),
        (re.compile(GH + r"api\s+graphql\b[^|;&]*(mutation|merge|automerge)", re.I), "gh api graphql is read-only in a factory run"),
        (re.compile(GH + r"(repo|secret|ruleset|variable|auth)\s"), "repo settings, secrets and auth are out of scope"),
        (re.compile(GIT + r"push\b[^|;&]*(\s--force\b|\s-f\b|\s--force-with-lease\b|\s--delete\b|\s-d\b|\s\+|\s--mirror\b|\s--all\b)"),
         "no force pushes, remote deletes or bulk pushes"),
        (re.compile(GIT + rf"push\b[^|;&]*(\s|:|/){b}(\s|$|[;&|])"), f"never push {default_branch}; open a PR"),
        (re.compile(GIT + r"push(\s+-u)?(\s+origin)?\s*($|[;&|])"), "push a named factory/* branch explicitly"),
        (re.compile(r"\bfind\b[^|;&]*\s-(exec|execdir|ok|okdir|delete)\b"), "find may only list files in a factory run"),
    ]


HEAD_PUSH = re.compile(GIT + r"push\b[^|;&]*\sHEAD(\s|$|[;&|])")


def check(command: str, default_branch: str, cwd: str | None = None) -> str | None:
    for rx, why in rules(default_branch):
        if rx.search(command):
            return why
    if HEAD_PUSH.search(command):
        branch = subprocess.run(
            ["git", "symbolic-ref", "--short", "-q", "HEAD"], cwd=cwd or None, capture_output=True, text=True
        ).stdout.strip()
        if not branch.startswith("factory/"):
            return f"HEAD is {branch or 'unknown'}, not a factory/* branch"
    return None


def _root(cwd: str) -> Path:
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=cwd or None, capture_output=True, text=True)
    return Path(top.stdout.strip() or cwd or ".")


def agent_step(event: dict) -> tuple[str, Path] | None:
    """(flow run id, the checkout) when this tool call is an agent's inside a flow run, else None. Only an agent's
    calls reach this hook: unattended, the run says so in its environment; a chat that drives a run has that run's
    agent step open."""
    if os.environ.get("FACTORY_RUN"):
        return os.environ.get("FACTORY_FLOW_RUN", ""), _root(event.get("cwd", ""))
    from . import runlog

    run = runlog.driven(event.get("session_id") or "")
    return (run.id, Path(run.root)) if run else None


def full_suite(event: dict, command: str) -> str | None:
    """Why an agent step may not run `command`, or None."""
    found = agent_step(event)
    if found is None:
        return None
    from . import config, gate

    run, root = found
    cfg = config.governing(root, run=run)  # the run's rules, not the ones the agent may be editing
    if command.strip() in cfg.agent_sandbox.must_run:  # the sandbox probe's own commands
        return None
    listed = [*gate.commands(cfg, None, every=True), *cfg.upgrade.deprecation_check]
    if not suite.full_run(command, listed):
        return None
    if os.environ.get("FACTORY_RUN"):
        return suite.REFUSED
    return (f"{suite.REFUSED}. This chat has an agent step of flow run {run} open: end the step, or end the run with "
            f"`factory sdlc run stop {run}`, and this chat runs what it likes again")


def main() -> int:
    unattended = bool(os.environ.get("FACTORY_RUN"))
    try:
        event = json.load(sys.stdin)
        if event.get("tool_name") not in ("Bash", "Monitor"):
            return 0
        command = (event.get("tool_input") or {}).get("command", "")
        why = check(command, os.environ.get("FACTORY_DEFAULT_BRANCH", "main"), event.get("cwd")) if unattended else None
        why = why or full_suite(event, command)
    except Exception as exc:
        if not unattended:
            return 0  # an ordinary session is never stopped by the guard's own failure
        print(f"factory guard: could not check the command ({exc}); blocked", file=sys.stderr)
        return 2
    if why:
        print(f"factory guard: blocked `{command[:120]}` — {why}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
