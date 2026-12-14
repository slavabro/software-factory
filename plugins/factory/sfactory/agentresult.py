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

import json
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


def blocked(denials: tuple[Denial, ...]) -> str:
    """Why a step that was refused commands did not do its work, and the line that fixes it."""
    rules = list(dict.fromkeys(d.rule() for d in denials))
    shown = ", ".join(rules[:8]) + (f" and {len(rules) - 8} more" if len(rules) > 8 else "")
    return (f"the agent was refused {len(denials)} command{'s' if len(denials) != 1 else ''} it needed, so the step "
            f"cannot have done its work; to allow them add to `[agent] extra_allowed_tools`: {shown}")
