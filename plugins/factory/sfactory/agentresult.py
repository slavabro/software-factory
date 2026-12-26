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

A flow step's agent also returns the step's result, `Answer`: `done`, or `blocked` with the question only a person can
answer. It is asked for by the client's own structured output (`[agent] result_args` with SCHEMA, agentclients.py) and
read here: claude's `structured_output`, codex's last message, a text client's last line. A session that gives none,
or one that is not SCHEMA, has `answer` None: the step's contract was not kept (causes.CONTRACT). Never read from
what the agent said in words.
"""

from __future__ import annotations

import fnmatch
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from . import excerpt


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
    """Whether a list of rules (`Bash(pattern)`, or `Bash` for the whole shell) matches this simple command."""
    return matching(command, allowed) is not None


def matching(command: str, rules: tuple[str, ...] | list[str]) -> str | None:
    """The first rule of `rules` that matches this simple command, or None."""
    for rule in rules:
        if rule == "Bash" or (rule.startswith("Bash(") and rule.endswith(")") and fnmatch.fnmatchcase(command, rule[5:-1])):
            return rule
    return None


@dataclass(frozen=True)
class Boxed:
    """One command the OS sandbox refused (not the client's permission rules: those are `Denial`s): what it was and the
    line of its output that says so."""

    command: str
    line: str


STATUSES = ("done", "blocked")
SCHEMA = {  # what a flow step's agent returns (`[agent] result_args`), the descriptions being how it knows what each means
    "type": "object",
    "properties": {
        "status": {"enum": list(STATUSES),
                   "description": "done: the step's work is finished. blocked: you cannot finish it without a person's "
                                  "answer; the run waits for it and you go on in this same session once it comes."},
        "question": {"type": "string",
                     "description": "With blocked: the one question the person must answer, in plain words, with what "
                                    "you need to know and why. Empty with done."},
    },
    "required": ["status"],
    "additionalProperties": False,
}


ASK_AGAIN = ("You ended without returning the step's result. Return it now: done when the step's work is finished, "
             "or blocked with the one question only a person can answer.")  # once, in the same session


@dataclass(frozen=True)
class Answer:
    """A flow step's result, as the agent returned it: `done`, or `blocked` with its question."""

    status: str
    question: str = ""


def answer_of(data: object) -> Answer | None:
    """The result in a decoded value, when it is SCHEMA's: a status it knows, and a question when it is blocked."""
    if not isinstance(data, dict) or data.get("status") not in STATUSES:
        return None
    question = data.get("question", "")
    question = question.strip() if isinstance(question, str) else ""
    if data["status"] == "blocked":
        return Answer("blocked", question) if question else None
    return Answer("done")


def _answer_in(text: str) -> Answer | None:
    try:
        return answer_of(json.loads(text))
    except ValueError:
        return None


@dataclass(frozen=True)
class AgentResult:
    message: str  # what the agent finally said: the run's digest
    denials: tuple[Denial, ...] = ()
    failed: bool = False  # the client itself reports the session ended in error
    boxed: tuple[Boxed, ...] = ()  # commands the box refused: a different stop with a different fix than a denial
    trail: tuple[str, ...] = ()  # the shell commands it ran, in order: what it was doing when it stopped
    session: str = ""  # the session's ID, as the client reports it ("" when its output names none)
    answer: Answer | None = None  # the step's result; None: it returned none (the contract)


def _text(raw: str) -> AgentResult:
    """Plain output. Its last line, when it is SCHEMA's JSON, is the step's result, and the words are what came before."""
    lines = raw.rstrip().splitlines()
    found = _answer_in(lines[-1].strip()) if lines else None
    return AgentResult(message="\n".join(lines[:-1]), answer=found) if found else AgentResult(message=raw)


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
        found = answer_of(data.get("structured_output"))
        return AgentResult(message="" if found else str(data.get("result") or ""), denials=tuple(denials),
                           failed=bool(data.get("is_error")), session=str(data.get("session_id") or ""), answer=found)
    return AgentResult(message=raw)  # no JSON object: an agent that was killed, or a client that printed text


# What a box refusal looks like in a client's own text. A heuristic over free text, not a fact about an OS, so it is
# keyed by format: a second client adds its own row and its own test. Only the text of a failed shell tool result is
# matched, never what the agent said or what a passing command printed.
BOX_SIGNATURES: dict[str, tuple[re.Pattern[str], ...]] = {
    "claude-stream": (re.compile(r"operation not permitted", re.I),
                      re.compile(r"unable to open database file", re.I)),  # sqlite in a box that cannot write the folder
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
    box's refusals. A killed agent has no final event: its last words are the message. With a result, `result` is that
    result's JSON, so the message is the agent's last words."""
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
    found = answer_of(final.get("structured_output"))
    return AgentResult(message=last_text if found else str(final.get("result") or last_text), denials=tuple(denials),
                       failed=bool(final.get("is_error")), boxed=tuple(boxed), trail=tuple(trail), session=session,
                       answer=found)


# The tools of a format's record that read and never write: a call of any other may have changed the work. Keyed by
# format, as BOX_SIGNATURES is: a format with no row tells no repeated call (`Repeats`), and only its own test adds one.
# source: Claude Code 2.1.352's tools reference (code.claude.com/docs/en/tools-reference): each of these reads files
# or the web and modifies nothing.
READ_ONLY_TOOLS: dict[str, frozenset[str]] = {
    "claude-stream": frozenset({"Read", "Glob", "Grep", "WebFetch", "WebSearch"}),
}


class Repeats:
    """A session's record, read as it grows: a failing call made again, failing the same way (the same tool, the same
    input, the same error), with no call between that could have changed the work. The fact, in words, the first
    time it holds; else "". Nothing is guessed: a format that declares no read-only tools tells nothing."""

    def __init__(self, fmt: str) -> None:
        self.read_only = READ_ONLY_TOOLS.get(fmt)
        self.calls: dict[str, tuple[str, str]] = {}  # tool_use id -> (tool, its input)
        self.writes = 0  # calls so far that may have changed the work
        self.failed: dict[tuple[str, str, str], int] = {}  # (tool, input, error) -> `writes` just after that call
        self.rest = ""

    def feed(self, text: str) -> str:
        if self.read_only is None:
            return ""
        lines = (self.rest + text).split("\n")
        self.rest = lines.pop()
        for line in lines:
            if found := self._line(line.strip()):
                return found
        return ""

    def _line(self, line: str) -> str:
        if not line.startswith("{"):
            return ""
        try:
            event = json.loads(line)
        except ValueError:
            return ""
        body = event.get("message") if isinstance(event, dict) else None
        items = body.get("content") if isinstance(body, dict) else None
        if not isinstance(items, list):
            return ""
        for item in (i for i in items if isinstance(i, dict)):
            if item.get("type") == "tool_use":
                tool = str(item.get("name", ""))
                self.calls[str(item.get("id", ""))] = (tool, json.dumps(item.get("input"), sort_keys=True))
                assert self.read_only is not None
                self.writes += tool not in self.read_only
            elif item.get("type") == "tool_result" and item.get("is_error"):
                call = self.calls.get(str(item.get("tool_use_id", "")))
                if call is None:
                    continue
                key = (*call, _result_text(item.get("content")).strip())
                own = int(call[0] not in self.read_only)  # the call itself, made again
                if key in self.failed and self.writes - self.failed[key] - own == 0:
                    return _repeated(*key)
                self.failed[key] = self.writes
        return ""


# What bounds a tool call of a format's record by the call's own declaration: the input field that names its timeout,
# else the client's default for it, read from the session's environment where the client reads it.
# source: Claude Code 2.1.352, code.claude.com/docs/en/env-vars: BASH_DEFAULT_TIMEOUT_MS, "Default timeout for a
# foreground Bash or PowerShell tool command, in milliseconds (default: 120000, or 2 minutes)"; the tool's own
# `timeout` input sets one call's, up to BASH_MAX_TIMEOUT_MS.
DECLARED_TIMEOUTS: dict[str, dict[str, tuple[str, str, int]]] = {
    "claude-stream": {"Bash": ("timeout", "BASH_DEFAULT_TIMEOUT_MS", 120000)},
}


@dataclass(frozen=True)
class Doing:
    """What a session is doing as its record says: in words, the state's identity (`key`: the call or event it waits
    on), and the bound that state itself declares in milliseconds (None: it declares none, so it is never overdue)."""

    what: str = ""
    key: str = ""
    bound_ms: int | None = None


class Heard:
    """A session's record, read as it grows: what it is doing now (`doing`). A tool call in flight is bounded by what
    it declares (DECLARED_TIMEOUTS); a model response streaming, a retry's wait, or a call that declares nothing has
    no bound here: the client bounds those itself. A format with no events read hears nothing.

    Not a bound: an `api_retry`'s `retry_delay_ms`. It bounds only the wait before the next request; that request is
    then a model response streaming, which prints nothing until the whole message is done, so a retry that succeeds
    with a long answer would be taken for overdue. The client's own stream watchdogs and API_TIMEOUT_MS bound it."""

    def __init__(self, fmt: str, env: Mapping[str, str]) -> None:
        self.reads = fmt == "claude-stream"
        self.declared = DECLARED_TIMEOUTS.get(fmt, {})
        self.env = env
        self.flight: dict[str, tuple[str, int | None]] = {}  # tool_use id -> (in words, its declared bound)
        self.doing = Doing()
        self.rest = ""
        self.replies = 0  # the model's replies heard (`assistant` events): when a run's spend moves

    def feed(self, text: str) -> bool:
        """Read what grew; whether it held an event (the session was heard)."""
        if not self.reads:
            return False
        lines = (self.rest + text).split("\n")
        self.rest = lines.pop()
        heard = False
        for line in lines:
            heard = self._line(line.strip()) or heard
        return heard

    def _bound(self, tool: str, given: object) -> int | None:
        if tool not in self.declared:
            return None
        field_, variable, default = self.declared[tool]
        own = given.get(field_) if isinstance(given, dict) else None
        if isinstance(own, int) and not isinstance(own, bool) and own > 0:
            return own
        set_ = str(self.env.get(variable, "")).strip()
        return int(set_) if set_.isdigit() and int(set_) > 0 else default

    def _line(self, line: str) -> bool:
        if not line.startswith("{"):
            return False
        try:
            event = json.loads(line)
        except ValueError:
            return False
        if not isinstance(event, dict):
            return False
        if event.get("type") == "system" and event.get("subtype") == "api_retry":
            delay = event.get("retry_delay_ms")
            seconds = f", next try in {int(delay) // 1000} s" if isinstance(delay, int) else ""
            self.doing = Doing(f"retries the model request ({event.get('error') or 'an error'}){seconds}",
                               str(event.get("uuid") or ""))
            return True
        self.replies += event.get("type") == "assistant"
        body = event.get("message")
        items = body.get("content") if isinstance(body, dict) else None
        for item in (i for i in items if isinstance(i, dict)) if isinstance(items, list) else ():
            if item.get("type") == "tool_use":
                tool, given = str(item.get("name", "")), item.get("input")
                what = given.get("command") if isinstance(given, dict) and isinstance(given.get("command"), str) \
                    else ""
                said = f"a {tool} call in flight" + (f": {what.splitlines()[0][:120]}" if what else "")
                self.flight[str(item.get("id", ""))] = (said, self._bound(tool, given))
            elif item.get("type") == "tool_result":
                self.flight.pop(str(item.get("tool_use_id", "")), None)
        if self.flight:
            key = next(reversed(self.flight))
            bounds = [b for _, b in self.flight.values()]
            self.doing = Doing(self.flight[key][0], key, None if None in bounds else max(b for b in bounds if b))
        else:
            self.doing = Doing("waiting on the model", str(event.get("uuid") or ""))
        return True


def _repeated(tool: str, given: str, error: str) -> str:
    try:
        shown = json.loads(given)
    except ValueError:
        shown = given
    what = shown.get("command") if isinstance(shown, dict) and isinstance(shown.get("command"), str) else given
    first = next((ln.strip() for ln in error.splitlines() if ln.strip()), "")
    return f"`{tool} {str(what)[:200]}` failed the same way twice with nothing changed between: {first[:300]}"


def _codex_json(raw: str) -> AgentResult:
    """`codex exec --json`: one JSON event per line. `thread.started` names the session (`thread_id`); the last
    `agent_message` item is the message; `turn.failed` is the client's own failure. With `--output-schema` the last
    message is the step's result, and the one before it the agent's words."""
    session, failed = "", False
    said: list[str] = []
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
            said.append(str(item.get("text") or ""))
    found = _answer_in(said[-1]) if said else None
    message = (said[-2] if len(said) > 1 else "") if found else (said[-1] if said else "")
    return AgentResult(message=message or ("" if session else raw), failed=failed, session=session, answer=found)


FORMATS: dict[str, Callable[[str], AgentResult]] = {"text": _text, "claude-json": _claude_json,
                                                    "claude-stream": _claude_stream, "codex-json": _codex_json}


def read(fmt: str, raw: str) -> AgentResult:
    """The result in `raw` as `fmt` says; an unknown format reads as text."""
    try:
        return FORMATS.get(fmt, _text)(raw)
    except Exception:  # noqa: BLE001 — the contract: never raises
        return AgentResult(message=raw)


def blocked(denials: tuple[Denial, ...], allowed: tuple[str, ...] | list[str] = (),
            denied: tuple[str, ...] | list[str] = (), fixed: tuple[str, ...] | list[str] = (), worked: bool = False,
            what: str = "step") -> str:
    """What the agent was refused and why, read against the rules its session was given (runner.given): `allowed`,
    `denied` (all its deny rules) and `fixed` (those the factory denies every flow agent, which no setting lifts). A
    part a deny rule matches is named with its rule's owner; one the allow list misses gets the rule that allows it; a
    refusal no rule explains reached where the agent was not given. "Needed" only when the `what` (a step, a run)
    failed for it: with `worked` it produced its work another way and goes on."""
    count = f"{len(denials)} command{'s' if len(denials) != 1 else ''}"
    ours: list[str] = []
    theirs: list[str] = []
    rules: list[str] = []
    for denial in denials:
        if denial.tool != "Bash" or not denial.what.strip():
            rules.append(denial.tool)
            continue
        for part in simple_commands(denial.what):
            shown = f"`{part[:80]}`"
            if matching(part, fixed):
                ours.append(shown)
            elif matching(part, denied):
                theirs.append(shown)
            elif not allowed or not covered(part, allowed):
                rules.append(Denial("Bash", part).rule())
    reasons = []
    if ours := list(dict.fromkeys(ours)):
        reasons.append(f"{', '.join(ours)} denied to every flow agent (it shows or clears the variable that marks a "
                       "flow step, or acts for a person), which no setting allows")
    if theirs := list(dict.fromkeys(theirs)):
        reasons.append(f"{', '.join(theirs)} denied by `[agent] disallowed_tools`")
    if rules := list(dict.fromkeys(rules)):
        shown = ", ".join(rules[:8]) + (f" and {len(rules) - 8} more" if len(rules) > 8 else "")
        reasons.append(f"to allow them add to `[agent] extra_allowed_tools`: {shown}")
    if not reasons:
        reasons.append("the allow list permits every command in them, so they reached a folder the agent was not "
                       "given (its worktree and the run's folders are given); grant the folder with `[agent] dir_args`, "
                       "or keep the command inside the worktree")
    why = "; ".join(reasons)
    if worked:
        return f"the agent was refused {count} ({why}); the {what} produced its work another way, so it goes on"
    return f"the agent was refused {count} it needed, so the {what} cannot have done its work: {why}"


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


def trail_note(trail: tuple[str, ...], lines: int, whole: str) -> str:
    """The shell commands the agent ran, one per line, as an excerpt of `lines` (excerpt.py): what it was doing when
    it stopped; `whole` is its record, which holds every one."""
    if not trail:
        return ""
    said = "\n".join(f"- `{(c.strip().splitlines() or [''])[0][:160]}`" for c in trail)
    return "its commands:\n" + excerpt.excerpt(said, lines, whole)
