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
class Boxed:
    """One command the OS sandbox refused (not the client's permission rules: those are `Denial`s): what it was and the
    line of its output that says so."""

    command: str
    line: str


@dataclass(frozen=True)
class AgentResult:
    message: str  # what the agent finally said: the run's digest
    denials: tuple[Denial, ...] = ()
    failed: bool = False  # the client itself reports the session ended in error
    boxed: tuple[Boxed, ...] = ()  # commands the box refused: a different stop with a different fix than a denial
    trail: tuple[str, ...] = ()  # the shell commands it ran, in order: what it was doing when it stopped
    session: str = ""  # the session's ID, as the client reports it ("" when its output names none)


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
                           failed=bool(data.get("is_error")), session=str(data.get("session_id") or ""))
    return _text(raw)  # no JSON object: an agent that was killed, or a client that printed text


# What a box refusal looks like in a client's own text. A heuristic over free text, not a fact about an OS, so it is
# keyed by format: a second client adds its own row and its own test. Only the text of a failed shell tool result is
# matched, never what the agent said or what a passing command printed.
BOX_SIGNATURES: dict[str, tuple[re.Pattern[str], ...]] = {
    "claude-stream": (re.compile(r"operation not permitted", re.I),),
}


def _result_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(c.get("text", "")) for c in content if isinstance(c, dict))
    return ""


def _claude_stream(raw: str) -> AgentResult:
    """`claude -p --output-format stream-json --verbose`: one JSON event per line, as it happens. The final `result`
    event gives what `claude-json` gives (message, refusals, failure); the events before it give the trail and the
    box's refusals. A killed agent has no final event: its last words are the message."""
    signatures = BOX_SIGNATURES["claude-stream"]
    commands: dict[str, str] = {}  # tool_use id -> the shell command it ran
    trail: list[str] = []
    boxed: list[Boxed] = []
    last_text, final, session = "", None, ""
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        session = str(event.get("session_id") or "") or session
        kind, body = event.get("type"), event.get("message")
        items = body.get("content") if isinstance(body, dict) else None
        if kind == "assistant" and isinstance(items, list):
            for item in items:
                if not isinstance(item, dict):
                    continue
                if item.get("type") == "text" and str(item.get("text", "")).strip():
                    last_text = str(item["text"])
                elif item.get("type") == "tool_use" and item.get("name") == "Bash":
                    given = item.get("input")
                    command = str(given.get("command", "")) if isinstance(given, dict) else ""
                    commands[str(item.get("id", ""))] = command
                    trail.append(command)
        elif kind == "user" and isinstance(items, list):
            for item in items:
                if not isinstance(item, dict) or item.get("type") != "tool_result" or not item.get("is_error"):
                    continue
                command = commands.get(str(item.get("tool_use_id", "")))
                if command is None:  # not a shell command
                    continue
                text = _result_text(item.get("content"))
                hit = next((ln.strip() for ln in text.splitlines() if any(sig.search(ln) for sig in signatures)), "")
                if hit:
                    boxed.append(Boxed(command, hit[:200]))
        elif kind == "result":
            final = event
    if final is None:
        return AgentResult(message=last_text or ("" if trail or boxed else raw), boxed=tuple(boxed), trail=tuple(trail),
                           session=session)
    denials = []
    for d in final.get("permission_denials") or []:
        if isinstance(d, dict):
            given = d.get("tool_input")
            what = given.get("command", "") if isinstance(given, dict) else ""
            denials.append(Denial(str(d.get("tool_name", "")), what if isinstance(what, str) else ""))
    return AgentResult(message=str(final.get("result") or last_text), denials=tuple(denials),
                       failed=bool(final.get("is_error")), boxed=tuple(boxed), trail=tuple(trail), session=session)


def _codex_json(raw: str) -> AgentResult:
    """`codex exec --json`: one JSON event per line. `thread.started` names the session (`thread_id`); the last
    `agent_message` item is the message; `turn.failed` is the client's own failure."""
    session, message, failed = "", "", False
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        item = event.get("item")
        if event.get("type") == "thread.started":
            session = str(event.get("thread_id") or "")
        elif event.get("type") == "turn.failed":
            failed = True
        elif event.get("type") == "item.completed" and isinstance(item, dict) and item.get("type") == "agent_message":
            message = str(item.get("text") or "")
    return AgentResult(message=message or ("" if session else raw), failed=failed, session=session)


FORMATS: dict[str, Callable[[str], AgentResult]] = {"text": _text, "claude-json": _claude_json,
                                                    "claude-stream": _claude_stream, "codex-json": _codex_json}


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


def boxed_note(boxed: tuple[Boxed, ...]) -> str:
    """Why a step's tests or commands failed when the box, not the change, was the reason, and the fix. One sentence per
    distinct command, not one per failure: the digest says it once."""
    if not boxed:
        return ""
    seen = list(dict.fromkeys((b.command.strip().splitlines() or [""])[0][:100] for b in boxed))
    shown = "; ".join(f"`{c}`" for c in seen[:3]) + (f" and {len(seen) - 3} more" if len(seen) > 3 else "")
    return (f"the box refused {len(boxed)} command{'s' if len(boxed) != 1 else ''} ({shown}: {boxed[0].line}). A failure "
            "that comes from this is the box's, not the change's: list a command the box must let run under "
            "`[agent.sandbox] must_run` so `factory agent probe` says so before a run, or make the code stop needing it")


def trail_note(trail: tuple[str, ...], limit: int = 20) -> str:
    """The last shell commands the agent ran, one per line: what it was doing when it stopped."""
    if not trail:
        return ""
    lines = [f"- `{(c.strip().splitlines() or [''])[0][:160]}`" for c in trail[-limit:]]
    return (f"its last {len(lines)} commands:\n" if len(trail) > limit else "its commands:\n") + "\n".join(lines)
