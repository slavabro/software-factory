"""The one place that says what a run's commands and agents see. Standard library only.

A run executes things of several kinds: its setup, an agent session, a flow step's command, a before/after action, a check,
the project's own gate. Each used to get its environment from a different piece of code, and every gap the first tickets
met was one of them seeing a different world from the one the project's gate needs. Now they all take it from here:

    start(cfg, worktree, name, branch)   what a run begins with: the caller's environment minus its own interpreter setup,
                                         plus the run's names. Setup and the engine's prepare step run in this.
    with_tools(cfg, worktree, env)       that environment with the repo's tool folders (`[worktree] path`, e.g. its
                                         virtualenv's bin) first on PATH. An agent session, a step's command, a before/after
                                         action and a check all run in this, so a tool the repo installs is found by each.
    unresolved(cfg, worktree, env, process)
                                         the commands a flow runs that this environment cannot find, named by step. Run when
                                         a run starts, it turns "the gate failed in 13 ms, an hour in" into a one-line
                                         refusal before any agent runs.

What the environment contains is declared once, in the project's `.factory.toml` (`[worktree] setup, path, env`,
`[verify] commands`, `[agent]`); this module is the one reader that turns it into what a process sees.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
from pathlib import Path
from typing import Any

from .config import Config

SCRUB = ("PYTHONPATH", "VIRTUAL_ENV", "PYTHONHOME", "CLAUDECODE")  # the caller's interpreter setup is not the run's
RUN_DIR = ".factory-run"  # a run's own files in its worktree (report, agent pid and lock, settings); git-excluded
REPORT_REL = f"{RUN_DIR}/report.md"  # where a run writes its report

# What a shell provides itself: nothing to find on PATH.
BUILTINS = frozenset({"if", "then", "else", "elif", "fi", "for", "do", "done", "while", "until", "case", "esac", "in",
                      "function", "{", "}", "!", "cd", "echo", "true", "false", "test", "[", "export", "set", "unset", "exit", ":", "read", "printf",
                      "exec", "eval", "source", ".", "wait", "trap", "umask", "ulimit", "command", "type", "alias"})
KEYWORDS = frozenset({"if", "then", "else", "elif", "fi", "for", "do", "done", "while", "until", "case", "esac", "{", "}", "!",
                      "time"})  # shell syntax that precedes a command or ends a block, not a command itself
SEPARATORS = frozenset({"&&", "||", ";", "|", "&", ";;", "(", ")", "&&&"})  # what ends one simple command in a shell line
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
HEREDOC = re.compile(r"(?<!<)<<-?\s*(['\"]?)([A-Za-z_]\w*)\1")


def start(cfg: Config, worktree: Path, name: str, branch: str) -> dict[str, str]:
    """The environment a run begins with, before the repo's own tools: the caller's, minus what is the caller's own
    interpreter setup, plus the run's names."""
    env = {k: v for k, v in os.environ.items() if k not in SCRUB}
    env.update(REPO=str(cfg.root), WORKTREE=str(worktree), FACTORY_RUN=name, FACTORY_BRANCH=branch,
               FACTORY_REPORT=REPORT_REL, FACTORY_DEFAULT_BRANCH=cfg.default_branch)
    return env


def path(cfg: Config, worktree: Path, base: str = "") -> str:
    """`base` with the repo's `[worktree] path` folders first, as a run in `worktree` sees PATH."""
    return os.pathsep.join([str(worktree / p) for p in cfg.worktree_path] + ([base] if base else []))


def with_tools(cfg: Config, worktree: Path, env: dict[str, str]) -> dict[str, str]:
    """`env` as a command or an agent in the worktree sees it: the repo's tool folders first on PATH. A repo that sets
    none keeps the PATH it had."""
    if not cfg.worktree_path:
        return env
    return {**env, "PATH": path(cfg, worktree, env.get("PATH", ""))}


def _lex(text: str) -> list[str] | None:
    """A line's tokens, or None while a quote is still open."""
    lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = "#"
    try:
        return list(lexer)
    except ValueError:
        return None


def _logical_lines(command: str) -> list[list[str]]:
    """The tokens of each shell line: a quote left open or a trailing backslash joins the next; a heredoc's body is
    left out."""
    found: list[list[str]] = []
    held, until = "", ""
    for line in command.splitlines():
        if until:
            until = "" if line.strip() == until else until
            continue
        held = f"{held}\n{line}" if held else line
        if held.endswith("\\"):
            held = held[:-1] + " "
            continue
        tokens = _lex(held)
        if tokens is None:
            continue
        if opened := HEREDOC.search(held):
            until = opened.group(2)
        found.append(tokens)
        held = ""
    return found


def simple_commands(command: str) -> list[tuple[list[str], str]]:
    """Each simple command of a shell text as its words, with the folder a `cd` before it moved to ("" for the
    worktree's own). `VAR=x` and `if`/`then`/`do` before a command are not part of it."""
    found: list[tuple[list[str], str]] = []
    for tokens in _logical_lines(command):
        words: list[str] = []
        cwd, after_cd, in_cd = "", False, False
        for token in [*tokens, ";"]:
            if token in SEPARATORS:
                if words:
                    found.append((words, cwd))
                words, after_cd, in_cd = [], False, False
            elif after_cd:
                # a `cd` adds to the one before it; a `cd` the factory cannot follow (`$VAR`) is not guessed
                moved = "" if token.startswith(("$", "~", "-")) else os.path.normpath(os.path.join(cwd or ".", token))
                cwd, after_cd = ("" if moved == "." else moved), False
            elif in_cd or not words and (ASSIGNMENT.match(token) or token in KEYWORDS):
                continue
            elif not words and token == "cd":
                after_cd, in_cd = True, True
            else:
                words.append(token)
    return found


def _words(command: str) -> list[tuple[str, str]]:
    """The first word of each simple command in a shell line, with its folder: what has to be found for it to run."""
    return [(words[0], cwd) for words, cwd in simple_commands(command)]


def findable(word: str, worktree: Path, env: dict[str, str], cwd: str = "") -> bool:
    """Whether a command word runs here: a builtin, a variable or path the shell resolves (from `cwd`, a folder of the worktree a
    `cd` moved to), a file in the worktree, or a tool on the run's PATH."""
    if word in BUILTINS or word.startswith(("$", "{{", "~", "(", "!", "-")) or "$" in word:
        return True
    if "/" in word:
        base = worktree / cwd if cwd and not os.path.isabs(cwd) else (Path(cwd) if cwd else worktree)
        return (base / word).exists() or (worktree / word).exists() or Path(word).exists()
    return shutil.which(word, path=env.get("PATH", "")) is not None


def unresolved(commands: dict[str, list[str]], worktree: Path, env: dict[str, str]) -> list[str]:
    """`commands` maps where a command is declared (`flow p, step build`) to its shell lines. One sentence per command word
    the environment cannot find, naming the place; empty when everything a flow runs directly can be found."""
    problems = []
    for where, lines in commands.items():
        for line in lines:
            for word, cwd in _words(line):
                if not findable(word, worktree, env, cwd):
                    problems.append(f"{where}: `{word}` (in `{line.strip()[:60]}`) is not on the run's PATH")
    return list(dict.fromkeys(problems))


def flow_commands(cfg: Config, process: str | None = None) -> dict[str, list[str]]:
    """The shell lines each flow runs itself: a script step's commands, the `run` of a before/after action, and the
    project's verify commands for a step that runs them. Every flow, or the one named."""
    from . import flow, sdlc

    project = sdlc.load(cfg)
    found: dict[str, list[str]] = {}
    for pid in project.processes:
        if process and pid != process:
            continue
        try:
            entries = flow.plan(project, pid)
        except flow.FlowError:
            continue  # a flow the factory cannot plan is `sdlc check`'s to report
        for entry in entries:
            where = f"flow {pid}, step {entry['id']}"
            asked = str(entry.get("inputs", {}).get("tiers") or "")
            named = entry.get("run_from") == "verify" and asked not in ("", "all")  # only the tiers it names (gate.named)
            lines = [] if named else [c for c in entry.get("commands", []) if isinstance(c, str)]
            for phase in ("before", "after"):
                lines += [a["run"] for a in entry.get(phase, []) if isinstance(a, dict) and isinstance(a.get("run"), str)]
            if entry.get("run_from") == "verify":  # every tier the gate may add: each must be findable too
                lines += [c for tier in cfg.verify_tiers for c in tier.commands
                          if not named or tier.name in asked.replace(",", " ").split()]
            if lines:
                found.setdefault(where, []).extend(lines)
    return found


def preflight(cfg: Config, worktree: Path, env: dict[str, str], process: str | None = None) -> list[str]:
    """What this run's own flow cannot execute in this environment: `unresolved` for the flow's commands, with the repo's
    tool folders on PATH. Empty means every command a flow runs directly can be found."""
    return unresolved(flow_commands(cfg, process), worktree, with_tools(cfg, worktree, env))


def describe(cfg: Config) -> dict[str, Any]:
    """The environment as declared, for a person asking what a run will see."""
    return {"setup": list(cfg.worktree_setup), "path": list(cfg.worktree_path),
            "environments": [e.name for e in cfg.worktree_envs], "verify": list(cfg.verify)}
