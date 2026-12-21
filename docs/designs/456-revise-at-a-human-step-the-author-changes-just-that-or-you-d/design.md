# #456: Revise at a human step: the author changes just that, or you discuss it with them

**Design:** awaiting review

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
| 4 | `sf/runner.py` | Modify | `agent_argv` takes a session; `interactive_argv`; `FLOW_DENIED` adds discuss |
| 5 | `sf/agentresult.py` | Modify | `AgentResult.session`; `codex-json` reader |
| 6 | `sf/agentsandbox.py` | Modify | An interactive rendering: same box and denies, the person approves prompts |
| 7 | `sf/hostos.py` | Modify | `TERMINALS`, `open_terminal` |
| 8 | `sf/terminals.py` | Create | Where a discussion opens: `terminal` or `orca`, one interface |
| 9 | `sf/sdlc.py` | Modify | `exits` and `resume` on agent steps, inheritance, validation, pass target |
| 10 | `sf/callflow.py` | Modify | `resume` renamed with the other step references; inheritance applied |
| 11 | `sf/flow.py` | Modify | Outcomes per step, answer rules, notes, re-entry, kept files of a revision, `SetRevise`, `begin(base=)` |
| 12 | `sf/brief.py` | Modify | Kept files by work; `approve_note` and `discuss` in a waiting item |
| 13 | `sdlc/catalog.toml` | Modify | `revise` in `human_outcomes` |
| 14 | `sdlc/flows/feature-delivery.json` | Modify | `revise-design`, `revise-merge` |
| 15 | `sdlc/flows/design-to-main.json` | Modify | Its merge revise resumes the design |
| 16 | `sdlc/flows/quality-fix.json` | Modify | Its `approve` patch keeps `revise` |
| 17 | `sdlc/flows/quick-change.json` | Modify | `revise-merge` |
| 18 | `sdlc/flows/incident.json` | Modify | `revise-write` |
| 19 | `sdlc/flows/task-intake.json` | Modify | `revise-draft` |
| 20 | `sdlc/processes/architecture-doc.json` | Modify | `revise-write` |
| 21 | `sdlc/processes/release-notes.json` | Modify | `revise-write` |
| 22 | `eng/models.py` | Modify | New fields on `FlowInput`, `FlowNext`, `StepInput`, `FlowStepInput` |
| 23 | `eng/workflows/flow.py` | Modify | Check feedback by session ID; a discussed step skips its first session |
| 24 | `eng/activities/agent.py` | Modify | Resume by ID, keep the ID early, fall back to fresh |
| 25 | `eng/activities/flows.py` | Modify | Pass `resume_from`, the discussed base |
| 26 | `eng/discuss.py` | Create | The discussion: checks, the session, what changed, the answer |
| 27 | `eng/ops.py` | Modify | `answer_flow` refuses during a discussion; `SetRevise` from the form |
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
| 46 | `tests/test_sfactory.py` | Modify | The argv test: resume by ID |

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
| Approve with a note | `approved` plus a note, not a new outcome | It is an approval: trust (D-7), `requires`, `preapproved` and the production rule keep working |
| Where it is offered | Every human step except `binds: head` | A merge approval is for the work as it is; nothing changes after it |
| Where Revise is offered | Only a step with `exits.revise` (entry `outcomes`) | No revise path, no Revise and no Discuss |
| Session identity | `{client, session}` in `<state>/sessions/<run>/<step>.json` | No run log schema change; the sandbox does not let an agent write there |
| Who names the ID | The factory when the client allows (`--session-id`), else read from the output | Kept before the process starts, so a dead worker loses nothing |
| Which session a revision resumes | The newest record among the step itself and the step it names, same client | A second revision continues the first one, not the original |
| Client differences | A table of `Client` data, chosen by `[agent] client` | Flows and engine know only: name/report an ID, resume, open interactively. #370 extends the same table |
| Resume failed | A resumed session that exits non-zero having changed nothing runs once more, fresh | No client's error text is parsed |
| `--continue` | Removed | It resumes whichever session ran last in the folder |
| Kept files of a revision | They count as the resumed step's (`work`) | Later steps and the decision's page must read the revised `incident.md`, not the old one |
| Discuss | The person runs the session; the engine then records and commits it as the revise step | No workflow holds a terminal open; the change of state is still a flow run |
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
        interactive_command=("codex", "{args}", "{resume}", "{prompt}"),
    ),
    "custom": Client(),  # a `[agent] command` of the project's own: only what its other keys say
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
```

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
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from . import runlog


def folder(run_id: str) -> Path:
    return runlog.db_path().parent / "sessions" / run_id


def keep(run_id: str, step: str, client: str, session: str) -> None:
    """Record the session `step` runs in. An empty ID records nothing."""
    if not session:
        return
    path = folder(run_id) / f"{step}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"client": client, "session": session, "at": time.time_ns()}))
    tmp.replace(path)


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

`StepInput` gains `run_id`, `step`, `resume_from: str = ""` and `fallback_prompt: str = ""` (the prompt when a resume
was wanted and there is no session). `resume` keeps meaning "continue this step's own session".

```python
# eng/activities/agent.py  (inside `run_agent_session`, before the argv is built; again with fresh=True on a failed resume)
    chosen = agentsession.choose(inp.run_id, inp.step, inp.resume_from, inp.resume, wcfg.agent_client,
                                 bool(wcfg.agent_resume_args), bool(wcfg.agent_session_args), fresh)
    wanted = inp.resume or bool(inp.resume_from)
    prompt = inp.prompt if chosen.resume or not wanted else inp.fallback_prompt or inp.prompt
```

Rules inside `run_agent_session`:

- `agentsession.keep(...)` right after the process starts when the ID is known. Else, in the heartbeat loop, read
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
        discussed = inp.discussed  # the tree a person's own session started from: that step's work is done

        # ... in the agent branch, `this` carries the base for flow_begin:
            began = await self._state("flow_begin", this.model_copy(update={"base": discussed}), FlowStepResult)
            assert isinstance(began, FlowStepResult)
            if not began.ok:
                continue
            assert paths is not None
            budget = timedelta(minutes=nxt.budget_minutes)
            agents += 1
            timed_out, problem, prompt, resume = False, "", nxt.prompt, False
            fallback, done, discussed = "", bool(discussed), ""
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
entry.get("resume", "")`. `flow_begin` passes `base=inp.base` to `factory_flow.begin`, and with a base skips the cost
cap (ending the run would lose uncommitted work).

### Outcomes, answers, notes

`catalog.toml`: `human_outcomes = ["approved", "revise", "changes", "rejected", "timeout"]`.

```python
# plugins/factory/sfactory/flow.py  (in `_entry`, human branch: replaces the `outcomes=` argument)
                     outcomes=[o for o in project.catalog.human_outcomes
                               if o != "revise" or "revise" in value.get("exits", {})],
```

```python
# plugins/factory/sfactory/flow.py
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
    if outcome not in entry["outcomes"]:
        raise FlowError(f"an answer is one of {', '.join(entry['outcomes'])}")
    if outcome == "revise" and not (person and note.strip()):
        raise FlowError("revise is a person's, with what to change (--note)")
    if outcome == "approved" and note.strip() and entry.get("binds") == "head":
        raise FlowError("this approval takes no note: the work is not changed after it (revise it, or approve as is)")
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
`catches_up` when `base` is set.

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

### Discuss

```python
# eng/discuss.py
def held(run_id: str) -> Path:
    """The lock a discussion holds while its session is open."""
    return agentsession.folder(run_id) / "discuss.lock"


def pending(run_id: str) -> Path:
    """{"step", "base"}: the tree the first unrecorded discussion started from, kept until its changes are."""
    return agentsession.folder(run_id) / "discuss.json"


def refusal(settings: EngineSettings, run_id: str) -> str:
    """Why this run's decision cannot be discussed, in words; "" when it can."""
```

`refusal` returns, in this order: inside a flow step; no such run; a session run ("you are already talking to it");
not waiting on a person; the step has no `exits.revise`; the client has no `interactive_command`; no worktree on this
machine; a discussion is already open (`locks.held(..., blocking=False)`).

`discuss(client, settings, run_id, who)`, run only by the CLI in the person's terminal:

1. `refusal` → `OpError`. Hold `held(run_id)` and `process.WorktreeLock(worktree)`.
2. `base` = the one in `pending`, else `outputs.snapshot(worktree)`; write `pending`.
3. Prompt: `/<skill> <subject>`, the revise step's instructions, `flow.context(...)` for attempt
   `run.attempts(step) + 1`, then "The person is here. Ask what to change, change only that, and leave the rest.
   Do not commit and do not answer the decision; when they are done, tell them to exit." With no session to resume,
   it names the files under review (the brief's `files`) and the resumed step's kept folder.
4. argv: `agent_invocation(..., interactive=True, session=…, resume=…)` from `agentsession.choose(run, revise step,
   resumed step, False, …)`; the chosen ID is kept before the session starts. Environment: `run_env` plus
   `FACTORY_FLOW_RUN=<run>`, so every CLI refuses to answer. The parent ignores `SIGINT` and `SIGHUP` while the child
   runs, so closing the terminal still reaches step 5. A resumed session that exits non-zero with nothing changed
   runs once more, fresh.
5. A changed protected rule (`rulesguard.violations`) → say which, record nothing, keep `pending`. Tree equal to
   `base` → delete `pending`, print "Nothing changed: the decision still waits." Else
   `ops.answer_flow(..., "revise", note="We discussed it in a session; changes.md has what changed.",
   discussed=base)`, then delete `pending`.

`ops.answer_flow` gains `discussed: str = ""` (into `FlowInput.discussed`). Without it, it refuses while `held` is
taken ("a discussion is open on this run: end it first") or while `pending` exists and the tree differs from its
base ("a discussion left changes that are not recorded: run `factory engine flow discuss RUN` again").

**Opening it.**

```python
# plugins/factory/sfactory/hostos.py
def _applescript(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


TERMINALS: dict[str, Callable[[str], list[str]]] = {  # a shell line -> the command that runs it in a new terminal
    "darwin": lambda line: ["osascript", "-e", f'tell application "Terminal" to do script {_applescript(line)}',
                            "-e", 'tell application "Terminal" to activate'],
    "linux": lambda line: ["x-terminal-emulator", "-e", "sh", "-c", line],
}


def open_terminal(line: str, run: Runner = run_here) -> bool:
    """Run a shell line in a new terminal window of this machine; False where it has none or it failed."""
    make = TERMINALS.get(PLATFORM)
    cmd = make(line) if make else None
    return bool(cmd) and shutil.which(cmd[0]) is not None and run(cmd)[0] == 0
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


def _terminal(folder: Path, argv: list[str], title: str, run: hostos.Runner) -> bool:
    return hostos.open_terminal(_line(folder, argv), run)


def _orca(folder: Path, argv: list[str], title: str, run: hostos.Runner) -> bool:
    orca = hostos.find_tool("orca")
    return bool(orca) and run([orca, "terminal", "create", "--worktree", "active", "--title", title,
                               "--command", _line(folder, argv), "--json"])[0] == 0


OPENERS: dict[str, Callable[[Path, list[str], str, hostos.Runner], bool]] = {"terminal": _terminal, "orca": _orca}


def open_in(where: str, folder: Path, argv: list[str], title: str, run: hostos.Runner = hostos.run_here) -> bool:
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

**Desk.** A waiting item carries `approve_note` (`binds != "head"`) and `discuss` (revise path, engine run, client
with `interactive_command`). Buttons in order: Approve, "Approve with a note…", "Revise…", Discuss, "Ask for
changes…", "Reject…", each only when it applies (a form's boxes still move Approve to its page).

```python
# eng/desk/inbox_pages.py
ANSWERS = ("approved", "revise", "changes", "rejected")
NEEDS_WORDS = {"revise": "Revise…", "changes": "Ask for changes…"}


def _choices(item: dict[str, Any], form: str, then: str = "", keep: str = "", at: str = "",
             css: str = "") -> str:
    """The answers one decision takes: Approve is one press, or with a note; Revise and a change need their words;
    Discuss opens the author's session; Reject asks again. `css`: how Approve looks; `at`: tells a row's fields from
    the panel's."""
    outcomes = [o for o in ANSWERS if o in item.get("outcomes", [])]
    out = ""
    if "approved" in outcomes and not item.get("boxes"):
        out += _form(item, form, then, keep, "approved", "", OUTCOME_LABELS["approved"], css)
        if item.get("approve_note"):
            words = note_field(at + "ok-" + item["run"], "A note for later steps")
            out += ui.reveal("Approve with a note…", _form(item, form, then, keep, "approved", words,
                                                           "Approve with this note"))
    for outcome, opens in NEEDS_WORDS.items():
        if outcome in outcomes:
            words = note_field(at + outcome + "-" + item["run"]).replace("<textarea ", "<textarea required ")
            out += ui.reveal(opens, _form(item, form, then, keep, outcome, words, OUTCOME_LABELS[outcome]))
        if outcome == "revise" and item.get("discuss"):
            out += (f'<form method="post" action="/act/discuss">{hidden({"run": item["run"], "form": form})}'
                    '<button type="submit" class=secondary>Discuss</button></form>')
    if "rejected" in outcomes:
        sure = f'<p>Reject “{e(item["step_name"])}” for this run?</p>'
        out += ui.reveal("Reject…", _form(item, form, then, keep, "rejected", sure, "Yes, reject", " class=danger"))
    return out
```

`pages.py`: `note_field(key: str, label: str = "What to change")`; `OUTCOME_LABELS["revise"] = "Revise"`,
`OUTCOME_WORDS["revise"] = "Revise"`, `STEP_STATES["revise"] = ("degraded", "Revision asked")` and the same entry in
the run-state map beside `changes`; `"discuss"` in `ACTIONS`; a notice: opened → "Opened on <machine>: talk, then
exit.", else "Cannot be opened from here. On <machine> run: <code>command</code>". `decide_page` draws Revise and
Discuss from the same outcomes, with one shared note field. `server.py`: the words check covers `revise`.

## Constraints & Verification

- Names are those above. No flow or engine code names a client's flag, path or event: only `agentclients.py` and the
  readers in `agentresult.py` do.
- Never parse a client's transcript files. Never store a session ID in the run log, the worktree or `outputs/`.
- OS commands only in `hostos.py` (`factory os check`). No red-against-green in the new buttons or states.
- Errors: unknown `[agent] client`, a custom client with no command, `resume_args` without `{session}` →
  `ConfigError`. A missing or damaged session record → fresh. A terminal that cannot open → show the command. A
  refused discussion → its reason, nothing changed.
- Behaviour that changes for a project with its own `[agent] command` and no `client`: it no longer gets
  `--continue`; a failed check goes to a fresh session with the full prompt. Say so in `docs/factory-toml.md`.
- Do not: add a block kind or an outcome for "approve with a note"; let a face write the run log; add a web
  terminal; change `sync`/`recheck`.
- Verify against the installed clients before relying on them, and fix the `Client` entry to what they print:
  `claude -p --session-id <uuid>` then `claude -p --resume <uuid>`; `codex exec … resume <id> "<prompt>"` and
  `codex resume <id> "<prompt>"` flag order; `orca terminal create --worktree`.
- Gate: `factory verify`.

## Testing Approach

No test starts a real agent: the engine tests' stand-in agent command records its argv and prints events. Reuse the
fixtures of `tests/test_flow.py`, `tests/test_reentry.py`, `engine/tests/test_flow_engine.py` and
`engine/tests/test_flow_desk.py`.

| # | Test | File | Kind or tier | Description |
|---|---|---|---|---|
| T1 | client contract | `tests/test_agentsession.py` | unit | For every entry of `CLIENTS`: resume args name `{session}`; argv with and without resume places args once; `custom` offers nothing |
| T2 | store | `tests/test_agentsession.py` | unit | Newest among steps wins; another client, a damaged file and no record give "" |
| T3 | readers | `tests/test_agentresult.py` | unit | `claude-stream` and `codex-json` report the session; every format still never raises |
| T4 | terminals | `tests/test_hostos.py` | unit | Every OS has a terminal; a quote in the line is escaped; no tool → False |
| T5 | outcomes and notes | `tests/test_flow.py` | unit | Revise only with a route; it needs a person and words; a head decision refuses an approve note; a note reaches a later step's context |
| T6 | routing and files | `tests/test_flow.py` | unit | revise → side step → `exits.ok`; a later `from` input reads the revision's file |
| T7 | `SetRevise` | `tests/test_flow.py` | unit | On writes route and side step; off removes both; round-trips through `op_to_dict` |
| T8 | what it is told | `tests/test_reentry.py` | unit | The revise step gets the words, the resumed step's `previous.md` and `changes.md` |
| T9 | validation | `tests/test_sdlc.py` | unit | Each new problem; inheritance; every shipped flow checks clean and offers Revise as the table says |
| T10 | revise end to end | `engine/tests/test_flow_engine.py` | integration | The design review does not run again; argv carries `--resume <design's id>`; no record → `--session-id`, the run says so; a failing resume runs fresh once; check feedback resumes by ID |
| T11 | discuss | `engine/tests/test_discuss.py` | integration | Unchanged → still waiting; changed → revise step ok with no agent session, committed, asked again; the child has `FACTORY_FLOW_RUN`; an answer is refused while open or with unrecorded changes; a remote request only shows the command |
| T12 | pages | `engine/tests/test_flow_desk.py` | integration | Buttons per step (merge: no note button; no route: no Revise, no Discuss); the Revise section and its defaults |

## Looks

```toml
[[look]]
id = "inbox-answers"
page = "/inbox"

[[look]]
id = "flow-revise"
page = "/flows"
```

## Capability changes

The repo has no specs folder.

## Implementation Checklist

1. Add `revise` to `human_outcomes` in `sdlc/catalog.toml`.
2. Create `sf/agentclients.py`, then `sf/agentsession.py`.
3. Read the new `[agent]` keys in `sf/config.py`.
4. Add `session` and the `codex-json` reader to `sf/agentresult.py`.
5. Add the interactive rendering to `sf/agentsandbox.py`.
6. Change `agent_argv`, `agent_invocation` and `FLOW_DENIED` in `sf/runner.py`.
7. Add `exits`, `resume`, inheritance and validation to `sf/sdlc.py`.
8. Rename `resume` and apply inheritance in `sf/callflow.py`.
9. Change `sf/flow.py`: outcomes and `answer`, `approval_notes`, `_mine`, `produced`, `begin(base=)`, `SetRevise`.
10. Change `sf/brief.py`: files by work, `approve_note`, `discuss`.
11. Add the revise steps to `sdlc/flows/feature-delivery.json`, `design-to-main.json`, `quality-fix.json`, `quick-change.json`, `incident.json`, `task-intake.json`.
12. Add the revise steps to `sdlc/processes/architecture-doc.json` and `release-notes.json`.
13. Add the fields to `eng/models.py`.
14. Resume by ID in `eng/activities/agent.py`.
15. Pass `resume_from` and `base` in `eng/activities/flows.py`.
16. Change `eng/workflows/flow.py`.
17. Add `TERMINALS` to `sf/hostos.py`, then create `sf/terminals.py`.
18. Add `discuss_in` to `eng/settings.py`.
19. Create `eng/discuss.py`; add `discussed` and the refusals to `eng/ops.py`, and the Revise form ops there.
20. Add the `discuss` action and `Ctx.local` to `eng/api.py`, and the command to `eng/cli.py`.
21. Change `eng/desk/inbox_pages.py`, `eng/desk/pages.py`, `eng/desk/server.py`.
22. Update `plugins/factory/skills/run/SKILL.md` (offer the step's listed outcomes; a note with approval; revise needs words), `docs/factory-sdlc.md`, `docs/factory-toml.md`.
23. Write `tests/test_agentsession.py`; extend `tests/test_agentresult.py`, `test_hostos.py`, `test_flow.py`, `test_reentry.py`, `test_sdlc.py`, `test_sfactory.py`.
24. Extend `engine/tests/test_flow_engine.py`, `test_flow_desk.py`; write `engine/tests/test_discuss.py`.
25. Run `factory verify` and fix what it reports.

## Acceptance Criteria

- [ ] An approval with a note goes on, and each later agent step's context holds the note (T5).
- [ ] `flow.answer` refuses a note with an approval at a `binds: head` step (T5).
- [ ] `revise` at `approve` runs `revise-design`, `report`, `approve`; `review` and `look-plan` do not run (T10).
- [ ] `revise` at `approve-merge` runs checks, looks and the review gate again, and the approval binds the new head (T6, T10).
- [ ] A revision resumes the writing step's session by ID; with none it starts fresh, and the step's note says which (T10).
- [ ] No session ID is in the run log schema, the worktree or `outputs/` (`sf/agentsession.py`, T2).
- [ ] No `--continue` remains in `sf/` or `eng/`.
- [ ] `[agent] client = "codex"` builds resume and interactive argv and reads its thread id, with no client name in flows or engine (T1, T3).
- [ ] A step without `exits.revise` offers neither Revise nor Discuss (T12).
- [ ] A discussion that changes nothing leaves the run waiting; one that changes something is committed by the revise step and asked again (T11).
- [ ] The discussion's agent cannot answer the decision (T11).
- [ ] The person sets Revise with on/off, who revises and where to continue, and nothing else (T7, T12).
- [ ] The inbox's answers fit a phone and read in both themes (look:inbox-answers).
- [ ] The flow page's Revise section fits a phone and reads in both themes (look:flow-revise).

## Open Questions

- [ ] Should this be three tasks, in the issue's build order (approve with a note; Revise; Discuss)? Recommended: yes if you want something usable sooner, since each stands alone (checklist items: note 1, 9 partly, 21 partly; Revise 1–16; Discuss 17–21). Designed whole here because an unattended run does not split.
- [ ] Is "codex proven by contract tests on its documented output" enough, given codex is not installed here and running whole flows with it needs #370 (skills and prompt form)? Recommended: yes, and check the three command lines on a machine with codex when #370 lands.
- [ ] A Desk viewed from another machine: show the command only? Recommended: yes for now; a terminal in the Desk or the client's remote sessions is its own task, with its own security design.
- [ ] Does resuming save time and tokens (sessions end at 135k–305k tokens, often with an expired cache)? Recommended: ship resume and compare the revise steps' spend and duration after about ten revisions, using the step's "resumed / started fresh" note; if it does not pay, a `resume_args = []` turns it off.
- [ ] Should `sync` also resume the build session? Recommended: no, not asked, and it resolves a conflict from the tree itself.
- [x] Is "approve with a note" a new outcome? No: `approved` with a note.
- [x] Can Claude Code be given a session ID? `--session-id <uuid>` and `--resume <id>` are in `claude --help`; Codex reports `thread_id` on `thread.started` and resumes with `codex exec resume <id>` (its docs).
