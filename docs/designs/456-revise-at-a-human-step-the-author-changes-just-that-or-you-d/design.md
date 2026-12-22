# #456: Revise at a human step: the author changes just that, or you discuss it with them

**Design:** reviewed

## Description

Today "changes" at a human step repeats the whole loop, even for a one-line comment. This adds two answers, **Approve
with a note** (goes on; later agents get the note) and **Revise** (the agent that wrote the work changes only that,
then you are asked again), and **Discuss**, which is Revise done by you and that agent in a terminal. The agent's
session is resumed by its ID where it can be, and started fresh from the run's record where it cannot.

## Files to Create/Modify

Paths: `sf/` = `plugins/factory/sfactory/`, `sdlc/` = `plugins/factory/sdlc/`, `eng/` = `engine/engine/`.

| # | File | Action | Description |
|---|---|---|---|
| 1 | `sf/agentclients.py` | Create | The agent-client port as data: one `Client` per client (claude, codex, custom) |
| 2 | `sf/agentsession.py` | Create | Session IDs as files in the state folder, per run and step |
| 3 | `sf/config.py` | Modify | `[agent] client`, `session_args`, `resume_args` with `{session}`, `interactive_command`, `interactive_isolation_args` |
| 4 | `sf/runner.py` | Modify | `agent_argv` takes a session and `interactive`; `FLOW_DENIED` adds discuss |
| 5 | `sf/agentresult.py` | Modify | `AgentResult.session`; `codex-json` reader |
| 6 | `sf/agentsandbox.py` | Modify | An interactive rendering: same box and denies, the person approves prompts |
| 7 | `sf/hostos.py` | Modify | `TERMINALS`, `open_terminal`, `start_here` |
| 8 | `sf/terminals.py` | Create | Where a discussion opens: `terminal` or `orca`, one interface |
| 9 | `sf/sdlc.py` | Modify | `exits` and `resume` on agent steps, inheritance, validation, pass target |
| 10 | `sf/callflow.py` | Modify | `resume` renamed with the other step references; inheritance applied |
| 11 | `sf/flow.py` | Modify | Outcomes per step, answer rules, notes, re-entry, kept files of a revision, `SetRevise`, `begin(base=)` |
| 12 | `sf/brief.py` | Modify | Kept files by work; the answer facts in a waiting item; "Revised as you asked" |
| 13 | `sdlc/catalog.toml` | Modify | `revise` in `human_outcomes` |
| 14 | `sdlc/flows/feature-delivery.json` | Modify | `revise-design`, `revise-merge` |
| 15 | `sdlc/flows/design-to-main.json` | Modify | Its merge revise resumes the design |
| 16 | `sdlc/flows/quality-fix.json` | Modify | Its `approve` patch keeps `revise` |
| 17 | `sdlc/flows/quick-change.json` | Modify | `revise-merge` |
| 18 | `sdlc/flows/incident.json` | Modify | `revise-write` |
| 19 | `sdlc/flows/task-intake.json` | Modify | `revise-draft` |
| 20 | `sdlc/processes/architecture-doc.json` | Modify | `revise-write` |
| 21 | `sdlc/processes/release-notes.json` | Modify | `revise-write` |
| 22 | `eng/models.py` | Modify | New fields on `FlowNext`, `StepInput`, `FlowStepInput`, `FlowStepResult`, each with a default |
| 23 | `eng/workflows/flow.py` | Modify | Check feedback by session ID; a discussed step skips its first session |
| 24 | `eng/activities/agent.py` | Modify | Resume by ID, keep the ID early, fall back to fresh |
| 25 | `eng/activities/flows.py` | Modify | Pass `resume_from`; begin, check and end a discussed step |
| 26 | `eng/discuss.py` | Create | The discussion: checks, the session, what changed, the answer |
| 27 | `eng/ops.py` | Modify | `answer_flow` and `stop_run` refuse during a discussion; `SetRevise` from the form |
| 28 | `eng/api.py` | Modify | `discuss` action; `Ctx.local` |
| 29 | `eng/cli.py` | Modify | `factory engine flow discuss RUN` |
| 30 | `eng/settings.py` | Modify | `discuss_in` |
| 31 | `eng/desk/inbox_pages.py` | Modify | Approve with a note, Revise, Discuss |
| 32 | `eng/desk/pages.py` | Modify | Labels, state words, the Revise section of a human step, notices |
| 33 | `eng/desk/server.py` | Modify | Revise needs words; say whether the request is from this machine |
| 34 | `plugins/factory/skills/run/SKILL.md` | Modify | Offer the outcomes the step lists |
| 35 | `docs/factory-sdlc.md` | Modify | The answers, `resume`, side revise steps, Discuss |
| 36 | `docs/factory-toml.md` | Modify | The `[agent]` keys; `discuss_in` |
| 37 | `tests/test_agentsession.py` | Create | Store and client contract |
| 38 | `tests/test_agentresult.py` | Modify | Session ID, `codex-json` |
| 39 | `tests/test_hostos.py` | Modify | `TERMINALS` for every OS |
| 40 | `tests/test_flow.py` | Modify | Outcomes, notes, routing, kept files, `SetRevise` |
| 41 | `tests/test_reentry.py` | Modify | What a revise step is told |
| 42 | `tests/test_sdlc.py` | Modify | `resume`/`exits` validation; shipped flows |
| 43 | `engine/tests/test_flow_engine.py` | Modify | Revise end to end, resume, fallback |
| 44 | `engine/tests/test_discuss.py` | Create | The discussion |
| 45 | `engine/tests/test_flow_desk.py` | Modify | Buttons and the Revise section |
| 46 | `tests/test_sfactory.py` | Modify | The argv test: resume by ID; `[agent]` with and without `client` |
| 47 | `sf/runlog.py` | Modify | `streak` ends at an approval that carried a note |
| 48 | `tests/test_runlog.py` | Modify | The streak and a note |
| 49 | `tests/test_terminals.py` | Create | The contract every opener passes |
| 50 | `engine/tests/test_ops.py` | Modify | An answer refused before any flow starts |
| 51 | `sf/ui/html.py` | Modify | Answer boxes at the input size |
| 52 | `tests/test_callflow.py` | Modify | `resume` renamed and inherited in an expansion |
| 53 | `tests/test_agentsandbox.py` | Modify | The interactive document |
| 54 | `tests/test_brief.py` | Modify | A revised file where the original was |
| 55 | `engine/tests/test_activities.py` | Modify | A session kept while its agent runs; when a resume runs again |
| 56 | `tests/fixtures/agent-sessions/` | Create | What each client prints, trimmed: Claude's as captured, Codex's from its docs |

## Technical Design

### Flow of a revision

```
design → review → look-plan → report → approve ──approved──▶ build …
                                  ▲       │
                                  │       └─revise─▶ revise-design (resumes design's session) ─ok─┘
                                  └───────────────────────────────────────────────────────────────
merge: … approve-merge ─revise─▶ revise-merge (resumes build) ─ok─▶ verify → look → complete → gate →
       look-again → open-pr → name-in-pr → report-merge → approve-merge   (binds to the new head)

Discuss: `factory engine flow discuss RUN` → the person's session in the run's worktree → exit
         → nothing changed: still waiting │ changed: answer `revise` (discussed) → commit → same path
```

In the flow file:

```json
{"id": "approve", "block": "factory:approve", "exits": {"revise": "revise-design", "changes": "design", "rejected": "end"}},
{"id": "revise-design", "block": "factory:design-task", "side": true, "resume": "design",
 "description": "Revise the design",
 "instructions": "Change only what the person asked for: leave everything else as it is, and say in your summary what you changed.",
 "exits": {"ok": "report"}}
```

A `resume` step **is the resumed step again**: it takes that step's `model`, `budget_minutes`, `inputs`, `makes`,
`before`, `after` and `instructions` unless it sets them (its own instructions are added after the inherited ones).
No new block kind, no engine routing change: `_after` already routes `exits.ok` of any step.

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Approve with a note | `approved` plus a note, not a new outcome | It is an approval: `requires`, `preapproved` and the production rule keep working. It is not an approval *as is*, so the trust streak (D-7) ends there, as at a change |
| Where it is offered | Every human step except `binds: head` | A merge approval is for the work as it is; nothing changes after it |
| Where Revise is offered | Only a step with `exits.revise` (entry `outcomes`) | No revise path, no Revise and no Discuss |
| Session identity | `{client, session}` in `<state>/sessions/<run>/<step>.json` | No run log schema change; the sandbox does not let an agent write there |
| Who names the ID | The factory when the client allows (`--session-id`), else read from the output | Kept before the process starts, so a dead worker loses nothing |
| Which session a revision resumes | The newest record among the step itself and the step it names, same client | A second revision continues the first one, not the original |
| Client differences | A table of `Client` data, chosen by `[agent] client` | Flows and engine know only: name/report an ID, resume, open interactively. #370 extends the same table |
| Codex | Its entry and contract tests ship; `[agent] client = "codex"` is refused until #370 | The task names it as the second client to prove, but its commands cannot carry the deny list yet, and the deny list holds in every mode |
| Where an answer's rules live | One pure function, asked by the service before it starts the flow and again by `flow.answer` | A refusal inside the `flow_answer` activity ends the run failed |
| Resume failed | A resumed session that exits non-zero having changed nothing runs once more, fresh | No client's error text is parsed |
| `--continue` | Removed | It resumes whichever session ran last in the folder |
| Kept files of a revision | They count as the resumed step's (`work`) | Later steps and the decision's page must read the revised `incident.md`, not the old one |
| Discuss | The person runs the session; the engine then records and commits it as the revise step | No workflow holds a terminal open; the change of state is still a flow run |
| What a discussion started from | A record in the state folder, until the revise step has ended | A run held, failed or resumed between the answer and the step still credits and commits the person's changes; a workflow input would lose it |
| Desk terminal | Not built; a remote viewer is shown the command | A web terminal is a remote shell surface and a new dependency (Open Questions) |
| `discuss_in` | `engine.toml`, set by hand, default `terminal` | A machine preference; the file's own rule for new keys |

### The agent client port

```python
# plugins/factory/sfactory/agentclients.py
"""What differs between agent clients, as data: how each is run, names or reports a session, resumes one and opens it
for a person (docs/factory-toml.md, `[agent] client`). The flow and the engine know only these capabilities; a new
client is one entry. Standard library only.

In a command, `{args}` is where the factory's extra arguments go (model, folders, plugin, isolation, session) and
`{resume}` where `resume_args` go; a command without them takes both at its end, in that order."""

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
        interactive_command=("claude", "{prompt}", "--disallowedTools", "{disallowed_tools}"),
        interactive_isolation_args=("--settings", "{settings}"),
    ),
    "codex": Client(
        command=("codex", "exec", "--json", "--sandbox", "workspace-write", "{args}", "{resume}", "{prompt}"),
        result="codex-json",
        model_args=("--model", "{model}"),
        dir_args=("--add-dir", "{dir}"),
        resume_args=("resume", "{session}"),
        interactive_command=("codex", "--sandbox", "workspace-write", "{args}", "{resume}", "{prompt}"),
        fenced=False,  # until #370 gives it its deny list
    ),
    # a `[agent] command` of the project's own: the arguments it was always given, and no session until its keys say how
    "custom": Client(model_args=("--model", "{model}"), dir_args=("--add-dir", "{dir}"),
                     isolation_args=("--settings", "{settings}", "--permission-mode", "dontAsk")),
}
```

In `config.load`, the `[agent]` block takes its client-shaped defaults from the table (an explicit key wins):

```python
# plugins/factory/sfactory/config.py  (inside the parser, replacing the lines that set the client-shaped keys)
    agent = raw.get("agent", {})
    cfg.agent_client = str(agent.get("client", "custom" if "command" in agent else "claude"))
    spec = agentclients.CLIENTS.get(cfg.agent_client)
    if spec is None:
        raise ConfigError(f"{path}: agent.client must be one of {', '.join(agentclients.CLIENTS)}")
    if not spec.fenced:
        raise ConfigError(f"{path}: agent.client `{cfg.agent_client}` cannot run a step yet: its commands do not carry "
                          "the deny list")
    _client_keys(cfg, agent, spec, path)


def _client_keys(cfg: Config, agent: dict[str, Any], spec: agentclients.Client, path: Path) -> None:
    """The client-shaped `[agent]` keys: the project's own, else the client's."""

    def parts(key: str) -> list[str]:
        return [str(a) for a in agent.get(key, getattr(spec, key))]

    cfg.agent_command = parts("command")
    if not cfg.agent_command:
        raise ConfigError(f"{path}: agent.client `{cfg.agent_client}` needs agent.command")
    for key in ("model_args", "dir_args", "plugin_args", "isolation_args", "session_args", "resume_args",
                "interactive_command", "interactive_isolation_args"):
        setattr(cfg, f"agent_{key}", parts(key))
    if cfg.agent_resume_args and not any("{session}" in a for a in cfg.agent_resume_args):
        raise ConfigError(f"{path}: agent.resume_args must name {{session}}: resuming the latest session in the "
                          "folder would resume another step's")
    cfg.agent_isolation = str(agent.get("isolation", spec.isolation))
    cfg.agent_result = str(agent.get("result", spec.result))
    if cfg.agent_isolation == "sandbox" and not any("{settings}" in a for a in cfg.agent_isolation_args):
        raise ConfigError(f"{path}: agent.isolation \"sandbox\" needs {{settings}} in agent.isolation_args: without it "
                          "the agent would run with every command allowed and no sandbox")
```

(The rest of the `[agent]` block stays in `load`, as it is.) The contract tests build a `Config` from each entry through
`_client_keys`, so Codex is proven without being selectable.

`Config` gains `agent_client: str = "claude"`, `agent_session_args`, `agent_interactive_command`,
`agent_interactive_isolation_args`; every client-shaped field's default comes from `CLIENTS["claude"]`, and
`SECTIONS["agent"]` gains `client`, `session_args`, `interactive_command`, `interactive_isolation_args`.

### Command lines

```python
# plugins/factory/sfactory/runner.py
def _placed(command: list[str], extra: list[str], resume: list[str]) -> list[str]:
    """`command` with `{args}` and `{resume}` put where it names them, else at its end."""
    out: list[str] = []
    for part in command:
        out += extra if part == "{args}" else resume if part == "{resume}" else [part]
    return out + ([] if "{args}" in command else extra) + ([] if "{resume}" in command else resume)


def agent_argv(cfg: Config, prompt: str, model: str = "", tools: list[str] | None = None,
               deny: tuple[str, ...] = (), dirs: tuple[str, ...] = (), settings: Path | None = None,
               session: str = "", resume: bool = False, interactive: bool = False) -> list[str]:
    """The agent command with its placeholders filled. `session`: the session's ID; with `resume` it is continued
    (`[agent] resume_args`), else a new one is given that name where the client can (`[agent] session_args`).
    `interactive`: `[agent] interactive_command`, for a person at a terminal. `tools`, `deny`, `dirs` and `settings`
    as before; FLOW_DENIED is always denied."""
    fill = {
        "{prompt}": prompt,
        "{allowed_tools}": ",".join(_allowed(cfg, tools, settings is not None)),
        "{disallowed_tools}": ",".join(dict.fromkeys([*cfg.agent_disallowed_tools, *FLOW_DENIED, *deny])),
    }

    def filled(part: str) -> str:
        for k, v in fill.items():
            part = part.replace(k, v)
        return part.replace("{default_branch}", cfg.default_branch)

    extra: list[str] = []
    if model:
        extra += [a.replace("{model}", model) for a in cfg.agent_model_args]
    if session and not resume:
        extra += [a.replace("{session}", session) for a in cfg.agent_session_args]
    for folder in dirs:
        extra += [a.replace("{dir}", folder) for a in cfg.agent_dir_args]
    if code := pin.code():
        extra += [a.replace("{plugin}", code) for a in cfg.agent_plugin_args]
    if settings is not None:
        isolation = cfg.agent_interactive_isolation_args if interactive else cfg.agent_isolation_args
        extra += [a.replace("{settings}", str(settings)) for a in isolation]
    resumed = [a.replace("{session}", session) for a in cfg.agent_resume_args] if resume else []
    command = cfg.agent_interactive_command if interactive else cfg.agent_command
    # placeholders are placed first: a prompt that holds `{args}` is text, never a place
    return [filled(p) for p in _placed(command, extra, resumed)]
```

`agent_invocation` gains the same `session`, `resume`, `interactive` arguments and passes `interactive` to
`agentsandbox.write`. `_placed` runs on the template before `filled`, so the prompt is never read as a placeholder.
`FLOW_DENIED` gains `"Bash(factory engine flow discuss*)"` and `"Bash(factory engine do discuss*)"`.

`agentsandbox`: `Format.render`, `build` and `write` take `interactive: bool = False`. For `_claude` with
`interactive`, `permissions` holds only `deny` (no `defaultMode`, no `denyInsteadOfPrompting`); the `sandbox` block is
identical. `verify` still judges the unattended document only.

`agentresult`: `AgentResult` gains `session: str = ""`. `_claude_stream` and `_claude_json` set it from any event's
`session_id`. New reader:

```python
# plugins/factory/sfactory/agentresult.py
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
```

### Session records

```python
# plugins/factory/sfactory/agentsession.py
"""Agent session IDs, one file per run and step, in the factory's state folder: written by the factory only (no
agent's box lets it write there), never a dependency (a run's record is enough to start fresh). Standard library only."""

from __future__ import annotations

import json
import shutil
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from . import runlog


def folder(run_id: str) -> Path:
    return runlog.db_path().parent / "sessions" / run_id


def keep(run_id: str, step: str, client: str, session: str, at: int = 0) -> None:
    """Record the session `step` runs in, at `at` (now; a test names its own). An empty ID records nothing."""
    if not session:
        return
    path = folder(run_id) / f"{step}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"client": client, "session": session, "at": at or time.time_ns()}))
    tmp.replace(path)


def forget(run_id: str) -> None:
    """The run is over: its session records go (the client's own transcripts are the client's)."""
    shutil.rmtree(folder(run_id), ignore_errors=True)


def latest(run_id: str, steps: Sequence[str], client: str) -> str:
    """The newest session ID any of `steps` recorded in this run with this client; "" when there is none. A record
    of another client, or one that cannot be read, is none."""
    found: list[tuple[int, str]] = []
    for step in steps:
        try:
            data = json.loads((folder(run_id) / f"{step}.json").read_text())
            if data["client"] == client and data["session"]:
                found.append((int(data["at"]), str(data["session"])))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return max(found)[1] if found else ""


@dataclass(frozen=True)
class Choice:
    session: str  # "" when the client names its own new session
    resume: bool
    said: str  # what happened, for a step that wanted an earlier session; else ""


def choose(run_id: str, step: str, resume_from: str, own: bool, client: str, can_resume: bool, can_name: bool,
           fresh: bool = False) -> Choice:
    """The one rule, the engine's and a discussion's. Wanted: with `own` (a check sent back) the step's own session;
    with `resume_from` (a revision) the newest of the step's and that step's. No record, another client, a client
    that cannot resume, or `fresh` (a resume that failed): a new session, named here where the client allows."""
    wanted = [step] if own else [step, resume_from] if resume_from else []
    found = latest(run_id, wanted, client) if wanted and can_resume else ""
    if found and not fresh:
        return Choice(found, True, f"resumed the {resume_from or step} step's session")
    why = "the session could not be resumed" if fresh else "no session to resume" if wanted else ""
    return Choice(str(uuid.uuid4()) if can_name else "", False, f"started fresh: {why}" if why else "")
```

### The agent activity

`StepInput` gains `run_id: str = ""`, `step: str = ""`, `resume_from: str = ""` and `fallback_prompt: str = ""` (the
prompt when a resume was wanted and there is no session). `resume` keeps meaning "continue this step's own session".

```python
# eng/activities/agent.py  (inside `run_agent_session`, before the argv is built; again with fresh=True on a failed resume)
    chosen = agentsession.choose(inp.run_id, inp.step, inp.resume_from, inp.resume, wcfg.agent_client,
                                 bool(wcfg.agent_resume_args), bool(wcfg.agent_session_args), fresh)
    wanted = inp.resume or bool(inp.resume_from)
    prompt = inp.prompt if chosen.resume or not wanted else inp.fallback_prompt or inp.prompt
```

Rules inside `run_agent_session`:

- `agentsession.keep(...)` before the process starts when the ID is known. Else, in the heartbeat loop, read
  the new output with `agentresult.read` until `.session` is set, and keep it. After settle, keep
  `result.session or chosen.session`.
- Resumed, ended on its own (`stop is None`) with `code != 0` and `runner.did_work(...)` false: log it and run once
  more with `fresh=True`, in the same activity and budget.
- When `inp.resume_from` is set, `chosen.said` goes to `sessions/<run>/<step>.how`, and `_close_outputs` appends
  `session: <words>` to the step's note.

### The workflow

In `_drive`, the agent branch changes in two places (the rest is as it is):

```python
# eng/workflows/flow.py  (FlowWorkflow._drive)
            began = await self._state("flow_begin", this, FlowStepResult)
            assert isinstance(began, FlowStepResult)
            if not began.ok:
                continue
            this = this.model_copy(update={"discussed": began.discussed})  # flow_check and flow_end read it too
            assert paths is not None
            budget = timedelta(minutes=nxt.budget_minutes)
            agents += 1
            timed_out, problem, prompt, resume = False, "", nxt.prompt, False
            fallback, done = "", began.discussed  # a person's own session did this step's work
            began_at, turns = workflow.now(), 0
            while True:
                left = budget - (workflow.now() - began_at)
                result = "ok"
                if not done:  # a discussion already did this step's first turn
                    try:
                        session = await workflow.execute_activity(
                            "run_agent_session",
                            StepInput(repo=ref.repo, paths=paths, prompt=prompt, model=nxt.model,
                                      edits_rules=nxt.edits_rules, run_id=self.run_id, step=nxt.step,
                                      resume_from="" if resume else nxt.resume_from, fallback_prompt=fallback,
                                      budget_minutes=max(1, int(left.total_seconds() // 60)), resume=resume),
                            result_type=StepResult, **agent_options(left),
                            summary=f"agent: {prompt.splitlines()[0][:80]}")
                        result = "ok" if session.ok else "failed"
                        problem = "" if session.ok else session.message
                    except ActivityError as e:
                        result, timed_out = "failed", over_budget(e)
                        problem = str(e.cause or e)[:500]
                done = False
                if result != "ok":
                    break
                # ... flow_check and its bounds, unchanged, ending in:
                prompt, fallback, resume = checked.feedback, f"{nxt.prompt}\n\n{checked.feedback}", True
```

Workflow code changes are safe: `FlowWorkflow` is `PINNED` and every answer starts a new workflow.

`flow_answer` passes `inp.outcome`, `inp.note` as today. `flow_next` sets `FlowNext.resume_from =
entry.get("resume", "")`. `flow_begin` reads the discussion's record (`discuss.pending`): when it is
`answered` and names this step, it passes its base to `factory_flow.begin`, skips the cost cap (ending the run would lose
uncommitted work) and returns `discussed=True`. It only reads, so a second try, or a run resumed after a failure, gets the
same answer. `flow_end` removes the file, once `factory_flow.end` has committed the work.

### Outcomes, answers, notes

`catalog.toml`: `human_outcomes = ["approved", "revise", "changes", "rejected", "timeout"]`.

```python
# plugins/factory/sfactory/flow.py  (in `_entry`, human branch: replaces the `outcomes=` argument)
                     outcomes=[o for o in project.catalog.human_outcomes
                               if o != "revise" or "revise" in value.get("exits", {})],
```

```python
# plugins/factory/sfactory/flow.py
def takes_note(entry: dict[str, Any]) -> bool:
    """An approval here may carry a note: not one bound to the head, since nothing changes the work after it."""
    return entry.get("binds") != "head"


def answer_refusal(outcomes: Sequence[str], approve_note: bool, outcome: str, person: bool, note: str) -> str:
    """Why this answer cannot be taken, in words; "" when it can. The one rule: the service asks before it starts the
    flow, `answer` asks again as it records."""
    if outcome not in outcomes:
        return f"an answer is one of {', '.join(outcomes)}"
    if outcome == "revise" and not (person and note.strip()):
        return "revise is a person's, with what to change (--note)"
    if outcome == "approved" and note.strip() and not approve_note:
        return "this approval takes no note: the work is not changed after it (revise it, or approve with no note)"
    return ""


def answer(project: sdlc.Project, run_id: str, step: str, outcome: str, who: str = "",
           person: bool = False, note: str = "", again: bool = False) -> dict[str, Any]:
    """A human step's answer: one of the step's outcomes, which picks its exit; recorded with who gave it and whether
    a person did. `note`: the person's words. With `approved` they go to later agent steps (not at a decision bound to
    the head: nothing is changed after it); `revise` needs them and a person. `again`: the engine is trying the same
    answer a second time, so one already recorded stands."""
    run = _reload(run_id)
    if again and run.steps and (last := run.steps[-1]).ended and (last.step, last.result, last.who) == (step, outcome, who):
        _keep_words(run_id, last, step, note)
        return {"step": step, "ok": True, "result": outcome}
    entry = _expect(project, run, step, ("human",))
    if said := answer_refusal(entry["outcomes"], takes_note(entry), outcome, person, note):
        raise FlowError(said)
    if run.open_step is None:
        runlog.begin(run_id, step)
    basis = version(run) if entry.get("binds") == "head" else ""
    row = runlog.end(run_id, outcome, who=who, person=person, basis=basis)
    _keep_words(run_id, row, step, note)
    return {"step": step, "ok": True, "result": outcome}


def approval_notes(project: sdlc.Project, run: runlog.Run) -> list[str]:
    """The notes a person gave with an approval, one line per human step, from its latest decision."""
    notes = {o["seq"]: str(o.get("note") or "").strip() for o in runlog.outputs(run.id)}
    lines = []
    for entry in plan(project, run.process):
        if entry["kind"] != "human":
            continue
        row = decision(run, entry["id"], project.catalog.human_outcomes)
        if row and row.result == "approved" and not row.auto and notes.get(row.seq):
            lines.append(f"- {entry['name']}: {notes[row.seq]}")
    return lines
```

`ops.answer_flow` calls `answer_refusal(item["outcomes"], item["approve_note"], outcome, person, note)` in place of its
own outcomes check and raises `OpError`, so a wrong answer from the Desk, the API or the CLI is refused with the run
still waiting. `runlog.streak` reads each answer's note (`LEFT JOIN outputs`) and ends the count at an approval that has
one.

`context()` adds, before the re-entry paragraph:

```python
# plugins/factory/sfactory/flow.py  (inside `context`)
    if said := approval_notes(project, run):
        lines.append("The person approved and added these notes (for your work; nothing to re-check):\n" + "\n".join(said))
```

### What a revise step is told

A revise step has "run before" when the step it resumes has. One helper, used by `_reasons`, `feedback`,
`reentry_files` and `_write_reentry` in place of `r.step == entry["id"]`:

```python
# plugins/factory/sfactory/flow.py
def _mine(entry: dict[str, Any]) -> frozenset[str]:
    """The step ids whose attempts are this step's earlier attempts: itself, and the step it resumes."""
    return frozenset({entry["id"], entry.get("resume") or entry["id"]})
```

`_sends_back` returns True for `("revise", "changes", "rejected")`, and `_reasons` words a `revise` row exactly as a
`changes` row (skills match "the person asked for changes, in these words"):

```python
# plugins/factory/sfactory/flow.py  (in `_reasons`)
        if r.result in ("changes", "revise") and said:
            why.append(f"- {name}: the person asked for changes, in these words: {said}")
        elif r.result in ("changes", "revise"):
```

So `revise-design` gets the words, `previous.md` of the design step, and `changes.md` with what the design review
changed since. The catch-up merge (#362) applies as for any sent-back step, except with a discussed base.

```python
# plugins/factory/sfactory/flow.py
def _open_outputs(run: runlog.Run, row: runlog.StepRow, base: str = "") -> None:
    """A step attempt starts: its output folder, and the working tree it starts from (`base`: the tree a person's
    session started from, when the step's work is already done)."""
    outputs.folder(run.id, row.step, row.attempt).mkdir(parents=True, exist_ok=True)
    if not base:
        try:
            base = outputs.snapshot(Path(run.root))
        except OSError:
            base = ""
    runlog.output_begin(run.id, row.seq, row.step, row.attempt, base)
```

`begin(..., base: str = "")` passes it to `_begin`, which calls `_open_outputs(run, row, base)` and skips
`catches_up` when `base` is set. Its "already open" branch calls `_open_outputs(run, open_row, base)` too when the attempt
has no output record: a worker that died between the step's row and that record must not make `_close_outputs` start from
a tree that already holds the work.

### A revision's kept files count as the work they revise

```python
# plugins/factory/sfactory/flow.py
def produced(project: sdlc.Project, run: runlog.Run) -> list[dict[str, Any]]:
    """The run's step outputs, each with `work`: the step whose work it is (a revision's is the step it resumes)."""
    works = {e["id"]: e.get("resume") or e["id"] for e in plan(project, run.process)}
    return [{**o, "work": works.get(o["step"], o["step"])} for o in runlog.outputs(run.id)]


def _latest_kept(project: sdlc.Project, run: runlog.Run, step: str, file: str) -> Path | None:
    """The file as the latest attempt of `step`'s work (itself or a revision of it) kept it."""
    for o in reversed(produced(project, run)):
        if o["work"] == step and file in {k["name"] for k in o["kept"]}:
            return outputs.folder(run.id, o["step"], o["attempt"]) / file
    return None
```

`_from_file` and `preapproved` use these (`preapproved` takes `project`). In `brief.py`, `_kept(project, run, left)`
keys and names files by `work` (`"from": work`) and builds each path from the real step; `build` and `deliverables`
pass the project (`deliverables` callers follow).

### Definitions and validation (`sdlc.py`)

- `KIND_SETTINGS["agent"]` gains `exits`, `resume`; `_entry` copies `exits` and `resume` for agent steps.
- `_pass_target` covers agents: key `{"script": "ok", "agent": "ok", "human": "approved"}`; `lap_problems` adds an
  agent's `exits.ok` to `jumps`.
- Problems, each worded for the flow's author: an agent step's `exits` has a key other than `ok`; `resume` is not an
  earlier agent step of the flow with the same block; a `resume` step is not `side: true` or has no `exits.ok`; a
  human `exits.revise` does not name a `resume` step.
- `side_pruned` also leaves out a side path whose `resume` names a step the flow does not have, with its usual note:
  a project's flow that extends a shipped one and skips the resumed step keeps checking clean, without Revise there.
  `_referrers` (the editor's Remove) counts `resume` as leading to the step.
- Inheritance, applied by `process_problems` before its step checks and by `callflow.expand` on the expanded steps
  (after `_rewrite`, which also renames `resume`):

```python
# plugins/factory/sfactory/sdlc.py
INHERITED = ("model", "budget_minutes", "inputs", "makes", "before", "after")


def resumed_steps(steps: list[Any]) -> list[Any]:
    """Each step that `resume`s another, filled in as that step again: its settings unless the step sets its own,
    and its instructions before the step's. Pure; a `resume` that names nothing is left for `check`."""
    by = {s["id"]: s for s in steps if isinstance(s, dict) and isinstance(s.get("id"), str)}
    out = []
    for step in steps:
        target = by.get(step.get("resume")) if isinstance(step, dict) else None
        if target is None:
            out.append(step)
            continue
        made = {**{k: copy.deepcopy(target[k]) for k in INHERITED if k in target}, **step}
        said = [s for s in (target.get("instructions"), step.get("instructions")) if s]
        if said:
            made["instructions"] = "\n\n".join(said)
        out.append(made)
    return out
```

### Shipped flows

Each revise step is placed right after its human step (never next to `sync`/`recheck`: side steps in a row are one
side path), with the instructions above.

| Flow | Human step → side step | resumes | `exits.ok` |
|---|---|---|---|
| feature-delivery | approve → `revise-design` | design | report |
| feature-delivery | approve-merge → `revise-merge` | build | verify |
| quick-change | approve-merge → `revise-merge` | build | verify |
| incident | approve → `revise-write` | write | approve |
| architecture-doc, release-notes | approve → `revise-write` | write | check |
| task-intake | approve → `revise-draft` | draft | check |
| quality-fix (patch) | approve `exits` adds `revise: revise-design` | | |
| design-to-main (patch) | approve-merge `exits`: revise → `revise-merge`; `set` `revise-merge`: `block` design-task, `resume` design, `exits.ok` complete | design | complete |

`move-tasks` has no author agent: no Revise.

### Configuring it

A human step's panel gets one section, **Revise**: on or off, **Who revises** (an earlier agent step), **Then
continue from** (a step). It is one new op in the draft/publish machinery, so the person never edits `exits`:

```python
# plugins/factory/sfactory/flow.py
REVISE_ONLY = ("Change only what the person asked for: leave everything else as it is, and say in your summary what "
               "you changed.")


@dataclass(frozen=True)
class SetRevise:
    """A human step's Revise: `by` revises ("" turns it off), then the run goes on from `then`."""
    step: str
    by: str
    then: str
```

`SetRevise` joins `Op`, `OP_KINDS` (as `set-revise`) and `_structure`: it finds the human step; reuses its current
`exits.revise` step id, else `revise-<step>`; on, it writes the side step (`block` of `by`, `side`, `resume: by`,
`instructions: REVISE_ONLY`, `exits.ok: then`) right after the human step and sets `exits.revise`; off, it removes the
route and the side step (only one that nothing else leads to). Defaults the form shows: *Who revises* = the step
that kept the first reviewed file that is not the report, else `exits.changes` if it is an agent step, else the
nearest earlier agent step. *Then continue from* = the last `factory:report` step before the human step, else the
human step; for `binds: head`, the first `factory:verify` after *Who revises*. Its label in `CHANGE_LABELS`: "Revise".

The section's states: **On** (the two choices, filled in), **Off** (the box unticked, the choices hidden, "A small change
goes through Ask for changes."), **no author** (no earlier agent step, as in `move-tasks`: "No agent step comes before
this one, so there is nobody to revise.", nothing to press) and **read only** (no form token: the choices as words). The
button is the product's "Add to the draft".

### Discuss

```python
# eng/discuss.py
def held(run_id: str) -> Path:
    """The lock a discussion holds while its session is open."""
    return agentsession.folder(run_id) / "discussion" / "lock"  # a folder: a step may be called anything


def pending(run_id: str) -> Path:
    """{"step", "attempt", "base", "since", "answered"}: the tree and the time the first unrecorded discussion started
    from, kept until the revise step that records its changes has ended (`flow_end`). `answered`: the person's answer was
    given, so `flow_begin` takes the step's work as done."""
    return agentsession.folder(run_id) / "discussion" / "record.json"


def changed(run_id: str, worktree: Path) -> bool:
    """The pending discussion changed something: the tree, or a file in the revise attempt's output folder (some flows'
    work is only a kept file, `incident.md`). `runner.did_work` is the rule."""


def refusal(settings: EngineSettings, run_id: str) -> str:
    """Why this run's decision cannot be discussed, in words; "" when it can."""
```

`refusal` returns, in this order: inside a flow step; no such run; a session run ("you are already talking to it");
not waiting on a person; the step has no `exits.revise`; the client has no `interactive_command`; no worktree on this
machine; a discussion is already open (`locks.held(..., blocking=False)`).

`discuss(client, settings, run_id, who)`, run only by the CLI in the person's terminal:

1. `refusal` → `OpError`. Hold `held(run_id)` and `process.WorktreeLock(worktree)`.
2. Keep the `pending` there is, else write one: the revise step, its next attempt, `outputs.snapshot(worktree)`, now.
   Make that attempt's output folder and its inputs (`flow.prepare_inputs`); a problem there refuses the discussion.
3. Prompt: `/<skill> <subject>`, the revise step's instructions, `flow.context(..., again=False)` for that attempt
   (`again=False` leaves out the re-entry paragraph and its files: nothing has sent the step back yet, and `begin` has
   not written them), then "The person is here. Ask what to change, change only that, and leave the rest.
   Do not commit and do not answer the decision; when they are done, tell them to exit." With no session to resume,
   it names the files under review (the brief's `files`) and the resumed step's kept folder.
4. argv: `agent_invocation(..., interactive=True, session=…, resume=…)` from `agentsession.choose(run, revise step,
   resumed step, False, …)`; the chosen ID is kept before the session starts. Environment: `run_env` plus
   `FACTORY_FLOW_RUN=<run>`, so every CLI refuses to answer. The parent ignores `SIGINT` and `SIGHUP` while the child
   runs, so closing the terminal still reaches step 5. A resumed session that exits non-zero with nothing changed
   runs once more, fresh.
5. A changed protected rule (`rulesguard.violations`) → say which, record nothing, keep `pending`. Not `changed(...)`
   → delete `pending`, print "Nothing changed: the decision still waits." Else
   `ops.answer_flow(..., "revise", note="We discussed it in a session; changes.md has what changed.",
   discussed=True)` and print "Recorded: <N> files changed. The run goes on and asks you again."

A file the step `makes` that the discussion did not leave (`build.md` at a merge) must not end the run: with
`FlowStepInput.discussed` set, `flow_check` passes `discussed=True` to `flow.check`, which then also fails on a missing
`makes`, with the feedback "Save <files> in <folder>; change nothing else." It goes to the discussion's own session
like any failed check.

`ops.answer_flow` gains `discussed: bool = False`. With it, once its checks pass and before it starts the flow, it marks
`pending` `answered`. Without it, it refuses while `held` is taken ("a discussion is open on this run: end it first") or
while `pending` exists and `changed(...)` ("a discussion left changes that are not recorded: run `factory engine flow
discuss RUN` again"), and removes a `pending` that changed nothing. `ops.stop_preview` and `ops.stop_run` refuse while `held` is taken, in the same words
(stopping removes the worktree under the person's session), and `stop_run` calls `agentsession.forget`.

**Opening it.**

```python
# plugins/factory/sfactory/hostos.py
def _applescript(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def start_here(argv: list[str], settle: float = 2.0) -> tuple[int, str]:
    """A Runner for a command that lives as long as its window: started in a session of its own and never waited for,
    past the moment it takes to fail (`settle` seconds)."""
    try:
        child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 start_new_session=True)
        return child.wait(timeout=settle), ""
    except subprocess.TimeoutExpired:
        threading.Thread(target=child.wait, name="reap-terminal", daemon=True).start()
        return 0, ""
    except OSError as exc:
        return 127, str(exc)


@dataclass(frozen=True)
class Terminal:
    argv: Callable[[str], list[str]]  # a shell line -> the command that runs it in a new window
    run: Runner  # `run_here` for a command that returns at once, `start_here` for one that is the window


TERMINALS: dict[str, Terminal] = {
    "darwin": Terminal(lambda line: ["osascript", "-e", f'tell application "Terminal" to do script {_applescript(line)}',
                                     "-e", 'tell application "Terminal" to activate'], run_here),
    "linux": Terminal(lambda line: ["x-terminal-emulator", "-e", "sh", "-c", line], start_here),
}


def open_terminal(line: str, run: Runner | None = None) -> bool:
    """Run a shell line in a new terminal window of this machine; False where it has none or it failed."""
    terminal = TERMINALS.get(PLATFORM)
    if terminal is None:
        return False
    cmd = terminal.argv(line)
    return shutil.which(cmd[0]) is not None and (run or terminal.run)(cmd)[0] == 0
```

```python
# plugins/factory/sfactory/terminals.py
"""Where a discussion opens (engine.toml `discuss_in`): one function per place, `(folder, argv, title) -> opened`.
Each returns False when it cannot, and the face then shows the command. Standard library only."""

from __future__ import annotations

import shlex
from collections.abc import Callable
from pathlib import Path

from . import hostos


def _line(folder: Path, argv: list[str]) -> str:
    return f"cd {shlex.quote(str(folder))} && {shlex.join(argv)}"


def _terminal(folder: Path, argv: list[str], title: str, run: hostos.Runner | None) -> bool:
    return hostos.open_terminal(_line(folder, argv), run)


def _orca(folder: Path, argv: list[str], title: str, run: hostos.Runner | None) -> bool:
    orca = hostos.find_tool("orca")
    return bool(orca) and (run or hostos.run_here)([orca, "terminal", "create", "--worktree", "active", "--title", title,
                               "--command", _line(folder, argv), "--json"])[0] == 0


OPENERS: dict[str, Callable[[Path, list[str], str, hostos.Runner | None], bool]] = {"terminal": _terminal, "orca": _orca}


def open_in(where: str, folder: Path, argv: list[str], title: str, run: hostos.Runner | None = None) -> bool:
    return OPENERS[where](folder, argv, title, run)
```

`settings.py`: `discuss_in: str = "terminal"`, in `KEYS`, validated against `terminals.OPENERS`.

**Faces.** `api.Action("discuss", "/decisions/discuss", "open a discussion with the agent that wrote the work",
_discuss, (Field("run", "the run's id"),))`. `_discuss` refuses a non-person, then `discuss.refusal`; with
`ctx.local` it calls `terminals.open_in(settings.discuss_in, worktree, ["factory", "engine", "flow", "discuss",
run_id], title, run)` and logs `discuss-open`; returns `{"opened": bool, "command": "factory engine flow discuss
<run>", "machine": settings.machine}`. `Ctx.local: bool = False`; the Desk sets it when the request's `Host` is
loopback (not `public_url`); `factory engine do` sets it; API tokens never do. CLI: `fs.add_parser("discuss")` with
`run`, refusing inside a flow step.

**Desk.** A waiting item carries `approve_note` (`takes_note`), `author` (the name of the step a revision resumes, ""
with no revise path), `goes_on` (the name of the step the revision's `exits.ok` leads to, "" when it is this decision),
`goes_to` (the name of the step `exits.changes` leads to), `discuss` (revise path, engine run,
client with `interactive_command`) and `discussion`: `""`, `"open"` (`discuss.held` is taken) or `"unrecorded"`
(`pending` exists and `discuss.changed`), the last two added by the engine's `extra` in `ops.inbox`.

Buttons in order: Approve, "Approve with a note…", "Revise…", Discuss, "Ask for changes…", "Reject…", each only when
it applies (a form's boxes still move Approve to its page). A row of the Inbox shows the first ones a person needs in
passing, Approve and "Revise…" ("Ask for changes…" where there is no Revise), then "More answers", a link that opens the
decision; the panel and the page show all. Revise and Ask for changes each say, above their box, what they do.

A discussion replaces the answers while it needs the person: `open` shows "In discussion on <machine>: exit the session
there to go on."; `unrecorded` shows "A discussion left changes that are not recorded yet." with the button "Continue the
discussion" (the same action) and the command.

```python
# eng/desk/inbox_pages.py
ANSWERS = ("approved", "revise", "changes", "rejected")
NEEDS_WORDS = {"revise": "Revise…", "changes": "Ask for changes…"}


def effect(item: dict[str, Any], outcome: str) -> str:
    """What an answer that needs words does, in one plain line above its box."""
    if outcome == "revise":
        on = f'The run goes on from “{item["goes_on"]}” and asks you again.' if item.get("goes_on") else "Then you are asked again."
        return f'The agent of “{item["author"]}” changes only this. {on}'
    back = f'“{item["goes_to"]}”' if item.get("goes_to") else "an earlier step"
    return f"The work goes back to {back} and through every step after it. Then you are asked again."


def _discuss(item: dict[str, Any], form: str, then: str, keep: str, label: str = "Discuss") -> str:
    fields = {"run": item["run"], "then": then or key_of(item), "keep": keep, "form": form}
    return (f'<form method="post" action="/act/discuss">{hidden(fields)}'
            f'<button type="submit" class=secondary>{e(label)}</button></form>')


def _choices(item: dict[str, Any], form: str, then: str = "", keep: str = "", at: str = "",
             css: str = "", row: str = "") -> str:
    """The answers one decision takes: Approve is one press, or with a note; Revise and a change need their words;
    Discuss opens the author's session; Reject asks again. `css`: how Approve looks; `at`: tells a row's fields from
    the panel's; `row`: the decision's own address, on a row, which shows the first answers and leads to the rest."""
    if item.get("discussion"):
        return _in_discussion(item, form, then, keep)
    outcomes = [o for o in ANSWERS if o in item.get("outcomes", [])]
    words_for = [o for o in NEEDS_WORDS if o in outcomes]
    out = ""
    if "approved" in outcomes and not item.get("boxes"):
        out += _form(item, form, then, keep, "approved", "", OUTCOME_LABELS["approved"], css)
        if item.get("approve_note") and not row:
            words = note_field(at + "ok-" + item["run"], "A note for later steps")
            out += ui.reveal("Approve with a note…", _form(item, form, then, keep, "approved", words,
                                                           "Approve with this note"))
    for outcome in words_for[:1] if row else words_for:
        words = (f'<p class="note">{e(effect(item, outcome))}</p>'
                 + note_field(at + outcome + "-" + item["run"]).replace("<textarea ", "<textarea required "))
        out += ui.reveal(NEEDS_WORDS[outcome], _form(item, form, then, keep, outcome, words, OUTCOME_LABELS[outcome]))
        if outcome == "revise" and item.get("discuss") and not row:
            out += _discuss(item, form, then, keep)
    if row:
        return out + link(row, "More answers")
    if "rejected" in outcomes:
        sure = f'<p>Reject “{e(item["step_name"])}” for this run?</p>'
        out += ui.reveal("Reject…", _form(item, form, then, keep, "rejected", sure, "Yes, reject", " class=danger"))
    return out
```

`_in_discussion` draws the two states above. `pages.py`: `note_field(key: str, label: str = "What to change", name:
str = "note")`; `OUTCOME_LABELS["revise"] = "Revise"`, `OUTCOME_WORDS["revise"] = "Revise"`, `STEP_STATES["revise"] =
("degraded", "Revision asked")` and the same entry in the run-state map beside `changes`; `"discuss"` in `ACTIONS`.

`server.py`: `discuss` reads `then` and `keep` as `answer` does, and `after` returns to the Inbox with that decision open
and `done=discuss`. Its notice, `pages.discuss_notice(opened, machine, command)`: "Opened on <machine>: talk to the agent,
then exit.", else "Cannot be opened from here. On <machine>, run:" followed by the command in a `<code>` of its own that
selects in one press and wraps on a phone (`notice()` escapes its text, so it is not used for this one).

`decide_page` keeps its one answers form with two note fields of their own names: `approve_note` ("A note for later
steps (sent with Approve)", only where the item takes one) and `note` ("What to change (sent with Revise or Ask for
changes)"), with the effect line of each answer under it. Discuss is a form of its own after it, never inside. The
server sends `approve_note` with an approval and `note` with the other answers. Words in the other field are never
dropped: the answer is refused ("You wrote what to change: press Revise or Ask for changes, or clear it to approve"; "Your
words are in the note for later steps: move them to What to change") on the same page, with both fields as typed. The
words check covers `revise`.

A decision asked again after a revision leads with it: `brief.case` sets `revised` to the summary of the
`resume` step that ended ok since this step's last answer (the count of files it changed when it left no summary, as a
discussion may; "" when none ended ok), and `case_html` shows "Revised as you asked: <summary>" above the finding.

`sf/ui/html.py`: `details.answer textarea` and the decision page's text areas use `font-size:var(--size-input)`, so a
phone does not zoom in when one is focused.

## Constraints & Verification

- Names are those above. No flow or engine code names a client's flag, path or event: only `agentclients.py` and the
  readers in `agentresult.py` do.
- Never parse a client's transcript files. Never store a session ID in the run log, the worktree or `outputs/`.
- OS commands only in `hostos.py` (`factory os check`). No red-against-green in the new buttons or states.
- Errors: unknown `[agent] client`, a client not `fenced`, a custom client with no command, `resume_args`
  without `{session}`, a sandbox without `{settings}` → `ConfigError`. A missing or damaged session record → fresh. A terminal that cannot open → show the command. A
  refused discussion → its reason, nothing changed.
- Behaviour that changes for a project, all three said in `docs/factory-toml.md`: with its own `[agent] command` and no
  `client` it no longer gets `--continue` (a failed check goes to a fresh session with the full prompt); an explicit
  `resume_args` without `{session}`, the old documented `["--continue"]` among them, is refused with what to write;
  `isolation = "sandbox"` without `{settings}` in `isolation_args` is refused. Its model, folder and isolation
  arguments stay as they were.
- `flow_close` calls `agentsession.forget` when the run did not end failed (a failed one can be resumed).
- Do not: add a block kind or an outcome for "approve with a note"; let a face write the run log; add a web
  terminal; change `sync`/`recheck`.
- Verify once, by hand, against the installed client before relying on it (a paid call: never in `factory verify` or CI),
  fix the `Client` entry to what it prints, and keep the trimmed output as the sample T3 reads. Codex and Orca are not
  installed here: their lines stay as documented until #370 and until a machine with Orca runs them. A build that may not
  start the client writes the Claude sample from its documented events, says so in the pull request, and the person runs
  the two commands before the merge:
  `claude -p --session-id <uuid>` then `claude -p --resume <uuid>`; `codex exec … resume <id> "<prompt>"` and
  `codex resume <id> "<prompt>"` flag order; `orca terminal create --worktree`.
- Gate: `factory verify`.

## Testing Approach

No test starts a real agent: the engine tests' stand-in agent command records its argv and prints events. Reuse the
fixtures of `tests/test_flow.py`, `tests/test_reentry.py`, `engine/tests/test_flow_engine.py` and
`engine/tests/test_flow_desk.py`. The engine fixture's agent is a `[agent] command` of its own: it gains `session_args`
and `resume_args` that name `{session}`, else no test there could resume.

Tests that hold today's behaviour and are rewritten: `test_a_failing_check_goes_back_to_the_agent_in_the_same_session_and_passes`
(`engine/tests/test_flow_engine.py`) and `test_a_resumed_prompt_appends_the_clients_resume_args`
(`tests/test_sfactory.py`), from `--continue` to the ID; `test_every_library_flow_expands_to_its_own_steps`
(`tests/test_callflow.py`), which compares with `sdlc.resumed_steps(data["steps"])`.

The two looks are not taken by the flow: this repo has no `[look] serve`. A person checks both pages at 390 px and at
desk width, in both themes, before the merge; T12 holds what a test can.

| # | Test | File | Kind or tier | Description |
|---|---|---|---|---|
| T1 | client contract | `tests/test_agentsession.py` | unit | For every entry of `CLIENTS`: resume args name `{session}` and never `--continue`; argv with and without resume places args once; a `fenced` entry's commands carry `{disallowed_tools}`; `custom` offers no session and no Discuss |
| T2 | store | `tests/test_agentsession.py` | unit | Newest among steps wins, by the recorded time and not the order written; another client, a damaged file and no record give ""; `forget` removes a run's records |
| T2b | config | `tests/test_sfactory.py` | unit | A command with no `client` keeps its model, folder and isolation args; codex, `--continue` and a sandbox without `{settings}` are refused in words |
| T3 | readers | `tests/test_agentresult.py` | unit | From the kept samples, `claude-stream` and `codex-json` report the session; every format still never raises |
| T4 | terminals | `tests/test_hostos.py` | unit | Every OS has a terminal; a quote in the line is escaped; no tool → False; `start_here` returns while its command still runs, and reports one that fails at once |
| T4b | openers | `tests/test_terminals.py` | unit | Every entry of `OPENERS`, through a recorded runner: opened, tool missing, command failed; a space or quote in the folder survives |
| T4c | interactive box | `tests/test_agentsandbox.py` | unit | The interactive document has the unattended one's `sandbox` block and `deny` list, no `defaultMode` and no `denyInsteadOfPrompting`; its argv uses `interactive_isolation_args` and denies both discuss commands |
| T5 | outcomes and notes | `tests/test_flow.py` | unit | Revise only with a route; it needs a person and words; a head decision refuses an approve note; a note reaches a later step's context |
| T5b | refused before it starts | `engine/tests/test_ops.py` | integration | Revise without words or by a script's token, and a note with a head-bound approval: `OpError`, no flow started, the run still waiting |
| T5c | trust | `tests/test_runlog.py` | unit | An approval with a note ends the streak; one without counts |
| T6 | routing and files | `tests/test_flow.py` | unit | revise → side step → `exits.ok`; a later `from` input reads the revision's file |
| T6b | a merge revision | `tests/test_flow.py` | unit | The shipped feature delivery from `approve-merge`: `revise-merge`, `verify`, `look`, `complete`, `gate`, then `approve-merge` again; the earlier approval does not count and the new one's `basis` is the new head |
| T6c | what is shown | `tests/test_brief.py` | unit | After `revise-write` keeps a new `incident.md`, the brief and the deliverables show its text once, under `write`; `revised` is its summary, "" with no revision |
| T6d | a called flow | `tests/test_callflow.py` | unit | `resume` and `exits.revise` come out prefixed, with the resumed step's settings |
| T7 | `SetRevise` | `tests/test_flow.py` | unit | On writes route and side step; off removes both; round-trips through `op_to_dict` |
| T8 | what it is told | `tests/test_reentry.py` | unit | The revise step gets the words, the resumed step's `previous.md` and `changes.md` |
| T9 | validation | `tests/test_sdlc.py` | unit | Each new problem; inheritance; a patch that skips the resumed step checks clean and offers no Revise; every shipped flow checks clean and offers Revise as the table says |
| T10 | revise end to end | `engine/tests/test_flow_engine.py` | integration | The design review does not run again; argv carries `--resume <design's id>`; no record → `--session-id`, the run says so; a failing resume runs fresh once; check feedback resumes by ID; a client that cannot resume gets the full prompt plus the feedback; the design's session ID is in no run log row, worktree file or outputs file; a closed run's records are gone |
| T10b | the session itself | `engine/tests/test_activities.py` | integration | A named ID is on disk while the agent still runs; a reported one before it ends; a resume that failed after changing a file does not run again |
| T11 | discuss | `engine/tests/test_discuss.py` | integration | Unchanged → still waiting; a change only to a kept file (incident) is recorded; a missing `build.md` goes back to the session and the run goes on; changed → revise step ok with no agent session, committed, asked again; the child has `FACTORY_FLOW_RUN`; an answer is refused while open or with unrecorded changes; a remote request only shows the command |
| T11b | discuss, refused or cut short | `engine/tests/test_discuss.py` | integration | One row per `refusal` reason: its words, nothing changed; a changed rule records nothing and keeps `pending`; a second discussion keeps the first one's base; a failed resume runs once more, fresh; `SIGHUP` still records the work; stopping the run is refused while one is open |
| T11c | a discussion survives a failure | `engine/tests/test_discuss.py` | integration | A failure between `flow_answer` and `flow_begin`, then resume: the changes are committed by the revise step and no first session runs; `flow_begin` tried again after the row was written keeps the base |
| T12 | pages | `engine/tests/test_flow_desk.py` | integration | Buttons per step (merge: no note button; no route: no Revise, no Discuss); a row's short set; the effect lines; both discussion states in place of the answers; words in the wrong field are refused and kept; the command in the notice; "Revised as you asked"; the Revise section's four states and defaults; the answer boxes use `--size-input` |

## Looks

```toml
[[look]]
id = "inbox-answers"
page = "/design?part=answering"

[[look]]
id = "flow-revise"
page = "/design?part=answering"
```

## Capability changes

The repo has no specs folder.

## Implementation Checklist

1. Add `revise` to `human_outcomes` in `sdlc/catalog.toml`.
2. Create `sf/agentclients.py`, then `sf/agentsession.py`, with their contract in `tests/test_agentsession.py`.
3. Run `claude -p --session-id` and `--resume` once by hand and keep the samples in `tests/fixtures/agent-sessions/`.
4. Read the new `[agent]` keys in `sf/config.py`.
5. End the streak at an approval with a note in `sf/runlog.py`.
6. Add `session` and the `codex-json` reader to `sf/agentresult.py`.
7. Add the interactive rendering to `sf/agentsandbox.py`.
8. Change `agent_argv`, `agent_invocation` and `FLOW_DENIED` in `sf/runner.py`.
9. Add `exits`, `resume`, inheritance and validation to `sf/sdlc.py`.
10. Rename `resume` and apply inheritance in `sf/callflow.py`.
11. Change `sf/flow.py`: outcomes and `answer`, `approval_notes`, `_mine`, `produced`, `begin(base=)`, `SetRevise`.
12. Change `sf/brief.py`: files by work, `approve_note`, `author`, `goes_on`, `goes_to`, `discuss`, `revised`.
13. Add the revise steps to `sdlc/flows/feature-delivery.json`, `design-to-main.json`, `quality-fix.json`, `quick-change.json`, `incident.json`, `task-intake.json`.
14. Add the revise steps to `sdlc/processes/architecture-doc.json` and `release-notes.json`.
15. Add the fields to `eng/models.py`.
16. Create `eng/discuss.py` with `held`, `pending` and `changed`.
17. Resume by ID in `eng/activities/agent.py`.
18. Pass `resume_from`, read and remove the discussion's record, and forget a closed run's sessions in `eng/activities/flows.py`.
19. Change `eng/workflows/flow.py`.
20. Add `TERMINALS` to `sf/hostos.py`, then create `sf/terminals.py`, with their contracts in `tests/test_hostos.py` and `tests/test_terminals.py`.
21. Add `discuss_in` to `eng/settings.py`.
22. Add `refusal` and the session to `eng/discuss.py`; add `discussed` and the refusals to `eng/ops.py`, and the Revise form ops there.
23. Add the `discuss` action and `Ctx.local` to `eng/api.py`, and the command to `eng/cli.py`.
24. Change `eng/desk/inbox_pages.py`, `eng/desk/pages.py`, `eng/desk/server.py`, `sf/ui/html.py`.
25. Update `plugins/factory/skills/run/SKILL.md` (offer the step's listed outcomes; a note with approval; revise needs words), `docs/factory-sdlc.md`, `docs/factory-toml.md`.
26. Extend `tests/test_agentresult.py`, `test_flow.py`, `test_reentry.py`, `test_sdlc.py`, `test_sfactory.py`, `test_runlog.py`, `test_callflow.py`, `test_agentsandbox.py`, `test_brief.py`.
27. Extend `engine/tests/test_flow_engine.py`, `test_flow_desk.py`, `test_ops.py`, `test_activities.py`; write `engine/tests/test_discuss.py`.
28. Add to `/design` (`engine/engine/desk/design_page.py`) a sample of each new part: the inbox's answer buttons (Approve with a note, Revise, Ask for changes, Discuss), the two discussion states, and the Revise section of a human step; each with a test in `engine/tests/` as the page's other samples have. Point the two looks of `## Looks` at `/design?part=answering` (the page is taller than a look keeps, so the part is served alone; `design_page.PARTS`) (ids unchanged, so the criteria that cite `look:inbox-answers` and `look:flow-revise` stand), and run `factory look` on the design.
29. Run `factory verify` and fix what it reports.

## Acceptance Criteria

- [x] An approval with a note goes on, and each later agent step's context holds the note (T5).
- [x] `flow.answer` refuses a note with an approval at a `binds: head` step (T5).
- [x] `revise` at `approve` runs `revise-design`, `report`, `approve`; `review` and `look-plan` do not run (T10).
- [x] `revise` at `approve-merge` runs checks, looks and the review gate again, and the approval binds the new head (T6b).
- [x] A revision resumes the writing step's session by ID; with none it starts fresh, and the step's note says which (T10).
- [x] No session ID is in the run log schema, the worktree or `outputs/` (T10).
- [x] No `--continue` remains in `sf/` or `eng/` (T1, T2b).
- [x] The `codex` entry builds resume and interactive argv and its thread id is read, with no client name in flows or engine; `client = "codex"` is refused until #370 (T1, T2b, T3).
- [x] A step without `exits.revise` offers neither Revise nor Discuss (T12).
- [x] A discussion that changes nothing leaves the run waiting; one that changes something is committed by the revise step and asked again (T11).
- [x] The discussion's agent cannot answer the decision (T11).
- [x] A discussion that changed only a kept file is recorded, and one that left a `makes` file out does not end the run (T11).
- [x] An answer the rules refuse starts no flow and leaves the run waiting (T5b).
- [x] Revise and Ask for changes each say what they do before the person writes (T12, look:inbox-answers).
- [x] An open or unrecorded discussion shows on the decision in place of its answers (T12).
- [x] The person sets Revise with on/off, who revises and where to continue, and nothing else (T7, T12).
- [x] The inbox's answers fit a phone and read in both themes (look:inbox-answers, by a person).
- [x] The flow page's Revise section fits a phone and reads in both themes (look:flow-revise, by a person).

## Open Questions

- [ ] Should this be three tasks, in the issue's build order (approve with a note; Revise; Discuss)? Recommended: yes if you want something usable sooner, since each stands alone (checklist items: note 5, 11 and 24 partly; Revise 1–19; Discuss 16 and 20–24). Designed whole here because an unattended run does not split.
- [ ] Is "codex proven by contract tests on its documented output, and refused in `[agent] client` until #370" enough? It is not installed here, it needs #370 for skills and the prompt form, and its commands cannot carry the deny list yet. Recommended: yes, and check the three command lines on a machine with codex when #370 lands.
- [ ] A Desk viewed from another machine: show the command only? Recommended: yes for now; a terminal in the Desk or the client's remote sessions is its own task, with its own security design.
- [ ] Does resuming save time and tokens (sessions end at 135k–305k tokens, often with an expired cache)? Recommended: ship resume and compare the revise steps' spend and duration after about ten revisions, using the step's "resumed / started fresh" note; if it does not pay, a `resume_args = []` turns it off.
- [x] The look cannot take `/inbox` or `/flow?…`: the preview serves `/design` alone. Decided by the principal on 22 December: A. The new parts are samples on `/design` (`engine/engine/desk/design_page.py`), both looks point at `/design`, and the Looks block above is changed to say so. The preview serving every Desk page is task #460, which also makes `factory look --check` refuse a page the server cannot draw; nothing here waits for it and nothing here is removed when it lands.
- [ ] Should `sync` also resume the build session? Recommended: no, not asked, and it resolves a conflict from the tree itself.
- [x] Is "approve with a note" a new outcome? No: `approved` with a note.
- [x] Can Claude Code be given a session ID? `--session-id <uuid>` and `--resume <id>` are in `claude --help`; Codex reports `thread_id` on `thread.started` and resumes with `codex exec resume <id>` (its docs).
