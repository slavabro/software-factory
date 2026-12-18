# #387: Both executors stay, configurable and enforced where a run starts, and one record of a wait puts every person's decision in the inbox

**Design:** awaiting review

## Description

A flow is defined once but two executors carry it (the engine and a session), and they differ: the engine records a
wait for a person when a run reaches a human step, a session records nothing until the answer, so a session run
that waits (found on #365, 50 minutes at "Approve the merge") never reaches `factory inbox` or the Desk. Also
`runs_in` says where a flow may run, but `factory sdlc run start` never reads it, and the engine's checks are copied
at four places. This change makes the executor a setting (a flow's `runs_in`, else one project default `[sdlc] runs_in`),
enforces it in one function every starter calls, and gives "this run waits for a person" one writer and one reader
used by both executors and every face.

## Files to Create/Modify

| # | File | Action | Description |
|---|---|---|---|
| 1 | `plugins/factory/sfactory/config.py` | Modify | `Sdlc.runs_in`: the project default executors, parsed and validated |
| 2 | `plugins/factory/sfactory/starts.py` | Create | The one owner of "may this run start here": `allowed`, `check`, `begin`, the refusal words and start commands |
| 3 | `plugins/factory/sfactory/flow.py` | Modify | `wait_for_person` (the one writer of a wait); `_advance` calls it; `PROCESS_SETTINGS` unchanged |
| 4 | `plugins/factory/sfactory/brief.py` | Modify | `waiting(resolve, extra)`: the one reader of waits, used by the CLI and the Desk |
| 5 | `plugins/factory/sfactory/sdlc.py` | Modify | `run start` goes through `starts.begin`; `check` accepts a flow without `runs_in` when the project default covers it and reports a flow no executor can run |
| 6 | `plugins/factory/sfactory/bindings.py` | Modify | Read the executors through `starts.allowed` |
| 7 | `plugins/factory/sfactory/settingskinds.py` | Modify | Kind `executors`: saves `[sdlc] runs_in` through `settings.change` |
| 8 | `engine/engine/activities/flows.py` | Modify | `flow_start` uses `starts.check` and `starts.begin`; `flow_wait` uses `flow.wait_for_person` |
| 9 | `engine/engine/actions.py` | Modify | The preview refuses through `starts.check` |
| 10 | `engine/engine/ops.py` | Modify | `run_flow` checks through `starts.check`; `inbox` reads through `brief.waiting`; FlowView executors through `starts.allowed` |
| 11 | `engine/engine/schedules.py` | Modify | A schedule is desired only when `starts.allowed` has `engine` |
| 12 | `engine/engine/cli.py` | Modify | `run_line` says "Waiting for you" from the same reader as the inbox |
| 13 | `docs/factory-sdlc.md` | Modify | State the rule once (a new "Where a run executes" paragraph); drop the sentences it makes false |
| 14 | `docs/factory-toml.md` | Modify | `[sdlc] runs_in` |
| 15 | `plugins/factory/skills/run/SKILL.md` | Modify | Say a run reaching a human step is recorded and listed; no restated rule (point at the doc) |
| 16 | `tests/test_starts.py` | Create | Contract and per-flow, per-executor start tests |
| 17 | `tests/test_waits.py` | Create | One-function wait tests for both executors, inbox and status agreement |
| 18 | `tests/test_settings_kinds.py` | Modify | The `executors` kind |
| 19 | `tests/test_sdlc.py` | Modify | `check` with the project default and "no executor can run" |
| 20 | `engine/tests/test_flow_engine.py` | Modify | Engine start refusal and wait through the shared functions; `ops.inbox` lists a session run |

## Technical Design

### What is wrong today (read from the code)

- Run insert: `runlog.start` (`runlog.py:255`) takes `executor` but nothing checks it against `runs_in`. Session start
  (`sdlc.py` `run start`) hard-codes `executor="session"` and never reads `runs_in`; the engine checks `"engine" in
  runs_in` inline at `activities/flows.py` `flow_start`, again in `actions.py`, `ops.py`, `schedules.py`, `bindings.py`.
- Wait record: the engine's `flow_wait` does `runlog.begin` (an open human step is the wait) and saves the brief. A
  session's `_advance` returns the human step's view and writes nothing; `answer` does `begin` and `end` back to back.
  `brief.waiting` and `ops.inbox` read only runs with an open step, so a session run at a decision is invisible.
- Two readers of waits (`brief.waiting`, `ops.inbox`) and a third idea of it in `run_line` (`engine/cli.py`: "Running"
  when a step is open, "Waiting for you" when none: a run at a human step reads as Running, a run between steps as
  waiting). `ops.inbox` also skips a run whose project the engine does not know, so a session run in another repo is lost.

### The rule (one owner each)

| Fact | Owner |
|---|---|
| which executors may run a flow | `starts.allowed(cfg, process)`: the flow's `runs_in`, else `[sdlc] runs_in` |
| may this run start in this executor, and the words when not | `starts.check` (refusal text names the executor that may and its command) |
| the insert | `starts.begin` (check, then `runlog.start`); the only caller of `runlog.start` outside tests and `refused` |
| "this run waits for a person" (write) | `flow.wait_for_person` |
| "this run waits for a person" (read) | `brief.waiting` (a run waits when `flow.waiting` says its open step is a human step) |

A read never writes: `brief.waiting`, `ops.inbox`, `run_line` only read. `next` is a command, not a read, so it may
write the wait (it already writes skips and auto-passes).

### Flow of a session run

```
sdlc run start P --> starts.check(session) --> starts.begin --> flow.advance
sdlc run next --> _advance: human step that asks --> flow.wait_for_person (runlog.begin + brief saved, no agent pass)
                         --> view(open=True)         [run is now in factory inbox and the Desk inbox]
sdlc run answer RUN STEP OUTCOME   (from any face; the conversation need not exist)
                         --> flow.answer: step already open, so it ends it (existing behaviour) --> next
```

The engine path is the same function: `flow_wait` calls `flow.wait_for_person(project, run, step, write_views=on)`.

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Project default | `[sdlc] runs_in = ["engine"]` in `.factory.toml`; used only for a flow with no `runs_in` | The issue says "for flows that do not say"; reuses `runs_in`' meaning, no second vocabulary. Default `engine`: it is the regular way |
| Flow says both | The starter names the executor (`sdlc run start` session; Desk, `factory task run`, schedules, `factory engine flow run` engine); nothing guesses | Issue: starter says which unless the person names one; every starter already knows its own |
| Where enforced | `starts.check`/`begin`; every starter calls it; faces call `check` to preview | Rules §3-4: the service checks and previews, then starts; one owner |
| Wait storage | The open human `steps` row (as the engine already does); no new column or table | No stored-data change, so no migration; readers keep working on old runs |
| Brief at a session wait | Saved with `write=False` (the facts only; no agent pass, so no spend in someone's session) | The decision shows its head wherever the conversation went; `factory brief RUN` still builds written views on request |
| Reader | One `brief.waiting(resolve, extra)`; `ops.inbox` is a caller | Removes the copy that skipped unknown projects; one place decides a run waits |
| Open runs on a setting change | Untouched: `check` is at the start only; a run keeps `run.executor` | Issue: out of scope |
| Session answer from another face | `answer` stays refused for an engine run (existing); a session run is answered with its printed command (`--repo` root) from any shell | Existing contract; the Desk's answer button for session runs is out of scope (the inbox shows the command) |
| "Status line" | Read as `run_line` and the Desk's "Waiting for you" marks; neither has its own opinion any more | There is no other status line in the repo (see Open Questions) |

### Code Examples

```python
# plugins/factory/sfactory/starts.py  (new file)
"""Where a run may start: the one owner of which executor carries a flow, and the one place a run begins.

A flow's `runs_in` says where it may run; a flow that says nothing takes the project's `[sdlc] runs_in`. Every
starter (`factory sdlc run start`, the engine's `flow_start`, and the faces that preview one) asks `check` and begins
through `begin`, so no starter has its own idea of it (docs/factory-sdlc.md, "Where a run executes")."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from . import runlog, sdlc, targets
from .config import Config

START_COMMANDS = {
    "session": "factory sdlc run start {process} (a Claude session: /factory:run {process})",
    "engine": "factory engine flow run --repo REPO --process {process} (or the Desk's Run once now, factory task run)",
}


class StartRefused(ValueError):
    """A run that may not start here, in words: what is wrong and what to run instead."""


def allowed(cfg: Config, process: Mapping[str, Any]) -> list[str]:
    """The executors that may carry the flow: its own `runs_in`, else the project's default."""
    own = process.get("runs_in")
    return list(own) if own else list(cfg.sdlc.runs_in)


def refusal(cfg: Config, process: Mapping[str, Any], process_id: str, executor: str) -> str:
    """Why `executor` may not carry the flow, in words naming the command that starts it where it may run; "" when it may."""
    where = allowed(cfg, process)
    if executor in where:
        return ""
    if not where:
        return f"flow `{process_id}` runs nowhere: `runs_in` is empty and [sdlc] runs_in gives no default"
    commands = "; ".join(START_COMMANDS[x].format(process=process_id) for x in where if x in START_COMMANDS)
    return f"flow `{process_id}` doesn't run in the {executor} (runs_in: {', '.join(where)}); start it with {commands}"


def check(project: sdlc.Project, process_id: str, executor: str, target: str, subject: str,
          kinds: tuple[str, ...] = targets.BY_HAND) -> str:
    """Every check a start passes, in the order a person meets them: the flow exists, the executor may carry it, the
    flow takes the subject, the project has what its blocks need. "" when the run may start; else the reason."""
    process = project.processes.get(process_id)
    if process is None:
        return f"no flow `{process_id}`"
    if said := refusal(project.cfg, process, process_id, executor):
        return said
    try:
        targets.check(project.cfg, process, process_id, target, subject, kinds)
    except targets.TargetError as e:
        return str(e)
    if unmet := sdlc.unmet_needs(project, process_id):
        return f"{process_id} cannot start here: " + "; ".join(unmet)
    return ""


def begin(project: sdlc.Project, process_id: str, executor: str, *, target: str = targets.PROJECT.key,
          subject: str = "", kinds: tuple[str, ...] = targets.BY_HAND, **fields: Any) -> runlog.Run:
    """Check, then insert the run: the only way a run starts. `fields` are `runlog.start`'s (who, person, session,
    billing, data, trigger, workflow, ...); `executor` is never one of them. Raises StartRefused, or runlog.Busy when
    the subject has an open run."""
    if said := check(project, process_id, executor, target, subject, kinds):
        raise StartRefused(said)
    return runlog.start(project.cfg.project, fields.pop("root", ""), process_id, target=target, subject=subject,
                        executor=executor, parallel=bool(project.processes[process_id].get("parallel")), **fields)
```

```python
# plugins/factory/sfactory/config.py  (Sdlc: add the field; the existing list-of-strings validation at the
# `for key in ("skills_dirs", "extra_models", "extra_events"):` loop gains "runs_in", and a value outside
# ("session", "engine") raises ConfigError("[sdlc] runs_in: one of session, engine")
@dataclass
class Sdlc:
    """The project's SDLC (docs/factory-sdlc.md): its processes, gates and own blocks live in `dir`."""

    dir: str = ".factory"  # repo-relative folder: processes/*.json, gates.json, blocks/*.toml
    skills_dirs: list[str] = field(default_factory=lambda: [".claude/skills"])  # where `repo:` agent skills live
    extra_models: list[str] = field(default_factory=list)  # model aliases beyond the factory catalog's
    extra_events: list[str] = field(default_factory=list)  # event names this repo's sources deliver
    runs_in: list[str] = field(default_factory=lambda: ["engine"])  # where a flow that has no `runs_in` of its own may run
    replace: dict = field(default_factory=dict)  # a factory block -> the repo's own block that runs in its place (explicit, checked)
```

```python
# plugins/factory/sfactory/flow.py  (new function, beside `waiting`)
def wait_for_person(project: sdlc.Project, run: runlog.Run, step: str, *, write_views: bool = False,
                    unwritten: str = "") -> str:
    """The one place a run comes to wait for a person, in either executor: its human step opens (an open human step
    is the record of the wait) and its brief is kept, so the decision is in `factory inbox` and the Desk whether or not
    the conversation or worker that reached it is still there. Asking again changes nothing. Returns a note for the
    run's message; a brief that can't be made never stops the run from waiting. `write_views`: the written views
    are an agent pass (the engine's, with the spend switch on); a session leaves them to `factory brief`."""
    from . import brief

    fresh = _reload(run.id)
    if fresh.open_step is None:
        runlog.begin(run.id, step)
        fresh = _reload(run.id)
    try:
        made = brief.build(project, fresh, step, write=write_views, unwritten=unwritten)
        brief.save(made)
    except Exception as e:  # noqa: BLE001 — the decision is still asked; the brief is built on request
        return f"no brief: {str(e)[:200]}"
    return f"its brief is kept{' (' + made['written'] + ')' if made['written'] else ''}"
```

```python
# plugins/factory/sfactory/flow.py  (in _advance: the last line `return _view(entry, run.attempts(target) + 1, False)`
# becomes the block below; everything above it is unchanged)
        if entry["kind"] == "human":  # it asks: the wait is recorded now, so any face lists it, not only this conversation
            wait_for_person(project, run, target)
            return _view(entry, run.attempts(target) + 1, True)
        return _view(entry, run.attempts(target) + 1, False)
```

`_view(entry, attempt, open)` already takes the flag; after the call the attempt number is the open row's, so the
`run.attempts(target) + 1` is the same as the row `begin` wrote (it was computed before `begin` and `begin` uses
`attempts + 1`). Hence a second `next` returns the open step by the existing `open_step` branch.

```python
# plugins/factory/sfactory/brief.py  (replace `waiting`)
def waiting(resolve: Callable[[runlog.Run], Any] | None = None,
            extra: Callable[[sdlc.Project, runlog.Run, dict[str, Any]], None] | None = None) -> list[dict[str, Any]]:
    """Every decision that waits, oldest first, from sessions and the engine: a run waits when its open step is a human
    step (flow.waiting). It reads only. `resolve(run)` is a context manager giving the project as merged (default: the
    run's own checkout on origin's default branch; the engine passes its own); `extra` adds what a face shows to each
    item. Without `extra` a kept brief answers without opening the checkout."""
    from . import config, flow

    def own(run: runlog.Run) -> Any:
        root = Path(run.root)
        return flow.at_ref(root, f"origin/{config.load(root).default_branch}") if root.is_dir() else None

    found = []
    for run in runlog.open_runs():
        open_step = run.open_step
        if open_step is None:
            continue
        saved = load(run.id, open_step.step) if extra is None else None
        if saved is None:
            opened = (resolve or own)(run)
            if opened is None:
                continue
            try:
                with opened as project:
                    item = flow.waiting(project, run)
                    if item is None:
                        continue
                    if extra is not None:
                        extra(project, run, item)
            except Exception:  # noqa: BLE001 — one unreadable run never hides the others
                continue
            saved = {**item, "answer": answer_command(run, item["step"])}
        found.append({**saved, "since": open_step.begun})
    return found
```

```python
# plugins/factory/sfactory/sdlc.py  (`run start`: replaces the block from `with flow.at_ref(cfg.root, ...)` to the
# `out({...})` line; the arguments, `run_data`, `unmet_needs` and the rest of the function stay)
        if args.run_action == "start":
            with flow.at_ref(cfg.root, f"origin/{cfg.default_branch}") as merged:
                entries = flow.plan(merged, args.process)
                if problems := flow.session_problems(entries):
                    raise flow.FlowError("; ".join(problems))
                on = [t for t in targets.TARGETS if t.data and getattr(args, t.data)]
                if len(on) > 1:
                    raise flow.FlowError("a run is on one subject: give one of " + ", ".join(
                        f"--{t.data}" for t in on))
                target = on[0].key if on else targets.PROJECT.key
                subject = getattr(args, on[0].data) if on else ""
                try:
                    run = starts.begin(merged, args.process, "session", target=target, subject=subject,
                                       root=str(cfg.root), who="cli", person=True, session=args.session,
                                       billing=args.billing, data=run_data(args.data))
                except starts.StartRefused as e:
                    raise flow.FlowError(str(e)) from None
                except runlog.Busy as e:
                    raise flow.FlowError(f"{e} (`{e.stop_command}` ends it)") from None
                out({"run": run.id, "plan": entries, "next": flow.advance(merged, run)})
            return 0
```

```python
# plugins/factory/sfactory/sdlc.py  (flow validation, replacing the `runs_in = process.get("runs_in")` block at ~1264)
    runs_in = process.get("runs_in", [])
    if "runs_in" in process and (not _strs(runs_in) or not runs_in):
        problems.append(f"`runs_in` lists where it may run ({', '.join(cat.executors)}), or is left out for the project's default")
        runs_in = []
    problems += [f"runs_in: unknown executor `{x}`" for x in runs_in if x not in cat.executors]
    runs_in = list(runs_in) or list(project.cfg.sdlc.runs_in)  # a flow that says nothing runs where the project says
    if not runs_in:
        problems.append("no executor can run this flow: its `runs_in` is empty and [sdlc] runs_in gives no default")
```

(`_step_problems` is then called with this effective `runs_in`, so the existing "block can't run in X" line is the
"no executor can run it" report for a block; the new line above is the report when no executor remains at all. When
the effective set is non-empty but one of its executors lacks a block, the existing per-step line stays, now naming
the flow's effective set.)

```python
# plugins/factory/sfactory/settingskinds.py  (new kind; KINDS gains Kind("executors", "factory/executors-settings", _executors))
def _executors(cfg: Config, name: str, fields: dict[str, str]) -> Change:
    _no_name("executors", name)
    if set(fields) - {"runs_in"}:
        raise KindError(f"an executors change takes only `runs_in` (given {', '.join(sorted(set(fields) - {'runs_in'}))})")
    chosen = fields.get("runs_in", "").split()
    if not chosen or set(chosen) - set(sdlc_mod.KNOWN_EXECUTORS):
        raise KindError(f"executors: give runs_in as one or both of {', '.join(sdlc_mod.KNOWN_EXECUTORS)}, space-separated")

    def change(tree: Path) -> tuple[list[str], str, str]:
        path = tree / CONFIG_NAME
        text = path.read_text() if path.is_file() else ""
        new = tomledit.set_key(text, ("sdlc",), "runs_in", chosen, create=True)
        config_mod.parse(tree, new, path)  # what is written is what every run reads
        if new == text:
            raise KindError("nothing to change: [sdlc] runs_in already says that")
        path.write_text(new)
        return [CONFIG_NAME], f"sdlc: flows with no runs_in run in {' and '.join(chosen)}", (
            f"Sets `[sdlc] runs_in` in `{CONFIG_NAME}`: where a flow that does not say may run.\n\n"
            "Runs already open finish where they started; a start reads the default branch, so it applies once this merges.")
    return change
```
(import `from . import sdlc as sdlc_mod` with the other module imports; add `executors` to the module docstring's kind list.)

```python
# engine/engine/activities/flows.py  (flow_start: the three inline checks `"engine" not in ...runs_in`, `targets.check`,
# `unmet_needs` are replaced by one; the `runlog.start(...)` call becomes `starts.begin`)
            with merged(ref) as project:
                if said := factory_starts.check(project, ref.process, "engine", inp.target, inp.subject,
                                                ("event",) if inp.trigger == "event" else targets.BY_HAND):
                    return FlowStart(ok=False, reason=said)
                light = not factory_flow.needs_checkout(project, ref.process)
                spends = factory_flow.has_agents(project, ref.process)
```
and at the insert (still inside the `with`, indentation moves one level):
```python
                try:  # one open run per subject (runlog.busy, checked with the insert): a person's or a schedule's
                    run = factory_starts.begin(
                        project, ref.process, "engine", target=inp.target, subject=inp.subject,
                        kinds=("event",) if inp.trigger == "event" else targets.BY_HAND, root="", who=inp.who,
                        session="", billing="plan", event=inp.event, data=inp.data, depth=inp.depth,
                        workflow=activity.info().workflow_id,
                        trigger="manual" if inp.trigger == "answer" else inp.trigger, person=inp.person,
                        execution=activity.info().workflow_run_id)
                except (runlog.Busy, factory_starts.StartRefused) as e:
                    return FlowStart(ok=False, reason=str(e))
```
(the spend-switch and budget refusals stay between the check and the insert; `import factory.starts as factory_starts`
beside the module's other `factory.*` imports; delete the `parallel` local, `begin` reads it.)

```python
# engine/engine/activities/flows.py  (flow_wait body: the open-step and brief block becomes one call)
        def go() -> FlowStepResult:
            run = runlog.get(inp.run_id)
            assert run is not None
            try:
                with merged(inp.ref, inp.run_id) as project:
                    on = settings_mod.load().unattended  # its written views are an agent pass: only with the switch on
                    note = "; " + factory_flow.wait_for_person(project, run, inp.step, write_views=on,
                                                               unwritten="" if on else factory_brief.SPEND_OFF)
            except Exception as e:  # noqa: BLE001 — the run still waits: the step is opened with no project to read
                if runlog.get(inp.run_id).open_step is None:  # type: ignore[union-attr]
                    runlog.begin(run.id, inp.step)
                note = f"; no brief: {str(e)[:200]}"
            report_current(inp.ref, inp.run_id)
            return FlowStepResult(ok=True, message=f"waiting for an answer to {inp.step}{note}")
        return await asyncio.to_thread(go)
```

```python
# engine/engine/cli.py  (run_line: takes the ids that wait, from brief.waiting; a caller lists them once)
def run_line(run: runlog.Run, waits: frozenset[str] = frozenset()) -> str:
    """One flow run in the shared status words: `✕ Failed`, `▶ Running`, `◆ Waits for you`, never a colour or a raw enum name."""
    if run.ended is None:
        state = status.text("waiting", "Waits for you") if run.id in waits else status.text("running", "Running")
    else:
        key = {"ok": "done"}.get(run.result or "", run.result or "")
        state = status.text(key if key in status.STATUSES else "unknown", (run.result or "?").replace("ok", "done").capitalize())
    where = run.executor + (f" · {run.event}" if run.event else "")
    if run.ended is None and run.held:
        state = status.text("paused", runlog.HOLDS.get(run.held, run.held).capitalize())
    return f"{run.project} · {run.process} · {run.subject or run.id}: {state} ({where}, started {run.started[:16]})"
```
Callers pass `frozenset(i["run"] for i in ops.inbox(settings))`. `ops.inbox` becomes:
```python
# engine/engine/ops.py
def inbox(settings: EngineSettings) -> list[dict[str, Any]]:
    """Every person's decision a flow run waits for, oldest first: what it is, where it runs, how to answer. The same
    reader as `factory inbox` (brief.waiting); the engine only says where a project's checkout is."""
    roots = {name: root for root, name in flow_acts.repo_refs(settings)}

    def resolve(run: factory_runlog.Run) -> Any:
        root = roots.get(run.project)
        if root is None:  # a session's run in a repo the engine does not host: its own checkout
            return None
        return flow_acts.merged(FlowRef(repo=str(root), project_id=run.project, process=run.process), run.id)

    def extra(project: Any, run: factory_runlog.Run, item: dict[str, Any]) -> None:
        item["boxes"] = factory_brief.form_boxes(project, run.process, item["step"])
        item["case"] = factory_brief.case(run, factory_brief.load(run.id, item["step"]))
        item["title"] = _subject_title(run.project, run.target, run.subject)

    return factory_brief.waiting(resolve=resolve, extra=extra)
```
`brief.waiting` falls back to the run's own checkout when `resolve` returns `None` (change `(resolve or own)(run)` to
`(resolve(run) if resolve else None) or own(run)`; use that form when writing the build).

### Other modified call sites (each a one-line swap, shown for exactness)

- `engine/engine/actions.py` (the `elif ... "engine" not in process.get("runs_in", [])` branch and the `unmet_needs`
  branch) become `elif not refused and process is not None and (said := factory_starts.check(project, chosen, "engine", target.key, subject)): refused = said`; the preceding `_takes` branch stays (it carries the action's own
  words for a subject the flow does not take).
- `engine/engine/ops.py` `run_flow`: the `targets.check` try-block becomes `if said := factory_starts.check(project, process, "engine", target, subject): raise OpError(said)`. The FlowView's `runs_in = ...` becomes `runs_in = factory_starts.allowed(project.cfg, project.processes[process])`.
- `engine/engine/schedules.py`: `if "engine" in repo.processes[pid].get("runs_in", []):` becomes `if "engine" in starts.allowed(repo.cfg, repo.processes[pid]):`.
- `plugins/factory/sfactory/bindings.py` both places: `"engine" not in starts.allowed(cfg, whole)` / `(cfg, process)` (the function already has the project config to pass; if it only has `cfg`-less arguments, pass `project.cfg`).

## Constraints & Verification

- New module `sfactory/starts.py`; new function `flow.wait_for_person`; kind key `executors`; config key `[sdlc] runs_in`.
- `runlog.start` has no caller besides `starts.begin` and `doctor.py`'s self-test (which runs a stand-in flow: it
  calls `starts.begin` too). `runlog.refused` stays: a refused run is a record, not a start. A test greps the source for it.
- No stored-data change: no schema or store version bump, no migration.
- Errors: unknown executor in `runs_in` or `[sdlc] runs_in`: `check`/config refuse by name. A flow with no executor: refused
  at start and reported by `check`. Starting in an executor the flow lacks: `StartRefused` (session CLI exit 1, engine
  `FlowStart(ok=False)`, Desk/API refusal text) naming the command for the allowed one. A brief that can't be built never stops a run waiting.
- A read never writes: `brief.waiting`, `ops.inbox`, `run_line`, `flow.waiting` call no `runlog.begin/end`.
- Do not: add a second reader of waits; read `runs_in` anywhere but `starts.allowed` (a test greps `get("runs_in"` in
  `sfactory/` and `engine/engine/` and allows `sdlc.py`'s own validation and `flow.py` settings); guess an executor; change a run already open.
- Do not add a `FACTORY_*` variable or a compat flag; a flow that listed both executors keeps working unchanged.
- Gate: `factory verify` (`factory verify --list` shows the commands: unittest, skillcheck, os check, runtime and engine suites).

## Testing Approach

Existing fixtures: `tests/test_sdlc.py` project builders, `tests/test_brief.py` `waiting_run`, `tests/test_flow.py` stand-in agent and
temp `FACTORY_RUNS_DB`, `engine/tests/test_flow_engine.py` engine activity harness. Tier: unit unless the row says otherwise.

| # | Test | File | Kind or tier | Description |
|---|---|---|---|---|
| 1 | every shipped flow, each executor | `tests/test_starts.py` | integration | For each flow in `plugins/factory/sdlc/flows/*.json` and each executor: `starts.begin` makes a run exactly when the executor is in `allowed`; else `StartRefused` names the command of one that is |
| 2 | project default applies only without `runs_in` | `tests/test_starts.py` | unit | `allowed` returns the flow's own set, else `[sdlc] runs_in`; default is `["engine"]` |
| 3 | no executor can run | `tests/test_sdlc.py` | unit | `check` reports a flow whose effective set is empty, and a flow without `runs_in` whose blocks lack the default executor |
| 4 | session start enforces | `tests/test_starts.py` | integration | `sdlc run start` of an engine-only flow exits 1 with the refusal; of a session-allowed flow starts |
| 5 | engine start enforces | `engine/tests/test_flow_engine.py` | integration | `flow_start` of a session-only flow returns `ok=False` with the refusal; `actions.act` preview refuses the same |
| 6 | one wait function, both executors | `tests/test_waits.py` | integration | A session run via `advance` and an engine run via `flow_wait` reach a human step; both leave an open human row and a kept brief through `wait_for_person`; running it twice changes nothing |
| 7 | session wait is listed after the conversation ends | `tests/test_waits.py` | integration | Start, `next` to the human step, drop the process; `brief.waiting()` lists it with its answer command; answering with that command continues the run |
| 8 | engine and Desk read the same | `engine/tests/test_flow_engine.py` | integration | `ops.inbox` lists the session run (project not hosted by the engine) and the engine run, with boxes and title |
| 9 | state matrix agrees | `tests/test_waits.py` | unit | For both executors and each state (agent step open, between steps, human step open, ended): `brief.waiting`, `run_line`, and `ops.open_flow_runs`'s `waits_for_you` agree; between steps and at an agent step nothing is listed |
| 10 | reads do not write | `tests/test_waits.py` | unit | `brief.waiting` and `run_line` leave the `steps` table byte-equal |
| 11 | settings kind | `tests/test_settings_kinds.py` | unit | `executors` writes `[sdlc] runs_in`, refuses unknown executors, empty values, extra fields and a no-op |
| 12 | one owner of `runs_in` | `tests/test_starts.py` | unit | Source scan: `runs_in` is read through `starts.allowed` outside `sdlc.py` validation |

(Tests 6, 9 use a `FACTORY_RUNS_DB` temp file and injected ids; no sleeps; the brief agent pass is off, `write_views=False`.)

## Implementation Checklist

1. Add `runs_in` to `Sdlc` and its validation in `plugins/factory/sfactory/config.py`.
2. Create `tests/test_starts.py` rows 1, 2, 12 against the contract of `starts` (failing first), then create `plugins/factory/sfactory/starts.py`.
3. Modify `plugins/factory/sfactory/flow.py`: add `wait_for_person`, change `_advance` to call it for a human step that asks.
4. Modify `plugins/factory/sfactory/brief.py`: replace `waiting` with the `resolve`/`extra` reader.
5. Modify `plugins/factory/sfactory/sdlc.py`: `run start` through `starts.begin`; the flow check's effective `runs_in` and the "no executor" problem.
6. Modify `plugins/factory/sfactory/bindings.py` to read `starts.allowed`.
7. Modify `plugins/factory/sfactory/settingskinds.py`: the `executors` kind.
8. Modify `engine/engine/activities/flows.py`: `flow_start` through `starts.check`/`begin`, `flow_wait` through `wait_for_person`.
9. Modify `engine/engine/actions.py`, `engine/engine/ops.py` (`run_flow`, `inbox`, FlowView) and `engine/engine/schedules.py`.
10. Modify `engine/engine/cli.py`: `run_line` and its callers.
11. Create `tests/test_waits.py` (rows 6, 7, 9, 10) and extend `tests/test_sdlc.py`, `tests/test_settings_kinds.py`, `engine/tests/test_flow_engine.py` (rows 3, 4, 5, 8, 11).
12. Modify `docs/factory-sdlc.md`: one paragraph "Where a run executes" (the three levels, who starts where, the refusal, a wait is one record, open runs finish where they began); fix "the engine's inbox" sentences that said session runs appear only once answered; point, not restate, from `docs/factory-toml.md` and `plugins/factory/skills/run/SKILL.md`.
13. Modify `docs/factory-toml.md` (`[sdlc] runs_in`) and `plugins/factory/skills/run/SKILL.md`.
14. Run the project's gate (`factory verify`) and fix what it reports.

## Acceptance Criteria

- [ ] `starts.allowed` returns a flow's `runs_in`, else `[sdlc] runs_in` (default `["engine"]`); `.factory.toml` accepts it and refuses unknown executors (`tests/test_starts.py`, `tests/test_sdlc.py`).
- [ ] `factory sdlc check` reports a flow no executor can run, and accepts a flow without `runs_in` when the project default covers its blocks (`tests/test_sdlc.py`).
- [ ] Every starter (`factory sdlc run start`, `flow_start`, `actions.act`, `ops.run_flow`, schedules) refuses an executor the flow lacks, naming the command that starts it where it may run; a test starts each shipped flow from each executor (`tests/test_starts.py`).
- [ ] `runlog.start` is called only by `starts.begin` (and the refusal record `runlog.refused`) in product code (`tests/test_starts.py` source scan).
- [ ] `flow.wait_for_person` is the only code that opens a human step to wait; the engine's `flow_wait` and the session's `_advance` both call it (`tests/test_waits.py`).
- [ ] A session run at a human step is in `factory inbox` and `ops.inbox` with brief and answer command after its conversation ended; answering with that command continues the run (`tests/test_waits.py`, `engine/tests/test_flow_engine.py`).
- [ ] `factory inbox`, `ops.inbox`, `run_line` and the Desk's `waits_for_you` agree for both executors in every state, and a run between steps is not listed (`tests/test_waits.py`).
- [ ] A read (`brief.waiting`, `run_line`) leaves the run log unchanged (`tests/test_waits.py`).
- [ ] `settings.change` kind `executors` saves `[sdlc] runs_in` as a PR (`tests/test_settings_kinds.py`).
- [ ] `docs/factory-sdlc.md` states the rule once; `docs/factory-toml.md` and the run skill point at it.
- [ ] `factory verify` passes.

## Open Questions

- [ ] What is "the status line's Waiting for you"? Recommended: read it as the engine CLI's `run_line` and the Desk's "Waits for you" marks (the only places the words appear; there is no other status line in this repo), now fed by the one reader, because a status line outside the repo (a user's own) would call `factory inbox --json`, which is fixed by the same change.
- [ ] Should the Desk answer a session run with a button? Recommended: no, show the answer command (the issue asks for "its brief and answer command"), because a session run's worktree and session belong to the person's machine and an engine-side answer would write a run it does not hold.
- [ ] Default of `[sdlc] runs_in`: `["engine"]` or both? Recommended: `["engine"]`, because the engine is the regular executor and a flow that wants a session says so.
- [ ] Should the project default also decide which executor a both-allowed flow uses when a starter has no opinion? Recommended: no starter lacks one, so it would be dead code; each starter names its executor.
- [ ] Does a person naming an executor need a flag (`factory sdlc run start --executor`)? Recommended: no: the command names the executor (`sdlc run start` is the session, `engine flow run` the engine), which is what the refusal text points to.
