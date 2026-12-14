"""What an agent session said and what it was refused, read from the client's own output (docs/factory-toml.md,
`[agent] result`). Standard library only.

An agent that was refused a command it needed does not fail: it writes a polite note and exits 0, so a step whose
only test is the exit code "succeeds" having done nothing. The client reports each refusal as data, so a reader
here turns its output into one `AgentResult`: the message (what a person reads, the run's digest) and the refusals.
The caller decides what a refusal means (`[agent] on_denied`).

A format is one function from the raw output to an `AgentResult`, listed in FORMATS; a client with no structured
output reads as `text` and reports no refusals. The contract (tests/test_agentresult.py, for every format): never
raises, whatever the input (a killed agent leaves half an output); keeps the whole input's text when it can read
no structure, so nothing the agent said is lost.
"""

from __future__ import annotations

import fnmatch
import json
import re
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class Denial:
    """One refusal: the tool and, for a shell command, the command."""

    tool: str
    what: str = ""

    def rule(self) -> str:
        """The allow rule that would permit it, as `[agent] extra_allowed_tools` takes one: a command of up to three
        words exactly, a longer one by its first three words and anything after."""
        if self.tool != "Bash" or not self.what.strip():
            return self.tool
        words = self.what.split()
        return f"Bash({' '.join(words)})" if len(words) <= 3 else f"Bash({' '.join(words[:3])} *)"


_HEREDOC = re.compile(r"<<-?\s*['\"]?(\w+)['\"]?")


def simple_commands(command: str) -> list[str]:
    """The simple commands a shell line runs: heredoc bodies dropped, split at newlines, `;`, `&&`, `||` and `|`. The
    client refuses a line when any part is not allowed, so it is the parts that need a rule, not the line."""
    kept, end = [], ""
    for line in command.splitlines():
        if end:
            if line.strip() == end:
                end = ""
            continue
        kept.append(line)
        if match := _HEREDOC.search(line):
            end = match.group(1)
    parts = re.split(r"&&|\|\||[;|\n]", "\n".join(kept))
    return [p.strip() for p in parts if p.strip()]


def covered(command: str, allowed: tuple[str, ...] | list[str]) -> bool:
    """Whether an allow list (`Bash(pattern)` rules) already permits this simple command."""
    for rule in allowed:
        if rule.startswith("Bash(") and rule.endswith(")") and fnmatch.fnmatchcase(command, rule[5:-1]):
            return True
    return False


@dataclass(frozen=True)
class AgentResult:
    message: str  # what the agent finally said: the run's digest
    denials: tuple[Denial, ...] = ()
    failed: bool = False  # the client itself reports the session ended in error


def _text(raw: str) -> AgentResult:
    return AgentResult(message=raw)


def _claude_json(raw: str) -> AgentResult:
    """`claude -p --output-format json` prints one JSON object, possibly after warning lines on the same stream."""
    for line in reversed(raw.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if not isinstance(data, dict) or "result" not in data:
            continue
        denials = []
        for d in data.get("permission_denials") or []:
            if isinstance(d, dict):
                given = d.get("tool_input")
                what = given.get("command", "") if isinstance(given, dict) else ""
                denials.append(Denial(str(d.get("tool_name", "")), what if isinstance(what, str) else ""))
        return AgentResult(message=str(data.get("result") or ""), denials=tuple(denials),
                           failed=bool(data.get("is_error")))
    return _text(raw)  # no JSON object: an agent that was killed, or a client that printed text


FORMATS: dict[str, Callable[[str], AgentResult]] = {"text": _text, "claude-json": _claude_json}


def read(fmt: str, raw: str) -> AgentResult:
    """The result in `raw` as `fmt` says; an unknown format reads as text."""
    try:
        return FORMATS.get(fmt, _text)(raw)
    except Exception:  # noqa: BLE001 — the contract: never raises
        return _text(raw)


def blocked(denials: tuple[Denial, ...], allowed: tuple[str, ...] | list[str] = ()) -> str:
    """Why a step that was refused commands did not do its work, and the line that fixes it. With the allow list, only
    the parts of a command it does not permit are named; when it permits every part, the refusal was about where the
    command reached (a folder the agent was not given), and saying so is the fix."""
    count = f"{len(denials)} command{'s' if len(denials) != 1 else ''}"
    rules: list[str] = []
    for denial in denials:
        if denial.tool != "Bash" or not denial.what.strip():
            rules.append(denial.tool)
            continue
        parts = [part for part in simple_commands(denial.what) if not covered(part, allowed)]
        rules += [Denial("Bash", part).rule() for part in parts]
    rules = list(dict.fromkeys(rules))
    if not rules:
        return (f"the agent was refused {count} although the allow list permits every command in them, so they reached "
                "a folder the agent was not given (its worktree and the run's folders are given); grant the folder "
                "with `[agent] dir_args`, or keep the command inside the worktree")
    shown = ", ".join(rules[:8]) + (f" and {len(rules) - 8} more" if len(rules) > 8 else "")
    return (f"the agent was refused {count} it needed, so the step cannot have done its work; "
            f"to allow them add to `[agent] extra_allowed_tools`: {shown}")
