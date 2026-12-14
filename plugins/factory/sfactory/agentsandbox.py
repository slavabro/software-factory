"""The agent's isolation: confine what it can reach, then let it work freely inside. Standard library only.

Listing the commands an agent may run is a bet on what a model will type: every run finds one more. What an agent must
not do is short and known (merge, push to the default branch, change repo settings, read credentials, send data to a
stranger), and it is the operating system that can enforce it on whatever the agent runs, not a list of command names.
So an agent run is built in layers, each one a different kind of fact:

    1. the client's OS sandbox: writes only in the worktree, the run's folders and what `[agent.sandbox]` adds; network
       only to the listed domains; credential folders unreadable. Whatever the agent runs inside it is allowed.
    2. the deny list (`[agent] disallowed_tools`) and the guard hook: refused in every mode.
    3. the outward commands (gh, git push), which cannot run inside the sandbox, are allowed one by one: that list is the
       few things that leave the machine, and it does not grow with what the agent tries.
    4. no prompts: anything else is refused at once, never waited on.

`[agent] isolation = "sandbox"` is this; `"allowlist"` is for a client with no sandbox and keeps the command list as the
only fence. A format is one function from the config and the run's paths to the client's settings document, listed in
FORMATS, as agentresult's formats are.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

SETTINGS_NAME = "agent-settings.json"


def git_dirs(worktree: Path) -> list[str]:
    """The folders git writes to when the agent commits in a linked worktree: its own, and the main repo's shared ones
    (objects and refs live there), which are outside the worktree."""
    found: list[str] = []
    for flag in ("--git-dir", "--git-common-dir"):
        out = subprocess.run(["git", "rev-parse", "--path-format=absolute", flag], cwd=worktree, capture_output=True, text=True)
        if out.returncode == 0 and out.stdout.strip():
            found.append(out.stdout.strip())
    return list(dict.fromkeys(found))


def _claude(cfg: Any, worktree: Path, folders: list[str]) -> dict[str, Any]:
    """Claude Code's settings: the sandbox (docs: code.claude.com/docs/en/sandboxing) and no prompts."""
    box = cfg.agent_sandbox
    return {
        "sandbox": {
            "enabled": True,
            "failIfUnavailable": True,  # never silently run unconfined
            "autoAllowBashIfSandboxed": True,  # inside the box nothing needs a rule
            "allowUnsandboxedCommands": False,  # no model-chosen way out of the box
            "excludedCommands": list(box.excluded),
            "enableWeakerNetworkIsolation": box.tls_service,
            "filesystem": {"allowWrite": [*folders, *git_dirs(worktree), *box.write],
                           "denyRead": [str(Path(p).expanduser()) for p in box.hide]},
            "network": {"allowedDomains": [*box.domains, *box.extra_domains]},
        },
        "permissions": {"defaultMode": "dontAsk", "denyInsteadOfPrompting": True},
    }


FORMATS: dict[str, Callable[[Any, Path, list[str]], dict[str, Any]]] = {"claude": _claude}


def build(cfg: Any, worktree: Path, folders: list[str]) -> dict[str, Any] | None:
    """The settings document for a run, or None when the config keeps the command list as the only fence."""
    if cfg.agent_isolation != "sandbox":
        return None
    return FORMATS[cfg.agent_sandbox.format](cfg, worktree, folders)


def write(cfg: Any, worktree: Path, folders: list[str], where: Path) -> Path | None:
    """Write the run's settings to `where` / SETTINGS_NAME; the path, or None when there is no sandbox."""
    document = build(cfg, worktree, folders)
    if document is None:
        return None
    where.mkdir(parents=True, exist_ok=True)
    path = where / SETTINGS_NAME
    path.write_text(json.dumps(document, indent=2) + "\n")
    return path
