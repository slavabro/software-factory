# #387: Both executors stay, configurable and enforced where a run starts, and one record of a wait puts every person's decision in the inbox

**Design:** reviewed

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
| 1 | `plugins/factory/sfactory/config.py` | Modify | `Sdlc.runs_in`: the project default executors, parsed as a list of strings (the names are checked against the catalog by `sdlc check` and `starts`) |
| 2 | `plugins/factory/sfactory/starts.py` | Create | The one owner of "may this run start here": `allowed`, `check`, `begin`, the refusal words and start commands |
| 3 | `plugins/factory/sfactory/flow.py` | Modify | `wait_for_person` (the one writer of a wait) and `session_next` (a session's `advance` that records a wait); `_advance` unchanged; `PROCESS_SETTINGS` unchanged |
| 4 | `plugins/factory/sfactory/brief.py` | Modify | `waiting(resolve, extra)`: the one reader of waits, used by the CLI and the Desk |
| 5 | `plugins/factory/sfactory/sdlc.py` | Modify | `run start`, `run next` and `run answer` move on through `flow.session_next`; `run start` goes through `starts.begin`; `check` accepts a flow without `runs_in` when the project default covers it, reports a flow no executor can run and an unknown name in `[sdlc] runs_in`; `sdlc show` prints `starts.allowed` |
| 6 | `plugins/factory/sfactory/bindings.py` | Modify | Read the executors through `starts.allowed` |
| 7 | `plugins/factory/sfactory/settingskinds.py` | Modify | Kind `executors`: saves `[sdlc] runs_in` through `settings.change` |
| 8 | `engine/engine/activities/flows.py` | Modify | `flow_start` uses `starts.check` and `starts.begin`; `flow_wait` uses `flow.wait_for_person` |
| 9 | `engine/engine/actions.py` | Modify | The preview refuses through `starts.check` |
| 10 | `engine/engine/ops.py` | Modify | `run_flow` checks through `starts.check`; `inbox` and `waiting_ids` read through `brief.waiting`; `open_flow_runs`'s `waits_for_you` from `waiting_ids`; FlowView executors and `step_choices` through `starts.allowed`; the Desk's "Runs in" field gains "Project default" (removes the flow's own `runs_in`) |
| 11 | `engine/engine/schedules.py` | Modify | A schedule is desired only when `starts.allowed` has `engine` |
| 12 | `engine/engine/cli.py` | Modify | `run_line` says "Waits for you" from `ops.waiting_ids`, the same reader as the inbox |
| 13 | `docs/factory-sdlc.md` | Modify | State the rule once (a new "Where a run executes" paragraph); drop the sentences it makes false |
| 14 | `docs/factory-toml.md` | Modify | `[sdlc] runs_in` |
| 15 | `plugins/factory/skills/run/SKILL.md` | Modify | Say a run reaching a human step is recorded and listed; no restated rule (point at the doc) |
| 16 | `tests/test_starts.py` | Create | Contract and per-flow, per-executor start tests; the source scans |
| 17 | `tests/test_waits.py` | Create | The #365 reproduction; the session side of the one wait writer; the reader's failure paths; the session cells of the state matrix |
| 18 | `tests/test_settings_kinds.py` | Modify | The `executors` kind |
| 19 | `tests/test_sdlc.py` | Modify | `check` with the project default, "no executor can run", an unknown name in `[sdlc] runs_in`; `sdlc show` |
| 20 | `engine/tests/test_flow_engine.py` | Modify | Engine starters' refusal; schedules with the default; the engine side of the one wait writer; `ops.inbox` lists a session run; the engine cells of the state matrix |
| 21 | `plugins/factory/sfactory/doctor.py` | Modify | Its self-test starts its stand-in flow through `starts.begin` |
| 22 | `tests/test_bindings.py` | Modify | Both checks read the project default |
| 23 | `tests/test_doctor.py` | Modify | The self-test's start goes through `begin` |
| 24 | `engine/tests/test_flow_desk.py` | Modify | The "Runs in" project default in `FlowSettingsTest` |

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
| "this run waits for a person" (read) | `brief.waiting` (a run waits when `flow.waiting` says its open step is a human step); `ops.inbox` and `ops.waiting_ids` are its callers, and `run_line` and `open_flow_runs` take their marks from `waiting_ids` |

A read never writes: `brief.waiting`, `ops.inbox`, `ops.waiting_ids`, `open_flow_runs`, `run_line` only read.
`flow.advance` stays a "what runs next" answer for both executors (it writes skips and auto-passes, never a wait): each
executor records the wait in its own command or activity, through the same `wait_for_person`. The session's is
`flow.session_next` (a command, called by `sdlc run start`, `next` and `answer`); the engine's is the `flow_wait`
activity, which the workflow runs after `flow_next` returns `how == "ask"`.

### Flow of a session run

```
sdlc run start P --> starts.check(session) --> starts.begin --> flow.session_next
sdlc run next    --> flow.session_next: advance; a human step that asks (how == "ask", not open)
                         --> flow.wait_for_person (runlog.begin + brief saved, no agent pass)
                         --> view(open=True)         [run is now in factory inbox and the Desk inbox]
sdlc run answer RUN STEP OUTCOME   (from any face; the conversation need not exist)
                         --> flow.answer: step already open, so it ends it (existing behaviour) --> session_next
```

The engine path is the same writer: `flow_next` (unchanged, `advance` only) returns `how == "ask"`, then the workflow's
`flow_wait` calls `flow.wait_for_person(run.id, step, project, write_views=on)`.

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Project default | `[sdlc] runs_in = ["engine"]` in `.factory.toml`; used only for a flow with no `runs_in` | The issue says "for flows that do not say"; reuses `runs_in`' meaning, no second vocabulary. Default `engine`: it is the regular way |
| Flow says both | The starter names the executor (`sdlc run start` session; Desk, `factory task run`, schedules, `factory engine flow run` engine); nothing guesses | Issue: starter says which unless the person names one; every starter already knows its own |
| Where enforced | `starts.check`/`begin`; every starter calls it; faces call `check` to preview | Rules §3-4: the service checks and previews, then starts; one owner |
| Wait storage | The open human `steps` row (as the engine already does); no new column or table | No stored-data change, so no migration; readers keep working on old runs |
| Deadline of a wait | None, on purpose, in both executors (as today for the engine); the inbox shows its age (`since`) | A deadline (remind, escalate) is its own change; when it comes it hangs off the one writer, `wait_for_person`, so both executors get it (see Open Questions) |
| Brief at a session wait | Saved with `write=False` (the facts only; no agent pass, so no spend in someone's session) | The decision shows its head wherever the conversation went; `factory brief RUN` still builds written views on request |
| Reader | One `brief.waiting(resolve, extra)`; `ops.inbox` and `ops.waiting_ids` are its callers; `run_line` and `open_flow_runs` mark from `waiting_ids` | Removes the copy that skipped unknown projects and `open_flow_runs`' own "is it human" test; one place decides a run waits |
| Desk "Runs in" | Adds "Project default", which removes the flow's own `runs_in` | Without it a saved form pins every flow and a later `[sdlc] runs_in` change silently stops applying |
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
# `for key in ("skills_dirs", "extra_models", "extra_events"):` loop gains "runs_in". config names no executor: the
# one list is the catalog's `executors`, against which `factory sdlc check` reports an unknown name in [sdlc] runs_in
# (the flow-level check already does the same for a flow's own runs_in) and `starts.refusal` refuses it at a start)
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
def wait_for_person(run_id: str, step: str, project: sdlc.Project | None = None, *, write_views: bool = False,
                    unwritten: str = "") -> str:
    """The one place a run comes to wait for a person, in either executor: its human step opens first (an open human
    step is the record of the wait), then its brief is kept, so the decision is in `factory inbox` and the Desk whether
    or not the conversation or worker that reached it is still there. Asking again changes nothing. `project` None
    (the merged project could not be read): the step still opens, with no brief. Returns a note for the run's message;
    a brief that can't be made never stops the run from waiting. `write_views`: the written views are an agent pass
    (the engine's, with the spend switch on); a session leaves them to `factory brief`."""
    from . import brief

    with _one(run_id, step):  # an engine retry of flow_wait and a second `next` meet here, and the second opens nothing
        fresh = _reload(run_id)
        if fresh.open_step is None:
            runlog.begin(run_id, step)
            fresh = _reload(run_id)
    if project is None:
        return "no brief: the flow could not be read (factory brief RUN builds it)"
    try:
        made = brief.build(project, fresh, step, write=write_views, unwritten=unwritten)
        brief.save(made)
    except Exception as e:  # noqa: BLE001 — the decision is still asked; the brief is built on request
        return f"no brief: {str(e)[:200]}"
    return f"its brief is kept{' (' + made['written'] + ')' if made['written'] else ''}"


def session_next(project: sdlc.Project, run: runlog.Run) -> dict[str, Any]:
    """What a session run does next (`advance`), and when that is a human step that asks, the wait is recorded now,
    so any face lists it, not only this conversation. The engine records its wait in `flow_wait`, not here."""
    nxt = advance(project, run)
    if nxt["state"] == "step" and nxt["how"] == "ask" and not nxt["open"]:
        wait_for_person(run.id, nxt["step"]["id"], project)
        return {**nxt, "open": True}
    return nxt
```

`_advance` is unchanged. The attempt in the returned view is `run.attempts(target) + 1`, computed before the step
opened; `runlog.begin` numbers the row the same way, so the view and the open row agree. A second `next` returns the
open step by the existing `open_step` branch, and `wait_for_person` finds it open and opens nothing.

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
                out({"run": run.id, "plan": entries, "next": flow.session_next(merged, run)})
            return 0
```

The two other session calls of `flow.advance` in the same function become `flow.session_next`: `run next`
(`out(flow.session_next(merged, run))`) and the line after `begin`/`end`/`exec`/`answer`
(`out(result | {"next": flow.session_next(merged, fresh)})`).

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

and once per project, beside the other `.factory.toml` checks of `factory sdlc check`:

```python
    problems += [f"[sdlc] runs_in: unknown executor `{x}` (one of {', '.join(cat.executors)})"
                 for x in project.cfg.sdlc.runs_in if x not in cat.executors]
```

`sdlc show` (the `runs in` line at ~2053) prints `', '.join(starts.allowed(cfg, proc))`, adding ` (project default)`
when the flow has no `runs_in` of its own.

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
    known = sdlc_mod.load_catalog().executors  # the one list of executors
    if not chosen or set(chosen) - set(known):
        raise KindError(f"executors: give runs_in as one or both of {', '.join(known)}, space-separated")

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
            with contextlib.ExitStack() as stack:
                try:  # only opening the merged flow falls back; any other error reaches Temporal and is retried
                    project = stack.enter_context(merged(inp.ref, inp.run_id))
                except Exception as e:  # noqa: BLE001 — the flow can't be read: the run still waits, through the same writer
                    note = f"; {factory_flow.wait_for_person(run.id, inp.step)}: {str(e)[:200]}"
                else:
                    on = settings_mod.load().unattended  # its written views are an agent pass: only with the switch on
                    note = "; " + factory_flow.wait_for_person(run.id, inp.step, project, write_views=on,
                                                               unwritten="" if on else factory_brief.SPEND_OFF)
            report_current(inp.ref, inp.run_id)
            return FlowStepResult(ok=True, message=f"waiting for an answer to {inp.step}{note}")
        return await asyncio.to_thread(go)
```

```python
# engine/engine/cli.py  (run_line: takes the ids that wait, from ops.waiting_ids; a caller lists them once)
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
Callers pass `ops.waiting_ids(settings)`, computed once per listing. `ops.inbox` and `ops.waiting_ids` become:
```python
# engine/engine/ops.py
def _resolver(settings: EngineSettings) -> Callable[[factory_runlog.Run], Any]:
    """The engine's view of a run's project: its hosted checkout as merged; None for a repo it does not host (the
    reader then opens the run's own checkout)."""
    roots = {name: root for root, name in flow_acts.repo_refs(settings)}

    def resolve(run: factory_runlog.Run) -> Any:
        root = roots.get(run.project)
        if root is None:
            return None
        return flow_acts.merged(FlowRef(repo=str(root), project_id=run.project, process=run.process), run.id)
    return resolve


def inbox(settings: EngineSettings) -> list[dict[str, Any]]:
    """Every person's decision a flow run waits for, oldest first: what it is, where it runs, how to answer. The same
    reader as `factory inbox` (brief.waiting); the engine only says where a project's checkout is."""
    def extra(project: Any, run: factory_runlog.Run, item: dict[str, Any]) -> None:
        item["boxes"] = factory_brief.form_boxes(project, run.process, item["step"])
        item["case"] = factory_brief.case(run, factory_brief.load(run.id, item["step"]))
        item["title"] = _subject_title(run.project, run.target, run.subject)

    return factory_brief.waiting(resolve=_resolver(settings), extra=extra)


def waiting_ids(settings: EngineSettings) -> frozenset[str]:
    """The runs that wait for a person, by the same reader as the inbox, without what a face shows: a kept brief
    answers without opening a checkout. What `run_line` and `open_flow_runs` mark "Waits for you" from."""
    return frozenset(i["run"] for i in factory_brief.waiting(resolve=_resolver(settings)))
```
`brief.waiting` falls back to the run's own checkout when `resolve` returns `None` (change `(resolve or own)(run)` to
`(resolve(run) if resolve else None) or own(run)`; use that form when writing the build).

`open_flow_runs` keeps naming a run's flow and step from its own `plan`, but its `human` flag (the `waits_for_you`
field) becomes `run.id in waits`, with `waits = waiting_ids(settings)` read once before the loop, so the Desk's marks
and the inbox cannot disagree.

```python
# engine/engine/ops.py  (Desk flow settings: the "Runs in" field gains the project default)
    out.append(Field("runs_in", "Runs in", "choice", options=(
        ("default", f"Project default ({' and '.join(view.default_runs_in)})"), ("both", "The engine or your session"),
        ("engine", "The engine only"), ("session", "Your session only"))))
```
`FlowView` gains `runs_in_own: bool` (the flow has its own `runs_in`) and `default_runs_in: tuple[str, ...]`
(`project.cfg.sdlc.runs_in`); `engine_ok`/`session_ok` come from `starts.allowed`. `field_now` returns `("default",
"default")` for a flow without its own `runs_in`, so the form shows it as inherited; `flow_changes` maps `"default"` to
`Change("", "runs_in", None)` (a `None` value already removes the key). Saving the form unchanged therefore keeps a
defaulted flow on the default, and a later `[sdlc] runs_in` change still applies to it.

### Other modified call sites (each a one-line swap, shown for exactness)

- `engine/engine/actions.py` (the `elif ... "engine" not in process.get("runs_in", [])` branch and the `unmet_needs`
  branch) become `elif not refused and process is not None and (said := factory_starts.check(project, chosen, "engine", target.key, subject)): refused = said`; the preceding `_takes` branch stays (it carries the action's own
  words for a subject the flow does not take).
- `engine/engine/ops.py` `run_flow`: the `targets.check` try-block becomes `if said := factory_starts.check(project, process, "engine", target, subject): raise OpError(said)`. The FlowView's `runs_in = ...` becomes `runs_in = factory_starts.allowed(project.cfg, project.processes[process])`. `step_choices` (~1484): `runs_in = set(factory_starts.allowed(project.cfg, project.processes.get(process, {})))`, so a defaulted flow is offered only blocks that run where the project default says.
- `engine/engine/schedules.py`: `if "engine" in repo.processes[pid].get("runs_in", []):` becomes `if "engine" in starts.allowed(repo.cfg, repo.processes[pid]):`.
- `plugins/factory/sfactory/bindings.py` both places: `"engine" not in starts.allowed(cfg, whole)` / `(cfg, process)` (the function already has the project config to pass; if it only has `cfg`-less arguments, pass `project.cfg`).

## Constraints & Verification

- New module `sfactory/starts.py`; new functions `flow.wait_for_person`, `flow.session_next`, `ops.waiting_ids`; kind
  key `executors`; config key `[sdlc] runs_in`; `engine/engine/activities/flows.py` imports `contextlib` (for `flow_wait`).
- `runlog.start` has no caller besides `starts.begin`: today's three callers (`sdlc.py` `run start`, `flow_start`,
  `doctor.py`'s self-test, whose stand-in flow is `runs_in = ["session"]`) all go through it. `runlog.refused` stays:
  a refused run is a record, not a start. A test greps the source for it (row 14).
- No stored-data change: no schema or store version bump, no migration.
- Errors: unknown executor in a flow's `runs_in` or in `[sdlc] runs_in`: `factory sdlc check` reports it by name and
  `starts.check` refuses it (config only checks the value is a list of strings). A flow with no executor: refused at
  start and reported by `check`. Starting in an executor the flow lacks: `StartRefused` (session CLI exit 1, engine
  `FlowStart(ok=False)`, Desk/API refusal text) naming the command for the allowed one. A brief that can't be built
  never stops a run waiting; in the engine only a merged flow that can't be opened falls back, any other error is retried.
- A read never writes: `brief.waiting`, `ops.inbox`, `ops.waiting_ids`, `open_flow_runs`, `run_line`, `flow.waiting`
  call no `runlog.begin/end`.
- Do not: add a second reader of waits; read `runs_in` anywhere but `starts.allowed` (a test greps `get("runs_in"` in
  `sfactory/` and `engine/engine/` and allows `sdlc.py`'s own validation and `flow.py` settings); guess an executor; change a run already open.
- `flow.advance` never writes a wait (the engine's `flow_next` activity calls it and stays free of that effect); only
  `session_next` and `flow_wait` call `wait_for_person`.
- `starts.START_COMMANDS` has a command for every executor in the catalog (a test compares the keys).
- Do not add a `FACTORY_*` variable or a compat flag; a flow that listed both executors keeps working unchanged.
- Gate: `factory verify` (`factory verify --list` shows the commands: unittest, skillcheck, os check, runtime and engine suites).

## Testing Approach

Existing fixtures: `tests/test_sdlc.py` project builders, `tests/test_brief.py` `waiting_run`, `tests/test_flow.py` stand-in agent and
temp `FACTORY_RUNS_DB`, `engine/tests/test_flow_engine.py` `FlowEngineTest` harness (Temporal environment, stand-in
agent), `engine/tests/test_flow_desk.py` `FlowSettingsTest` (plain `unittest.TestCase`). Tier: unit unless the row
says otherwise. The root suite (`tests/`) imports only `sfactory.*`; whatever calls `engine.*` is in `engine/tests/`
(its own CI job), per CLAUDE.md rule 2.

| # | Test | File | Kind or tier | Description |
|---|---|---|---|---|
| 1 | every shipped flow, each executor | `tests/test_starts.py` | integration | For each flow in `plugins/factory/sdlc/flows/*.json` and each catalog executor: the expected set is read from the JSON (its `runs_in`, else the fixture's `[sdlc] runs_in`), not from `allowed`. Each case gets a fresh `FACTORY_RUNS_DB`, a subject of a kind the flow takes and a fixture project that meets its blocks' needs; `starts.begin` makes a run exactly when the executor is expected, else `StartRefused` whose text names the refused executor and the start command of one that is expected |
| 2 | project default applies only without `runs_in` | `tests/test_starts.py` | unit | `allowed` returns the flow's own set, else `[sdlc] runs_in`; default is `["engine"]` |
| 3 | default accepted, no executor reported | `tests/test_sdlc.py` | unit | `check` reports no `runs_in` problem for a flow without `runs_in` whose blocks run in the default; reports a flow whose effective set is empty; reports a flow without `runs_in` whose blocks lack the default executor |
| 4 | session start enforces | `tests/test_starts.py` | integration | `sdlc run start` of an engine-only flow exits 1 with the refusal; of a session-allowed flow starts |
| 5 | engine starters enforce | `engine/tests/test_flow_engine.py` | integration | `flow_start` of a session-only flow returns `ok=False` with the refusal; `actions.act` preview refuses the same words; `ops.run_flow` raises `OpError` with them |
| 6 | schedules and bindings read the default | `engine/tests/test_flow_engine.py`, `tests/test_bindings.py` | unit | `schedules` desires a schedule for a defaulted flow when `[sdlc] runs_in = ["engine"]` and none when it is `["session"]` or the flow is session-only; both `bindings.py` checks accept a defaulted flow under an engine default and report it under a session default |
| 7 | session wait is listed after the conversation ends (reproduces #365) | `tests/test_waits.py` | integration | Start a session run, `next` to the human step, drop the process; `brief.waiting()` lists it with its answer command; answering with that command continues the run. Written first: on today's code it fails because `brief.waiting` lists nothing |
| 8 | one wait writer, session side | `tests/test_waits.py` | integration | `session_next` at a human step that asks leaves an open human row and a kept brief; a second `session_next` changes nothing; `flow.advance` alone at the same point opens nothing; `wait_for_person` with no project opens the step and says "no brief"; when `brief.build` raises, the step still opens and the note says "no brief: …" |
| 9 | one wait writer, engine side | `engine/tests/test_flow_engine.py` | integration | An engine run reaches a human step: `flow_wait` leaves the same open row and kept brief through `wait_for_person`; run twice it changes nothing; with `merged` raising it still opens the step and says "no brief" |
| 10 | reader holds up | `tests/test_waits.py` | integration | `brief.waiting` with one unreadable run among several lists the others; a run whose `resolve` gives `None` and whose own checkout is gone is skipped, not listed; it leaves the `steps` table byte-equal |
| 11 | engine and Desk read the same | `engine/tests/test_flow_engine.py` | integration | `ops.inbox` lists the session run (project not hosted by the engine) and the engine run, with boxes and title |
| 12 | state matrix agrees | `tests/test_waits.py` (session cells, `brief.waiting`), `engine/tests/test_flow_engine.py` (both executors, engine readers) | integration | For each state (agent step open, between steps, human step open, ended): `brief.waiting`, `ops.waiting_ids`, `run_line` and `ops.open_flow_runs`'s `waits_for_you` agree; between steps and at an agent step nothing is listed; `run_line` leaves the `steps` table byte-equal |
| 13 | settings kind | `tests/test_settings_kinds.py` | unit | `executors` writes `[sdlc] runs_in`, refuses unknown executors, empty values, extra fields and a no-op |
| 14 | one owner of `runs_in` and of the start | `tests/test_starts.py` | unit | Source scan: `runs_in` is read through `starts.allowed` outside `sdlc.py` validation; `runlog.start` is called only in `starts.begin` (allowed: `runlog.py` itself, `tests/`); `START_COMMANDS` keys equal the catalog's `executors` |
| 15 | doctor's self-test starts through `begin` | `tests/test_doctor.py` | integration | The stand-in flow the self-test runs starts (no `StartRefused`), and its run is recorded with the self-test's executor |
| 16 | Desk "Runs in" default | `engine/tests/test_flow_desk.py` (`FlowSettingsTest`) | unit | A flow without `runs_in` shows "Project default" as inherited; saving it unchanged writes nothing; choosing it on a flow with its own `runs_in` removes the key; `step_choices` of a defaulted flow offers only blocks that run in the default |
| 17 | unknown name in `[sdlc] runs_in` | `tests/test_sdlc.py` | unit | `check` reports it by name; `sdlc show` prints the effective set marked "(project default)" |

(The run-log tests use a `FACTORY_RUNS_DB` temp file and injected ids; no sleeps; the brief agent pass is off, `write_views=False`.)

## Implementation Checklist

1. [x] Create `tests/test_waits.py` with row 7 (the #365 reproduction) and run it: it must fail on today's code because `brief.waiting` lists nothing.
2. [x] Add `runs_in` to `Sdlc` and its validation in `plugins/factory/sfactory/config.py`.
3. [x] Create `tests/test_starts.py` rows 1, 2, 14 against the contract of `starts` (failing first), then create `plugins/factory/sfactory/starts.py`.
4. [x] Modify `plugins/factory/sfactory/flow.py`: add `wait_for_person` and `session_next`; leave `_advance` as it is.
5. [x] Modify `plugins/factory/sfactory/brief.py`: replace `waiting` with the `resolve`/`extra` reader.
6. [x] Modify `plugins/factory/sfactory/sdlc.py`: `run start` through `starts.begin`; `run start`, `next` and `answer` through `flow.session_next`; the flow check's effective `runs_in`, the "no executor" problem and the `[sdlc] runs_in` name check; `sdlc show` through `starts.allowed`.
7. [x] Modify `plugins/factory/sfactory/doctor.py`: its self-test starts its stand-in flow through `starts.begin`.
8. [x] Extend `tests/test_waits.py` (rows 8, 10, the session cells of 12), `tests/test_sdlc.py` (rows 3, 17), `tests/test_starts.py` (row 4), `tests/test_doctor.py` (row 15) and run them: row 7 now passes.
9. [x] Modify `plugins/factory/sfactory/bindings.py` to read `starts.allowed`, and extend `tests/test_bindings.py` (row 6, bindings half).
10. [x] Modify `plugins/factory/sfactory/settingskinds.py`: the `executors` kind, with `tests/test_settings_kinds.py` (row 13).
11. [x] Modify `engine/engine/activities/flows.py`: `flow_start` through `starts.check`/`begin`, `flow_wait` through `wait_for_person`.
12. [x] Modify `engine/engine/actions.py`, `engine/engine/ops.py` (`run_flow`, `inbox`, `waiting_ids`, `open_flow_runs`, FlowView, `step_choices`, the "Runs in" field with its project default) and `engine/engine/schedules.py`.
13. [x] Modify `engine/engine/cli.py`: `run_line` and its callers.
14. [x] Extend `engine/tests/test_flow_engine.py` (rows 5, 6 schedules half, 9, 11, the engine cells of 12) and `engine/tests/test_flow_desk.py` (row 16).
15. [x] Modify `docs/factory-sdlc.md`: one paragraph "Where a run executes" (the three levels, who starts where, the refusal, a wait is one record with no deadline and its age shown, open runs finish where they began); fix "the engine's inbox" sentences that said session runs appear only once answered.
16. [x] Modify `docs/factory-toml.md` (`[sdlc] runs_in`) and `plugins/factory/skills/run/SKILL.md` to point at that paragraph, not restate it.
17. [x] Run the project's gate (`factory verify`) and fix what it reports.

## Acceptance Criteria

- [ ] `starts.allowed` returns a flow's `runs_in`, else `[sdlc] runs_in` (default `["engine"]`); `.factory.toml` accepts it and `factory sdlc check` reports an unknown executor in it by name (`tests/test_starts.py`, `tests/test_sdlc.py`).
- [ ] `factory sdlc check` reports a flow no executor can run, and accepts a flow without `runs_in` when the project default covers its blocks (`tests/test_sdlc.py`).
- [ ] Every starter (`factory sdlc run start`, `flow_start`, `actions.act`, `ops.run_flow`) refuses an executor the flow lacks, naming the command that starts it where it may run; schedules and bindings read the same set; a test starts each shipped flow from each executor (`tests/test_starts.py`, `engine/tests/test_flow_engine.py`, `tests/test_bindings.py`).
- [ ] `runlog.start` is called only by `starts.begin` (and the refusal record `runlog.refused`) in product code, the doctor's self-test included (`tests/test_starts.py` source scan, `tests/test_doctor.py`).
- [ ] `flow.wait_for_person` is the only code that opens a human step to wait; the engine's `flow_wait` (also when the flow can't be read) and the session's `session_next` both call it, a brief that fails never stops the wait, and `flow.advance` writes no wait (`tests/test_waits.py`, `engine/tests/test_flow_engine.py`).
- [ ] The Desk's "Runs in" shows a flow without its own `runs_in` as the project default, and can put a flow back on it (`engine/tests/test_flow_desk.py`).
- [ ] A session run at a human step is in `factory inbox` and `ops.inbox` with brief and answer command after its conversation ended; answering with that command continues the run (`tests/test_waits.py`, `engine/tests/test_flow_engine.py`).
- [ ] `factory inbox`, `ops.inbox`, `run_line` and the Desk's `waits_for_you` agree for both executors in every state, and a run between steps is not listed; one unreadable run hides no other (`tests/test_waits.py`, `engine/tests/test_flow_engine.py`).
- [ ] A read (`brief.waiting`, `run_line`) leaves the run log unchanged (`tests/test_waits.py`, `engine/tests/test_flow_engine.py`).
- [ ] `settings.change` kind `executors` saves `[sdlc] runs_in` as a PR (`tests/test_settings_kinds.py`).
- [ ] `docs/factory-sdlc.md` states the rule once; `docs/factory-toml.md` and the run skill point at it.
- [ ] `factory verify` passes.

## Open Questions

- [ ] What is "the status line's Waiting for you"? Recommended: read it as the engine CLI's `run_line` and the Desk's "Waits for you" marks (the only places the words appear; there is no other status line in this repo), now fed by the one reader, because a status line outside the repo (a user's own) would call `factory inbox --json`, which is fixed by the same change.
- [ ] Should the Desk answer a session run with a button? Recommended: no, show the answer command (the issue asks for "its brief and answer command"), because a session run's worktree and session belong to the person's machine and an engine-side answer would write a run it does not hold.
- [ ] Default of `[sdlc] runs_in`: `["engine"]` or both? Recommended: `["engine"]`, because the engine is the regular executor and a flow that wants a session says so.
- [ ] Should the project default also decide which executor a both-allowed flow uses when a starter has no opinion? Recommended: no starter lacks one, so it would be dead code; each starter names its executor.
- [ ] Should a recorded wait have a deadline (remind or escalate after a time)? Recommended: not in this change; file a follow-up task for a timeout path on `flow.wait_for_person`, because a wait now sits in the inbox with its age for both executors, which answers #365's "nobody saw it", and a deadline is a new behaviour with its own design.
- [ ] Does a person naming an executor need a flag (`factory sdlc run start --executor`)? Recommended: no: the command names the executor (`sdlc run start` is the session, `engine flow run` the engine), which is what the refusal text points to.
- [ ] (build) The engine reaches `sfactory` only through its shim, `engine/engine/factory.py`, which the file table does not list. Recommended and done: add `starts` to the shim's import line and `__all__`, as every other module is reached (`from engine.factory import starts as factory_starts`, in place of the design's `import factory.starts`).
- [ ] (build) `bindings.department_table_problems` (the catalog's department tables) has no project config to pass to `starts.allowed`. Recommended and done: it takes `cfg` first, and `sdlc.catalog_table_problems(catalog, cfg)` passes the config `sdlc.check` already holds; `tests/test_bindings.py` passes this repo's config.
- [ ] (build) With the doctor's start going through `begin`, a project missing what the doctor flow's blocks need is refused at the start, not at a step. Recommended and done: the doctor prints the refusal (`factory doctor: ...`) and exits 1, as it does when the project has no doctor flow.
- [ ] (build) `brief.waiting`'s own-checkout opener reads the run's `.factory.toml`, which can raise. Recommended and done: opening the run's project is inside the reader's per-run `try`, so one unreadable run still hides no other (the design's code opened it outside).
- [ ] (build) The catalog's `settings.change` action help (`plugins/factory/sdlc/catalog.toml`) lists the kinds by hand and was already missing `verify`. Recommended: a follow-up that derives that help from `settingskinds.KINDS`; not changed here (not in this design's files). `docs/factory-sdlc.md`'s list of kinds gains `executors`.
