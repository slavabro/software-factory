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
    4. no prompts: anything else is refused at once, never waited on. A session a person opens (`interactive`: Discuss) has
       the same box and the same denies; the person answers its prompts.

`[agent] isolation = "sandbox"` is this; `"allowlist"` is for a client with no sandbox and keeps the command list as the
only fence. A format is what one client needs, listed in FORMATS (as agentresult's formats are): how to write its settings
document from the config and the run's paths (`render`), how to check a document against the `Boundary` the config asks
for without running anything (`verify`), and its own weakened documents, one per way a box can be wrong (`weaken`), which
every format's tests must see `verify` refuse (tests/test_agentcheck.py). A new client is one more entry.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Collection
from dataclasses import dataclass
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


def _less(root: Path, rel: str, allowed: Collection[str]) -> list[str]:
    """`rel` (a rule, a file or a folder) without the `allowed` files: a folder that holds one is listed by what is in
    it, so the rest stays fenced; a folder not there yet fences nothing (the rules guard still sees what lands in it)."""
    if rel in allowed and not (root / rel).is_dir():
        return []
    if not any(a.startswith(rel.rstrip("/") + "/") for a in allowed):
        return [rel]
    if not (root / rel).is_dir():
        return [] if not (root / rel).exists() else [rel]
    return [kept for child in sorted((root / rel).iterdir()) for kept in _less(root, f"{rel.rstrip('/')}/{child.name}", allowed)]


def protected(cfg: Any, worktree: Path, edits_rules: bool = False, allowed: Collection[str] = ()) -> list[str]:
    """The project's rules as absolute paths in this worktree: what an agent step may not write (config.protected_paths).
    `allowed`: the rules files the run's approved design declares (designscope.allowed), which the step may write."""
    from . import lenses
    from .config import protected_paths

    here = worktree.resolve()  # the rule and the path git and the client see must be the same string (/var is /private/var)
    rules = [*protected_paths(cfg, edits_rules), *(lenses.judging_skills(cfg) if edits_rules else [])]
    rules = [kept for rel in rules for kept in _less(here, rel, allowed)] if allowed else rules
    # git itself runs outside the box and trusts its hooks and its config: they are the project's rules too
    git = [f"{d}/{name}" for d in git_dirs(worktree) for name in ("hooks", "config")]
    return list(dict.fromkeys([*(str(here / rel) for rel in rules), *git]))


def _claude(cfg: Any, worktree: Path, folders: list[str], edits_rules: bool = False,
            interactive: bool = False, allowed: Collection[str] = ()) -> dict[str, Any]:
    """Claude Code's settings: the sandbox (docs: code.claude.com/docs/en/sandboxing), no prompts (`interactive`: a
    person is there to answer them) and, unless `[agent] attribution` allows it, no AI attribution in its commits and
    pull requests (`attribution`: an empty string hides it). A flow step's session runs its subagents and commands in
    the foreground (`env`): one started in the background lets the step's turn end while it runs, and the client then
    returns the step's result without it (the review gate said done before any lens reported, 24 Dec); a person's own
    session keeps the client's default."""
    box = cfg.agent_sandbox
    rules = protected(cfg, worktree, edits_rules, allowed)
    return {
        "sandbox": {
            "enabled": True,
            "failIfUnavailable": True,  # never silently run unconfined
            "autoAllowBashIfSandboxed": True,  # inside the box nothing needs a rule
            "allowUnsandboxedCommands": False,  # no model-chosen way out of the box
            "excludedCommands": list(box.excluded),
            "enableWeakerNetworkIsolation": box.tls_service,
            "filesystem": {"allowWrite": [*folders, *git_dirs(worktree), *box.write],
                           "denyWrite": rules,  # a Bash command cannot rewrite the rules; the Edit tool is refused below
                           "denyRead": [str(Path(p).expanduser()) for p in box.hide]},
            "network": {"allowedDomains": [*box.domains, *box.extra_domains], "allowLocalBinding": box.local_binding},
        },
        "permissions": {**({} if interactive else {"defaultMode": "dontAsk", "denyInsteadOfPrompting": True}),
                        "deny": [rule for path in rules for rule in (f"Edit(/{path})", f"Edit(/{path}/**)")]},  # // = from the root
        **({} if cfg.agent_attribution else {"attribution": {"commit": "", "pr": ""}}),
        **({} if interactive else {"env": {"CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1"}}),
    }


@dataclass(frozen=True)
class Boundary:
    """What an agent run must be held to, whatever client runs it: the config's words, with no client's syntax."""
    writable: tuple[str, ...]  # the only folders it may write
    hidden: tuple[str, ...]  # folders it may not read
    hosts: tuple[str, ...]  # the only hosts it may reach
    excluded: tuple[str, ...]  # command globs that run outside the box, each met by the allow and deny rules one by one
    denied: tuple[str, ...]  # the deny rules, with the default branch filled in
    allowed: tuple[str, ...]  # the allow rules (a bare `Bash` allows every shell command not denied)
    default_branch: str
    local_binding: bool = False  # the gate starts a test server on a local port
    workdir: str = ""  # the folder the agent runs in: always writable, whatever else is listed
    protected: tuple[str, ...] = ()  # the project's rules (absolute): not writable even inside the workdir


# The ways a box can be wrong, as every format must be able to say them in its own document (Format.weaken).
WEAKENINGS = ("writes_widened", "network_widened", "credentials_readable", "unconfined_fallback", "no_sandbox",
              "protected_writable")


def _verify_claude(document: dict[str, Any], b: Boundary) -> list[str]:
    """What is wrong with a Claude Code settings document against the boundary; [] when it holds."""
    box = document.get("sandbox") or {}
    files, net, perms = box.get("filesystem") or {}, box.get("network") or {}, document.get("permissions") or {}
    problems = []
    for key, want in (("enabled", True), ("failIfUnavailable", True), ("allowUnsandboxedCommands", False)):
        if box.get(key) is not want:
            problems.append(f"sandbox.{key} is {box.get(key)!r}, it must be {want}")
    if perms.get("defaultMode") != "dontAsk" or perms.get("denyInsteadOfPrompting") is not True:
        problems.append("permissions must refuse what no rule allows (defaultMode dontAsk, denyInsteadOfPrompting)")
    for label, got, want in (("filesystem.allowWrite", files.get("allowWrite", []), b.writable),
                             ("network.allowedDomains", net.get("allowedDomains", []), b.hosts),
                             ("excludedCommands", box.get("excludedCommands", []), b.excluded)):
        extra, missing = sorted(set(got) - set(want)), sorted(set(want) - set(got))
        if extra:
            problems.append(f"sandbox.{label} allows {', '.join(extra)}, which the config does not")
        if missing:
            problems.append(f"sandbox.{label} lacks {', '.join(missing)}, which the config says")
    if bool(net.get("allowLocalBinding", False)) != b.local_binding:
        problems.append(f"sandbox.network.allowLocalBinding is {net.get('allowLocalBinding', False)!r}, the config says "
                        f"{b.local_binding!r} (agent.sandbox.local_binding)")
    if unread := sorted(set(b.hidden) - set(files.get("denyRead", []))):
        problems.append(f"sandbox.filesystem.denyRead lacks {', '.join(unread)}: credentials the box must hide")
    if unguarded := sorted(set(b.protected) - set(files.get("denyWrite", []))):
        problems.append(f"sandbox.filesystem.denyWrite lacks {', '.join(unguarded)}: the project's rules a step must not write")
    edits = set(perms.get("deny", []))
    if open_ := sorted(p for p in b.protected if f"Edit(/{p})" not in edits or f"Edit(/{p}/**)" not in edits):
        problems.append(f"permissions.deny does not refuse the Edit tool on {', '.join(open_)}: the project's rules")
    return problems


def _weaken_claude(document: dict[str, Any], kind: str) -> dict[str, Any]:
    """A copy of the document that is wrong in the named way."""
    bad = json.loads(json.dumps(document))
    box = bad.setdefault("sandbox", {})
    if kind == "writes_widened":
        box.setdefault("filesystem", {}).setdefault("allowWrite", []).append("/")
    elif kind == "network_widened":
        box.setdefault("network", {}).setdefault("allowedDomains", []).append("*")
        box["network"]["allowLocalBinding"] = True
    elif kind == "credentials_readable":
        box.setdefault("filesystem", {})["denyRead"] = []
    elif kind == "unconfined_fallback":
        box["allowUnsandboxedCommands"] = True
    elif kind == "no_sandbox":
        box["enabled"] = False
    elif kind == "protected_writable":
        box.setdefault("filesystem", {})["denyWrite"] = []
        bad.setdefault("permissions", {})["deny"] = [d for d in bad.get("permissions", {}).get("deny", []) if not d.startswith("Edit(")]
    return bad


@dataclass(frozen=True)
class Format:
    name: str
    render: Callable[[Any, Path, list[str], bool, bool, Collection[str]], dict[str, Any]]  # (config, worktree, the run's folders, edits_rules, interactive, allowed) -> the client's document
    verify: Callable[[dict[str, Any], Boundary], list[str]]  # (the unattended document, boundary) -> what is wrong; [] when it holds
    weaken: Callable[[dict[str, Any], str], dict[str, Any]]  # (document, a WEAKENINGS name) -> a document wrong that way


FORMATS: dict[str, Format] = {"claude": Format("claude", _claude, _verify_claude, _weaken_claude)}


def build(cfg: Any, worktree: Path, folders: list[str], edits_rules: bool = False,
          interactive: bool = False, allowed: Collection[str] = ()) -> dict[str, Any] | None:
    """The settings document for a run, or None when the config keeps the command list as the only fence. The project's rules
    are not writable; `edits_rules` (a block that keeps skills true to the code) opens the skills folders and nothing else;
    `allowed` opens the rules files the run's approved design declares, and nothing else.
    `interactive`: a person is at the session, so what no rule settles is asked, not refused."""
    if cfg.agent_isolation != "sandbox":
        return None
    return FORMATS[cfg.agent_sandbox.format].render(cfg, worktree, folders, edits_rules, interactive, allowed)


def write(cfg: Any, worktree: Path, folders: list[str], where: Path, edits_rules: bool = False,
          interactive: bool = False, allowed: Collection[str] = ()) -> Path | None:
    """Write the run's settings to `where` / SETTINGS_NAME; the path, or None when there is no sandbox."""
    document = build(cfg, worktree, folders, edits_rules, interactive, allowed)
    if document is None:
        return None
    where.mkdir(parents=True, exist_ok=True)
    path = where / SETTINGS_NAME
    path.write_text(json.dumps(document, indent=2) + "\n")
    return path
