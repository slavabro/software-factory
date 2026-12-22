"""What differs between agent clients, as data: how each is run, names or reports a session, resumes one and opens it
for a person (docs/factory-toml.md, `[agent] client`). The flow and the engine know only these capabilities; a new
client is one entry. Standard library only.

In a command, `{args}` is where the factory's extra arguments go (model, folders, plugin, isolation, session, result)
and `{resume}` where `resume_args` go; a command without them takes both at its end, in that order.

A flow step's result (agentresult.SCHEMA: done, or blocked with a question) comes back through the client's own
structured output, asked for by `result_args`: `{result_schema}` is the schema as JSON, `{result_schema_file}` a file
that holds it. A client with none is told nothing on its command line, and its output's last line is read for it
(agentresult `text`)."""

from __future__ import annotations

from dataclasses import dataclass

_CLAUDE_TOOLS = ("--allowedTools", "{allowed_tools}", "--disallowedTools", "{disallowed_tools}")


@dataclass(frozen=True)
class Client:
    command: tuple[str, ...] = ()
    result: str = "text"
    model_args: tuple[str, ...] = ()
    dir_args: tuple[str, ...] = ()
    plugin_args: tuple[str, ...] = ()
    isolation: str = "allowlist"
    isolation_args: tuple[str, ...] = ()
    session_args: tuple[str, ...] = ()  # names a new session `{session}`; () = the client picks and `result` reports it
    resume_args: tuple[str, ...] = ()  # continues `{session}`; () = this client cannot resume
    result_args: tuple[str, ...] = ()  # asks a flow step for its result in SCHEMA; () = its last line is read
    interactive_command: tuple[str, ...] = ()  # opens it for a person; () = no Discuss
    interactive_isolation_args: tuple[str, ...] = ()
    fenced: bool = True  # False: its commands do not carry the deny list yet, so `[agent] client` refuses it


CLIENTS: dict[str, Client] = {
    "claude": Client(
        command=("claude", "-p", "{prompt}", *_CLAUDE_TOOLS, "--output-format", "stream-json", "--verbose"),
        result="claude-stream",
        model_args=("--model", "{model}"),
        dir_args=("--add-dir", "{dir}"),
        plugin_args=("--plugin-dir", "{plugin}"),
        isolation="sandbox",
        isolation_args=("--settings", "{settings}", "--permission-mode", "dontAsk"),
        session_args=("--session-id", "{session}"),
        resume_args=("--resume", "{session}"),
        result_args=("--json-schema", "{result_schema}"),  # the final `result` event's `structured_output`
        interactive_command=("claude", "{prompt}", "--disallowedTools", "{disallowed_tools}"),
        interactive_isolation_args=("--settings", "{settings}"),
    ),
    "codex": Client(
        command=("codex", "exec", "--json", "--sandbox", "workspace-write", "{args}", "{resume}", "{prompt}"),
        result="codex-json",
        model_args=("--model", "{model}"),
        dir_args=("--add-dir", "{dir}"),
        resume_args=("resume", "{session}"),
        result_args=("--output-schema", "{result_schema_file}"),  # its last agent message is the result's JSON
        interactive_command=("codex", "--sandbox", "workspace-write", "{args}", "{resume}", "{prompt}"),
        fenced=False,  # until #370 gives it its deny list
    ),
    # a `[agent] command` of the project's own: the arguments it was always given, and no session until its keys say how
    "custom": Client(model_args=("--model", "{model}"), dir_args=("--add-dir", "{dir}"),
                     isolation_args=("--settings", "{settings}", "--permission-mode", "dontAsk")),
}
