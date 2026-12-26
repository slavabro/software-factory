"""The factory's one table of reads and actions: the API (`/api/v1`), the CLI (`factory engine get|do`) and the Desk's
forms all go through it (docs/designs/platform.md §2–§4).

A **read** is a path and a function returning a value; an **action** is a name, a path, the scope a token needs, its
inputs in words, what it does, how to preview it (where a person should see the change before it is made) and the
function that makes it through engine.ops, logged with who. Every value leaves as JSON through `encode`, the one
encoder: the Desk renders the same objects the API returns. Nothing here knows HTML.
"""

from __future__ import annotations

import dataclasses
import itertools
import json
import re
from collections.abc import Callable, Coroutine, Iterable
from dataclasses import dataclass, field
from functools import partial
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, TypeVar

from pydantic import BaseModel
from temporalio.client import Client

from engine import actions, backlog, discuss, feeds, ops, production, registry, tokens
from engine.factory import atonce as factory_atonce
from engine.factory import board as factory_board
from engine.factory import causes as factory_causes
from engine.factory import ci_write as factory_ci_write
from engine.factory import config as factory_config
from engine.factory import deploy_policy
from engine.factory import flow as factory_flow
from engine.factory import gh as factory_gh
from engine.readings import Readings
from engine.factory import identity as factory_identity
from engine.factory import install
from engine.factory import targets as factory_targets
from engine.factory import terminals as factory_terminals
from engine.factory import runlog as factory_runlog
from engine.factory import ui_list
from engine.factory import settingskinds as factory_settingskinds
from engine.readings import Reading
from engine import settings as settings_mod
from engine.settings import MACHINE_ID
from engine.settings import EngineSettings
from engine.support import service as support_service

T = TypeVar("T")
Scope = Literal["read", "act", "machine"]
# source: the API's version, in every answer and path (/api/v1): docs/designs/platform.md
VERSION = 1


# ---- the one encoder -----------------------------------------------------------------------------------------------

def encode(value: Any) -> Any:
    """Any value the service returns, as JSON-ready data: a value that says what it carries (`as_dict`: the flow
    figures, never their samples) by that, dataclasses and the engine's models by their fields, paths and times as
    text, a Reading as its value with where it came from and how old it is."""
    if isinstance(value, Reading):
        return {"value": encode(value.value), "reading": reading_meta(value)}
    if callable(getattr(value, "as_dict", None)) and not isinstance(value, type):
        return encode(value.as_dict())
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: encode(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, BaseModel):  # the engine's own models (a rollout run): by their fields, never their repr
        return encode(value.model_dump(mode="json"))
    if isinstance(value, dict):
        return {str(k): encode(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [encode(v) for v in value]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def reading_meta(r: Reading[Any]) -> dict[str, Any]:
    return {"source": r.source, "read_at": r.read_at, "age_seconds": r.age(), "stale": r.stale(), "error": r.error}


# ---- what an action or a read runs with ---------------------------------------------------------------------------

@dataclass
class Ctx:
    """What a read or an action runs with: the settings, who asks (logged), and the engine's Temporal client."""

    settings: EngineSettings
    who: str
    on_engine: Callable[[Callable[[Client], Coroutine[Any, Any, Any]]], Any]
    sent: dict[str, Any] | None = None  # the request's JSON as sent (a machine's report keeps its numbers)
    # kept reads: the Desk's own, answering (each key read to its end); none given, read inline (this call's own)
    readings: Readings = field(default_factory=lambda: Readings(background=False))
    person: bool = True  # a person asks (the Desk, the CLI, a person's token), not a script's or a machine's token
    local: bool = False  # the person is at this machine (`factory engine do`, the Desk on loopback): a window may open here


class Refused(Exception):
    """A request the service won't take, in the reader's words; `status` is the HTTP status it means."""

    def __init__(self, message: str, status: int = 400, code: str = "refused") -> None:
        super().__init__(message)
        self.status, self.code = status, code


@dataclass(frozen=True)
class Field:
    name: str
    says: str  # what it is, in words
    required: bool = True


@dataclass(frozen=True)
class Action:
    name: str  # what the Desk posts and `factory engine do` takes
    path: str  # under /api/v1; {project} is a repository id (owner/repo)
    says: str  # what it does, in words
    run: Callable[[Ctx, dict[str, str]], Any]
    fields: tuple[Field, ...] = ()
    preview: Callable[[Ctx, dict[str, str]], Any] | None = None  # what it would change; None: it says itself
    scope: Scope = "act"
    keeps_answer: bool = True  # False: its answer is a secret shown once (a join code), never kept for a retry
    settings: tuple[str, ...] = ()  # the settings it changes, by name (above P: CLAUDE.md rule 12)


@dataclass(frozen=True)
class Read:
    name: str
    path: str  # under /api/v1
    says: str
    run: Callable[[Ctx, dict[str, str]], Any]
    scope: Scope = "read"
    settings: tuple[str, ...] = ()  # the settings it shows with their values, by name (above P)


def _work_report(ctx: Ctx, p: dict[str, str]) -> Any:
    from engine import reports

    try:
        data = reports.report(ctx.settings, p["project"], p["subject"])
    except ops.OpError as e:
        raise Refused(str(e), 404, "not-found") from None
    return {"report": data}


def _base_flow(ctx: Ctx, p: dict[str, str]) -> Any:
    catalogue, (fid,) = ops.flows_view(ctx.settings), _need(p, "id")
    entry = next((x for x in catalogue.entries if x.id == fid and x.home == p.get("home", "")), None)
    if entry is None:
        raise Refused("no such flow", 404, "not-found")
    try:
        return ops.base_flow_view(ctx.settings, catalogue, entry)
    except ops.OpError as e:
        raise Refused(str(e)) from None


def _need(fields: dict[str, str], *names: str) -> list[str]:
    missing = [n for n in names if not fields.get(n, "").strip()]
    if missing:
        raise Refused("give " + " and ".join(f"the {n}" for n in missing))
    return [fields[n].strip() for n in names]


def _project(ctx: Ctx, fields: dict[str, str]) -> str:
    [project] = _need(fields, "project")
    if project not in {name for _, name in ops.ci_projects(ctx.settings)}:
        raise Refused(f"{project} is not one of the engine's projects", 404, "not-found")
    return project


def _saved(save: Callable[[Ctx, dict[str, str], Client], Coroutine[Any, Any, Any]]) -> Callable[[Ctx, dict[str, str]], Any]:
    """A settings change: its checks run here, the change is the settings.change flow's run on the engine
    (engine/settings_change.py)."""
    def run(ctx: Ctx, f: dict[str, str]) -> Any:
        return ctx.on_engine(lambda c: save(ctx, f, c))
    return run


# ---- the actions ----------------------------------------------------------------------------------------------------

def _spend(on: bool) -> Callable[[Ctx, dict[str, str]], Any]:
    def run(ctx: Ctx, f: dict[str, str]) -> Any:
        change = ops.set_unattended(ctx.settings, on, who=ctx.who)
        if on:  # a run held at an agent step for the switch goes on now
            try:
                ctx.on_engine(lambda c: ops.release_held(c, ctx.settings))
            except Exception:  # noqa: BLE001 — the engine not answering: the upkeep pass tells each held run
                pass
        return change
    return run


def _schedule(pause: bool) -> Callable[[Ctx, dict[str, str]], Any]:
    def run(ctx: Ctx, f: dict[str, str]) -> Any:
        [sid] = _need(f, "schedule")
        if not any(sid.startswith(f"schedule/{p}/flow-") for _, p in ops.ci_projects(ctx.settings)):
            raise Refused("no such flow schedule in the engine's projects", 404, "not-found")
        note = f.get("note", "").strip() or None  # the person's words, whole
        act = ops.pause if pause else ops.resume
        return ctx.on_engine(lambda c: act(c, ctx.settings, sid, note, who=ctx.who))
    return run


def _flow_run(ctx: Ctx, f: dict[str, str]) -> Any:
    project, (process,) = _project(ctx, f), _need(f, "process")
    root = ops.flow_root(ctx.settings, project)
    data = {k[5:]: v for k, v in f.items() if k.startswith("data.") and v}
    subject = subject_of(f)
    target = next((t.key for t in factory_targets.TARGETS if t.data and f.get(t.data, "").strip()), "project")
    schedule = f.get("schedule", "").strip()
    if schedule and not schedule.isdigit():
        raise Refused("schedule: which of the flow's `schedule:` triggers, from 0")
    return {"workflow": ctx.on_engine(lambda c: ops.run_flow(
        c, ctx.settings, str(root), process, target, subject, data=data, who=ctx.who, person=ctx.person,
        schedule=int(schedule) if schedule else None))}


def _answer(ctx: Ctx, f: dict[str, str]) -> Any:
    run_id, step, outcome = _need(f, "run", "step", "outcome")
    ticked = {int(k[4:]) for k, v in f.items() if k.startswith("box-") and k[4:].isdigit() and v}
    return ctx.on_engine(lambda c: ops.answer_flow(c, ctx.settings, run_id, step, outcome, who=ctx.who, ticked=ticked,
                                                   person=ctx.person, note=f.get("note", "")))


def _discuss(ctx: Ctx, f: dict[str, str]) -> Any:
    """Open a discussion of a decision with the agent that wrote the work: in a window of this machine when the person
    is here (`ctx.local`), else the command to run there (engine/discuss.py records it when the session ends)."""
    [run_id] = _need(f, "run")
    if not ctx.person:
        raise Refused("a discussion is a person's: a script's token, or a flow step, can't open one", 403, "person-only")
    if said := discuss.refusal(ctx.settings, run_id):
        raise Refused(said)
    command = ["factory", "engine", "flow", "discuss", run_id]
    opened = False
    if ctx.local:
        run = factory_runlog.get(run_id)
        assert run is not None  # refusal said so otherwise
        opened = bool(factory_terminals.open_in(ctx.settings.discuss_in, Path(run.root), command,
                                                f"Discuss {run.subject or run.id}"))
        if opened:
            ops.log_action(ctx.settings, ctx.who, "discuss-open", f"{run.project}/{run.process}/{run.id}", None,
                           ctx.settings.discuss_in)
    return {"opened": opened, "command": " ".join(command), "machine": ctx.settings.machine}


def _add_repo(ctx: Ctx, f: dict[str, str]) -> Any:
    [path] = _need(f, "path")
    return ctx.on_engine(lambda c: ops.add_repo(c, ctx.settings, path, who=ctx.who))


def _remove_repo(ctx: Ctx, f: dict[str, str]) -> Any:
    [entry] = _need(f, "entry")
    if entry not in ctx.settings.repos:
        raise Refused(f"{entry} is not one of the engine's checkouts", 404, "not-found")
    return ctx.on_engine(lambda c: ops.remove_repo(c, ctx.settings, entry, who=ctx.who))


def _remove_preview(ctx: Ctx, f: dict[str, str]) -> Any:
    [entry] = _need(f, "entry")
    snap = ctx.on_engine(lambda c: ops.snapshot(c, ctx.settings))
    repo = next((r for r in snap.repos if r.entry == entry), None)
    if repo is None:
        raise Refused(f"{entry} is not one of the engine's checkouts", 404, "not-found")
    return {"schedules_deleted": [x.schedule.schedule_id for x in repo.flows],
            "runs_still_open": [r.id for r in factory_runlog.open_runs() if repo.project and r.project == repo.project]}


def _ci_use(ctx: Ctx, f: dict[str, str]) -> Any:
    project, (raw,) = _project(ctx, f), _need(f, "order")
    order = None if raw == "default" else [t.strip() for t in raw.split(",") if t.strip()]
    return ops.ci_use(ctx.settings, project, order, who=ctx.who)


def _all_but_project(f: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in f.items() if k != "project"}


def _policy() -> list[dict[str, Any]]:
    """Every delivery setting (deploy/policy.py), as a client chooses one: its key, where it may be set, its
    question, its options and what each means (or its unit, for a number)."""
    return [{"key": s.key, "label": s.label, "question": s.question, "levels": list(s.levels), "default": s.default,
             "options": [{"value": o.value, "label": o.label, "means": o.means} for o in s.options],
             **({"unit": s.unit} if s.unit else {})} for s in deploy_policy.SETTINGS]


def _rows(rows: list[tuple[str, str, str]]) -> list[dict[str, str]]:
    return [{"what": w, "now": n, "after": a} for w, n, a in rows]


def _tasks_settings_preview(ctx: Ctx, f: dict[str, str]) -> Any:
    now, after, changes = backlog.settings_preview(ctx.settings, _project(ctx, f), _settings_form(f))
    return {"changes": _rows(changes), "now": now, "after": after}


def _flow_change_preview(ctx: Ctx, f: dict[str, str]) -> Any:
    project, [process, step] = _project(ctx, f), _need(f, "process", "step")
    shown = ops.preview_change(ctx.settings, project, process, step, f)
    return {"changes": _rows(list(shown.rows)), "settings_only": shown.light}


def _draft_preview(ctx: Ctx, f: dict[str, str]) -> Any:
    project, (process,) = _project(ctx, f), _need(f, "process")
    shown = ops.draft_preview(ctx.settings, project, process)
    return {"changes": _rows(list(shown.rows)), "settings_only": shown.light}


def _deploy_preview(ctx: Ctx, f: dict[str, str]) -> Any:
    plan = ops.deploy_plan(ctx.settings)
    if plan is None:
        raise Refused("the engine has no deploy source to read (factory engine deploy-source)", 409, "nothing-to-deploy")
    return plan


def _sdlc_preview(ctx: Ctx, f: dict[str, str]) -> Any:
    project, (process, name, steps) = _project(ctx, f), _need(f, "process", "name", "steps")
    return ops.preview_flow(ctx.settings, project, process, name, steps)


def _add_flow(ctx: Ctx, f: dict[str, str]) -> Any:
    project, (process, name, steps) = _project(ctx, f), _need(f, "process", "name", "steps")
    return ops.add_flow(ctx.settings, project, process, name, steps, who=ctx.who)


def _emit(ctx: Ctx, f: dict[str, str]) -> Any:
    [event] = _need(f, "event")
    root = str(ops.flow_root(ctx.settings, _project(ctx, f))) if f.get("project") else ""
    try:
        data = json.loads(f.get("data") or "{}")
    except ValueError:
        raise Refused("data: give a JSON object of strings") from None
    if not isinstance(data, dict):
        raise Refused("data: give a JSON object of strings")
    return ctx.on_engine(lambda c: ops.emit_event(c, ctx.settings, event, root, {k: str(v) for k, v in data.items()},
                                                  who=ctx.who, person=ctx.person))


def _fleet_code(ctx: Ctx, f: dict[str, str]) -> Any:
    code = tokens.join_code(ctx.settings)
    ops.log_action(ctx.settings, ctx.who, "fleet-code", "a join code", None, f"valid {ctx.settings.join_minutes} min")
    return {"code": code, "valid_minutes": ctx.settings.join_minutes,
            "command": f"factory fleet join {ctx.settings.desk_url} --as <its id> --code {code}"}


def join(settings: EngineSettings, sent: dict[str, Any]) -> Any:
    """A machine joins with a one-time code (no token yet: the code is its proof); it gets its own token."""
    machine, code, label = (str(sent.get(k) or "").strip() for k in ("machine", "code", "label"))
    if not machine or not code:
        raise Refused("give the machine and the code")
    if not MACHINE_ID.fullmatch(machine):  # before the code is used up: a typo costs no code
        raise Refused(f"{machine!r} is not a fleet id: lowercase letters, digits and hyphens")
    if not tokens.redeem(settings, code):
        raise Refused("that join code is not valid: it is used once, ends when a newer one is made, and lasts "
                      f"{settings.join_minutes} minutes (factory engine fleet code makes a new one)", 403, "forbidden")
    try:
        joined = registry.join(settings, machine, label)
    except registry.RegistryError as e:
        raise Refused(str(e), 409, "conflict") from e
    ops.log_action(settings, f"machine:{machine}", "fleet-join", machine, None, joined.label)
    return {"machine": encode(joined), "token": tokens.machine_token(settings, machine)}


def _report(ctx: Ctx, f: dict[str, str]) -> Any:
    [machine] = _need(f, "machine")
    if ctx.who != f"token:machine-{machine}":
        raise Refused(f"only {machine} reports for itself", 403, "forbidden")
    try:
        registry.report(ctx.settings, machine, ctx.sent or {})
    except registry.RegistryError as e:
        raise Refused(str(e), 404 if "no machine" in str(e) else 400) from e
    return {"reported": machine}


def _fleet_remove(ctx: Ctx, f: dict[str, str]) -> Any:
    [machine] = _need(f, "machine")
    try:
        gone = registry.remove(ctx.settings, machine)
    except registry.RegistryError as e:
        raise Refused(str(e), 409, "conflict") from e
    tokens.revoke(ctx.settings, f"machine-{machine}")
    return ops.log_action(ctx.settings, ctx.who, "fleet-remove", machine, gone.label, None)


def _prod(fn: Callable[..., Any]) -> Callable[..., Any]:
    """A production call whose refusal (ProductionError) is said in the reader's words, and GitHub's own refusal
    or absence (the record) as GitHub said it."""
    def run(ctx: Ctx, f: dict[str, str]) -> Any:
        try:
            return fn(ctx, f)
        except production.ProductionError as e:
            raise Refused(str(e), 409, "refused") from e
        except factory_gh.GhError as e:
            raise Refused(f"the record (GitHub) didn't take it: {e}", 502, "record") from e
    return run


def _person(fn: Callable[..., Any]) -> Callable[..., Any]:
    """What only a person may do to production (deploy, approve, roll back, pause, resume): refused for a script's
    token, and for the CLI inside a flow step ($FACTORY_FLOW_RUN), so a flow changes production only through its
    production blocks and their safety rule (docs/factory-sdlc.md)."""
    def run(ctx: Ctx, f: dict[str, str]) -> Any:
        if not ctx.person:
            raise Refused("only a person changes production directly: a script's token, or a flow step, can't; a flow "
                          "does it through its production blocks", 403, "person-only")
        return fn(ctx, f)
    return run


def _approve_preview(ctx: Ctx, f: dict[str, str]) -> dict[str, Any]:
    env, wave = _need(f, "environment")[0], int(_need(f, "wave")[0])
    run = ctx.on_engine(lambda c: production.waits_for_yes(c, _project(ctx, f), env, wave))
    return {"environment": env, "release": run.version[:12], "wave": f"{wave} of {run.waves}",
            "then": "its instances are asked for the release, then must stay healthy for "
                    f"{run.soak_minutes} min"}


def _runs(ctx: Ctx) -> Callable[[str, str], Any]:
    """An environment's rollout run, read on the engine (production.rollout_run)."""
    return lambda project, env: ctx.on_engine(lambda c: production.rollout_run(c, project, env))


INSTANCE = Field("instance", "the instance, environment/instance, e.g. production/default")


def _fleet_set(ctx: Ctx, f: dict[str, str]) -> Any:
    [machine] = _need(f, "machine")
    if f.get("roles-given"):  # the Desk's boxes: each role ticked or not; the control plane keeps its own role
        held = registry.get(ctx.settings, machine)
        roles: list[str] | None = [r for r in registry.ROLES if f.get(f"role-{r}") or (
            r == registry.CONTROL_PLANE and held and held.control_plane)]
    else:
        roles = [r.strip() for r in f["roles"].split(",") if r.strip()] if f.get("roles", "").strip() else None
    return ops.fleet_set(ctx.settings, machine, f.get("label", "").strip() or None, roles, who=ctx.who)



# ---- the catalog's actions on any target (engine/actions.py): every action runs the flow bound to it -------------

def _given(f: dict[str, str]) -> dict[str, str]:
    """An action's inputs: the fields named `in.<input>` (the Desk's form, the CLI's k=v, the API's body)."""
    return {k[3:]: v for k, v in f.items() if k.startswith("in.")}


def subject_of(f: dict[str, str]) -> str:
    """The subject an action names: the field its target's data names it by (`task`, `environment`)."""
    given = [f[t.data].strip() for t in factory_targets.TARGETS if t.data and f.get(t.data, "").strip()]
    if len(given) > 1:
        raise Refused("an action is on one subject: give one of " + ", ".join(
            t.data for t in factory_targets.TARGETS if t.data))
    return given[0] if given else ""


def _act_plan(ctx: Ctx, f: dict[str, str]) -> actions.Plan:
    project, [act] = _project(ctx, f), _need(f, "act")
    return actions.plan(ctx.settings, project, act, subject_of(f), f.get("flow", ""), _given(f))


def _act(ctx: Ctx, f: dict[str, str]) -> Any:
    checked = _act_plan(ctx, f)
    if checked.refused:
        raise Refused(checked.refused, 409, "refused")
    return ctx.on_engine(lambda c: actions.act(c, ctx.settings, checked.project, checked.action, checked.subject,
                                               f.get("flow", ""), _given(f), who=ctx.who, person=ctx.person))


def _support_close(f: dict[str, str]) -> dict[str, str]:
    """Closing a case is the catalog's `support.close` action on the project, with the case and the reason as given."""
    case, reason = _need(f, "case", "reason")
    return {"project": f.get("project", ""), "act": "support.close", "in.case": case, "in.reason": reason}


def _support(ctx: Ctx, p: dict[str, str]) -> Any:
    root = ops.repo_root(ctx.settings, _project(ctx, p))
    return support_service.as_data(support_service.board(ctx.settings, root, ops.waiting_ids(ctx.settings)))


def _ticks(f: dict[str, str]) -> tuple[str, str, frozenset[str], frozenset[str], dict[tuple[str, str], str]]:
    [flow_id] = _need(f, "flow_id")

    def ticked(prefix: str) -> frozenset[str]:
        return frozenset(k.removeprefix(prefix) for k, v in f.items() if k.startswith(prefix) and v)

    said: dict[tuple[str, str], str] = {}
    for k, v in f.items():  # set.<project>.<setting>: both may hold dots (git.example.com/app, ci.gate)
        if not k.startswith("set."):
            continue
        rest = k.removeprefix("set.")
        for name in factory_config.WRITABLE_FACTS:
            if rest.endswith(f".{name}"):
                said[(rest.removesuffix(f".{name}"), name)] = v
                break
    return flow_id, f.get("home", ""), ticked("pick."), ticked("was."), said


def _flow_projects_preview(ctx: Ctx, f: dict[str, str]) -> dict[str, Any]:
    changes = actions.plan_flow_projects(ctx.settings, *_ticks(f))
    if not changes:
        raise Refused("nothing to change: tick, untick or set something first", 409, "nothing")
    had, hasnt = "has it", "doesn’t have it"

    def row(c: actions.ProjectChange) -> dict[str, str]:
        before = {"detach": had, "attach": hasnt}.get(c.verb, had)
        after = {"detach": hasnt, "attach": had}.get(c.verb, had)
        if c.setting:
            after += f", with {c.setting.lower()} set" if c.verb == "attach" else f"; {c.setting.lower()} changed"
        return {"where": factory_identity.label(c.project), "setting": "",  # one flow: the title names it
                "before": before, "after": "no change" if c.plan.refused else after, "means": c.means}

    return {"changes": [row(c) for c in changes]}


def _flow_projects(ctx: Ctx, f: dict[str, str]) -> Any:
    ticks = _ticks(f)
    return ctx.on_engine(lambda c: actions.act_flow_projects(c, ctx.settings, *ticks, who=ctx.who))


def _settings_form(f: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in f.items() if k not in ("project", "back")}


def _task(ctx: Ctx, p: dict[str, str]) -> Any:
    project, [key] = _project(ctx, p), _need(p, "key")
    every = factory_board.Filters(days=None)  # wherever the task sits; the runs read are its own and the open work's
    card = backlog.board(ctx.settings, project, every,
                         factory_board.runs_of(project, factory_board.Filters().days, [key])).board.card(key)
    if card is None:
        raise Refused(f"no task {key} in {project}'s board", 404, "not-found")
    return factory_board.card_json(card)


DEPLOY_SOURCE_KEYS = {st.key: st.question + (f" ({' · '.join(o.value for o in st.options)})" if st.options else "")
                      for st in install.enginesource.SETTINGS}  # declared once, in enginesource.SETTINGS


def _feed_values(f: dict[str, str]) -> dict[str, int]:
    """The intervals the request gives, as whole seconds."""
    out: dict[str, int] = {}
    for key in ("pull_seconds", "reconcile_seconds"):
        if f.get(key, "").strip():
            try:
                out[key] = int(f[key])
            except ValueError:
                raise Refused(f"{key}: whole seconds, e.g. 60") from None
    if not out:
        raise Refused("give pull_seconds and/or reconcile_seconds")
    return out


def _feed_set_preview(ctx: Ctx, f: dict[str, str]) -> Any:
    feed = _need(f, "feed")[0]
    subject, kind = ops.feed_id(feed)
    pull, reconcile = feeds.intervals(ctx.settings, feeds.kinds()[kind], subject)
    after = {"pull_seconds": pull, "reconcile_seconds": reconcile} | _feed_values(f)
    return {"feed": feed, "pull seconds": {"now": pull, "after": after["pull_seconds"]},
            "reconcile seconds": {"now": reconcile, "after": after["reconcile_seconds"]}}


def _fresh_seconds(f: dict[str, str]) -> int:
    try:
        return int(_need(f, "fresh_seconds")[0])
    except ValueError:
        raise Refused("fresh_seconds: whole seconds, e.g. 60") from None


def _reading_set_preview(ctx: Ctx, f: dict[str, str]) -> Any:
    kind = _need(f, "kind")[0]
    now = next((r["fresh_seconds"] for r in ctx.readings.overview() if r["kind"] == kind), None)
    if now is None:
        raise Refused(f"no such reading: {kind}")
    return {"reading": kind, "fresh seconds": {"now": now, "after": _fresh_seconds(f)}}


def _reading_again(ctx: Ctx, f: dict[str, str]) -> Any:
    """A person asks to try the failed reads again now: each is read before it is next shown (one kind, or all)."""
    return {"tried_again": ctx.readings.again(f.get("kind", "").strip())}


def _feed_read(ctx: Ctx, f: dict[str, str]) -> Any:
    subject, kind = ops.feed_id(_need(f, "feed")[0])
    told = ctx.on_engine(lambda c: feeds.poke(c, ctx.settings, kind, subject, bool(f.get("full"))))
    if not told:
        raise Refused(f"{subject}/{kind} is not running (factory engine reconcile starts it)", 404, "not-found")
    ops.log_action(ctx.settings, ctx.who, "feed-read", f"{subject}/{kind}", None, "full" if f.get("full") else "changes")
    return {"feed": f"{subject}/{kind}", "reading": "everything" if f.get("full") else "what changed"}


AT_ONCE_KEYS = {c.key: f"{c.label}: {c.means} (default: {c.derived}; empty: back to it)"
                for c in factory_atonce.COUNTS}  # declared once, in sfactory/atonce.py COUNTS


def _at_once_keys(f: dict[str, str]) -> dict[str, str]:
    """The counts the request gives (an empty value puts a count back to its derived default)."""
    keys = {k: f[k].strip() for k in AT_ONCE_KEYS if k in f}
    if not keys:
        raise Refused("give at least one of " + ", ".join(AT_ONCE_KEYS))
    return keys


def _at_once_preview(ctx: Ctx, f: dict[str, str]) -> Any:
    keys = _at_once_keys(f)
    before = install.settings()
    try:
        after = factory_atonce.changed(before, keys)
    except ValueError as e:
        raise Refused(str(e), 409, "refused") from None
    now, then = ({s.count.key: s for s in factory_atonce.shown(t)} for t in (before, after))
    said = {now[k].count.label: {"now": _count_words(now[k]), "after": _count_words(then[k])} for k in keys}
    if all(v["now"] == v["after"] for v in said.values()):
        raise Refused("nothing to change: the counts already say that", 409, "nothing")
    return said


def _count_words(s: Any) -> str:
    value = "every one planned" if s.value is None else str(s.value)
    return value + ("" if s.chosen else f" (default: {s.count.derived})")


def _deploy_source_keys(f: dict[str, str]) -> dict[str, str]:
    """The deploy source's keys the request gives (an empty value puts a key back to its default)."""
    keys = {k: f[k].strip() for k in DEPLOY_SOURCE_KEYS if k in f}
    if not keys:
        raise Refused("give at least one of " + ", ".join(DEPLOY_SOURCE_KEYS))
    return keys


def _deploy_source() -> dict[str, Any]:
    try:
        source = install.deploy_source_config()
    except install.enginesource.SourceError as e:
        raise Refused(str(e), 409, "refused") from None
    return {**{s.key: getattr(source, s.field) for s in install.enginesource.SETTINGS}, "says": source.words()}


def _engine_set(ctx: Ctx, values: dict[str, str]) -> Any:
    """Set engine.toml keys; a key Temporal carries is applied to it at once: the namespace's retention, and the
    ticks its schedules and feeds keep (ops.reconcile). With the engine's server out of reach, the worker's start
    applies the retention and the next reconcile the ticks."""
    change = ops.set_engine_settings(ctx.settings, values, ENGINE_SET, who=ctx.who)
    fresh = settings_mod.load()
    ticks = {"poll_seconds", "feed_reconcile_seconds"} & set(values)
    try:
        if ticks:
            ctx.on_engine(lambda c: ops.reconcile(c, fresh, who=ctx.who))  # the namespace's retention with them
        elif "retention_days" in values:
            ctx.on_engine(lambda c: ops.ensure_namespace(c, fresh))
    except Exception:  # noqa: BLE001 — written; the worker's start applies it
        pass
    return change


def _engine_values(f: dict[str, str]) -> dict[str, str]:
    """The engine settings the request gives, each one of ENGINE_SET."""
    values = dict(f)
    if bad := sorted(set(values) - set(ENGINE_SET)):
        raise Refused(f"{bad[0]} can't be set here (these can: {', '.join(ENGINE_SET)})")
    if not values:
        raise Refused("give at least one of " + ", ".join(ENGINE_SET))
    return values


def _deploy_source_preview(ctx: Ctx, f: dict[str, str]) -> Any:
    keys = _deploy_source_keys(f)
    try:
        before = install.deploy_source_config()
        after = install.enginesource.with_changes(before, keys)
    except install.enginesource.SourceError as e:
        raise Refused(str(e), 409, "refused") from None
    return {"deploy source": {"now": before.words(), "after": after.words()}}


# Every setting is seen and changed in all three faces through this table (CLAUDE.md rule 12): a read names the
# settings it shows with their values, an action the ones it changes, and the Desk offers that action
# (engine/tests/test_every_face.py holds every declared setting to it). A setting is named `<file>:<section>.<key>`,
# the file by its name (.factory.toml, tasks.toml, engine.toml, deploy-source.toml, the user's factory.toml), and `*`
# stands for every key of a file or a table.
CI_FORM = tuple(f".factory.toml:ci.{k}" for k in factory_ci_write.FORM_KEYS)  # CI's own form's
# A setting no face may change, shown all the same, with why it is fixed.
SHOWN_ONLY = {
    "engine.toml:machine": "the machine's fleet id: the fleet's registry and the machine's token are keyed by it, so "
                           "it is set when the machine joins (`factory fleet join --as`), never alone",
    "engine.toml:control_plane_url": "where a joined machine reaches the control plane: set with the machine's token "
                                     "when it joins (`factory fleet join`), never alone",
}

ENGINE_SET = ops.engine_changeable({k.split(":", 1)[1] for k in SHOWN_ONLY if k.startswith("engine.toml:")})

P = Field("project", "the project's repository id, e.g. owner/repo")
FLOW = Field("process", "the flow's id, e.g. feature-delivery")
STEP = Field("step", "the step's id in the flow")

ACTIONS: dict[str, Action] = {a.name: a for a in (
    Action("spend-on", "/engine/spend/on",
           "turn unattended agent runs on: flows may start agent sessions; runs held for it go on",
           _spend(True), preview=lambda ctx, f: {"unattended": {"now": ctx.settings.unattended, "after": True}},
           settings=("engine.toml:unattended",)),
    Action("spend-off", "/engine/spend/off",
           "turn unattended agent runs off: runs wait at their next agent step until it is on",
           _spend(False), settings=("engine.toml:unattended",)),
    Action("feed-set", "/engine/feeds/set", "set a feed's intervals: how often it pulls, and how often it reads everything",
           lambda ctx, f: ops.set_feed(ctx.settings, _need(f, "feed")[0], _feed_values(f), who=ctx.who),
           (Field("feed", "its name: <subject>/<kind>, e.g. machine/delivery or owner/repo/tasks"),
            Field("pull_seconds", "seconds between reads (at least 1)", False),
            Field("reconcile_seconds", "seconds between full reads (at least 1)", False)), preview=_feed_set_preview,
           settings=("engine.toml:feeds",)),
    Action("reading-set", "/engine/readings/set",
           "set how fresh a reading is kept: read again behind the pages after this many seconds",
           lambda ctx, f: ops.set_reading(ctx.settings, _need(f, "kind")[0], _fresh_seconds(f), who=ctx.who),
           (Field("kind", "the reading, e.g. github.ci (the readings read lists them)"),
            Field("fresh_seconds", "seconds it is kept before it is read again")), preview=_reading_set_preview,
           settings=("engine.toml:readings",)),
    Action("reading-again", "/engine/readings/again",
           "try the readings whose last read failed again now: each is read before it is next shown", _reading_again,
           (Field("kind", "only this reading, e.g. engine.state (all when empty)", False),)),
    Action("feed-read", "/engine/feeds/read", "read a feed now (everything with full)", _feed_read,
           (Field("feed", "its name: <subject>/<kind>"), Field("full", "read everything, not only what changed", False))),
    Action("deploy-source-set", "/engine/deploy-source",
           "set where the engine's code comes from and what ships by itself (deploy-source.toml; a key left empty goes "
           "back to its default)",
           lambda ctx, f: ops.set_deploy_source(ctx.settings, _deploy_source_keys(f), who=ctx.who),
           tuple(Field(k, DEPLOY_SOURCE_KEYS[k], False) for k in DEPLOY_SOURCE_KEYS), preview=_deploy_source_preview,
           settings=("deploy-source.toml:*",)),
    Action("at-once-set", "/engine/at-once",
           "set how many of a kind of work run at once on this machine (engine.toml max_parallel and [at_once]; a key "
           "left empty goes back to its derived default)",
           lambda ctx, f: ops.set_at_once(ctx.settings, _at_once_keys(f), who=ctx.who),
           tuple(Field(k, AT_ONCE_KEYS[k], False) for k in AT_ONCE_KEYS), preview=_at_once_preview,
           settings=("engine.toml:max_parallel", "engine.toml:at_once")),
    Action("engine-set", "/engine/settings",
           "set this machine's engine settings in engine.toml (a key left empty goes back to its default; the "
           "Desk's address and the Temporal server's take hold once the engine restarts)",
           lambda ctx, f: _engine_set(ctx, _engine_values(f)),
           tuple(Field(k, f"engine.toml {k}", False) for k in ENGINE_SET),
           preview=lambda ctx, f: {"changes": _rows(ops.engine_settings_preview(ctx.settings, _engine_values(f),
                                                                                ENGINE_SET))},
           settings=tuple(f"engine.toml:{k}" for k in ENGINE_SET)),
    Action("pause", "/schedules/pause", "pause a flow's schedule", _schedule(True),
           (Field("schedule", "the schedule's id"), Field("note", "why, for whoever resumes it", False))),
    Action("resume", "/schedules/resume", "resume a flow's schedule", _schedule(False),
           (Field("schedule", "the schedule's id"), Field("note", "a note", False))),
    Action("flow-run", "/projects/{project}/flows/run", "start a flow's run now", _flow_run,
           (P, FLOW, *(Field(t.data, f"{t.names}: run it on {t.label}", False) for t in factory_targets.TARGETS
                       if t.data),
            Field("schedule", "run it as this schedule trigger would (its index): on that schedule's subject", False),
            Field("data.<name>", "what the run is given, e.g. data.tag=v1.4.0", False)),
           preview=lambda ctx, f: {"starts": f"a run of {f.get('process', '')}",
                                   "spend_switch_on": ctx.settings.unattended}),
    Action("flow-stop", "/runs/stop", "end an open run where it is: its session stops, it ends stopped",
           lambda ctx, f: ctx.on_engine(lambda c: ops.stop_run(c, ctx.settings, _need(f, "run")[0], who=ctx.who)),
           (Field("run", "the run's id"),), preview=lambda ctx, f: ops.stop_preview(ctx.settings, _need(f, "run")[0])),
    Action("flow-resume", "/runs/resume", "go on with a run the engine failed between steps, from where it is",
           lambda ctx, f: ctx.on_engine(lambda c: ops.resume_run(c, ctx.settings, _need(f, "run")[0], who=ctx.who)),
           (Field("run", "the run's id"),),
           preview=lambda ctx, f: ops.resume_preview(ctx.settings, _need(f, "run")[0])),
    Action("answer", "/decisions/answer", "answer a decision a run waits for", _answer,
           (Field("run", "the run's id"), STEP, Field("outcome", "the answer, as the decision lists it"),
            Field("note", "what to change, for the step that runs again", required=False))),
    Action("discuss", "/decisions/discuss", "open a discussion with the agent that wrote the work", _discuss,
           (Field("run", "the run's id"),)),
    Action("trust-stop", "/projects/{project}/flows/trust-stop", "a trusted human step asks again, at once",
           lambda ctx, f: ops.stop_trusting(ctx.settings, _project(ctx, f), _need(f, "process")[0],
                                            _need(f, "step")[0], who=ctx.who),
           (P, FLOW, STEP)),
    Action("add-repo", "/projects/add", "add a checkout on this machine to the engine's projects", _add_repo,
           (Field("path", "the checkout's path on the control plane"),), settings=("engine.toml:repos",)),
    Action("remove-repo", "/projects/remove", "remove a checkout from the engine's projects (history stays)",
           _remove_repo, (Field("entry", "the checkout as engine.toml lists it"),), preview=_remove_preview,
           settings=("engine.toml:repos",)),
    Action("ci-use", "/projects/{project}/ci/use", "set where CI runs, now (a live order), or back to the file's",
           _ci_use, (P, Field("order", "targets in order, comma-separated, or default")),
           preview=lambda ctx, f: {"order": {"now": list(ops.ci_snapshot(ctx.settings, _project(ctx, f)).order),
                                             "after": f.get("order", "")}}),
    Action("ci-tick", "/projects/{project}/ci/tick", "one pass of CI control: route, record, re-run what is stuck",
           lambda ctx, f: ops.ci_tick(ctx.settings, _project(ctx, f), who=ctx.who), (P,)),
    Action("ci-settings", "/projects/{project}/ci/settings", "change [ci] in .factory.toml: opens a PR",
           _saved(lambda ctx, f, c: ops.ci_settings_save(c, ctx.settings, _project(ctx, f), _all_but_project(f),
                                                         who=ctx.who, person=ctx.person)),
           (P,), preview=lambda ctx, f: {"changes": _rows(ops.ci_settings_preview(
               ctx.settings, _project(ctx, f), _all_but_project(f)))}, settings=CI_FORM),
    Action("flow-change", "/projects/{project}/flows/change", "change one step's settings: opens a PR",
           lambda ctx, f: ops.change_flow(ctx.settings, _project(ctx, f), _need(f, "process")[0], _need(f, "step")[0],
                                          f, who=ctx.who), (P, FLOW, STEP), preview=_flow_change_preview),
    Action("draft-add", "/projects/{project}/flows/draft/add", "add a change to the flow's draft",
           lambda ctx, f: ops.add_to_draft(ctx.settings, _project(ctx, f), _need(f, "process")[0],
                                           f.get("step", ""), f, who=ctx.who), (P, FLOW)),
    Action("draft-undo", "/projects/{project}/flows/draft/undo", "take one change out of the draft",
           lambda ctx, f: ops.undo_draft(ctx.settings, _project(ctx, f), _need(f, "process")[0],
                                         _index(f), who=ctx.who), (P, FLOW, Field("index", "the change's place"))),
    Action("draft-discard", "/projects/{project}/flows/draft/discard", "drop the whole draft",
           lambda ctx, f: ops.discard_draft(ctx.settings, _project(ctx, f), _need(f, "process")[0], who=ctx.who),
           (P, FLOW)),
    Action("draft-publish", "/projects/{project}/flows/draft/publish", "publish the draft as one PR",
           lambda ctx, f: ops.publish_draft(ctx.settings, _project(ctx, f), _need(f, "process")[0], who=ctx.who),
           (P, FLOW), preview=_draft_preview),
    Action("sdlc-init", "/projects/{project}/flows/add", "add a flow from the project's skills: opens a PR",
           _add_flow,
           (P, FLOW, Field("name", "the flow's name"), Field("steps", "its steps, comma-separated")),
           preview=_sdlc_preview),
    Action("template-override", "/projects/{project}/templates/override",
           "copy a factory template into the project to change it: opens a PR",
           _saved(lambda ctx, f, c: ops.override_template(c, ctx.settings, _project(ctx, f), _need(f, "name")[0],
                                                          who=ctx.who, person=ctx.person)),
           (P, Field("name", "the template's name")),
           preview=lambda ctx, f: {"copies": f.get("name", ""), "into": _project(ctx, f)}),
    Action("deploy", "/engine/deploy", "deploy the source checkout's HEAD to the engine",
           lambda ctx, f: ops.start_deploy(ctx.settings, who=ctx.who), preview=_deploy_preview),
    Action("production-deploy", "/projects/{project}/production/deploy",
           "roll a release out through an environment, wave by wave (its deployer acts on requests)",
           _person(_prod(lambda ctx, f: ctx.on_engine(lambda c: production.deploy(
               c, ctx.settings, _project(ctx, f), _need(f, "environment")[0], _need(f, "version")[0], ctx.who)))),
           (P, Field("environment", "e.g. production"), Field("version", "the commit or tag to deploy")),
           preview=_prod(lambda ctx, f: production.deploy_preview(ctx.settings, ctx.readings, _project(ctx, f),
                                                                  _need(f, "environment")[0], _need(f, "version")[0]))),
    Action("production-approve", "/projects/{project}/production/approve",
           "say yes to the wave a rollout waits at (an instance whose gate asks)",
           _person(_prod(lambda ctx, f: ctx.on_engine(lambda c: production.approve(
               c, ctx.settings, _project(ctx, f), _need(f, "environment")[0], int(_need(f, "wave")[0]), ctx.who)))),
           (P, Field("environment", "e.g. production"), Field("wave", "the wave it waits at, from 1")),
           preview=_prod(lambda ctx, f: _approve_preview(ctx, f))),
    Action("production-rollback", "/projects/{project}/production/rollback",
           "ask an instance's deployer to go back to the release it ran before",
           _person(_prod(lambda ctx, f: production.rollback(ctx.settings, ctx.readings, _project(ctx, f),
                                                            _need(f, "instance")[0], ctx.who))), (P, INSTANCE),
           preview=_prod(lambda ctx, f: production.rollback_preview(ctx.settings, ctx.readings, _project(ctx, f),
                                                                    _need(f, "instance")[0]))),
    Action("production-retire", "/projects/{project}/production/retire",
           "retire an instance whose machine is gone: nothing ships to it again, its history stays",
           _person(_prod(lambda ctx, f: production.retire(ctx.settings, _project(ctx, f), _need(f, "instance")[0],
                                                          ctx.who))), (P, INSTANCE),
           preview=lambda ctx, f: {"instance": f.get("instance", ""),
                                   "then": "it is paused and retired: nothing ships to it again, its history stays, "
                                           "and a machine may join under its name again"}),
    Action("production-pause", "/projects/{project}/production/pause",
           "pause an instance: its deployer starts no rollout until it is resumed",
           _person(_prod(lambda ctx, f: production.pause(ctx.settings, _project(ctx, f), _need(f, "instance")[0],
                                                         _need(f, "reason")[0], ctx.who))),
           (P, INSTANCE, Field("reason", "why, for whoever resumes it")),
           preview=lambda ctx, f: {"instance": f.get("instance", ""),
                                   "then": "its deployer ships nothing there until someone resumes it"}),
    Action("production-resume", "/projects/{project}/production/resume",
           "resume a paused instance, or every paused instance of an environment",
           _person(_prod(lambda ctx, f: production.resume_environment(ctx.settings, _project(ctx, f),
                                                                      f["environment"], ctx.who)
                         if f.get("environment") else production.pause(ctx.settings, _project(ctx, f),
                                                                        _need(f, "instance")[0], None, ctx.who))),
           (P, Field("instance", "the instance, environment/instance, e.g. production/default; or", required=False),
            Field("environment", "an environment: every paused instance of it", required=False)),
           preview=_prod(lambda ctx, f: {"environment": f["environment"],
                                         "instances": list(production.paused_in(ctx.settings, _project(ctx, f),
                                                                                f["environment"])),
                                         "resumes": "their deployer may roll out again"} if f.get("environment")
                         else {"instance": f.get("instance", ""), "resumes": "its deployer may roll out again"})),
    Action("production-settings", "/projects/{project}/production/settings",
           "change how releases reach the product's environments (its delivery policy, in .factory.toml): opens a PR",
           _prod(_saved(lambda ctx, f, c: production.policy_save(c, ctx.settings, _project(ctx, f),
                                                                 _all_but_project(f), ctx.who, person=ctx.person))),
           (P, Field("<where>.<setting>", "e.g. production.gate=ask, production/eu.gate= (follows its environment "
                                          "again), release=main; GET /production/policy lists them", False)),
           preview=_prod(lambda ctx, f: production.policy_preview(ctx.settings, _project(ctx, f),
                                                                  _all_but_project(f))),
           settings=tuple(f".factory.toml:deploy.{s.key}" for s in deploy_policy.at(deploy_policy.PROJECT))),
    Action("reconcile", "/engine/reconcile", "make the schedules match every project's flows, as merged",
           lambda ctx, f: {"report": ctx.on_engine(lambda c: ops.reconcile(c, ctx.settings, who=ctx.who))}),
    Action("emit", "/events/emit", "send an event: every flow listening for it starts", _emit,
           (Field("event", "the event's name, e.g. pr.merged"), Field("project", "only this project's flows", False),
            Field("data", "a JSON object of strings", False))),
    Action("fleet-set", "/machines/set", "a machine's label or roles", _fleet_set,
           (Field("machine", "the machine's fleet id"), Field("label", "its label", False),
            Field("roles", "roles, comma-separated", False))),
    Action("act", "/projects/{project}/act",
           "a catalog action on the project, a task or an environment (task.create, task.start, …): starts the flow "
           "bound to it", _act,
           (P, Field("act", "the catalog's action, e.g. task.start"),
            *(Field(t.data, f"{t.names}, for an action on {t.label}", False)
              for t in factory_targets.TARGETS if t.data),
            Field("flow", "run this flow instead of the bound one (Run ▸)", False),
            Field("in.<input>", "each of the action's inputs, e.g. in.title", False)),
           preview=_act_plan),
    Action("support-close", "/projects/{project}/support/close",
           "close a support case by hand: starts the flow bound to it",
           lambda ctx, f: _act(ctx, _support_close(f)),
           (P, Field("case", "the case's number"), Field("reason", "why it is closed")),
           preview=lambda ctx, f: _act_plan(ctx, _support_close(f))),
    Action("flow-projects", "/flows/projects",
           "attach or detach a library flow across projects, and set what each needs: each change opens its own PR",
           _flow_projects,
           (Field("flow_id", "the flow"), Field("home", "the one project whose own it is", False),
            Field("pick.<project>", "a project ticked now", False),
            Field("was.<project>", "a project ticked when the page was read", False),
            Field("set.<project>.<setting>", "a setting typed for a project (one of flow_settings)", False)),
           preview=_flow_projects_preview),
    Action("task-sync", "/projects/{project}/tasks/sync", "the project's feed reads its tracker now",
           lambda ctx, f: ctx.on_engine(lambda c: backlog.poke(c, ctx.settings, _project(ctx, f), bool(f.get("full")),
                                                               who=ctx.who)),
           (P, Field("full", "read everything, not only what changed", False))),
    Action("settings-set", "/projects/{project}/settings",
           "change the project's settings in .factory.toml, each <section>.<key>: opens a PR",
           _saved(lambda ctx, f, c: ops.project_settings_save(c, ctx.settings, _project(ctx, f), _all_but_project(f),
                                                              who=ctx.who, person=ctx.person)),
           (P, Field("<section>.<key>", "a setting and its value, e.g. dispatch.max_parallel=3; a list one item per "
                                        "line; empty: back to its default. GET settings lists them", False)),
           preview=lambda ctx, f: {"changes": _rows(ops.project_settings_preview(ctx.settings, _project(ctx, f),
                                                                                  _all_but_project(f)))},
           settings=tuple(f".factory.toml:{n}" for n in factory_config.declared()
                          if factory_settingskinds.writable(n))),
    Action("practice-set", "/projects/{project}/practices/addendum",
           "change the project's addendum to a factory practice, its waivers among it: opens a PR",
           _saved(lambda ctx, f, c: ops.practice_save(c, ctx.settings, _project(ctx, f), _need(f, "name")[0],
                                                      f.get("addendum", ""), who=ctx.who, person=ctx.person)),
           (P, Field("name", "the practice's name (GET practices lists them)"),
            Field("addendum", "the whole addendum: rules and pointers, a waiver one per line as `waive: <rule id> — "
                              "<reason>`; empty takes it out", False)),
           preview=lambda ctx, f: {"changes": _rows(ops.practice_preview(ctx.settings, _project(ctx, f),
                                                                          _need(f, "name")[0],
                                                                          f.get("addendum", "")))}),
    Action("user-set", "/user/settings",
           "change your own settings in ~/.config/solo/factory.toml (spend, budgets, the org, this machine's "
           "[machine]), each <section>.<key>: written at once and logged",
           lambda ctx, f: {"changes": _rows(ops.set_user_settings(ctx.settings, dict(f), who=ctx.who))},
           (Field("<section>.<key>", "a setting and its value, e.g. cost.plan_monthly_usd=100; a table as its TOML "
                                     "with its header; empty: back to the default. GET user-settings lists them",
                  False),),
           preview=lambda ctx, f: {"changes": _rows(ops.user_settings_preview(dict(f)))},
           settings=("factory.toml:*",)),
    Action("tasks-settings", "/projects/{project}/settings/tasks",
           "change where the project's tasks live and how they map: opens a PR on .factory/tasks.toml",
           _saved(lambda ctx, f, c: backlog.settings_save(c, ctx.settings, _project(ctx, f), _settings_form(f),
                                                          who=ctx.who, person=ctx.person)),
           (P,), preview=_tasks_settings_preview, settings=("tasks.toml:*",)),
    Action("fleet-code", "/machines/code", "a one-time code a new machine joins with (engine.toml join_minutes)",
           _fleet_code, keeps_answer=False),
    Action("fleet-remove", "/machines/remove", "a machine leaves the fleet; its token stops working", _fleet_remove,
           (Field("machine", "the machine's fleet id"),),
           preview=lambda ctx, f: {"removes": f.get("machine", ""), "revokes": f"machine-{f.get('machine', '')}"}),
    Action("machine-report", "/machines/{machine}/report", "a machine's report about itself (its own token only)",
           _report, (Field("machine", "the machine's fleet id"),), scope="machine"),
)}


def _index(f: dict[str, str]) -> int:
    try:
        return int(_need(f, "index")[0])
    except ValueError:
        raise Refused("no such change in the draft") from None


# ---- the reads ------------------------------------------------------------------------------------------------------

def _flow(ctx: Ctx, p: dict[str, str]) -> Any:
    project, (process,) = _project(ctx, p), _need(p, "process")
    view = ops.flow_view(ctx.settings, project, process, days=_window(p))
    if not view.trigger_read:
        return view
    try:  # what its reads at the trigger found, counted by the engine; the engine down leaves it out (null)
        return ctx.on_engine(lambda c: ops.with_reads(c, view))
    except Exception:  # noqa: BLE001 — the flow is read all the same
        return view


def _ruler(ctx: Ctx, p: dict[str, str]) -> Any:
    project = _project(ctx, p)
    try:
        since = factory_flow.since_window(p.get("since") or "")  # none asked for: every run
        until = factory_flow.since_window(p["until"]) if p.get("until") else None
        return ops.ruler(ctx.settings, project, since, until, p.get("process", ""))
    except (ops.OpError, ValueError) as e:
        raise Refused(str(e)) from None


def _limits(ctx: Ctx, p: dict[str, str]) -> Any:
    project = _project(ctx, p)
    try:
        return ops.limits(ctx.settings, project).as_dict()
    except ops.OpError as e:
        raise Refused(str(e)) from None


def _landing(ctx: Ctx, p: dict[str, str]) -> Any:
    project = _project(ctx, p)
    try:
        return ops.landing(ctx.settings, project, _page(p))  # every change that left, a page at a time
    except ops.OpError as e:
        raise Refused(str(e)) from None


def _flows_figures(ctx: Ctx, view: ops.FlowsView, days: int | None) -> ops.FlowsFigures:
    """The catalogue's figures, with its deciding flows' reads at the trigger counted by the engine; the engine down
    leaves the reads out, as `_flow` does."""
    figures = ops.flows_figures(ctx.settings, view, days=days)
    if not figures.deciding:
        return figures
    try:
        counted: ops.FlowsFigures = ctx.on_engine(lambda c: ops.flows_with_reads(c, figures))
    except Exception:  # noqa: BLE001 — the figures are read all the same
        return figures
    return counted


def _flows(ctx: Ctx, p: dict[str, str]) -> Any:
    """The catalogue, each flow with its runs and spend, every run's or over the `days` asked for, from the kept reading
    (the Desk's own, never waited for; the CLI's waits, readings.background False): None while it has never been read,
    never zeros."""
    view = ops.flows_view(ctx.settings)
    days = _window(p)
    figures = ctx.readings.ask("flows.figures", days, partial(_flows_figures, ctx, view, days))
    read = figures.value
    out = encode(view)
    for entry, x in zip(out["entries"], view.entries):
        entry["figures"] = encode(read.by_flow.get((x.home, x.id))) if read is not None else None
    return out | {"figures_as_of": figures.read_at, "figures_since": encode(read.since) if read is not None else None,
                  "figures_error": figures.error, "figures_unread": list(read.unread) if read is not None else []}


def _pipeline(ctx: Ctx, p: dict[str, str]) -> Any:
    settings_, view = ops.ci_pipeline(ctx.settings, _project(ctx, p), _need(p, "id")[0])
    return {"settings": settings_, "pipeline": view}


def _run(ctx: Ctx, p: dict[str, str]) -> Any:
    run = factory_runlog.get(_need(p, "id")[0])
    if run is None:
        raise Refused("no such run", 404, "not-found")
    try:
        heard = ctx.on_engine(lambda c: ops.run_heard(c, run))
    except Exception:  # noqa: BLE001 — the engine not answering: the run is said without it
        heard = None
    try:  # the events that woke its waits, from its workflows' history; the engine down leaves them out
        woke = ctx.on_engine(lambda c: ops.run_woke(c, run.id))
    except Exception:  # noqa: BLE001 — the run is read all the same
        woke = []
    return {"run": run, "actions": ops.run_actions(run.id, woke), "outputs": ops.run_outputs(run.id), "heard": heard,
            "lost": ops.run_lost(ctx.settings, run)}


def _kept(ctx: Ctx, p: dict[str, str]) -> Any:
    run_id, seq, (name,) = _need(p, "id")[0], p.get("seq", ""), _need(p, "name")
    paging = {k: int(p[k]) for k in ("offset", "limit") if p.get(k, "").isdigit()}
    got = ops.kept_text(run_id, int(seq), name, **paging) if seq.isdigit() else None
    if got is None:
        raise Refused("no such kept file", 404, "not-found")
    return got


def _page(p: dict[str, str]) -> tuple[int, int]:
    """Where the asked page starts and how many it holds (`per` items, page `page` from 1). `per` defaults to a list
    page's own size (listview.Spec.per), as the Desk's lists do."""
    try:
        per = int(p.get("per") or ui_list.Spec.per)
        page = int(p.get("page") or 1)
    except ValueError:
        raise Refused("per and page: whole numbers") from None
    if per < 1 or page < 1:
        raise Refused("per and page: whole numbers of at least 1")
    return (page - 1) * per, per


def _paged(items: Iterable[Any], p: dict[str, str]) -> list[Any]:
    """One page of a list: every item is reachable, none cut. `items` is read only as far as the page reaches, so a
    reader that yields newest first as it reads (runlog.each, ops.actions_newest) costs a page, not the history."""
    start, per = _page(p)
    return list(itertools.islice(items, start, start + per))


def _window(p: dict[str, str]) -> int | None:
    """The `days` a read is narrowed to: none or `all` is every record (a view's window is the person's, never ours)."""
    raw = (p.get("days") or "").strip()
    if raw in ("", ui_list.ALL):
        return None
    days: int | None = ui_list.window(raw)
    if days is None:
        raise Refused(f"days: a whole number of days, or {ui_list.ALL}")
    return days


def _deploy(ctx: Ctx, p: dict[str, str]) -> Any:
    found = ops.read_deploy(ctx.settings, _need(p, "id")[0])
    if found is None:
        raise Refused("no such deploy", 404, "not-found")
    return found


def _projects(ctx: Ctx, p: dict[str, str]) -> Any:
    snap = ctx.on_engine(lambda c: ops.snapshot(c, ctx.settings))
    return [{"id": r.project, "name": r.label, "checkout": r.entry, "problem": r.problem, "flows": r.processes,
             "schedules": r.flows} for r in snap.repos]


READS: dict[str, Read] = {r.name: r for r in (
    Read("engine", "/engine", "the engine: builds, workers, schedules, settings",
         lambda ctx, p: ctx.on_engine(lambda c: ops.snapshot(c, ctx.settings)), settings=("engine.toml:*",)),
    Read("deploy-source", "/engine/deploy-source", "where the engine's code comes from (deploy-source.toml): each "
         "setting's value, and the whole in words", lambda ctx, p: _deploy_source(), settings=("deploy-source.toml:*",)),
    Read("machines", "/machines", "the fleet: every machine and its roles", lambda ctx, p: ops.fleet(ctx.settings)),
    Read("feeds", "/engine/feeds", "every feed: what it keeps current, how it learns of change (push or pull only, and "
         "why), its intervals and what it last read",
         lambda ctx, p: ctx.on_engine(lambda c: ops.feed_views(c, ctx.settings)), settings=("engine.toml:feeds",)),
    Read("readings", "/engine/readings", "every reading the Desk keeps: its source, how fresh it is kept (and its own), "
         "past what age it is stale, and its keys kept and failed",
         lambda ctx, p: ctx.readings.overview(), settings=("engine.toml:readings",)),
    Read("projects", "/projects", "every project, its flows and schedules", _projects),
    Read("flows", "/flows", "every flow, by department, with the projects that have it; each entry's figures (runs, "
         "tokens, plan and billed cost, every run's or over `days`, and times: each timing figure's value and backing; "
         "null until read), and figures_as_of, figures_since, figures_error and figures_unread", _flows),
    Read("flow-base", "/flows/{id}", "one flow as every project starts from it (a project's own: home=): its steps "
         "and the projects that have it", _base_flow),
    Read("report", "/projects/{project}/reports/{subject}", "the engine's facts about one piece of work: its state, stage, step times against their usual and proof counts",
         lambda ctx, p: _work_report(ctx, p)),
    Read("flow", "/projects/{project}/flows/{process}", "one flow: its steps, spend and runs; spend.times and each step's times "
         "hold each timing figure's value and backing, and a step's latest reasons; trigger_read: the step a flow that "
         "decides at its trigger reads first (\"\" none), and trigger_reads: what those reads found over the window "
         "(looked, started, idle, last_at, last_said); spend.lost and each run's lost say where machine time was "
         "lost", _flow),
    Read("ruler", "/projects/{project}/ruler", "the ruler over a window (since: 7d, 2w or a date, default 7d; until: "
         "a date, default now; process: one flow): per flow, each task's time split into machine, waiting for a "
         "person and in a queue, failed runs by class, the share of machine time on repeated steps, landings and "
         "failed rollouts, each step's time and failures, the machine time lost by class (failed, route, noop, "
         "repeated: `lost`, where it went: `lost_parts`) beside its `value`, per task and per flow; and the settings "
         "changes that landed in the window", _ruler),
    Read("limits", "/projects/{project}/limits", "which limit the line is over: each of the ruler's numbers over the "
         "last [limits] window tasks of the delivery flows, against its limit, with what it rests on; `over` names the "
         "crossed ones (dispatch then starts only a fix to the line); beside them, against no limit, the window's "
         "machine time and the part of it lost, by class (`lost`, `lost_parts`)",
         _limits, settings=(".factory.toml:limits.*",)),
    Read("blocks", "/projects/{project}/blocks", "every block a step can be made of: what it is and does, where it "
         "runs, what it needs and reads, the words it may report, its defaults",
         lambda ctx, p: ops.blocks(ctx.settings, _project(ctx, p))),
    Read("landing", "/projects/{project}/landing", "the lane onto the default branch: whether it holds and why, the "
         "changes in it in their order and every one that left it, newest first and paged (per, page), each with its "
         "state and why (landed, put out with the reason and the failed log, the rollout that carries it)", _landing),
    Read("ci", "/projects/{project}/ci", "a project's CI: where it runs, targets, runs, what is stuck",
         lambda ctx, p: ops.ci_snapshot(ctx.settings, _project(ctx, p)), settings=CI_FORM),
    Read("pipeline", "/projects/{project}/ci/pipelines/{id}", "one CI run, as its stages", _pipeline),
    Read("runs", "/runs", "every flow run, newest first, a page at a time (per, page)",
         lambda ctx, p: _paged(factory_runlog.each(), p)),
    Read("run", "/runs/{id}", "one run: its steps and what each did (actions: each command and its exit; a `woke` "
         "row is the event a waiting step's wait was for, ts when it happened and seconds the lag to hear it), with "
         "the files each step attempt kept (by name and size), and where its machine time was lost (`lost`: each "
         "class's seconds, `lost_parts` with each round's sender and cause, each lost attempt; null when its flow "
         "can't be read)", _run),
    Read("kept", "/runs/{id}/kept/{seq}", "a file a step attempt kept, as text (name=: one its outputs list), e.g. "
         "a verify step's tiers.md with its per-case table; offset= and limit= read it a page of lines at a time "
         "(next_offset: where the next starts, 0 at the end; no limit: to the end)", _kept),
    Read("deploys", "/engine/deploys", "every engine deploy, newest first, a page at a time (per, page): each with its log "
         "and whether it has ended", lambda ctx, p: _paged(ops.deploys_newest(ctx.settings), p)),
    Read("deploy", "/engine/deploys/{id}", "an engine deploy: its log and whether it has ended", _deploy),
    Read("templates", "/projects/{project}/templates", "every document template the project's flows can use",
         lambda ctx, p: ops.templates_view(ctx.settings, _project(ctx, p))),
    Read("production", "/production",
         "every product's production: instances, releases, health, rollouts, and each environment's next release",
         lambda ctx, p: production.read(ctx.settings, ctx.readings, _runs(ctx))),
    Read("production-policy", "/production/policy",
         "every delivery setting: where it may be set, its options and what each means", lambda ctx, p: _policy()),
    Read("product-production", "/projects/{project}/production", "one product's production",
         lambda ctx, p: production.product(ctx.settings, ctx.readings, _project(ctx, p), _runs(ctx))),
    Read("causes", "/causes", "the classes a failed step records its cause in, and what each means (a run's steps "
         "carry each attempt's cause)", lambda ctx, p: [{"class": c, "means": factory_causes.MEANS[c]}
                                                       for c in factory_causes.CLASSES]),
    Read("places", "/places", "the run places: each project's limit, the runs that hold its places and those "
         "waiting for one in their turn (a resume before a new start), and the machine's limit",
         lambda ctx, p: ops.places(ctx.settings)),
    Read("at-once", "/engine/at-once", "how many of each kind of work run at once on this machine: each count in "
         "effect, whether it was set, and the default it is derived from", lambda ctx, p: ops.at_once(ctx.settings),
         settings=("engine.toml:max_parallel", "engine.toml:at_once")),
    Read("decisions", "/decisions", "every decision a run waits for", lambda ctx, p: ops.inbox(ctx.settings)),
    Read("costs", "/costs", "agent spend, every day since the first or over the last `days`",
         lambda ctx, p: ops.costs_view(ctx.settings, days=_window(p))),
    Read("actions", "/actions", "every change made, by whom, newest first, a page at a time (per, page)",
         lambda ctx, p: _paged(ops.actions_newest(ctx.settings), p)),
    Read("support", "/projects/{project}/support",
         "a project's open support cases, what support may do there and how each is set, and why it is not working",
         _support),
    Read("backlog", "/projects/{project}/backlog",
         "a project's backlog: every task where it sits (view, lane and the filters as parameters)",
         lambda ctx, p: factory_board.board_json(backlog.board(ctx.settings, _project(ctx, p),
                                                               factory_board.Filters.parse(p)).board)),
    Read("task", "/projects/{project}/tasks/{key}", "one task: every field the tracker gave, its links and runs",
         _task),
    Read("settings", "/projects/{project}/settings", "every setting of the project's .factory.toml as its default "
         "branch has it: its value in force, what the file says (null: the default holds), its default, whether it is "
         "a table, and whether the settings form (settings-set) changes it",
         lambda ctx, p: ops.project_settings(ctx.settings, _project(ctx, p)), settings=(".factory.toml:*",)),
    Read("tasks-settings", "/projects/{project}/settings/tasks",
         "where the project's tasks live, how they map, the check and the feed",
         lambda ctx, p: backlog.settings_view(ctx.settings, _project(ctx, p)), settings=("tasks.toml:*",)),
    Read("practices", "/projects/{project}/practices", "every practice of the project as its default branch has "
         "it: whether it applies and why, its rules (fixed by the factory, waived by the project), the project's "
         "addendum (practice-set changes it) and what is wrong in its files",
         lambda ctx, p: ops.practices_view(ctx.settings, _project(ctx, p))),
    Read("lenses", "/projects/{project}/lenses", "each reviewer that applies to the project: its skill, mode, "
         "triggers, whether it is on, and where it comes from (the factory, a practice, the project's [[lens]])",
         lambda ctx, p: ops.lenses_view(ctx.settings, _project(ctx, p))),
    Read("rules", "/rules", "the factory's rules every project follows, each by its number: shown only, they "
         "change by a PR to the factory", lambda ctx, p: ops.rules_view()),
    Read("user-settings", "/user/settings", "your own settings in ~/.config/solo/factory.toml: spend, budgets, "
         "the org and this machine's [machine], each with what the file says (null: the default holds) and a "
         "table's TOML; user-set changes them", lambda ctx, p: ops.user_settings(), settings=("factory.toml:*",)),
    Read("routes", "/", "this table: every read and action", lambda ctx, p: describe()),
)}


def describe() -> dict[str, Any]:
    """The API as data: what `factory engine get /` and GET /api/v1/ answer."""
    return {"api": VERSION,
            "reads": [{"name": r.name, "method": "GET", "path": "/api/v1" + r.path, "says": r.says, "scope": r.scope}
                      for r in READS.values()],
            "actions": [{"name": a.name, "method": "POST", "path": "/api/v1" + a.path, "says": a.says,
                         "scope": a.scope, "preview": a.preview is not None,
                         "fields": [{"name": f.name, "says": f.says, "required": f.required} for f in a.fields]}
                        for a in ACTIONS.values()]}


# ---- matching a path ------------------------------------------------------------------------------------------------

def _pattern(path: str) -> re.Pattern[str]:
    out = re.escape(path)
    out = out.replace(re.escape("{project}"), r"(?P<project>[A-Za-z0-9._~-]+(?:/[A-Za-z0-9._~-]+)+?)")
    out = re.sub(r"\\\{(\w+)\\\}", r"(?P<\1>[^/]+)", out)
    return re.compile(f"^{out}/?$")


_READ_PATTERNS = [(r, _pattern(r.path)) for r in READS.values()]
_ACTION_PATTERNS = [(a, _pattern(a.path)) for a in ACTIONS.values()]
_PREVIEW_PATTERNS = [(a, _pattern(a.path + "/preview")) for a in ACTIONS.values() if a.preview is not None]


def match(method: str, path: str) -> tuple[Read | Action, dict[str, str], bool] | None:
    """(the read or action, its path's values, whether it is a preview) for a path under /api/v1."""
    table: list[tuple[Any, re.Pattern[str], bool]] = (
        [(r, p, False) for r, p in _READ_PATTERNS] if method == "GET" else
        [(a, p, True) for a, p in _PREVIEW_PATTERNS] + [(a, p, False) for a, p in _ACTION_PATTERNS])
    for entry, pattern, preview in table:
        if m := pattern.match(path):
            values = {k: v for k, v in m.groupdict().items()}
            if "project" in values and not factory_identity.is_id(values["project"]):
                continue
            return entry, values, preview
    return None


def perform(entry: Read | Action, ctx: Ctx, values: dict[str, str], preview: bool = False) -> Any:
    """Do a read, an action or an action's preview: its result as the service returns it (the Desk renders it), or
    Refused with the reader's words when it can't be done."""
    try:
        if isinstance(entry, Action) and preview:
            assert entry.preview is not None
            return entry.preview(ctx, values)
        return entry.run(ctx, values)
    except Refused:
        raise
    except (ops.OpError, registry.RegistryError, ValueError) as e:
        raise Refused(str(e) or type(e).__name__) from e


def run(entry: Read | Action, ctx: Ctx, values: dict[str, str], preview: bool = False) -> Any:
    """`perform`, as JSON-ready data: what the API and the CLI answer."""
    return encode(perform(entry, ctx, values, preview))


def fields_of(sent: dict[str, Any]) -> dict[str, str]:
    """A JSON body as an action's fields: text and numbers as text, true as "on" and false as "" (a box ticked or
    not), null as absent. A list or an object is refused: no field takes one."""
    out: dict[str, str] = {}
    for key, value in sent.items():
        if value is None:
            continue
        if isinstance(value, bool):
            out[key] = "on" if value else ""
        elif isinstance(value, (str, int, float)):
            out[key] = str(value)
        else:
            raise Refused(f"{key}: give text, a number or true/false")
    return out


def allowed(scope: Scope, needs: Scope) -> bool:
    """A token's scope against what a read or action needs: act includes read; machine only its own reports."""
    return scope == needs or (scope == "act" and needs == "read")


def body_json(data: Any) -> str:
    return json.dumps({"api": VERSION, "data": data}, ensure_ascii=False, separators=(",", ":"))


def error_json(e: Refused) -> str:
    return json.dumps({"api": VERSION, "error": {"code": e.code, "message": str(e)}}, ensure_ascii=False)


CLI_GET = "factory engine get PATH [key=value …]"  # every read
CLI_DO = "factory engine do ACTION [key=value …] [--preview]"  # every action
