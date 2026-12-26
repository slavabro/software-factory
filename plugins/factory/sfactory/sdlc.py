"""The SDLC a project runs: processes built from blocks, started by triggers.

Every layer is data, and none names a project (reference: docs/factory-sdlc.md; design: docs/designs/sdlc.md):

- the factory catalog, `plugins/factory/sdlc/catalog.toml`: the vocabularies (models, ask modes, executors,
  resources, events) and the defaults per block kind;
- factory blocks, `plugins/factory/sdlc/blocks/<id>.toml`, referenced as `factory:<id>`;
- factory starters, `plugins/factory/sdlc/processes/<id>.json`, ready-made flows a project starts from;
- the factory's action flows, `plugins/factory/sdlc/flows/<id>.json`: the default flow of each catalog action
  (`[actions.*]`), part of every project unless it has a flow of the same id (which replaces it);
- document templates, `plugins/factory/templates/<name>.md`, overridden by name in `<dir>/templates/` (templates.py);
- the project, configured by `.factory.toml` [sdlc]: in its folder (default `.factory/`) its own blocks
  (`blocks/<id>.toml`, referenced as `repo:<id>`) and its processes (`processes/<id>.json`);
- the project's skills, each an agent block as it is, referenced as `skill:<name>` (its SKILL.md says what it does).

`check` validates a project against all of them and names every problem with its file. Only what an executor
runs is accepted: a setting nothing reads is unknown. A step's kind is its block's; a step with `steps` is a
parallel group; a step's `stage` starts a stage that lasts until the next one. Values resolve step, then block
defaults, then the catalog's defaults for the kind, and `resolve` says which one each came from.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sys
import tempfile
import tomllib
import dataclasses
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any
from collections.abc import Callable, Container, Mapping, Sequence

from . import causes
from . import config as config_mod
from . import supportsettings
from . import targets
from .config import CONFIG_NAME, Config

FACTORY_DIR = Path(__file__).resolve().parents[1] / "sdlc"
KNOWN_EXECUTORS = ("session", "engine")  # where a skill can run as an agent step (CI runs checks only)
KINDS = ("agent", "script", "human", "flow")  # an AI runs a skill · code runs · a person decides (D-31) · a flow step runs
# another flow's steps (callflow.py)
ON_FAIL_WORDS = ("stop", "continue")  # a script's on_fail, besides going back: {"back_to": step}
PARALLEL = "parallel"  # the kind of a step that groups `steps`: they run one after another today
ID = re.compile(r"[a-z][a-z0-9-]*")
FILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")  # a file a step keeps (sfactory/outputs.py names it the same)
EVENT = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+")
REF = re.compile(r"(factory|repo|skill):([a-z][a-z0-9-]*)")
EXIT_TARGETS = ("next", "end")  # besides a step id

# Settings a step of each kind may carry (and its block may default), besides COMMON_KEYS. An agent step that (or
# whose block) names a model runs on its own context in a session; without one it runs in the conversation.
KIND_SETTINGS: dict[str, frozenset[str]] = {
    "agent": frozenset({"model", "instructions", "before", "after", "makes", "inputs", "exits", "resume",
                        "transient_retries", "budget_minutes"}),  # the last two: RETIRED_SETTINGS, accepted, not read
    "script": frozenset({"on_fail", "announce", "env", "makes", "inputs", "transient_exits", "transient_retries", "exits"}),
    "human": frozenset({"asks", "shows", "exits", "trusted_since", "review", "binds", "preapproved"}),
    "flow": frozenset({"flow"}),
}
# What a step that resumes another takes from it, unless it sets its own (`resumed_steps`)
INHERITED = ("model", "inputs", "makes", "before", "after")
COMMON_KEYS = frozenset({"id", "block", "stage", "description", "when", "requires", "side"})
PARALLEL_KEYS = frozenset({"id", "steps", "stage", "description"})
BLOCK_KEYS = frozenset({"kind", "name", "does", "skill", "run", "run_from", "runs_in", "needs", "reads", "touches", "takes",
                        "defaults", "checkout", "production", "edits_rules", "read_only", "merges_main", "changes_code",
                        "outcomes", "hands_over", "needs_after", "step_inputs", "waits", "role"})
INPUT = re.compile(r"[a-z][a-z0-9_]*")  # an input's name: $FACTORY_IN_<NAME> for a script
# Words a script block may not report as an outcome: a step's results and the run log's own causes
NOT_OUTCOMES = ("ok", "failed", *causes.CLASSES, causes.ENGINE, causes.RESUMED)
INPUT_KINDS = ("from", "template", "source", "path", "data", "decision")  # besides plain text
INPUT_FORMS = ("text", *INPUT_KINDS)  # every form an input takes: what each layer's table of them must cover


def input_kind(item: Any) -> str:
    """The form of one input: "text", or its kind. The one place that reads it: a layer keeps a table keyed by
    `INPUT_FORMS` and looks the form up, so an unknown one stops here, loudly, and a new one is a new table row
    (a test per table fails until it is there)."""
    if isinstance(item, str):
        return "text"
    kinds = [k for k in INPUT_KINDS if isinstance(item, dict) and k in item]
    if len(kinds) != 1:
        raise ValueError(f"not an input: {item!r} (plain text, or one of {', '.join(INPUT_KINDS)})")
    return kinds[0]


def made_from_repo(makes: list[str], inputs: dict[str, Any]) -> dict[str, str]:
    """The files a step `makes` that the factory keeps itself, {name: repo path}: each one a `path` input of the step
    names by its file name (`write_to: {"path": "docs/architecture.md"}` with `makes: ["architecture.md"]`). The step
    writes the repo file; after its commit the factory copies it into the step's folder, so the kept copy is always the
    committed one, never one the agent made by hand. The first such input wins."""
    paths = [item["path"] for item in inputs.values() if isinstance(item, dict) and set(item) == {"path"}
             and isinstance(item["path"], str)]
    return {name: path for name in makes
            if (path := next((p for p in paths if PurePosixPath(p).name == name), None)) is not None}


# What a production block does through the deploy record (engine/production.py, the same code as the Production
# page's): only the factory's blocks declare one, the engine runs it itself, and its block touches `production`.
PRODUCTION_ACTS = {"pause": "pauses releases into the run's environment",
                   "resume": "resumes releases into the run's environment",
                   "request": "asks the deploy record to roll a release out through the run's environment"}
PRODUCTION = "production"  # the resource a production block touches: no other block may name it
PROCESS_KEYS = frozenset({"name", "description", "department", "runs_in", "triggers", "limits", "steps", "copied_from", "parallel",
                          "starts_at", "coalesce", "simple"})
PATCH_FLOW_KEYS = frozenset({"extends", "patch", "name", "description", "department", "runs_in", "triggers", "limits"})
# A factory block or flow that was renamed keeps its old id here for a release, so a project's flow that names it still runs and
# `check` says what to change: {"factory:old-id": "factory:new-id"}. Step ids and block ids of the shipped flows are a contract.
BLOCK_ALIASES: dict[str, str] = {}
SIDE_SHAPE = "side: true or false (true: a side step, entered only by a route: `exits`, `on_fail.back_to`)"
SIDE_GROUP = "side: a parallel group is never a side step: a side path is a run of single steps (set `side` on those)"
NEEDS_UNSET = "set in .factory.toml"  # how a block's unmet need reads: a flow the factory ships is not refused for it by `check`
PATCH_KEYS = frozenset({"set", "skip", "insert"})  # a patch flow: change a step, drop a step, add a step to a shipped flow
ACTION_KEYS = frozenset({"name", "does", "on", "flow", "needs", "inputs", "by_department"})
ACTION_TARGETS = targets.KEYS  # what an action acts on (sfactory/targets.py)
IMAGES_KIND = "images"  # an action input of pictures sent with the action, kept only while its run lasts (engine/attachments.py KIND)
ACTION_INPUT_TYPES = ("text", "long", "choice", "flag", IMAGES_KIND)  # flag: ticked ("yes") or not ("")
ACTION_CHOICES = tuple(c.of for c in targets.CHOICES)  # where a choice's options come from
ACTION_DATA = frozenset({"action", "target"}) | targets.DATA_NAMES  # what a run's data holds besides its inputs
TRIGGER_KINDS = ("event", "schedule", "manual")
CHOSEN = "chosen"  # a schedule trigger's reason: why nothing the system knows can stand in for its cron (a person's)
LIMIT_KEYS = frozenset({"budget_usd", "budget_minutes", "check_retries"})  # the last two: RETIRED_SETTINGS
# Settings a flow may still carry that are no longer read, and what decides instead: `factory sdlc check` says so, and a
# flow that has one still loads. Add a row when a setting is removed. One rule now decides whether work runs again: once
# for each cause, a cause already seen in the run asks a person, and an agent step the run comes back to with nothing
# changed since its last attempt asks a person.
RETIRED_SETTINGS = {
    "transient_retries": "a failure of the world runs the step again once for each cause; the same cause again asks you",
    "on_fail.retries": "a failure goes back once for each cause; the same cause again asks you",
    "limits.check_retries": "a failing check goes back to the agent once for each cause; the same cause again asks you",
    "budget_minutes": "no wall time bounds an agent step: the client bounds its own requests, a call past the timeout "
                      "it declared asks you, and you can stop a run",
    "limits.budget_minutes": "no wall time bounds an agent step: the client bounds its own requests, a call past the "
                             "timeout it declared asks you, and you can stop a run",
}
# source: crontab(5): minute 0-59, hour 0-23, day of month 1-31, month 1-12, day of week 0-7 (0 and 7 are Sunday)
CRON_RANGES = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))
# A deterministic action an agent step runs before or after its agent: a shell command (`run`) or a repo script.
HOOK_KEYS = frozenset({"name", "run", "script", "args", "blocking", "timeout_seconds"})
HOOK_PHASES = ("before", "after")


class SdlcError(ValueError):
    """A factory file (catalog, block, template) is malformed: the factory itself is broken."""


@dataclass
class Catalog:
    models: list[str]
    cheap_model: str
    asks: list[str]
    executors: list[str]
    human_outcomes: list[str]
    binds: list[str]
    gated_resources: list[str]
    person_acts: list[str]  # a step's word for what a person did themselves at the forge: it may stand for their yes
    chain_depth: int
    resources: dict[str, str]
    events: dict[str, str]
    defaults: dict[str, dict[str, Any]]
    views: dict[str, dict[str, str]] = field(default_factory=dict)  # id -> group, name, made, does (in order)
    unattended: str = ""  # said once to every agent step the engine runs: nobody is there to answer a question
    review_sets: dict[str, dict[str, Any]] = field(default_factory=dict)  # id -> name, views, detail
    actions: dict[str, dict[str, Any]] = field(default_factory=dict)  # id -> name, does, on, flow, needs, inputs
    windows: dict[str, tuple[int, int]] = field(default_factory=dict)  # model -> (context, output), in tokens
    roles: dict[str, str] = field(default_factory=dict)  # a step's part in a flow, said by its block -> what it means

    def fits(self, model: str, text: str) -> bool:
        """Whether `text` fits the prompt room of `model`'s window (its context less its longest reply); a model whose
        window is not known fits nothing. A token stands for one byte of text or more, so counting bytes never
        says a prompt fits that does not."""
        context, output = self.windows.get(model, (0, 0))
        return len(text.encode()) <= context - output


@dataclass
class Block:
    ref: str  # factory:<id>, repo:<id> or skill:<name>
    kind: str
    name: str
    does: str
    path: Path
    skill: str = ""  # agent: the skill it runs
    run: list[str] = field(default_factory=list)  # script: the commands
    run_from: str = ""  # script: a .factory.toml setting holding the commands (e.g. "verify")
    runs_in: list[str] = field(default_factory=list)
    needs: list[str] = field(default_factory=list)  # project settings that must be set (config.fact names: `ci.gate`)
    reads: list[str] = field(default_factory=list)  # project settings it uses when they are set; shown, never required
    touches: str = ""  # a resource its steps touch, shown with them (e.g. deploy)
    takes: list[str] = field(default_factory=list)  # inputs every step of it must be given (e.g. template)
    defaults: dict[str, Any] = field(default_factory=dict)
    checkout: bool = True  # its step needs the repo's code checked out (False: a light step, e.g. a task block)
    production: str = ""  # a factory production block: what it does through the deploy record (PRODUCTION_ACTS)
    edits_rules: bool = False  # an agent block that may edit the repo's own rules (skills folders); every other agent may not
    read_only: bool = False  # an agent block that only looks and reports: its session gets runner.READ_ONLY_TOOLS
    merges_main: bool = False  # an agent block whose step first has the default branch merged in, conflicts left open for it
    changes_code: bool = False  # an agent block whose work the project's tests judge: its step, run again, is told to run those it names
    outcomes: list[str] = field(default_factory=list)  # script: the words its command may report, passed or failed
    # (its step's `exits` route them; the row's cause records the one it reported)
    hands_over: list[str] = field(default_factory=list)  # script: the actions its step may start
    needs_after: list[str] = field(default_factory=list)  # the blocks that take up this one's work (land its change, file
    # the tasks it kept): a flow without a later step of each does not start
    step_inputs: list[str] = field(default_factory=list)  # its inputs that name an earlier step of the flow
    waits: list[str] = field(default_factory=list)  # script: the events its step may wait on (its command says which
    # data, flow.execute): the step stays open, the run holding no place, until one of them comes
    role: str = ""  # its step's part in a flow (catalog [roles]): what code finds the step by, never the block's name


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


@dataclass
class Project:
    cfg: Config
    catalog: Catalog
    blocks: dict[str, Block]
    processes: dict[str, dict[str, Any]]  # id -> definition
    paths: dict[str, Path]  # process id -> its file
    report: Report  # problems found while loading
    factory_flows: frozenset[str] = frozenset()  # the factory's action flows the project hasn't replaced
    patched: dict[str, str] = field(default_factory=dict)  # a flow that extends another (a patch) -> its base
    replaced: dict[str, str] = field(default_factory=dict)  # `[sdlc] replace`: a factory block -> the repo's block that runs in its place

    @property
    def dir(self) -> Path:
        return self.cfg.root / self.cfg.sdlc.dir


# ---------------------------------------------------------------------------------------------------------- loading


def _toml(path: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as e:
        raise SdlcError(f"{path}: not valid TOML ({e})") from None


def _strs(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) and v for v in value)


def load_catalog(directory: Path = FACTORY_DIR) -> Catalog:
    path = directory / "catalog.toml"
    raw = _toml(path)
    lists = ("models", "asks", "executors", "human_outcomes", "binds", "gated_resources", "person_acts")
    tables = ("resources", "events", "roles")
    ints = ("chain_depth",)
    known = set(lists) | set(tables) | set(ints) | {"defaults", "views", "review_sets", "actions", "cheap_model", "unattended", "windows"}
    if unknown := sorted(set(raw) - known):
        raise SdlcError(f"{path}: unknown keys {unknown}")
    for key in lists:
        if not _strs(raw.get(key)) or len(set(raw[key])) != len(raw[key]):
            raise SdlcError(f"{path}: {key} must be a list of distinct names")
    for key in tables:
        if not isinstance(raw.get(key), dict) or not all(isinstance(v, str) for v in raw[key].values()):
            raise SdlcError(f"{path}: [{key}] must be a table of names to text")
    for key in ints:
        if not isinstance(raw.get(key), int) or isinstance(raw[key], bool) or raw[key] < 1:
            raise SdlcError(f"{path}: {key} must be a whole number of at least 1")
    if bad := [e for e in raw["events"] if not EVENT.fullmatch(e)]:
        raise SdlcError(f"{path}: event names {bad} must look like source.what (lowercase)")
    if raw.get("cheap_model") not in raw["models"]:
        raise SdlcError(f"{path}: cheap_model must be one of the models ({', '.join(raw['models'])})")
    windows = raw.get("windows", {})
    if not (isinstance(windows, dict) and set(windows) <= set(raw["models"]) and all(
            isinstance(w, dict) and set(w) == {"context", "output"} and all(
                isinstance(n, int) and not isinstance(n, bool) and n > 0 for n in w.values()) and w["output"] < w["context"]
            for w in windows.values())):
        raise SdlcError(f"{path}: [windows] gives a known model its context and output, whole numbers of tokens, the "
                        "output less than the context")
    defaults = raw.get("defaults", {})
    if unknown := sorted(set(defaults) - set(KINDS)):
        raise SdlcError(f"{path}: [defaults] for unknown kinds {unknown}")
    defaults.setdefault("script", {}).setdefault("transient_exits", [causes.TEMPFAIL])  # the world's exit: one owner
    views, review_sets = raw.get("views", {}), raw.get("review_sets", {})
    problems = []
    for vid, view in views.items():
        if not (isinstance(view, dict) and set(view) == {"group", "name", "made", "does"}
                and view.get("group") in VIEW_GROUPS and view.get("made") in ("fact", "written")
                and all(isinstance(v, str) and v for v in view.values())):
            problems.append(f"[views.{vid}]: group ({', '.join(VIEW_GROUPS)}), name, made (fact or written) and does")
    for sid, rset in review_sets.items():
        if not (isinstance(rset, dict) and set(rset) == {"name", "views", "detail"} and isinstance(rset["name"], str)
                and _strs(rset["views"]) and set(rset["views"]) <= set(views) and rset["detail"] in DETAIL):
            problems.append(f"[review_sets.{sid}]: name, views (known views) and detail ({', '.join(DETAIL)})")
    actions = raw.get("actions", {})
    for aid, action in actions.items():
        problems += [f"[actions.{aid}]: {p}" for p in action_problems(action)]
    catalog = Catalog(
        models=raw["models"], cheap_model=raw["cheap_model"], asks=raw["asks"], executors=raw["executors"], human_outcomes=raw["human_outcomes"], binds=raw["binds"],
        gated_resources=raw["gated_resources"], person_acts=raw["person_acts"],
        chain_depth=raw["chain_depth"],
        resources=raw["resources"], events=raw["events"], defaults=defaults, views=views, review_sets=review_sets,
        actions=actions, unattended=str(raw.get("unattended", "")).strip(), roles=raw["roles"],
        windows={m: (w["context"], w["output"]) for m, w in windows.items()},
    )
    for kind, values in defaults.items():
        problems += [f"[defaults.{kind}] {key}: not a {kind} setting" for key in values if key not in KIND_SETTINGS[kind]]
        problems += [f"[defaults.{kind}] {p}" for key in values if (p := _not_a_default(kind, key))]
        for key, value in values.items():
            problems += _setting_problems(kind, key, value, catalog, None)
    if problems:
        raise SdlcError(f"{path}: " + "; ".join(problems))
    return catalog


def action_problems(action: Any) -> list[str]:
    """What is wrong with one catalog action: what it acts on, its default flow, what it needs and the inputs it asks
    for."""
    if not isinstance(action, dict):
        return ["a table: name, does, on, flow, inputs"]
    found = [f"unknown key `{k}`" for k in sorted(set(action) - ACTION_KEYS)]
    by_department = action.get("by_department", {})
    if not isinstance(by_department, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in by_department.items()):
        found.append("`by_department` maps a department's id to the flow it runs")
    for key in ("name", "does", "flow"):
        if not isinstance(action.get(key), str) or not action[key].strip():
            found.append(f"`{key}` is text")
    target = targets.BY_KEY.get(action.get("on")) if isinstance(action.get("on"), str) else None
    if target is None:
        found.append(f"`on` is one of {', '.join(ACTION_TARGETS)}")
    if "needs" in action:
        needs = action["needs"]
        port = targets.port_of(target, needs) if target is not None and isinstance(needs, str) else None
        if not (isinstance(needs, str) and needs) or (target is not None and (
                port is None or needs not in port.capabilities)):
            offered = [target.port] if target is not None and target.port else list(targets.PORTS)
            found.append("`needs`: a capability of " + "; ".join(
                f"{p.label} ({', '.join(p.capabilities)})" for p in offered))
    names = []
    for n, item in enumerate(action.get("inputs", []) if isinstance(action.get("inputs", []), list) else [None], 1):
        ok = (isinstance(item, dict) and set(item) <= {"name", "label", "type", "of", "required", "help"}
              and isinstance(item.get("name"), str) and INPUT.fullmatch(item["name"])
              and isinstance(item.get("label"), str) and item.get("type") in ACTION_INPUT_TYPES
              and (item.get("of") in ACTION_CHOICES if item.get("type") == "choice" else "of" not in item)
              and isinstance(item.get("required", False), bool))
        if not ok:
            found.append(f"inputs[{n}]: name, label, type ({', '.join(ACTION_INPUT_TYPES)}), and for a choice `of` "
                         f"({', '.join(ACTION_CHOICES)}); optional required, help")
            continue
        if item["name"] in ACTION_DATA:
            found.append(f"inputs[{n}]: the run's data keeps `{item['name']}` for itself "
                         f"({', '.join(sorted(ACTION_DATA))}): name the input otherwise")
        choice = targets.CHOICE_BY_OF.get(item.get("of", ""))
        if choice is not None and choice.target and target is not None and target.key != choice.target:
            found.append(f"inputs[{n}]: a choice of {choice.of} is for an action on {choice.target}")
        names.append(item["name"])
    found += [f"input `{x}` is named twice" for x in sorted({x for x in names if names.count(x) > 1})]
    return found


def load_block(path: Path, ref: str, catalog: Catalog) -> tuple[Block | None, list[str]]:
    """A block file and its problems (a block with problems is still returned when its kind is known)."""
    from . import callflow

    try:
        raw = _toml(path)
    except SdlcError as e:
        return None, [str(e)]
    problems = [f"unknown key `{k}`" for k in sorted(set(raw) - BLOCK_KEYS)]
    kind = raw.get("kind")
    if kind not in KINDS:
        return None, [f"{path}: `kind` must be one of {', '.join(KINDS)}"]
    if kind == "flow" and ref != callflow.BLOCK:
        return None, [f"{path}: `kind = \"flow\"` belongs to {callflow.BLOCK} alone"]
    derived = shipped_skill_words(raw.get("skill", "")) if kind == "agent" and ref.startswith("factory:") else None
    for key in ("name", "does"):
        if key not in raw and derived:  # a factory block of a shipped skill: the skill is the one owner of what it does
            raw[key] = derived[key]
        if not isinstance(raw.get(key), str) or not raw[key].strip():
            problems.append(f"`{key}` is required (text)")
    if "edits_rules" in raw and (not isinstance(raw["edits_rules"], bool) or kind != "agent"):
        problems.append("`edits_rules` is true or false, and only an agent block has it")
    problems += [f"`{key}` is true or false, and only an agent block has it" for key in ("read_only", "merges_main")
                 if key in raw and (not isinstance(raw[key], bool) or kind != "agent")]
    if "changes_code" in raw and (not isinstance(raw["changes_code"], bool) or kind != "agent"):
        problems.append("`changes_code` is true or false, and only an agent block has it")
    for key in ("runs_in", "needs", "reads", "run", "takes", "step_inputs"):
        if key in raw and not (isinstance(raw[key], list) and all(isinstance(v, str) and v for v in raw[key])):
            problems.append(f"`{key}` must be a list of text")
    if "needs_after" in raw and not _needs_after(raw):
        problems.append("`needs_after` names a block, or is a list of blocks")
    problems += [f"unknown executor `{x}`" for x in raw.get("runs_in", []) if x not in catalog.executors]
    if not raw.get("runs_in"):
        problems.append("`runs_in` names where it can run")
    if raw.get("touches") and raw["touches"] not in catalog.resources:
        problems.append(f"touches unknown resource `{raw['touches']}`")
    if "role" in raw and raw["role"] not in catalog.roles:
        problems.append(f"role `{raw['role']}` is none of the catalog's ({', '.join(catalog.roles)})")
    if kind == "agent" and not raw.get("skill"):
        problems.append("an agent names the `skill` it runs")
    if kind != "agent" and raw.get("skill"):
        problems.append("only an agent has a `skill`")
    if "checkout" in raw and (not isinstance(raw["checkout"], bool) or (kind == "agent" and not raw["checkout"])):
        problems.append("`checkout` is true or false (false: its step needs no checkout; never an agent)")
    problems += _production_problems(raw, ref) + _outcomes_problems(raw) + _hands_over_problems(raw, catalog)
    problems += _waits_problems(raw, catalog)
    defaults = raw.get("defaults", {})
    if not isinstance(defaults, dict):
        problems.append("`defaults` must be a table")
        defaults = {}
    for key, value in defaults.items():
        if key not in KIND_SETTINGS[kind]:
            problems.append(f"defaults.{key}: not a {kind} setting (known: {', '.join(sorted(KIND_SETTINGS[kind]))})")
        elif refused := _not_a_default(kind, key):
            problems.append(f"defaults.{refused}")
        else:
            problems += [f"defaults.{p}" for p in _setting_problems(kind, key, value, catalog, None)]
    block = Block(
        ref=ref, kind=kind, name=str(raw.get("name", "")), does=str(raw.get("does", "")), path=path,
        skill=str(raw.get("skill", "")), run=list(raw.get("run", [])), run_from=str(raw.get("run_from", "")),
        runs_in=list(raw.get("runs_in", [])), needs=list(raw.get("needs", [])), reads=list(raw.get("reads", [])),
        touches=str(raw.get("touches", "")),
        takes=list(raw.get("takes", [])), defaults=dict(defaults), checkout=raw.get("checkout", True) is not False,
        production=str(raw.get("production", "")) if ref.startswith("factory:") else "",
        edits_rules=raw.get("edits_rules", False) is True,
        read_only=kind == "agent" and raw.get("read_only", False) is True,
        merges_main=kind == "agent" and raw.get("merges_main", False) is True,
        changes_code=raw.get("changes_code", False) is True,
        outcomes=list(raw.get("outcomes", [])) if kind == "script" and not _outcomes_problems(raw) else [],
        hands_over=list(raw.get("hands_over", [])) if kind == "script" and not _hands_over_problems(raw, catalog) else [],
        needs_after=_needs_after(raw), step_inputs=list(raw.get("step_inputs", [])),
        waits=list(raw.get("waits", [])) if kind == "script" and not _waits_problems(raw, catalog) else [],
        role=str(raw.get("role", "")) if raw.get("role") in catalog.roles else "",
    )
    return block, [f"{path}: {p}" for p in problems]


def resumed_steps(steps: list[Any]) -> list[Any]:
    """Each step that `resume`s another, filled in as that step again: its settings unless the step sets its own,
    and its instructions before the step's. Pure; a `resume` that names nothing is left for `check`."""
    by = {s["id"]: s for s in steps if isinstance(s, dict) and isinstance(s.get("id"), str)}
    out = []
    for step in steps:
        wanted = step.get("resume") if isinstance(step, dict) else None
        target = by.get(wanted) if isinstance(wanted, str) else None
        if target is None:
            out.append(step)
            continue
        made = {**{k: copy.deepcopy(target[k]) for k in INHERITED if k in target}, **step}
        said = [s for s in (target.get("instructions"), step.get("instructions")) if s]
        if said and all(isinstance(s, str) for s in said):
            made["instructions"] = "\n\n".join(said)
        out.append(made)
    return out


def _not_a_default(kind: str, key: str) -> str:
    """Why a setting may not be a default (a block's or the catalog's); "" when it may. A script's `exits` names its
    flow's steps and is checked against its block's words there (`_step_problems`), so it is the step's own."""
    if kind == "agent" and key in ("exits", "resume"):
        return f"{key}: it names a step of the flow, so it is the step's own (`{key}` in the flow)"
    if kind == "script" and key == "exits":
        return "exits: a script's routes name its flow's steps, so they are the step's own (`exits` in the flow)"
    return ""


def _waits_problems(raw: dict[str, Any], catalog: Catalog) -> list[str]:
    """A script block's `waits`: the catalog's events its step may wait on, each once."""
    if "waits" not in raw:
        return []
    if raw.get("kind") != "script":
        return ["only a script block has `waits`"]
    names = raw["waits"]
    if not (isinstance(names, list) and names and all(isinstance(n, str) for n in names) and len(set(names)) == len(names)):
        return ["`waits` must be a list of distinct event names, e.g. [\"lane.landed\"]"]
    return [f"`waits`: unknown event `{n}` (the catalog's [events])" for n in names if n not in catalog.events]


def _outcomes_problems(raw: dict[str, Any]) -> list[str]:
    """A script block's `outcomes`: distinct plain words, none a step's result or a run log cause."""
    if "outcomes" not in raw:
        return []
    if raw.get("kind") != "script":
        return ["only a script block has `outcomes`"]
    words = raw["outcomes"]
    if not (isinstance(words, list) and all(isinstance(w, str) and INPUT.fullmatch(w) for w in words)) \
            or len(set(words)) != len(words):
        return ["`outcomes` must be a list of distinct lowercase words, e.g. [\"conflict\"]"]
    return [f"`outcomes`: `{w}` is a step's result or the run log's own cause, not a word a block reports"
            for w in words if w in NOT_OUTCOMES]


def _hands_over_problems(raw: dict[str, Any], catalog: Catalog) -> list[str]:
    """A script block's `hands_over`: actions of the catalog, on any target."""
    if "hands_over" not in raw:
        return []
    if raw.get("kind") != "script":
        return ["only a script block has `hands_over`"]
    names = raw["hands_over"]
    if not (isinstance(names, list) and names
            and all(isinstance(n, str) and n in catalog.actions for n in names)):
        return ["`hands_over` must be a list of the catalog's actions, e.g. [\"task.start\"]"]
    return []


def _production_problems(raw: dict[str, Any], ref: str) -> list[str]:
    """Only the factory's production blocks change production: each names what it does (`production`), touches the
    `production` resource, runs no commands (the engine runs it itself) and runs only in the engine. A project's
    block can do neither, so no script of a project's can be the step that changes production."""
    act, touches = raw.get("production"), raw.get("touches")
    if act is None and touches != PRODUCTION:
        return []
    if not ref.startswith("factory:"):
        return ["only the factory's production blocks (factory:production-*) change production: a project's block "
                "neither declares `production` nor touches it"]
    found = []
    if act not in PRODUCTION_ACTS:
        found.append(f"`production` is one of {', '.join(PRODUCTION_ACTS)}")
    if touches != PRODUCTION:
        found.append(f'a production block touches "{PRODUCTION}"')
    if raw.get("kind") != "script" or raw.get("run") or raw.get("run_from"):
        found.append("a production block is a script with no commands: the engine runs it itself")
    if raw.get("runs_in") != ["engine"]:
        found.append('a production block runs only in the engine (runs_in = ["engine"])')
    return found


def load_blocks(directory: Path, prefix: str, catalog: Catalog) -> tuple[dict[str, Block], list[str]]:
    blocks, problems = {}, []
    for path in sorted(directory.glob("*.toml")) if directory.is_dir() else []:
        if not ID.fullmatch(path.stem):
            problems.append(f"{path}: a block's file name is its id: lowercase letters, digits and dashes")
            continue
        block, found = load_block(path, f"{prefix}:{path.stem}", catalog)
        problems += found
        if block:
            blocks[block.ref] = block
    return blocks, problems


def skill_summary(name: str, text: str) -> str:
    """What a skill does, from its SKILL.md: its description's first part (before "Use when"), cut at a word."""
    from skillcheck import frontmatter  # the parser skillcheck uses for SKILL.md files

    fm = frontmatter.parse(text)
    desc = str(fm.data.get("description") or "") if fm.present and not fm.error else ""
    what = desc.split(" Use when")[0].strip()
    if len(what) > 220:
        what = what[:220].rsplit(" ", 1)[0].rstrip(",;:— ") + "…"
    return what or f"Runs the {name} skill."


def shipped_skill_words(skill: object) -> dict[str, str] | None:
    """A factory skill's block name and description from its own SKILL.md (None when the factory has no such skill): a
    block that names a shipped skill restates nothing, so the two cannot drift."""
    if not isinstance(skill, str) or not ID.fullmatch(skill):
        return None
    md = FACTORY_DIR.parent / "skills" / skill / "SKILL.md"
    if not md.is_file():
        return None
    return {"name": skill.replace("-", " ").capitalize(), "does": skill_summary(skill, md.read_text())}


GUIDANCE_DIR = "guidance"  # <sdlc dir>/guidance/<skill>.md: what a project adds to a stage, read from the default branch


def guidance_path(project: "Project", block: Block) -> str:
    """The repo-relative guidance file a stage's agent is also given, or "" when the project has none for its skill."""
    if block.kind != "agent" or not block.skill:
        return ""
    rel = f"{project.cfg.sdlc.dir}/{GUIDANCE_DIR}/{block.skill}.md"
    return rel if (project.cfg.root / rel).is_file() else ""


def with_guidance(project: "Project", block: Block, instructions: str) -> str:
    """A step's instructions followed by the project's guidance for its skill: a project adds its own rules to a stage
    without replacing it (docs/designs/delivery-flow.md)."""
    rel = guidance_path(project, block)
    if not rel:
        return instructions
    text = (project.cfg.root / rel).read_text().strip()
    head = f"{instructions}\n\n" if instructions else ""
    return head + f"The project's guidance for this stage ({rel}):\n\n{text}"


def skill_blocks(cfg: Config) -> dict[str, Block]:
    """Every skill of the repo as an agent block, `skill:<name>`: a step names a skill directly, and the skill's own
    SKILL.md stays the one owner of what it does (no block file restating it). A repo block (`repo:<id>`) is only
    for defaults of its own (a model, instructions) on top of a skill."""
    out: dict[str, Block] = {}
    for d in cfg.sdlc.skills_dirs:
        for md in sorted((cfg.root / d).glob("*/SKILL.md")):
            name = md.parent.name
            if not ID.fullmatch(name) or f"skill:{name}" in out:
                continue
            out[f"skill:{name}"] = Block(ref=f"skill:{name}", kind="agent", name=name.replace("-", " ").capitalize(),
                                         does=skill_summary(name, md.read_text()), path=md,
                                         skill=name, runs_in=list(KNOWN_EXECUTORS))
    return out


def factory_blocks(catalog: Catalog | None = None) -> dict[str, Block]:
    catalog = catalog or load_catalog()
    blocks, problems = load_blocks(FACTORY_DIR / "blocks", "factory", catalog)
    if problems:
        raise SdlcError("; ".join(problems))
    return blocks


ACTION_FLOWS = FACTORY_DIR / "flows"


def action_flows() -> dict[str, Path]:
    """The factory's default flow for each catalog action, by id: part of every project that has none of that id."""
    return {p.stem: p for p in sorted(ACTION_FLOWS.glob("*.json"))}


def catalog_table_problems(catalog: Catalog, cfg: Config) -> list[str]:
    """The catalog's department tables against the org and the factory's own flows (bindings.department_table_problems):
    the same check CI and `factory sdlc check` run, so a new department or flow cannot be left out."""
    from . import bindings, org

    flows = {pid: _json(path)[0] for pid, path in action_flows().items()}
    return bindings.department_table_problems(cfg, catalog.actions, flows, [d.id for d in org.load().departments])


def shipped(flow_id: str, stack: tuple[str, ...] = ()) -> dict[str, Any] | None:
    """A factory flow whole, as the factory's own files make it: its file, or, when that `extends` another factory
    flow, that one with its patch applied. None when there is no such flow. The one reader of a factory flow outside
    `load`, where a shipped patch follows the project's flow of its base's id. SdlcError when the factory's files are
    broken."""
    path = starters().get(flow_id)
    if path is None:
        return None
    data, problems = _json(path)
    if not problems and "extends" in data:
        ref = str(data["extends"]).removeprefix("factory:")
        base = None if flow_id in stack else shipped(ref, (*stack, flow_id))
        if base is None:
            problems = [f"{path}: extends `{data['extends']}`, which is not a factory flow"]
        else:
            data, problems = apply_patch(base, data, str(path))
    if problems:
        raise SdlcError("; ".join(problems))
    return data


def flow_hash(flow_id: str) -> str:
    """What a copy of a factory flow records, so a later check can tell it moved: of the file, or of the whole flow when
    the file is a patch (its base can move without it)."""
    import hashlib

    path = starters()[flow_id]
    if "extends" not in _json(path)[0]:
        return file_hash(path)
    return hashlib.sha256(json.dumps(shipped(flow_id), sort_keys=True).encode()).hexdigest()[:12]


def file_hash(path: Path) -> str:
    """A short fingerprint of a shipped flow, kept in a copy (`copied_from: <id>@<hash>`) so a later check can tell it moved."""
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


def starters() -> dict[str, Path]:
    """The factory's ready-made flows, by id: what `factory sdlc new ID --from STARTER` copies."""
    found = {p.stem: p for p in sorted(ACTION_FLOWS.glob("*.json"))}  # a default flow is one to start a flow of one's own from
    found.update({p.stem: p for p in sorted((FACTORY_DIR / "processes").glob("*.json"))})
    return found


def _step_lists(steps: list[Any]) -> list[list[Any]]:
    """Every list of steps in a flow: the top one and each parallel group's."""
    found = [steps]
    for step in steps:
        if isinstance(step, dict) and isinstance(step.get("steps"), list):
            found.append(step["steps"])
    return found


def _drop_routes_to(steps: list[Any], gone: set[str]) -> list[tuple[Any, str, str]]:
    """Drop every `exits` route to a step in `gone`, in place: (step, word, target) for each dropped."""
    dropped = []
    for group in _step_lists(steps):
        for step in group:
            if isinstance(step, dict) and isinstance(step.get("exits"), dict):
                for word, target in list(step["exits"].items()):
                    if target in gone:
                        del step["exits"][word]
                        dropped.append((step.get("id"), word, target))
    return dropped


def _drop_ways_to(steps: list[Any], gone: set[str]) -> list[tuple[Any, str]]:
    """Drop, in place, each `requires` alternative that names a step in `gone`: it can never be met. This only narrows
    the ways: one left is the requirement as a single form, and with none left the requirement stays whole, so the check
    refuses the patch and the step never runs unguarded. (step, the skipped step) for each dropped."""
    dropped = []
    for group in _step_lists(steps):
        for step in group:
            if not (isinstance(step, dict) and isinstance(step.get("requires"), dict) and ANY in step["requires"]):
                continue
            ways = requirement_ways(step["requires"])
            kept = [w for w in ways if not set(w) & gone]
            if len(kept) == len(ways) or not kept:
                continue
            dropped += [(step.get("id"), sid) for w in ways if w not in kept for sid in sorted(set(w) & gone)]
            step["requires"] = requirement_of(kept)
    return dropped


def apply_patch(base: dict[str, Any], top: dict[str, Any], label: str,
                gone_ok: bool = False, notes: list[str] | None = None) -> tuple[dict[str, Any], list[str]]:
    """A shipped (or other) flow with a patch applied: `set` changes the named step's settings (a setting's value is replaced as
    a whole, a `null` removes it), `skip` drops steps, `insert` adds a step `after` or `before` another. A patch that names a step
    the base lacks is a problem, so a factory change that removes or renames a step is found by `factory sdlc check`, never by a
    run. Malformed patches are problems too: one bad project file never stops the project from loading. `gone_ok`: a
    step to skip that the base lacks is no problem (a factory patch over a base the project changed). A side step
    skipped takes the routes to it with it (a word routed there is a plain failure again, as in a flow that never had
    it); each is said in `notes`, when given."""
    out, problems = copy.deepcopy(base), []
    # the stage each of the base's steps is in, read before the patch moves anything: a skip must not lose a stage
    was_in = {sid: name for name, ids in stages(base.get("steps") or []) for sid in ids}
    patch = top.get("patch", {})
    if not isinstance(patch, dict) or set(patch) - PATCH_KEYS:
        return out, [f"{label}: patch is a table with only {', '.join(sorted(PATCH_KEYS))}"]
    sets, skips, inserts = patch.get("set") or {}, patch.get("skip") or [], patch.get("insert") or []
    if not (isinstance(sets, dict) and all(isinstance(k, str) and isinstance(v, dict) for k, v in sets.items())):
        problems.append(f"{label}: patch.set is a table of step id to its settings")
        sets = {}
    if not (isinstance(skips, list) and all(isinstance(i, str) for i in skips)):
        problems.append(f"{label}: patch.skip is a list of step ids")
        skips = []
    if not isinstance(inserts, list):
        problems.append(f"{label}: patch.insert is a list of {{after|before: STEP, step: {{…}}}}")
        inserts = []
    for key in ("name", "description", "department", "runs_in", "triggers", "limits"):
        if key in top:
            out[key] = top[key]
    steps = out.get("steps") if isinstance(out.get("steps"), list) else []

    def find(step_id: str) -> tuple[list[Any], int] | None:
        for group in _step_lists(steps):
            for i, step in enumerate(group):
                if isinstance(step, dict) and step.get("id") == step_id:
                    return group, i
        return None

    for step_id, changes in sets.items():
        at = find(step_id)
        if at is None:
            problems.append(f"{label}: patch.set names step `{step_id}`, which the base does not have")
            continue
        for key, value in changes.items():  # null removes the key: the block's or the catalog's default applies again
            if value is None:
                at[0][at[1]].pop(key, None)
            else:
                at[0][at[1]][key] = value
    side_gone: set[str] = set()
    for step_id in skips:
        at = find(step_id)
        if at is None:
            if not gone_ok:
                problems.append(f"{label}: patch.skip names step `{step_id}`, which the base does not have")
        else:
            if at[0][at[1]].get("side") is True:
                side_gone.add(step_id)
            del at[0][at[1]]
    for sid, word, target in _drop_routes_to(steps, side_gone):
        if notes is not None:
            notes.append(f"`{sid}` exits.{word} → `{target}` is left out, and the route with it (patch.skip drops side "
                         f"step `{target}`): a `{word}` there takes the step's other route, as before the side path")
    for sid, target in _drop_ways_to(steps, set(skips)):
        if notes is not None:
            notes.append(f"`{sid}` requires: the way through `{target}` is left out (patch.skip drops it): the others "
                         "still meet it")
    for n, ins in enumerate(inserts, 1):
        if not (isinstance(ins, dict) and isinstance(ins.get("step"), dict) and isinstance(ins["step"].get("id"), str)
                and ("after" in ins) != ("before" in ins)):
            problems.append(f"{label}: patch.insert #{n} is {{after|before: STEP, step: {{id, block, …}}}}")
            continue
        anchor = ins.get("after", ins.get("before"))
        at = find(anchor) if isinstance(anchor, str) else None
        if at is None:
            problems.append(f"{label}: patch.insert #{n} names step `{anchor}`, which the base does not have")
        else:
            at[0].insert(at[1] + (1 if "after" in ins else 0), copy.deepcopy(ins["step"]))
    said = {sid for sid, changes in sets.items() if "stage" in changes}
    _place_stages(steps, was_in, said)
    return out, problems


def _place_stages(steps: list[Any], was_in: Mapping[str, str], said: set[str]) -> None:
    """Each patched step back in its stage, written where each stage starts. A step the patch says nothing about stays
    in its stage even when the step that started it is skipped; a stage the patch names (a step inserted with one, or
    `set`) takes the steps after it to the end of the stage it splits; `"stage": null` joins the stage before."""
    name, renamed, last, shown = "", False, None, ""
    for step in steps:
        if not isinstance(step, dict):
            continue
        sid = step.get("id")
        stated = step.get("stage")
        if sid in said or sid not in was_in:  # the patch's own word on this step
            if isinstance(stated, str):
                name, renamed = stated, True
        elif was_in[sid] != last:
            name, renamed = was_in[sid], False
        elif not renamed:
            name = was_in[sid]
        last = was_in.get(sid, last)
        step.pop("stage", None)
        if name and name != shown:
            step["stage"] = name
            shown = name


def _dangling(flow: Mapping[str, Any]) -> list[tuple[str, str]]:
    """(step, the step it names) for each reference to a step the flow does not have."""
    found = _all_steps(flow)
    ids = {s.get("id") for s in found} | {"end"}
    out = []
    for step in found:
        if step.get("side") is True:  # a side step that names a missing step is left out when the flow runs
            continue
        on_fail, inputs = step.get("on_fail"), step.get("inputs")
        refs = [on_fail.get("back_to")] if isinstance(on_fail, dict) else []
        refs += list((step.get("exits") or {}).values()) + [k for w in requirement_ways(step.get("requires"))
                                                             for k in w]
        for given in (inputs or {}).values() if isinstance(inputs, dict) else []:
            if isinstance(given, dict):
                refs += [given.get("from"), given.get("decision")]
        out += [(str(step.get("id")), r) for r in refs if isinstance(r, str) and r not in ids]
    return out


def base_flow(project: "Project", ref: str) -> dict[str, Any] | None:
    """The flow a patch extends, whole: `factory:<id>` is a shipped one, any other id a flow of the project (as resolved)."""
    if ref.startswith("factory:"):
        return shipped(ref.removeprefix("factory:"))
    got = project.processes.get(ref)
    return got if isinstance(got, dict) else None


PATCH_TOP = ("name", "description", "department", "runs_in", "triggers", "limits")


def _dropped(steps: list[Any], gone: set[str]) -> list[Any]:
    """A copy of `steps` without the routes to `gone` (what `apply_patch` leaves when it skips them)."""
    steps = copy.deepcopy(steps)
    _drop_routes_to(steps, gone)
    return steps


def _flat(steps: list[dict[str, Any]]) -> list[tuple[str, dict[str, Any], str]]:
    """Every step with its id and the group it is in (""): the group first, then its steps."""
    out = []
    for step in steps:
        out.append((step["id"], step, ""))
        out += [(s["id"], s, step["id"]) for s in step.get("steps", []) if isinstance(s, dict)]
    return out


def diff_to_patch(base: dict[str, Any], changed: dict[str, Any]) -> dict[str, Any]:
    """The patch flow (its top-level overrides and `patch`) that turns `base` into `changed`: the steps changed, dropped and
    added. SdlcError when it cannot be said so (steps in another order, a step added inside a group, every step replaced): that
    flow is a copy, `factory sdlc detach`."""
    top = {k: changed[k] for k in PATCH_TOP if k in changed and changed[k] != base.get(k)}
    gone_top = [k for k in PATCH_TOP if k in base and k not in changed]
    if gone_top:
        raise SdlcError(f"`{gone_top[0]}` was removed: a patch overrides a flow's settings, it cannot take one away "
                        "(`factory sdlc detach` makes the flow a copy)")
    old, new = _flat(base.get("steps", [])), _flat(changed.get("steps", []))
    old_ids, new_ids = [i for i, _, _ in old], [i for i, _, _ in new]
    if side_gone := {i for i, s, _ in old if i not in new_ids and s.get("side") is True}:  # its skip drops the routes
        old = _flat(_dropped(base.get("steps", []), side_gone))
    kept = [i for i in new_ids if i in old_ids]
    if kept != [i for i in old_ids if i in new_ids]:
        raise SdlcError("the steps are in another order than the shipped flow's: a flow of its own order is a copy "
                        "(`factory sdlc detach`), not a patch")
    before, after = {i: (s, g) for i, s, g in old}, {i: (s, g) for i, s, g in new}
    own = lambda step: {k: v for k, v in step.items() if k != "steps"}  # noqa: E731 - a group's settings, not its children
    patch: dict[str, Any] = {}
    setting: dict[str, Any] = {}
    for i in kept:
        if before[i][1] != after[i][1]:
            raise SdlcError(f"step `{i}` moved between groups: a copy (`factory sdlc detach`), not a patch")
        was, now = own(before[i][0]), own(after[i][0])
        diff = {k: v for k, v in now.items() if was.get(k) != v}
        diff |= {k: None for k in was if k not in now}
        if diff:
            setting[i] = diff
    if setting:
        patch["set"] = setting
    if skip := [i for i in old_ids if i not in new_ids]:
        patch["skip"] = skip
    insert = []
    tops = [s for s in changed.get("steps", [])]
    for n, step in enumerate(tops):
        if step["id"] in before:
            continue
        if n:
            anchor = {"after": tops[n - 1]["id"]}
        else:
            first = next((s["id"] for s in tops[n + 1:] if s["id"] in before), None)
            if first is None:
                raise SdlcError("every step of the shipped flow was replaced: a flow of its own is a copy (`factory sdlc detach`)")
            anchor = {"before": first}
        insert.append({**anchor, "step": step})
    for i, s, g in new:
        if i not in before and g:
            raise SdlcError(f"step `{i}` was added inside group `{g}`: a copy (`factory sdlc detach`), not a patch")
    if insert:
        patch["insert"] = insert
    return _with_stages(base, {**top, **({"patch": patch} if patch else {})}, changed.get("steps", []))


def _with_stages(base: dict[str, Any], made: dict[str, Any], tops: list[dict[str, Any]]) -> dict[str, Any]:
    """`made`, saying the stage of each step the patch would otherwise put elsewhere than `tops` has it."""
    while True:
        got, _ = apply_patch(base, made, "")
        placed = {s["id"]: s.get("stage") for s in got.get("steps", [])}
        said = made.get("patch", {}).get("set", {})
        step = next((s for s in tops if s["id"] in placed and s.get("stage") != placed[s["id"]]
                     and "stage" not in said.get(s["id"], {})), None)
        if step is None:
            return made
        made.setdefault("patch", {}).setdefault("set", {}).setdefault(step["id"], {})["stage"] = step.get("stage")


def write_patch_flow(project: "Project", pid: str, base_ref: str, changed: dict[str, Any]) -> Path:
    """Write flow `pid` as a patch of `base_ref` that yields `changed` (validated by applying it back): a change to a shipped
    flow is a patch, never a fork."""
    base = base_flow(project, base_ref)
    if base is None:
        raise SdlcError(f"{pid}: its base `{base_ref}` is not a flow")
    raw = {"extends": base_ref, **diff_to_patch(base, changed)}
    again, problems = apply_patch(base, raw, pid)
    if problems or again != changed:
        raise SdlcError(f"{pid}: that change cannot be written as a patch of `{base_ref}`" + (f" ({'; '.join(problems)})" if problems else ""))
    folder = project.dir / "processes"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{pid}.json"
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=f".{pid}.", suffix=".json")
    with os.fdopen(fd, "w") as f:
        f.write(json.dumps(raw, indent=2) + "\n")
    os.replace(tmp, target)
    return target


def resolve_patch_flows(processes: dict[str, Any], paths: dict[str, Path], report: "Report",
                        factory: frozenset[str] = frozenset()) -> dict[str, str]:
    """Replace each flow that `extends` another by the result of its patch. `extends` is `factory:<id>` (a shipped flow)
    or the id of another flow of the project. `factory`: the ids that are the factory's own, whose patches skip a step
    the project's base no longer has without complaint. Returns {flow id: its base} for the flows that were patches."""
    patched: dict[str, str] = {}

    def base_of(ref: str, stack: tuple[str, ...]) -> Any:
        if ref.startswith("factory:"):
            return shipped(ref.removeprefix("factory:"))
        return resolve(ref, stack) if ref in processes else None

    def resolve(pid: str, stack: tuple[str, ...]) -> Any:
        data = processes.get(pid)
        if not (isinstance(data, dict) and "extends" in data):
            return data
        label = f"{paths[pid]}"
        if pid in stack:
            report.errors.append(f"{label}: extends itself ({' -> '.join((*stack, pid))})")
            return None
        if bad := sorted(set(data) - PATCH_FLOW_KEYS):
            report.errors.append(f"{label}: a flow that extends another has only {', '.join(sorted(PATCH_FLOW_KEYS))}; "
                                 f"unknown {', '.join(bad)}")
            return None
        ref = data["extends"]
        base = base_of(ref, (*stack, pid)) if isinstance(ref, str) else None
        if not isinstance(base, dict):
            report.errors.append(f"{label}: extends `{ref}`, which is not a flow (factory:<id> or a flow of this project)")
            return None
        notes: list[str] = []
        merged, problems = apply_patch(base, data, label, gone_ok=pid in factory, notes=notes)
        report.warnings += [f"{label}: {n}" for n in notes]
        if pid in factory:
            problems += [f"step `{a}` refers to `{b}`, which this variant leaves out" for a, b in _dangling(merged)]
        if problems and pid in factory:
            # the project's own main flow has not the steps this variant changes: its tasks run that flow as it is
            report.warnings.append(f"the factory's `{pid}` does not fit this project's `{ref}` ({'; '.join(problems)}): "
                                   f"its tasks run `{ref}`; a `{pid}` of the project's own replaces it")
            processes[pid] = copy.deepcopy(base)
            patched[pid] = str(ref)
            return processes[pid]
        report.errors += problems
        patched[pid] = str(ref)
        processes[pid] = merged
        return merged

    for pid in list(processes):
        if resolve(pid, ()) is None and pid in processes:
            del processes[pid]
    return patched


def _json(path: Path) -> tuple[Any, list[str]]:
    try:
        return json.loads(path.read_text()), []
    except json.JSONDecodeError as e:
        return None, [f"{path}: not valid JSON ({e.msg}, line {e.lineno})"]


def load(cfg: Config) -> Project:
    """The project's SDLC: the factory's catalog and blocks, the project's skills, blocks and processes."""
    catalog = load_catalog()
    catalog.models = catalog.models + [m for m in cfg.sdlc.extra_models if m not in catalog.models]
    catalog.events = {**catalog.events, **{e: "this repo" for e in cfg.sdlc.extra_events}}
    report = Report()
    report.errors += [f".factory.toml: sdlc.extra_events `{e}` is not an event name" for e in cfg.sdlc.extra_events
                      if not EVENT.fullmatch(e)]
    folder = cfg.root / cfg.sdlc.dir
    blocks = factory_blocks(catalog)
    own, problems = load_blocks(folder / "blocks", "repo", catalog)
    report.errors += problems
    blocks.update(skill_blocks(cfg))
    blocks.update(own)
    for old, new in BLOCK_ALIASES.items():
        if old not in blocks and new in blocks:
            blocks[old] = blocks[new]
            report.warnings.append(f"block `{old}` was renamed `{new}`: change the flows that name it")
    replaced: dict[str, str] = {}
    for old, new in cfg.sdlc.replace.items():  # explicit and checked: a same-named skill of the repo replaces nothing
        if old not in blocks or new not in blocks:
            missing = old if old not in blocks else new
            report.errors.append(f"{CONFIG_NAME}: sdlc.replace `{old}` = `{new}`: no block `{missing}`")
        elif blocks[old].kind != blocks[new].kind:
            report.errors.append(f"{CONFIG_NAME}: sdlc.replace `{old}` = `{new}`: a {blocks[old].kind} block cannot be "
                                 f"replaced by a {blocks[new].kind} one")
        elif blocks[new].role and blocks[old].role and blocks[new].role != blocks[old].role:
            report.errors.append(f"{CONFIG_NAME}: sdlc.replace `{old}` = `{new}`: `{new}` says role "
                                 f"`{blocks[new].role}`, and the step it stands in for is `{blocks[old].role}`")
        else:
            stands = blocks[new]  # it does the replaced step's work, so it changes code where that one did, in its role
            blocks[old] = dataclasses.replace(stands, changes_code=stands.changes_code or blocks[old].changes_code,
                                              role=stands.role or blocks[old].role)
            replaced[old] = new
    processes, paths = {}, {}
    for path in sorted((folder / "processes").glob("*.json")) if (folder / "processes").is_dir() else []:
        if not ID.fullmatch(path.stem):
            report.errors.append(f"{path}: a process's file name is its id: lowercase letters, digits and dashes")
            continue
        data, problems = _json(path)
        report.errors += problems
        if data is not None:
            processes[path.stem], paths[path.stem] = data, path
    own_ids = set(processes)
    for pid, path in action_flows().items():
        if pid not in own_ids:
            data, problems = _json(path)
            if problems:
                raise SdlcError("; ".join(problems))  # the factory's own file: the factory is broken
            processes[pid], paths[pid] = data, path
    # after the factory's flows are in: a factory patch follows the project's flow of its base's id
    patched = resolve_patch_flows(processes, paths, report, frozenset(processes) - own_ids)
    return Project(cfg=cfg, catalog=catalog, blocks=blocks, processes=processes, paths=paths, report=report,
                   factory_flows=frozenset(set(processes) - own_ids), replaced=replaced, patched=patched)


# ------------------------------------------------------------------------------------------------------- validation


def _setting_problems(kind: str, key: str, value: Any, catalog: Catalog, step_ids: list[str] | None) -> list[str]:
    """Problems with one setting's value. `step_ids`: the process's earlier and all step ids, for exits and on_fail
    (None for a block default: not checked)."""
    def one_of(options: list[str]) -> list[str]:
        return [] if value in options else [f"{key}: `{value}` is not one of {', '.join(options)}"]

    def whole(least: int) -> list[str]:
        ok = isinstance(value, int) and not isinstance(value, bool) and value >= least
        return [] if ok else [f"{key}: must be a whole number of at least {least}"]

    if key == "model":
        return one_of(catalog.models)
    if key in RETIRED_SETTINGS:  # no longer read: any value loads, and `retired_settings` says to delete it
        return []
    if key == "trusted_since":
        ok = isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)
        return [] if ok else ["trusted_since: the date the principal trusted it, YYYY-MM-DD (D-7)"]
    if key in ("instructions", "shows", "env"):
        return [] if isinstance(value, str) and value.strip() else [f"{key}: must be text"]
    if key == "asks":
        return one_of(catalog.asks)
    if key == "binds":
        return one_of(catalog.binds)
    if key == "transient_exits":
        # source: POSIX wait(2): a process's exit status is its low 8 bits, so a failing one ends with 1 to 255
        ok = isinstance(value, list) and all(isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 255 for v in value)
        return [] if ok else ["transient_exits: a list of exit codes (1 to 255) that mean the world failed, not the work; [] for none"]
    if key == "inputs":
        return input_shape_problems(value)
    if key == "review":
        return review_shape_problems(value, catalog)
    if key == "preapproved":
        need = value.get("if_kept") if isinstance(value, dict) else None
        ok = (isinstance(value, dict) and set(value) - {"data"} == {"if_kept"}
              and (isinstance(value.get("data"), str) and INPUT.fullmatch(value["data"]) or "data" not in value)
              and isinstance(need, dict) and set(need) == {"from", "file"} and isinstance(need["from"], str)
              and isinstance(need["file"], str) and FILE_NAME.fullmatch(need["file"]))
        return [] if ok else ["preapproved: {\"data\": \"<run data name>\" (optional when `from` is a script "
                              "step), \"if_kept\": {\"from\": \"<step>\", \"file\": \"<name>\"}}"]
    if key == "makes":
        ok = isinstance(value, list) and all(isinstance(v, str) and FILE_NAME.fullmatch(v) for v in value)
        if not ok or len(set(value)) != len(value):
            return ["makes: a list of distinct file names the step saves in its output folder, e.g. [\"notes.md\"]"]
        return []
    if key == "announce":
        return [] if isinstance(value, str) and EVENT.fullmatch(value) else [f"announce: `{value}` is not an event name (source.what)"]
    if key == "exits":
        if not isinstance(value, dict):
            return ["exits: maps each outcome to the step it leads to"]
        found = []
        if kind == "human":  # a script's words are its block's (`_step_problems`)
            found = [f"exits: `{o}` is not an outcome ({', '.join(catalog.human_outcomes)})" for o in value
                     if o not in catalog.human_outcomes]
        if kind == "agent":
            found = [f"exits: `{o}` is not `ok`: an agent step has one way on" for o in value if o != "ok"]
        if step_ids is not None:
            found += [f"exits.{o}: `{t}` is not a step of this process (or next, end)" for o, t in value.items()
                      if t not in EXIT_TARGETS and t not in step_ids]
        return found
    if key == "resume":  # which step it may name: `resume_problems`
        return [] if is_step_ref(value) else ["resume: the id of the earlier agent step whose session it continues"]
    if key in HOOK_PHASES:
        return hook_problems(key, value)
    if key == "flow":
        return [] if isinstance(value, str) and ID.fullmatch(value) else ["flow: a flow's id"]
    if key == "on_fail":
        if value in ON_FAIL_WORDS:
            return []
        if not isinstance(value, dict) or set(value) - {"back_to", "retries"} or "back_to" not in value:
            return ["on_fail: `stop`, `continue`, or {\"back_to\": an earlier step}"]
        found = []  # `retries` is no longer read (RETIRED_SETTINGS)
        if step_ids is not None and value["back_to"] not in step_ids:
            found.append(f"on_fail.back_to: `{value.get('back_to')}` is not an earlier step")
        return found
    return []


ANY = "any"  # `requires: {"any": [...]}`: alternatives, any one of which meets it


def requirement_ways(value: Any) -> list[dict[str, Any]]:
    """The ways a `requires` is met: its one {step: outcome(s)}, or each of its `any` alternatives."""
    if isinstance(value, dict) and set(value) == {ANY} and isinstance(value[ANY], list):
        return [w for w in value[ANY] if isinstance(w, dict)]
    return [value] if isinstance(value, dict) else []


def requirement_of(ways: list[dict[str, Any]]) -> dict[str, Any]:
    """A `requires` written from its ways: the one form for a single way, `any` for several."""
    return ways[0] if len(ways) == 1 else {ANY: ways}


def rename_requirement(value: Any, to: Callable[[str], str]) -> Any:
    """`value` with each step it names renamed by `to`, in its own form; not a requirement, as it is."""
    ways = requirement_ways(value)
    return requirement_of([{to(k): v for k, v in w.items()} for w in ways]) if ways else value


def both_requirements(first: Any, then: Any) -> Any:
    """A requirement met when `first` and `then` both are: each way of one with each way of the other."""
    if not requirement_ways(first):
        return then
    return requirement_of([{**a, **b} for a in requirement_ways(first) for b in requirement_ways(then)])


def requires_problems(value: Any, catalog: Catalog, earlier: list[str],
                      outcomes_of: dict[str, list[str]] | None = None) -> list[str]:
    """`requires`: {an earlier step's id: the outcome, or a list of outcomes, it must have ended with}: a person's
    decision at a human step, or a word a script step reports (its block's `outcomes`). `{"any": [{...}, {...}]}` is
    met by any one of them. The flow checks it when the step starts, in the run's own record of who decided what and
    what each step reported: no file to tick or to edit. `outcomes_of`: what each earlier step can end with (checked
    where the steps' blocks are known)."""
    shape = ["requires: {\"approve\": \"approved\"}, or {\"any\": [{...}, {...}]}: earlier steps and the outcomes "
             "they must have"]
    if not isinstance(value, dict) or not value:
        return shape
    if ANY in value and (set(value) != {ANY} or not isinstance(value[ANY], list) or not value[ANY]
                         or not all(isinstance(w, dict) and w for w in value[ANY])):
        return ["requires.any: a list of one or more {step: outcome} alternatives"]
    found = []
    for way in requirement_ways(value):
        for step_id, wanted in way.items():
            if step_id not in earlier:
                found.append(f"requires: `{step_id}` is not an earlier step")
                continue
            options = [wanted] if isinstance(wanted, str) else wanted
            can = None if outcomes_of is None else outcomes_of.get(step_id, [])
            if not isinstance(options, list) or not options or not all(isinstance(o, str) for o in options):
                found.append(f"requires.{step_id}: one or more outcomes")
            elif can is not None and not all(o in can for o in options):
                found.append(f"requires.{step_id}: one or more of {', '.join(can) or 'none: it reports none'}")
    return found


def hook_problems(phase: str, value: Any) -> list[str]:
    """`before` / `after`: a list of actions, each a shell command (`run`) or a repo script (`script`, `args`), with an
    optional `name`, `blocking` (default true: a failure fails the step) and `timeout_seconds` (none by default: it runs until it
    ends)."""
    if not isinstance(value, list):
        return [f"{phase}: a list of actions, each {{\"run\": \"a command\"}} or {{\"script\": \"path/in/repo\"}}"]
    found = []
    for i, hook in enumerate(value):
        at = f"{phase}[{i}]"
        if not isinstance(hook, dict):
            found.append(f"{at}: must be an object")
            continue
        found += [f"{at}: unknown key `{k}` (known: {', '.join(sorted(HOOK_KEYS))})" for k in sorted(set(hook) - HOOK_KEYS)]
        if ("run" in hook) == ("script" in hook):
            found.append(f"{at}: has exactly one of `run` (a command) or `script` (a file in the repo)")
        if "run" in hook and not (isinstance(hook["run"], str) and hook["run"].strip()):
            found.append(f"{at}.run: must be a command line")
        if "script" in hook:
            path = hook["script"]
            if not isinstance(path, str) or not path.strip() or path.startswith("/") or ".." in Path(path).parts:
                found.append(f"{at}.script: a path inside the repo, e.g. scripts/check.sh")
        if "args" in hook and ("script" not in hook or not _strs(hook["args"])):
            found.append(f"{at}.args: a list of strings, for a `script`")
        if "name" in hook and not (isinstance(hook["name"], str) and hook["name"].strip()):
            found.append(f"{at}.name: must be text")
        if "blocking" in hook and not isinstance(hook["blocking"], bool):
            found.append(f"{at}.blocking: must be true or false")
        if "timeout_seconds" in hook and (not isinstance(hook["timeout_seconds"], int)
                                          or isinstance(hook["timeout_seconds"], bool) or hook["timeout_seconds"] < 1):
            found.append(f"{at}.timeout_seconds: a whole number of at least 1")
    return found


def cron_problem(cron: Any) -> str | None:
    """None when `cron` is five numeric fields (minute hour day month weekday) of *, n, a-b, */n, a-b/n, lists."""
    if not isinstance(cron, str):
        return "a schedule is a cron line"
    parts = cron.split()
    if len(parts) != 5:
        return f"`{cron}`: a cron line has 5 fields (minute hour day month weekday)"
    for part, (low, high), name in zip(parts, CRON_RANGES, ("minute", "hour", "day", "month", "weekday")):
        for item in part.split(","):
            base, _, step = item.partition("/")
            if step and (not step.isdigit() or int(step) < 1):
                return f"`{cron}`: {name} step `{step}` must be a positive number"
            if base == "*":
                continue
            low_s, _, high_s = base.partition("-")
            if not low_s.isdigit() or (high_s and not high_s.isdigit()):
                return f"`{cron}`: {name} `{item}` must be numbers"
            a, b = int(low_s), int(high_s or low_s)
            if not (low <= a <= b <= high):
                return f"`{cron}`: {name} `{item}` is outside {low}-{high}"
    return None


def input_shape_problems(value: Any) -> list[str]:
    """`inputs`: {name: an input}. An input is plain text, or exactly one of {"from": an earlier step, "file": a file
    it makes}, {"template": a name}, {"source": a name}, {"path": a repo path}, {"data": a name of the run's data,
    "default": text when the run has none}, {"decision": an earlier human step}. Shape only: that a step is earlier,
    and human, is `input_problems`'s."""
    if not isinstance(value, dict):
        return ['inputs: {name: input}, e.g. {"notes": {"from": "write", "file": "notes.md"}}']
    found = []
    for name, given in value.items():
        if not INPUT.fullmatch(name):
            found.append(f"inputs.{name}: a name is lowercase letters, digits and _")
        elif isinstance(given, str):
            continue
        elif not isinstance(given, dict) or len(set(given) & set(INPUT_KINDS)) != 1:
            found.append(f"inputs.{name}: plain text, or one of " + ", ".join(f"`{k}`" for k in INPUT_KINDS))
        elif "from" in given:
            if set(given) != {"from", "file"} or not all(isinstance(v, str) for v in given.values()) \
                    or not is_step_ref(given["from"]):
                found.append(f"inputs.{name}: a file from an earlier step is {{\"from\": step, \"file\": name}}")
            elif not FILE_NAME.fullmatch(given["file"]):
                found.append(f"inputs.{name}: `{given['file']}` is not a file name")
        elif "decision" in given:
            if set(given) != {"decision"} or not is_step_ref(given["decision"]):
                found.append(f"inputs.{name}: a person's decision is {{\"decision\": an earlier human step's id}}")
        elif "data" in given:
            if not (set(given) <= {"data", "default"} and all(isinstance(v, str) for v in given.values())
                    and INPUT.fullmatch(given["data"])):
                found.append(f"inputs.{name}: the run's data is {{\"data\": a name, \"default\": text when it has "
                             "none}")
        elif len(given) != 1 or not isinstance(next(iter(given.values())), str):
            found.append(f"inputs.{name}: {{\"{next(iter(set(given) & set(INPUT_KINDS)))}\": text}}")
        elif "path" in given:
            rel = Path(given["path"])
            if not given["path"].strip() or rel.is_absolute() or ".." in rel.parts:
                found.append(f"inputs.{name}: `{given['path']}` must be a path inside the repo")
    return found


VIEW_GROUPS = {"change": "The change", "code": "The code", "judgement": "Judgement and money"}
DETAIL = ("short", "everything")
REVIEW_KEYS = ("set", "views", "files", "detail", "form")


def review_shape_problems(value: Any, catalog: Catalog, where: str = "review") -> list[str]:
    """A decision's `review` (or .factory.toml [review], without files): a starting set, views, kept files shown in
    full, how much, and a form (a template's name)."""
    if not isinstance(value, dict):
        return [f"{where}: a table of {', '.join(REVIEW_KEYS)}"]
    found = [f"{where}.{k}: unknown (known: {', '.join(REVIEW_KEYS)})" for k in value if k not in REVIEW_KEYS]
    if "set" in value and value["set"] not in catalog.review_sets:
        found.append(f"{where}.set: `{value['set']}` is not a starting set ({', '.join(catalog.review_sets)})")
    if "views" in value and not (_strs(value["views"]) and set(value["views"]) <= set(catalog.views)):
        found.append(f"{where}.views: a list of views ({', '.join(catalog.views)})")
    if "detail" in value and value["detail"] not in DETAIL:
        found.append(f"{where}.detail: {' or '.join(DETAIL)}")
    if "form" in value and not (isinstance(value["form"], str) and value["form"]):
        found.append(f"{where}.form: a template's name")
    files = value.get("files", [])
    if not (isinstance(files, list) and all(isinstance(f, dict) and set(f) == {"from", "file"}
                                            and all(isinstance(v, str) and v for v in f.values()) for f in files)):
        found.append(f'{where}.files: a list of {{"from": step, "file": name}}')
    return found


def effective_review(project: "Project", entry: dict[str, Any]) -> dict[str, Any]:
    """What a decision shows: its `review`, over .factory.toml [review], over the Quick look set. The set gives the
    views and how much unless they are given."""
    own, base = dict(entry.get("review") or {}), project.cfg.review
    sid = own.get("set") or base.set or "quick"
    rset = project.catalog.review_sets.get(sid) or {"name": sid, "views": [], "detail": "short"}
    views = own.get("views") or (base.views if not own.get("set") and base.views else None) or rset["views"]
    order = list(project.catalog.views)
    return {"set": sid, "set_name": rset["name"],
            "views": sorted(dict.fromkeys(v for v in views if v in project.catalog.views), key=order.index),
            "detail": own.get("detail") or (base.detail if not own.get("set") else "") or rset["detail"],
            "files": list(own.get("files") or []), "form": own.get("form") or base.form}


def input_problems(process: dict[str, Any], project: "Project") -> list[str]:
    """What the shape check can't see: a `from` names an earlier step that makes that file, a template resolves, a
    source exists, and every input a block takes is given; a decision's files and form likewise."""
    from . import sources, templates

    found: list[str] = []
    made: dict[str, list[str]] = {}  # earlier steps' files, in run order
    decidable: set[str] = set()  # earlier human steps: where a person's decision can be read
    reports: dict[str, list[str]] = {}  # earlier steps a `requires` can read: a person's decisions, a script's words
    scripts: dict[str, bool] = {}  # earlier steps: whether each is a script
    names = set(templates.available(project.dir))
    order = [s for s in _all_steps(process) if isinstance(s.get("id"), str)]
    ids, side = [s["id"] for s in order], {s["id"] for s in order if s.get("side") is True}
    for step in _all_steps(process):
        block = project.blocks.get(step.get("block", ""))
        if block is None or "steps" in step:
            continue
        values = resolve(step, block, project.catalog)
        before = set(preceding(ids, side, step["id"])) if step.get("id") in ids else set(made)
        given = values.get("inputs", ({}, ""))[0]
        label = f"step `{step.get('id')}`"
        required = step.get("requires")
        if isinstance(required, dict):
            ways = requirement_ways(required)
            found += [f"{label}: requires: `{sid}` is not an earlier human step, nor one that reports an outcome"
                      for sid in dict.fromkeys(k for w in ways for k in w) if sid not in reports]
            for way in ways:
                for sid, wanted in way.items():
                    options = [wanted] if isinstance(wanted, str) else wanted
                    if sid in reports and isinstance(options, list) and not all(o in reports[sid] for o in options):
                        found.append(f"{label}: requires.{sid}: one or more of "
                                     f"{', '.join(reports[sid]) or 'none: it reports none'}")
        if isinstance(given, dict):
            for name, item in given.items():
                if not isinstance(item, dict):
                    continue
                if "from" in item and isinstance(item.get("file"), str):
                    if item["from"] not in made:
                        found.append(f"{label}: inputs.{name}: `{item['from']}` is not an earlier step")
                    elif item["from"] not in before:
                        found.append(f"{label}: inputs.{name}: `{item['from']}` is a side step off this step's path: "
                                     "it may not have run")
                    elif item["file"] not in made[item["from"]]:
                        found.append(f"{label}: inputs.{name}: step `{item['from']}` doesn't make "
                                     f"`{item['file']}` (its `makes`: {', '.join(made[item['from']]) or 'none'})")
                elif "template" in item and item["template"] not in names:
                    found.append(f"{label}: inputs.{name}: no template `{item['template']}` (the factory's, or "
                                 f"{project.cfg.sdlc.dir}/templates/)")
                elif "source" in item and item["source"] not in sources.SOURCES:
                    found.append(f"{label}: inputs.{name}: no source `{item['source']}` "
                                 f"(known: {', '.join(sources.SOURCES)})")
                elif "decision" in item and isinstance(item["decision"], str) and item["decision"] not in decidable:
                    found.append(f"{label}: inputs.{name}: `{item['decision']}` is not an earlier human step")
            missing = [t for t in block.takes if t not in given]
            if missing:
                found.append(f"{label}: block `{block.ref}` takes inputs " + ", ".join(f"`{m}`" for m in missing))
        review = values.get("review", (None, ""))[0]
        if isinstance(review, dict):
            for f in review.get("files", []) if isinstance(review.get("files"), list) else []:
                if not isinstance(f, dict) or not isinstance(f.get("file"), str):
                    continue
                if f.get("from") not in made:
                    found.append(f"{label}: review.files: `{f.get('from')}` is not an earlier step")
                elif f["from"] not in before:
                    found.append(f"{label}: review.files: `{f['from']}` is a side step off this step's path: it may "
                                 "not have run")
                elif f["file"] not in made[f["from"]]:
                    found.append(f"{label}: review.files: step `{f['from']}` doesn't make `{f['file']}`")
            if isinstance(review.get("form"), str) and review["form"] not in names:
                found.append(f"{label}: review.form: no template `{review['form']}`")
        rule = values.get("preapproved", (None, ""))[0]
        if isinstance(rule, dict) and "data" not in rule and isinstance(rule.get("if_kept"), dict):
            source = rule["if_kept"].get("from")
            if scripts.get(source) is not True:  # with no run data, only a rule a command applied may pass it
                found.append(f"{label}: preapproved: with no `data`, `if_kept.from` names an earlier script step "
                             f"(`{source}` is not one)")
        if isinstance(step.get("id"), str):
            scripts[step["id"]] = block.kind == "script"
            makes = values.get("makes", ([], ""))[0]
            made[step["id"]] = list(makes) if isinstance(makes, list) else []
            if block.kind == "human":
                decidable.add(step["id"])
                reports[step["id"]] = list(project.catalog.human_outcomes)
            elif block.kind == "script" and block.outcomes:
                reports[step["id"]] = list(block.outcomes)
    steps = process.get("steps")
    return found + step_input_problems(steps if isinstance(steps, list) else [], project)


def step_input_problems(steps: list[Any], project: Project) -> list[str]:
    """An input that names a step (the block's `step_inputs`) names an earlier one, of the flow that holds the step.
    `check` refuses the flow and `starts.check` the run: else it is found only after the paid steps before it."""
    from . import callflow

    found: list[str] = []
    seen: set[str] = set()
    for step in _all_steps({"steps": steps}):
        block = project.blocks.get(step.get("block", ""))
        given = resolve(step, block, project.catalog).get("inputs", ({}, ""))[0] if block and "steps" not in step else {}
        for name in block.step_inputs if block and isinstance(given, dict) else ():
            if name in given and callflow.sibling(str(step.get("id")), str(given[name])) not in seen:
                found.append(f"step `{step.get('id')}`: inputs.{name}: `{given[name]}` is not an earlier step")
        seen.add(str(step.get("id")))
    return found


def emitted(process: dict[str, Any], blocks: dict[str, Block]) -> set[str]:
    """Events a process may emit: what its scripts announce (the step's, else its block's default)."""
    found: set[str] = set()
    for step in _all_steps(process):
        block = blocks.get(step.get("block", ""))
        if block and block.kind == "script":
            event = step.get("announce", block.defaults.get("announce"))
            if isinstance(event, str):
                found.add(event)
    return found


def _all_steps(process: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for step in process.get("steps", []) if isinstance(process.get("steps"), list) else []:
        if isinstance(step, dict):
            out.append(step)
            if isinstance(step.get("steps"), list):
                out += [s for s in step["steps"] if isinstance(s, dict)]
    return out


def process_steps(project: "Project", pid: str, process: dict[str, Any]) -> dict[str, Any]:
    """`process` with its calls expanded: what a reader of a flow's steps reads."""
    from . import callflow

    return {**process, "steps": callflow.expand(project, pid, process).steps}


IDLE = "idle"  # a step's word that its flow has nothing to do


def trigger_read(project: "Project", pid: str) -> dict[str, Any] | None:
    """The step a flow decides at its trigger with, or None. A flow decides at its trigger when its first step needs
    no checkout and routes `idle` to the end (a script block that may report it): when an event or a schedule asks for
    the flow, the engine runs that step's own commands first (flow.read_at_trigger), and `idle` starts no run at all, with
    no record and no worktree. Any other answer (work, another word, a command that failed) records the run as any
    start does, and the step runs in it again. A person's start always records its run. `factory sdlc check` names
    each flow it holds for. The one statement of the rule."""
    process = project.processes.get(pid)
    steps = process_steps(project, pid, process)["steps"] if process else []
    first = steps[0] if steps else None
    if not isinstance(first, dict) or "steps" in first:
        return None
    block = project.blocks.get(str(first.get("block", "")))
    if block is None or block.kind != "script" or block.checkout or IDLE not in block.outcomes:
        return None
    return first if (first.get("exits") or {}).get(IDLE) == "end" else None


def needed_settings(project: "Project", pid: str) -> tuple[str, ...]:
    """The project settings the blocks of a flow's steps need (its calls included), each once, in step order."""
    steps = _all_steps(process_steps(project, pid, project.processes.get(pid, {})))
    return tuple(dict.fromkeys(need for step in steps if (block := project.blocks.get(step.get("block", "")))
                               for need in block.needs))


def is_step_ref(value: Any) -> bool:
    """The one test of a step reference (a step's id, `back_to`, `exits`, `requires`, `inputs.decision`,
    `inputs.from`): an authored id, or an expanded one (ids joined by callflow.SEP). That an author never writes a
    dot is process_problems' raw-id check below, not this test's."""
    return isinstance(value, str) and all(ID.fullmatch(part) for part in value.split("."))


def step_face(block: Block, value: Mapping[str, Any]) -> str:
    """How a step is drawn and counted (flow._entry, flowlib.shape: one owner): `production` for a step that touches
    production, including a deploy aimed at it; `gate` for a person's decision; else the block's kind."""
    production = block.touches == PRODUCTION or (
        block.touches == "deploy" and (value.get("env") or "production") == "production")
    return "production" if production else {"human": "gate"}.get(block.kind, block.kind)


def process_problems(process: Any, project: Project, known_events: set[str], pid: str = "") -> list[str]:
    """Every problem with one process definition (the factory's meaning; the runtime checks execution); `pid` is its
    id, for the calls it makes."""
    if not isinstance(process, dict):
        return ["must be an object"]
    cat, problems = project.catalog, []
    problems += [f"unknown key `{k}` (known: {', '.join(sorted(PROCESS_KEYS))})" for k in sorted(set(process) - PROCESS_KEYS)]
    problems += [f"unknown key `{k}`: a step's stage is its own `stage`, and its kind is its block's"
                 for k in ("stages",) if k in process]
    if not isinstance(process.get("name"), str) or not process["name"].strip():
        problems.append("`name` is required")
    if "department" in process:
        from . import org as org_mod

        known = [d.id for d in org_mod.load().departments]
        if process["department"] not in known:
            problems.append(f"department: one of the org's ({', '.join(known)})")
    runs_in = process.get("runs_in", [])
    if "runs_in" in process and (not _strs(runs_in) or not runs_in):
        problems.append(f"`runs_in` lists where it may run ({', '.join(cat.executors)}), or is left out for the project's default")
        runs_in = []
    problems += [f"runs_in: unknown executor `{x}`" for x in runs_in if x not in cat.executors]
    runs_in = list(runs_in) or list(project.cfg.sdlc.runs_in)  # a flow that says nothing runs where the project says
    if not runs_in:
        problems.append("no executor can run this flow: its `runs_in` is empty and [sdlc] runs_in gives no default")
    problems += _trigger_problems(process.get("triggers"), known_events, project.cfg)
    if not isinstance(process.get("parallel", False), bool):
        problems.append("`parallel` is true or false: whether a run may start while another of this flow is open")
    if "starts_at" in process and not (isinstance(process["starts_at"], str) and INPUT.fullmatch(process["starts_at"])):
        problems.append("`starts_at` names the run data that holds the branch its worktree starts at, e.g. \"branch\"")
    if not isinstance(process.get("simple", False), bool):
        problems.append("`simple` is true or false: whether a simple task may take this flow besides its kind's own")
    coalesce = process.get("coalesce", False)
    triggers = [t for t in process.get("triggers") or [] if isinstance(t, dict)]
    if not isinstance(coalesce, bool):
        problems.append("`coalesce` is true or false: one run at a time, and a start meanwhile makes it run once more")
    elif coalesce and (any("on" in t for t in triggers) or not any("schedule" in t for t in triggers)):
        problems.append("a `coalesce` flow runs on the project (no `on`) and has a `schedule` trigger: "
                        "pausing it is how the flow is turned off")
    limits = process.get("limits", {})
    if not isinstance(limits, dict):
        problems.append("`limits` must be an object")
    else:
        problems += [f"limits: unknown `{k}`" for k in sorted(set(limits) - LIMIT_KEYS)]
        usd = limits.get("budget_usd")
        if "budget_usd" in limits and (not isinstance(usd, (int, float)) or isinstance(usd, bool) or usd <= 0):
            problems.append("limits.budget_usd: dollars a run may spend, more than 0")
    steps = process.get("steps")
    if not isinstance(steps, list) or not steps:
        return problems + ["`steps` must be a non-empty list"]
    problems += [f"step id `{s.get('id')}`: letters, digits and dashes only" for s in _all_steps(process)
                 if "." in str(s.get("id", ""))]
    from . import callflow

    made = callflow.expand(project, pid, process)
    problems += made.problems
    problems += _stage_problems(steps)  # the caller's own stages
    process = {**process, "steps": made.steps}
    steps = made.steps
    if coalesce is True and any((b := project.blocks.get(str(s.get("block")))) and b.kind == "human"
                                for s in _all_steps(process)):
        problems.append("a `coalesce` flow has no human step: it runs one at a time and never waits for an answer")
    all_ids = [s.get("id") for s in _all_steps(process)]
    top_ids = [s.get("id") for s in steps if isinstance(s, dict)]
    problems += [f"step id `{i}` is used twice" for i in sorted({i for i in all_ids if isinstance(i, str) and all_ids.count(i) > 1})]
    earlier: list[str] = []
    for step in steps:
        problems += _step_problems(step, project, runs_in, earlier, top_ids, inside=False)
        if isinstance(step, dict) and isinstance(step.get("id"), str):
            earlier.append(step["id"])
    problems += input_problems(process, project)
    problems += production_problems(process, project)
    problems += gate_problems(process, project)
    left = [s.get("id") for s in made.left_out]
    for step in made.left_out:  # a side step left out is still checked for what it says, if not for what it reaches
        problems += _step_problems(step, project, runs_in, [*all_ids, *left], None, inside=False)
    problems += lap_problems(steps, project)
    problems += resume_problems(process, project)
    return problems


def resume_problems(process: dict[str, Any], project: Project) -> list[str]:
    """`resume` and the answer that leads to it: a step that continues an earlier agent step's session is that step
    again, entered only by its route, and says where the run goes on; `exits.revise` leads to such a step."""
    found: list[str] = []
    agents: dict[Any, Any] = {}  # earlier agent steps: their block
    every = _all_steps(process)
    resuming = {s.get("id") for s in every if "resume" in s}
    for step in every:
        block = project.blocks.get(step.get("block", "")) if isinstance(step.get("block"), str) else None
        kind, label = block.kind if block else "", f"step `{step.get('id')}`"
        if kind == "agent" and "resume" in step and is_step_ref(step["resume"]):
            named = step["resume"]
            if named not in agents:
                found.append(f"{label}: resume: `{named}` is not an earlier agent step")
            elif agents[named] != step.get("block"):
                found.append(f"{label}: resume: `{named}` runs block `{agents[named]}`, and this step "
                             f"`{step.get('block')}`: it is that step again, so the block is the same")
            if step.get("side") is not True:
                found.append(f"{label}: resume: only an answer or a failure leads to it: set `side: true`")
            if not (isinstance(step.get("exits"), dict) and step["exits"].get("ok")):
                found.append(f"{label}: resume: say where the run goes on when it is done: `exits.ok`")
        if kind == "human" and isinstance(step.get("exits"), dict) and "revise" in step["exits"] \
                and step["exits"]["revise"] not in resuming:
            found.append(f"{label}: exits.revise: `{step['exits']['revise']}` is not a step that resumes another "
                         "(`resume`): a revision is the work's own author, again")
        if kind == "agent":
            agents[step.get("id")] = step.get("block")
    return found


def following(ids: Sequence[Any], side: Container[Any], at: Any) -> Any:
    """The step a pass at `at` falls through to (None: the end): the next in the list, past every side step when `at`
    is on the normal pass. A side step is entered only by a route (`exits`, `on_fail.back_to`), or by a pass of the
    side step before it: side steps in a row are one side path. The one owner of "the next step" (flow._following,
    lap_problems, the plan)."""
    i = ids.index(at) + 1
    if at not in side:
        while i < len(ids) and ids[i] in side:
            i += 1
    return ids[i] if i < len(ids) else None


def preceding(ids: Sequence[Any], side: Container[Any], at: Any) -> list[Any]:
    """The earlier steps of `at`, in list order: the normal steps listed before it. A side step is entered only by a
    route, so it is never one of them for a step of the normal pass; for a side step `at`, its own side path (the side
    steps in a row before it) counts, and the normal steps listed before that path. The counterpart of `following`,
    and the one owner of "which earlier steps' files a step may take" (input_problems, the Desk's file pickers)."""
    i = ids.index(at)
    if at not in side:
        return [x for x in ids[:i] if x not in side]
    start = i
    while start and ids[start - 1] in side:
        start -= 1
    return [x for x in ids[:start] if x not in side] + list(ids[start:i])


def lap_problems(steps: list[Any], project: Project) -> list[str]:
    """A lap nothing bounds: steps that lead back round to themselves when each passes (an agent's or a script's next
    step, or its `exits.ok`), with no person in it (a human step that always asks and is never skipped). A failure's
    way back is bounded (it runs through an agent step, whose return with nothing changed asks a person, or a person:
    `back_problems`) and a person's answer is theirs; a pass is
    neither, so such a lap would run, and pay, without end. Any other step (a person who may not be asked, a call)
    passes on. Only a lap through what #365 added is checked (a side step, an `exits.ok`): a lap of a person's
    own routes (one who may be skipped, or asks until trusted) is the flow's author's, and passed before."""
    order: list[dict[str, Any]] = []
    for step in steps:
        if isinstance(step, dict):
            order += [s for s in step["steps"] if isinstance(s, dict)] if isinstance(step.get("steps"), list) else [step]
    ids = [s.get("id") for s in order]
    side = {s.get("id") for s in order if s.get("side") is True}
    after: dict[Any, Any] = {}  # each step's next step when it passes; a person, or the end, leads nowhere
    jumps: set[Any] = set()  # the steps whose pass is an `exits.ok`: with a side step, the edges #365 added
    for step in order:
        block = project.blocks.get(step.get("block")) if isinstance(step.get("block"), str) else None
        values = {k: v for k, (v, _) in resolve(step, block, project.catalog).items()} \
            if block is not None and block.kind in KIND_SETTINGS else {}
        kind = block.kind if block is not None else ""
        if kind == "human" and values.get("asks", "always") == "always" and not step.get("when"):
            continue  # a person gates the lap
        target = _pass_target(step, project)
        if kind in ("script", "agent") and target != "next":
            jumps.add(step.get("id"))
        if target == "next":
            target = following(ids, side, step.get("id"))
        after[step.get("id")] = None if target == "end" else target
    found, seen = [], set()
    for start in ids:
        path, at = [], start
        while at in after and at not in path:
            path.append(at)
            at = after[at]
        lap = path[path.index(at):] if at in path else []
        if lap and frozenset(lap) not in seen and any(s in side or s in jumps for s in lap):
            seen.add(frozenset(lap))
            found.append(f"steps {' → '.join(f'`{s}`' for s in (*lap, at))} go round when each passes, with no person in "
                         "the lap, so nothing ends it: route one past the others (`exits`), or put a human step that "
                         "always asks in it")
    return found


def back_notes(steps: list[Any], project: Project) -> list[str]:
    """A way back only its causes bound: a step's route to an earlier step (its `on_fail.back_to`, or a word its `exits`
    route) with neither an agent step nor a person's step on the way round. No route counts its tries: a failure whose
    cause came before goes to a person, and an agent step the run comes back to with nothing changed asks a person
    (flow._no_progress). Scripts alone change nothing to tell by, so each time round after the first asks the person
    (flow._scripts_round): said, so the flow's author knows."""
    order: list[dict[str, Any]] = []
    for step in steps:
        if isinstance(step, dict):
            order += [s for s in step["steps"] if isinstance(s, dict)] if isinstance(step.get("steps"), list) else [step]
    ids = [s.get("id") for s in order]

    def kind(step: dict[str, Any]) -> str:
        block = project.blocks.get(step.get("block")) if isinstance(step.get("block"), str) else None
        return block.kind if block is not None else "flow"  # a called flow: its own steps are checked where it is

    found = []
    for at, step in enumerate(order):
        for target in _routes(step):
            if target not in ids or ids.index(target) > at:
                continue
            way = order[ids.index(target):at + 1]
            if not any(kind(s) in ("agent", "human", "flow") for s in way):
                found.append(f"step `{step.get('id')}` goes back to `{target}` with no agent or person's step on the way "
                             "round, so nothing tells a round that works from one that does not: each time round after the first asks you, whatever the "
                             "failure. Put the agent step that fixes it on the way round to let it go on by itself")
    return found


def _routes(step: Mapping[str, Any]) -> list[str]:
    """The steps a step routes to by name: its `exits` targets and its `on_fail.back_to`."""
    exits, on_fail = step.get("exits"), step.get("on_fail")
    found = [t for t in exits.values() if isinstance(t, str) and t not in EXIT_TARGETS] if isinstance(exits, dict) else []
    return found + ([on_fail["back_to"]] if isinstance(on_fail, dict) and isinstance(on_fail.get("back_to"), str) else [])


def _pass_target(step: Mapping[str, Any], project: Project) -> Any:
    """Where a step's pass goes by name: a script's or an agent's `exits.ok`, a person's `exits.approved` (the step's, or its block's
    default); "next" when it falls through (`following`), as every other step's does."""
    block = project.blocks.get(step.get("block")) if isinstance(step.get("block"), str) else None
    if block is None or block.kind not in ("script", "agent", "human"):
        return "next"
    exits = resolve(dict(step), block, project.catalog).get("exits", ({}, ""))[0]
    return exits.get({"script": "ok", "agent": "ok", "human": "approved"}[block.kind], "next") if isinstance(exits, dict) else "next"


def side_pruned(project: Project, steps: list[Any]) -> tuple[list[Any], list[str], list[Any]]:
    """(the steps that run, a note for each side path left out that a step that runs routes to, the steps left out).
    A side path is a run of side steps in a row (`"side": true`; never a parallel group), left out whole for the first
    of: a step on it needs a project setting that is unset; one resumes, or routes to, a step the flow does not have, or routes
    into another side path; its last step's pass has no `exits.ok`/`exits.approved` saying where the path goes (it would
    run onto the normal pass, a merge never pushed, or off the end of the flow, a failure ending the run ok); nothing
    on the normal pass routes to it (said by no note: a patch dropped what routed there). A route to a path left out is
    dropped (a word routed there is a plain failure again, which `on_fail` takes); so is a route a replacing block
    (`[sdlc] replace`) cannot take, because it does not report the word. A route from the normal pass to a step the
    flow never had stays, for `check` to refuse. Pure."""
    tops = [s for s in steps if isinstance(s, dict)]
    paths: list[list[dict[str, Any]]] = []
    for i, step in enumerate(tops):
        if step.get("side") is True and "steps" not in step and isinstance(step.get("id"), str):
            if paths and i and paths[-1][-1] is tops[i - 1]:
                paths[-1].append(step)
            else:
                paths.append([step])
    if not paths:
        return steps, [], []
    every = [x for s in tops for x in (s, *[i for i in s.get("steps") or [] if isinstance(i, dict)])]
    known, ids, side = {s.get("id") for s in every}, [s.get("id") for s in tops], {s["id"] for p in paths for s in p}
    notes: list[str] = []
    into: dict[Any, list[str]] = {}  # a side step: the routes from the normal pass that take the run to it
    dropped: set[tuple[Any, str]] = set()  # (step, word): a route its replacing block cannot take
    for step in (s for s in every if s.get("id") not in side):
        block, exits = project.blocks.get(step.get("block", "")), step.get("exits")
        for word, target in (exits.items() if isinstance(exits, dict) else ()):
            if not isinstance(target, str):  # a malformed route: `check` says so
                continue
            if target in side and block is not None and block.kind == "script" and word != "ok" \
                    and word not in block.outcomes and step.get("block") in project.replaced:
                dropped.add((step.get("id"), word))
                notes.append(f"step `{step.get('id')}` runs `{block.ref}` in place of `{step.get('block')}`, which "
                             f"does not report `{word}`: its route to side step `{target}` is left out")
            elif target in side:
                into.setdefault(target, []).append(f"`{step.get('id')}` exits.{word} → `{target}`")
        if (back := next(iter(_routes({"on_fail": step.get("on_fail")})), None)) in side:
            into.setdefault(back, [])  # reached by a failure's way back, with no route to drop

    def why(path: list[dict[str, Any]]) -> str:
        mine = [s.get("id") for s in path]
        for s, block in ((s, project.blocks.get(s.get("block", ""))) for s in path):
            for need, got in ((n, config_mod.fact(project.cfg, n)) for n in (block.needs if block else [])):
                if got is not None and not got[0]:
                    return f"side step `{s['id']}` ({block.ref}) needs `{need}` {NEEDS_UNSET} ({got[1]})"
        for s in path:
            if isinstance(s.get("resume"), str) and s["resume"] not in known:
                return f"side step `{s['id']}` resumes `{s['resume']}`, which this flow does not have"
        for s, t in ((s, t) for s in path for t in _routes(s) if t not in known or (t in side and t not in mine)):
            return f"side step `{s['id']}` routes to `{t}`, " + ("a step of another side path" if t in known
                                                                  else "which this flow does not have")
        if _pass_target(path[-1], project) != "next":
            return ""
        nxt, go = following(ids, side, mine[-1]), ": end its side path with a step whose `exits.ok` says where it goes"
        return (f"side step `{mine[-1]}` runs off the end of the flow, so a failure routed to it would end the run ok"
                if nxt is None else f"side step `{mine[-1]}` passes on to `{nxt}`, a step of the normal pass, so a "
                "change it makes would go on unchecked") + go

    dead: set[Any] = set()
    for path in paths:
        mine, reason = [s["id"] for s in path], why(path)
        if reason or not any(i in into for i in mine):
            dead |= set(mine)
            if reason and (came := [r for i in mine for r in into.get(i, [])]):
                notes.append(f"{' and '.join(came)} {'is' if len(came) == 1 else 'are'} left out, and the route"
                             f"{'' if len(came) == 1 else 's'} with it ({reason})")
    out, left = [], [s for s in tops if s.get("id") in dead]
    for step in (copy.deepcopy(s) for s in tops if s.get("id") not in dead):
        for one in (step, *[i for i in step.get("steps") or [] if isinstance(i, dict)]):
            if isinstance(one.get("exits"), dict):
                one["exits"] = {w: t for w, t in one["exits"].items()
                                if not (isinstance(t, str) and t in dead) and (one.get("id"), w) not in dropped}
        out.append(step)
    return out, notes, left


def unmet_needs(project: Project, pid: str) -> list[str]:
    """What a flow's blocks need that the project has not set, one line each: the same check `factory sdlc check` makes of a
    flow, asked before a run starts, so a project without `[verify] commands` is told so by name, not by a failed step an
    hour in."""
    found: list[str] = []
    for step in _all_steps(process_steps(project, pid, project.processes.get(pid, {}))):
        block = project.blocks.get(step.get("block", ""))
        for need in (block.needs if block else []):
            got = config_mod.fact(project.cfg, need)
            line = f"step `{step.get('id')}` ({step.get('block')}) needs `{need}` set in .factory.toml ({got[1] if got else need})"
            if got is not None and not got[0] and line not in found:
                found.append(line)
    return found


def gate_problems(process: dict[str, Any], project: Project) -> list[str]:
    """A gate nothing requires is decoration. In a flow with a human step, a step that touches a gated resource (the
    catalog's `gated_resources`, e.g. a deploy) comes after it and every way to it `requires` one, or a person's own act
    at the forge (the catalog's `person_acts`: a merge they made by hand): the flow checks it, in the run's own record,
    when the step starts, so a flow that goes back (a failure, a retry) and comes forward again cannot reach it on a
    decision it never got for that work."""
    found: list[str] = []
    decisions: list[str] = []
    acts = set(project.catalog.person_acts)
    for step in _all_steps(process):
        block = project.blocks.get(step.get("block", ""))
        if block is None or "steps" in step:
            continue
        if block.kind == "human":
            decisions.append(str(step.get("id")))
        elif decisions and block.touches in project.catalog.gated_resources and not all(
                set(way) & set(decisions) or any(acts & set([w] if isinstance(w, str) else w) for w in way.values())
                for way in requirement_ways(step.get("requires")) or [{}]):
            one = "" if len(requirement_ways(step.get("requires"))) < 2 else " in one of its ways"
            found.append(f"step `{step.get('id')}`: it touches {block.touches} after the decision at "
                         f"{', '.join(f'`{d}`' for d in decisions)} but requires none of them{one} (nor a person's own "
                         f"act): add `requires` ({{\"{decisions[-1]}\": \"approved\"}})")
    return found


def _needs_after(raw: Mapping[str, Any]) -> list[str]:
    """A block's `needs_after`: one block or a list of them ([] when it is neither)."""
    value = raw.get("needs_after", [])
    value = [value] if isinstance(value, str) else value
    return list(value) if isinstance(value, list) and all(isinstance(v, str) and v for v in value) else []


def landing_problems(project: Project, pid: str) -> list[tuple[str, str]]:
    """A block whose work other blocks take up (`needs_after`: the PR that lands its change, the step that files the
    tasks it kept) has a later step of each. `check` warns of it and `starts.check` refuses the start."""
    steps = list(_all_steps(process_steps(project, pid, project.processes.get(pid, {}))))
    found: list[tuple[str, str]] = []
    for n, step in enumerate(steps):
        block = project.blocks.get(step.get("block", ""))
        for needed in block.needs_after if block else []:
            if any(s.get("block") == needed for s in steps[n + 1:]):
                continue
            name = project.blocks[needed].name if needed in project.blocks else needed
            copy = f"copy the steps of `plugins/factory/sdlc/processes/{pid}.json` into it" if pid in starters() else \
                f"add a step with the block `{needed}` after it"
            found.append((str(step.get("id")), f"step `{step.get('id')}` leaves work for a later step (\"{name}\"), "
                          f"and this flow has none: {copy}"))
    return found


def production_problems(process: dict[str, Any], project: Project) -> list[str]:
    """The production safety rule, as far as a file shows it (the engine checks the rest when the step runs,
    flow.production_refusal): a production step acts on the run's environment, so every trigger of its flow is on an
    environment; and a run no person started (a schedule's, an event's) reaches it only after a person's decision, so
    a flow with such a trigger has a human step that always asks before it."""
    found: list[str] = []
    triggers = [t for t in process.get("triggers", []) if isinstance(t, dict)] \
        if isinstance(process.get("triggers"), list) else []
    unattended = [k for t in triggers for k in ("schedule", "event") if k in t]
    asked = False  # a human step that always asks came before
    for step in _all_steps(process):
        block = project.blocks.get(step.get("block", ""))
        if block is None or "steps" in step:
            continue
        if block.kind == "human":  # one that may be skipped (`when`) asks nobody in some runs
            asks = resolve(step, block, project.catalog).get("asks", ("always", ""))[0]
            asked = asked or (asks == "always" and not step.get("when"))
            continue
        if not block.production:
            continue
        label = f"step `{step.get('id')}`"
        if any(targets.trigger_target(t).key != targets.ENVIRONMENT.key for t in triggers):
            found.append(f"{label}: it changes production (`{block.ref}`), which acts on the run's environment: "
                         f'every trigger of its flow is on one ("on": "environment")')
        if unattended and not asked:
            found.append(f"{label}: it changes production, and a {unattended[0]} can start this flow with no person "
                         "there: put a human step that always asks (e.g. factory:approve) before it")
    return found


def _trigger_problems(triggers: Any, known_events: set[str], cfg: Config | None = None) -> list[str]:
    if not isinstance(triggers, list) or not triggers:
        return ["`triggers` lists what starts it: {\"event\": …}, {\"schedule\": …} or {\"manual\": true}, each "
                "with `on` for what it acts on"]
    found = []
    for n, trigger in enumerate(triggers, 1):
        where = f"triggers[{n}]"
        kinds = set(trigger) & set(TRIGGER_KINDS) if isinstance(trigger, dict) else set()
        if len(kinds) != 1:
            found.append(f"{where}: exactly one of event, schedule, manual")
            continue
        found += [f"{where}: {p}" for p in _on_problems(trigger, cfg)]
        if "event" in trigger:
            event = trigger["event"]
            if event not in known_events:
                found.append(f"{where}: unknown event `{event}` (the catalog's, [sdlc] extra_events, or one a process emits)")
        elif "schedule" in trigger:
            if problem := cron_problem(trigger["schedule"]):
                found.append(f"{where}: {problem}")
            if CHOSEN in trigger and not (isinstance(trigger[CHOSEN], str) and trigger[CHOSEN].strip()):
                found.append(f"{where}: `{CHOSEN}`: why only a person can choose it, in words")
        elif trigger["manual"] is not True:
            found.append(f"{where}: by hand is {{\"manual\": true}}")
    return found


def _on_problems(trigger: dict[str, Any], cfg: Config | None = None) -> list[str]:
    """A trigger's target (`on`, sfactory/targets.py) and its filter: the target's own key, a list of names the
    project has (its kinds in tasks.toml, its environments in [deploy]). A schedule on a target starts one run, so it
    names the one subject it runs on."""
    on = trigger.get("on", targets.PROJECT.key)
    target = targets.BY_KEY.get(on) if isinstance(on, str) else None
    if target is None:
        return [f"`on`: one of {', '.join(targets.KEYS)}"]
    kind = next(k for k in TRIGGER_KINDS if k in trigger)
    allowed = {kind, "on"} | ({target.filter} if target.filter else set()) | ({CHOSEN} if kind == "schedule" else set())
    found = [f"unknown key `{k}`" + (f" (a trigger on {target.key} narrows it with `{target.filter}`)"
                                     if target.filter else "") for k in sorted(set(trigger) - allowed)]
    if target.filter and target.filter in trigger and not (_strs(trigger[target.filter]) and trigger[target.filter]):
        found.append(f"`{target.filter}`: a list of names")
    elif target.filter and target.filter in trigger and cfg is not None:
        have = target.values(cfg)
        found += [f"`{target.filter}`: `{v}` is not one of the project's ({', '.join(have) or 'none'})"
                  for v in trigger[target.filter] if have is not None and v not in have]
    if kind == "schedule" and target.key != targets.PROJECT.key:
        names = trigger.get(target.filter) if target.filter else None
        if not target.filter_names_subjects or not (isinstance(names, list) and len(names) == 1):
            found.append(f"a schedule on {target.label} runs on one: name it" + (
                f' ({{"on": "{target.key}", "{target.filter}": ["…"]}})' if target.filter_names_subjects
                else f"; {target.label} can't be named by its `{target.filter}`"))
    return found


def stages(steps: list[Any]) -> list[tuple[str, list[str]]]:
    """(stage name, its top-level step ids) in order: a step's `stage` starts a stage that lasts until the next
    one; steps before the first named stage are in a stage named ""."""
    out: list[tuple[str, list[str]]] = []
    for step in steps:
        if not isinstance(step, dict):
            continue
        if isinstance(step.get("stage"), str) or not out:
            out.append((str(step.get("stage", "")), []))
        out[-1][1].append(str(step.get("id")))
    return out


def _stage_problems(steps: list[Any]) -> list[str]:
    found = [f"step `{s.get('id')}`: stage must be a name (text)" for s in steps
             if isinstance(s, dict) and "stage" in s and (not isinstance(s["stage"], str) or not s["stage"].strip())]
    names = [name for name, _ in stages(steps) if name]
    return found + [f"stage `{n}` starts twice: a stage's steps stand together" for n in sorted({n for n in names
                                                                                               if names.count(n) > 1})]


def _step_problems(step: Any, project: Project, runs_in: list[str], earlier: list[str], top_ids: list[Any] | None,
                   inside: bool) -> list[str]:
    """One step's problems. `top_ids` None: a side step left out (side_pruned), checked for what it says, not for the
    steps it routes to or the settings it needs (why it is left out, said by a warning)."""
    if not isinstance(step, dict):
        return ["each step must be an object"]
    sid = step.get("id")
    label = f"step `{sid}`" if isinstance(sid, str) else "a step"
    found = []
    if not is_step_ref(sid):
        found.append("needs an `id`: lowercase letters, digits and dashes")
    if inside and "stage" in step:
        found.append("a step inside a parallel group takes the group's stage")
    if inside and "side" in step:
        found.append("a step inside a parallel group is on its group's path: `side` is for a step of the flow's list")
    elif "side" in step and not isinstance(step["side"], bool):
        found.append(SIDE_SHAPE)
    if "steps" in step:
        if inside:
            found.append("a parallel step can't sit inside another")
        found += [f"unknown key `{k}`" for k in sorted(set(step) - PARALLEL_KEYS - {"side"})]
        if "side" in step:
            found.append(SIDE_GROUP)
        inner = step.get("steps")
        if not isinstance(inner, list) or len(inner) < 2:
            found.append("a parallel step runs two or more `steps`")
            inner = []
        problems = [f"{label}: {p}" for p in found]
        for sub in inner:
            problems += _step_problems(sub, project, runs_in, earlier, top_ids, inside=True)
        return problems
    ref = step.get("block")
    block = project.blocks.get(ref) if isinstance(ref, str) else None
    if block is None:
        return [f"{label}: " + p for p in found + [f"block `{ref}` not found (factory:<id>, repo:<id> or skill:<name>)"]]
    kind = block.kind
    found += [f"unknown key `{k}` (a {kind} step has: {', '.join(sorted(COMMON_KEYS | KIND_SETTINGS[kind]))})"
              for k in sorted(set(step) - COMMON_KEYS - KIND_SETTINGS[kind])]
    if missing := [x for x in runs_in if x not in block.runs_in]:
        found.append(f"block `{ref}` can't run in {', '.join(missing)} (it runs in {', '.join(block.runs_in)})")
    for need in block.needs if top_ids is not None else ():
        got = config_mod.fact(project.cfg, need)
        if got is not None and not got[0]:
            found.append(f"block `{ref}` needs `{need}` {NEEDS_UNSET} ({got[1]})")
    cat = project.catalog
    for key in sorted(set(step) & KIND_SETTINGS.get(kind, frozenset())):
        ids = None if top_ids is None else earlier if key in ("on_fail", "inputs") \
            else [i for i in top_ids if isinstance(i, str)] if key == "exits" else None
        found += _setting_problems(kind, key, step[key], cat, ids)
    if "requires" in step:
        found += requires_problems(step["requires"], cat, earlier)
    if kind == "human" and "trusted_since" in step and resolve(step, block, cat)["asks"][0] != "until-trusted":
        found.append("`trusted_since` belongs only to a step that asks until-trusted (D-7)")
    if "when" in step and not (isinstance(step["when"], str) and INPUT.fullmatch(step["when"])):
        found.append("when: the name of the run's data that must be set for the step to run (e.g. \"hold_releases\")")
    if kind == "script" and isinstance(step.get("exits"), dict):  # a script routes `ok` and what its block reports
        runs = f"`{block.ref}`" + (f" (in place of `{ref}`)" if block.ref != ref else "")  # the block that runs
        found += [f"exits: `{o}` is not `ok` or a word block {runs} reports ({', '.join(block.outcomes) or 'none'})"
                  for o in step["exits"] if o != "ok" and o not in block.outcomes]
    if kind == "script" and not (block.run or block.run_from or block.production) and "announce" not in step \
            and "announce" not in block.defaults:
        found.append("a script with no commands of its own announces an event (`announce`)")
    if kind == "script" and block.touches == "deploy" and "env" not in step and "env" not in block.defaults:
        found.append("a deploy step names its `env`")
    return [f"{label}: {p}" for p in found]


def resolve(step: dict[str, Any], block: Block, catalog: Catalog) -> dict[str, tuple[Any, str]]:
    """Each setting of a step's kind with its value and where it came from: step, block, catalog."""
    out: dict[str, tuple[Any, str]] = {}
    base = catalog.defaults.get(block.kind, {})
    for key in sorted(KIND_SETTINGS[block.kind]):
        if key in step:
            out[key] = (step[key], "step")
        elif key in block.defaults:
            out[key] = (block.defaults[key], "block")
        elif key in base:
            out[key] = (base[key], "catalog")
    return out


def event_cycles(project: Project) -> list[list[str]]:
    """Process chains that start each other through events, round to the first (each cycle once)."""
    starts: dict[str, set[str]] = {}
    for pid, proc in project.processes.items():
        for trigger in proc.get("triggers", []) if isinstance(proc.get("triggers"), list) else []:
            if isinstance(trigger, dict) and isinstance(trigger.get("event"), str):
                starts.setdefault(trigger["event"], set()).add(pid)
    edges = {pid: sorted({q for e in emitted(process_steps(project, pid, proc), project.blocks)
                          for q in starts.get(e, ())})
             for pid, proc in project.processes.items()}
    cycles, seen = [], set()

    def walk(path: list[str]) -> None:
        for nxt in edges.get(path[-1], []):
            if nxt == path[0]:
                key = frozenset(path)
                if key not in seen:
                    seen.add(key)
                    cycles.append(path + [nxt])
            elif nxt not in path and nxt > path[0]:
                walk(path + [nxt])

    for pid in sorted(edges):
        walk([pid])
    return cycles


# Variables the factory used to give a step and no longer does, with what replaced them. A script that still reads one
# gets an empty value and fails at run time ("no task"), on the first run, not before: so `check` names it. Add a row
# when a variable is renamed or removed (a rename shipped on 2026-12-06 broke a project's gate script until its first
# engine run, weeks later).
RETIRED_ENV = {
    "FACTORY_TASK": "FACTORY_SUBJECT, with FACTORY_TARGET set to `task`",
}


def retired_settings(project: Project) -> list[str]:
    """Where a flow or a block still sets what is no longer read (RETIRED_SETTINGS): one warning each, saying what
    decides instead. The flow still loads."""
    def said(key: str) -> str:
        return f"{key} is no longer read ({RETIRED_SETTINGS[key]}): delete it"

    def holds(where: Any, key: str) -> bool:
        head, _, rest = key.partition(".")
        return isinstance(where, dict) and head in where and (not rest or holds(where[head], rest))

    found = []
    for pid, proc in project.processes.items():
        if not isinstance(proc, dict):
            continue
        found += [f"{project.paths[pid]}: {said(k)}" for k in RETIRED_SETTINGS if k.startswith("limits.") and holds(proc, k)]
        for step in _all_steps(proc):
            found += [f"{project.paths[pid]}: step `{step.get('id')}`: {said(k)}" for k in RETIRED_SETTINGS
                      if not k.startswith("limits.") and holds(step, k)]
    for block in project.blocks.values():
        found += [f"{block.path}: {said(k)}" for k in RETIRED_SETTINGS if holds(block.defaults, k)]
    return found


def retired_env(text: str) -> list[str]:
    """The retired variable names `text` (a script or a command line) uses, in the order of RETIRED_ENV."""
    return [name for name in RETIRED_ENV if re.search(rf"\b{name}\b", text)]


ORDERED = re.compile(r"(?<![A-Za-z])Run `([^`]+)`")  # an order to the agent: "Run `X`", never "never run `X`"
_SHELL = (">", "<", "|", "&", ";", "2>")


def command_head(command: str) -> str:
    """What a command runs, without what it runs on: its words up to the first argument (a quoted or `$` value, a
    placeholder in capitals, a redirection), so `factory look --check DESIGN` and `factory look --check "$(…)"` are one
    command. Fewer than two words is no command a check can name (a bare program)."""
    words = []
    for word in command.split():
        if word[0] in "\"'$" or "$(" in word or re.fullmatch(r"[A-Z][A-Z0-9_]*", word) or word.startswith(_SHELL):
            break
        words.append(word)
    return " ".join(words) if len(words) > 1 else ""


def _agent_text(project: "Project", block: Block) -> str:
    """The SKILL.md text of the skill an agent block runs, or "" when it has none here."""
    if block.ref.startswith("skill:"):
        md = block.path
    elif block.ref.startswith("factory:"):
        md = FACTORY_DIR.parent / "skills" / block.skill / "SKILL.md"
    else:
        md = next((project.cfg.root / d / block.skill / "SKILL.md" for d in project.cfg.sdlc.skills_dirs
                   if (project.cfg.root / d / block.skill / "SKILL.md").is_file()), Path())
    return md.read_text() if block.skill and md.is_file() else ""


def agent_runs_its_actions(project: "Project", process: dict[str, Any]) -> list[str]:
    """Engineering rules §7 where a check can tell it: an agent step told (by its instructions or its skill) to run a
    command its own before or after action already runs. Code runs it and hands the agent what it found, so the order
    is work paid for twice."""
    notes = []
    for step in _all_steps(process):
        block = project.blocks.get(step.get("block", ""))
        if block is None or block.kind != "agent":
            continue
        settings = resolve(step, block, project.catalog)
        skill = _agent_text(project, block)
        said = [(text, label) for text, label in ((str(settings.get("instructions", ("", ""))[0] or ""),
                                                   "its instructions"), (skill, f"the skill `{block.skill}`"))
                if text]
        for phase in HOOK_PHASES:
            hooks = settings.get(phase, ([], ""))[0]
            for hook in hooks if isinstance(hooks, list) else []:
                head = command_head(hook.get("run", "")) if isinstance(hook, dict) and isinstance(hook.get("run"), str) else ""
                for text, label in said if head else []:
                    if any(command_head(ordered) == head for ordered in ORDERED.findall(text)):
                        notes.append(f"step `{step.get('id')}`: {label} tells the agent to run `{head}`, which the step's "
                                     f"{phase} action ({hook.get('name', 'unnamed')}) already runs: take the order out, "
                                     "since code runs it and hands the agent what it finds (engineering rules §7)")
    return notes


def check(cfg: Config) -> Report:
    """Validate the project's blocks and processes. Problems name their file."""
    from . import callflow

    project = load(cfg)
    report = project.report
    events = set(project.catalog.events)
    for pid, proc in project.processes.items():
        events |= emitted(process_steps(project, pid, proc), project.blocks)
    said: dict[str, list[str]] = {}  # a side path's note -> the flows it is true of: said once, by the first
    for pid, proc in project.processes.items():
        found = process_problems(proc, project, events, pid)
        left = callflow.expand(project, pid, proc).notes if isinstance(proc, dict) else []
        if pid in project.factory_flows:  # a flow the factory ships to every project: what it needs is asked when it starts
            found = [p for p in found if NEEDS_UNSET not in p]
            left = [n for n in left if NEEDS_UNSET not in n]
        report.errors += [f"{project.paths[pid]}: {p}" for p in found]
        for note in left:
            said.setdefault(note, []).append(pid)
    report.warnings += [f"{project.paths[pids[0]]}: {note}" + (f" (also in {', '.join(pids[1:])})" if pids[1:] else "")
                        for note, pids in said.items()]
    report.warnings += [f"{cfg.root / CONFIG_NAME}: {key} is no longer read ({config_mod.RETIRED_KEYS[key]}): delete it"
                        for key in sorted(cfg.explicit & config_mod.RETIRED_KEYS.keys())]
    report.warnings += retired_settings(project)
    report.errors += [f"{project.paths[pid]}: {p}" for pid, proc in project.processes.items() if isinstance(proc, dict)
                      for p in head_problems(project, process_steps(project, pid, proc))]
    report.warnings += [f"{project.paths[pid]}: {note}" for pid, proc in project.processes.items() if isinstance(proc, dict)
                        for note in agent_runs_its_actions(project, process_steps(project, pid, proc))]
    report.warnings += [f"{project.paths[pid]}: {note}" for pid, proc in project.processes.items() if isinstance(proc, dict)
                        for note in back_notes(process_steps(project, pid, proc)["steps"], project)]
    own = {k: v for k, v in vars(cfg.review).items() if v}
    report.errors += [f"{cfg.root / CONFIG_NAME}: {p}" for p in review_shape_problems(own, project.catalog, "[review]")]
    report.errors += [f"{cfg.root / CONFIG_NAME}: [sdlc] runs_in: unknown executor `{x}` (one of "
                      f"{', '.join(project.catalog.executors)})" for x in cfg.sdlc.runs_in if x not in project.catalog.executors]
    if cfg.review.form:
        from . import templates

        if templates.resolve(project.dir, cfg.review.form) is None:
            report.errors.append(f"{cfg.root / CONFIG_NAME}: [review] form: no template `{cfg.review.form}`")
    for block in project.blocks.values():
        if block.ref.startswith("repo:") and block.kind == "agent" and block.skill and not any(
                (cfg.root / d / block.skill / "SKILL.md").is_file() for d in cfg.sdlc.skills_dirs):
            report.errors.append(f"{block.path}: skill `{block.skill}` not found in {', '.join(cfg.sdlc.skills_dirs)}")
    for pid, proc in project.processes.items():
        for step in _all_steps(process_steps(project, pid, proc)):
            for phase in HOOK_PHASES:
                block = project.blocks.get(step.get("block", ""))
                hooks = step.get(phase, block.defaults.get(phase, []) if block else [])
                for hook in hooks if isinstance(hooks, list) else []:
                    script = hook.get("script") if isinstance(hook, dict) else None
                    where = f"{project.paths[pid]}: step `{step.get('id')}`: {phase}"
                    if isinstance(script, str) and script and not script.startswith("/"):
                        target = cfg.root / script
                        if not target.is_file():
                            report.errors.append(f"{where} script `{script}` not found")
                        elif not os.access(target, os.X_OK):
                            report.errors.append(f"{where} script `{script}` is not executable (chmod +x, and commit "
                                                 "the mode)")
                        else:
                            report.errors += [f"{where} script `{script}` reads ${name}, which the factory no longer "
                                              f"sets: use {RETIRED_ENV[name]}"
                                              for name in retired_env(target.read_text(errors="replace"))]
                    elif isinstance(hook, dict) and isinstance(hook.get("run"), str):
                        report.errors += [f"{where} command reads ${name}, which the factory no longer sets: use "
                                          f"{RETIRED_ENV[name]}" for name in retired_env(hook["run"])]
    for block in project.blocks.values():
        report.errors += [f"{block.path}: a command reads ${name}, which the factory no longer sets: use "
                          f"{RETIRED_ENV[name]}" for command in block.run for name in retired_env(command)]
        if block.run_from and not getattr(cfg, block.run_from, None):
            report.errors.append(f"{block.path}: run_from `{block.run_from}` is not a .factory.toml setting with commands")
        report.errors += [f"{block.path}: `{name}` is not a .factory.toml setting (a block's needs and reads name one: "
                          "`verify`, `ci.gate`, `merge.docs_only`)" for name in (*block.needs, *block.reads)
                          if config_mod.fact(cfg, name) is None]
    from . import bindings, lenses

    def skill_exists(skill: str) -> bool:
        if skill.startswith("factory:"):
            return (FACTORY_DIR.parent / "skills" / skill.removeprefix("factory:") / "SKILL.md").is_file()
        return any((cfg.root / d / skill / "SKILL.md").is_file() for d in cfg.sdlc.skills_dirs)

    report.errors += [f"{cfg.root / CONFIG_NAME}: {p}" for p in lenses.problems(cfg, skill_exists)]
    report.warnings += [f"{CONFIG_NAME}: `{old}` is replaced by `{new}`: every step that names it runs the repo's block"
                        for old, new in project.replaced.items()]
    for pid, proc in project.processes.items():  # a copy of a shipped flow is its owner's: say when the factory's moved on
        base, _, was = str(proc.get("copied_from", "")).partition("@")
        now = flow_hash(base) if was and base in starters() else was
        if now != was:
            report.warnings.append(f"{project.paths[pid]}: copied from the factory's `{base}` ({was}), which has changed since "
                                   f"({now}): `factory sdlc diff` shows what, or patch the shipped flow instead "
                                   "(extends)")
    for pid in project.processes:
        report.warnings += [f"{project.paths[pid]}: {p}; it does not start until then"
                            for _, p in landing_problems(project, pid)]
    for pid, proc in project.processes.items():  # a library flow's department is the library's (flowlib.department)
        library = shipped(pid) if pid in starters() and pid not in project.factory_flows else None
        if library is not None and "department" in proc and proc["department"] != library.get("department"):
            report.warnings.append(f"{project.paths[pid]}: `department` is ignored: the factory's `{pid}` is in "
                                   f"`{library.get('department', 'no department')}`, which a project's change of it "
                                   "can't move")
    report.errors += bindings.problems(cfg, project)
    report.errors += catalog_table_problems(project.catalog, cfg)
    report.errors += [f"{cfg.root / CONFIG_NAME}: {p}" for p in supportsettings.problems(cfg.support)]
    report.errors += [f"{cfg.root / CONFIG_NAME}: support.flows: {kind} names {flow}, which is not a flow of this project"
                      for kind, flow in cfg.support.flows.items() if flow not in project.processes]
    for cycle in event_cycles(project):
        report.warnings.append(f"processes start each other in a loop: {' → '.join(cycle)}; the engine stops a "
                               f"chain at depth {project.catalog.chain_depth}")
    return report


def flow_findings(cfg: Config, pid: str) -> dict[str, list[str]]:
    """What `check` says of one flow, without its path: the lines a flow's page and the API show beside it, so a
    finding is seen where the flow is managed, from the one check."""
    report, path = check(cfg), load(cfg).paths.get(pid)
    prefix = f"{path}: " if path else None
    return {kind: [line.removeprefix(prefix) for line in lines if prefix and line.startswith(prefix)]
            for kind, lines in (("errors", report.errors), ("warnings", report.warnings))}


REVIEW, CI = "review", "ci"  # the roles (catalog [roles]) of the judgments a head is asked about after


def unchecked_heads(entries: list[dict[str, Any]]) -> list[str]:
    """The routes `writer → asker` along which a step that asks a person about the head (`binds: head`) is reached from
    a step that may change the work without the flow's review and then its CI after it (each when the flow has one). A writer is every agent step but the review
    itself: the factory commits whatever an agent step leaves, whatever its block is for. Every route is followed: the
    normal pass, each `exits` target and each `on_fail.back_to`; a route back through the review and CI is fine.
    `entries` are the flow's steps in order, each with its block's `kind`."""
    by = {e["id"]: e for e in entries}
    order = [e["id"] for e in entries]
    reviewed = any(e.get("role") == REVIEW for e in entries)
    checked = any(e.get("role") == CI for e in entries)
    if not (reviewed or checked):
        return []  # no judgment to hold a head to: a flow that has neither asks about the work as it is
    done = 2 if checked else 1  # the phase a head must reach: past the review (when the flow has one), then CI

    def following(sid: str) -> str | None:
        return next((i for i in order[order.index(sid) + 1:] if not by[i].get("side")), None)

    def routes(e: dict[str, Any]) -> list[str]:
        out = [t for t in (e.get("exits") or {}).values() if t in by]
        if isinstance(e.get("on_fail"), dict) and e["on_fail"].get("back_to") in by:
            out.append(e["on_fail"]["back_to"])
        if e.get("kind") != "human" or "approved" not in (e.get("exits") or {}):
            if (e.get("exits") or {}).get("ok") not in by and (nxt := following(e["id"])):
                out.append(nxt)
        return out

    writers = [e["id"] for e in entries if e.get("kind") == "agent" and e.get("role") != REVIEW]
    found: list[str] = []
    for writer in writers:
        seen: set[tuple[str, int]] = set()
        todo = [(t, 0 if reviewed else 1) for t in routes(by[writer])]
        while todo:
            sid, phase = todo.pop()
            e = by[sid]
            if sid in writers:  # a later writer: its own walk says what it reaches
                continue
            if e.get("role") == REVIEW:
                phase = max(phase, 1)
            elif e.get("role") == CI:
                phase = 2 if phase == 1 else phase
            if (sid, phase) in seen:
                continue
            seen.add((sid, phase))
            if e.get("binds") == "head":
                if phase < done and f"{writer} → {sid}" not in found:
                    found.append(f"{writer} → {sid}")
                continue
            todo += [(t, phase) for t in routes(e)]
    return found


def head_problems(project: "Project", process: dict[str, Any]) -> list[str]:
    """`unchecked_heads` on a flow as it runs (its calls expanded), in `check`'s words."""
    entries = [{**s, "kind": block.kind, "role": block.role} for s in _all_steps(process)
               if isinstance(s.get("block"), str) and (block := project.blocks.get(s["block"])) is not None]
    return [f"step `{route.split(' → ')[1]}` asks about a head that step `{route.split(' → ')[0]}` may have changed with "
            "no review and CI after it: an agent step's work is committed, so put it before the review or make it a "
            "script step" for route in unchecked_heads(entries)]


# ----------------------------------------------------------------------------------------------------------- output


def reads(project: Project, block: Block | None) -> list[dict[str, Any]]:
    """What a block takes from the project's `.factory.toml`, for a person to see: each setting it needs (required) or
    reads (used when set) with its value and where it is written. The same for every block of every kind."""
    found = []
    for names, required in (((block.needs if block else []), True), ((block.reads if block else []), False)):
        for name in names:
            got = config_mod.fact(project.cfg, name)
            if got is None:
                continue  # `check` says so; a listing shows what is there
            value, where = got
            found.append({"name": name, "value": config_mod.plain(value), "set": bool(value), "where": where,
                          "required": required})
    return found


def step_rows(project: Project, proc: dict[str, Any], pid: str = "") -> list[dict[str, Any]]:
    """The rows `factory sdlc show` lists: each step's block, its settings and where each came from, the project
    settings it uses, and what the project changed about it (guidance added to the stage, the block it replaced).
    An unknown block gives an empty row (`check` reports it); the runnable plan is `flow.plan`."""
    rows = []
    for step in _all_steps(process_steps(project, pid, proc)):
        ref = step.get("block", "")
        block = project.blocks.get(ref)
        values = resolve(step, block, project.catalog) if block else {}
        rows.append({"id": step.get("id"), "type": block.kind if block else "", "block": step.get("block"),
                     "settings": {k: {"value": v, "from": src} for k, (v, src) in values.items()},
                     "reads": reads(project, block),
                     "guidance": guidance_path(project, block) if block else "",
                     "replaced_by": project.replaced.get(ref, "")})
    return rows


def card(project: Project, ref: str) -> dict[str, Any]:
    """Everything the Desk and the CLI show about a block: what it is, what it needs, and where it is used."""
    block = project.blocks[ref]
    used = [f"{pid}:{s.get('id')}" for pid, proc in project.processes.items()
            for s in _all_steps(process_steps(project, pid, proc)) if s.get("block") == ref]
    return {
        "ref": block.ref, "kind": block.kind, "name": block.name, "does": block.does, "role": block.role,
        "source": str(block.path.relative_to(project.cfg.root) if block.path.is_relative_to(project.cfg.root) else block.path),
        "skill": block.skill, "replaces": project.replaced.get(ref, ""), "guidance": guidance_path(project, block),
        "edits_rules": block.edits_rules, "read_only": block.read_only, "merges_main": block.merges_main,
        "changes_code": block.changes_code,
        "run": block.run or ([f"[{block.run_from}] in .factory.toml"] if block.run_from else []),
        "runs_in": block.runs_in, "needs": block.needs, "reads": block.reads, "touches": block.touches, "takes": block.takes,
        "defaults": {**project.catalog.defaults.get(block.kind, {}), **block.defaults}, "used_by": used,
    }


def _card_text(c: dict[str, Any]) -> str:
    lines = [f"{c['name']}  ({c['kind']}, {c['ref']})", f"  {c['does']}", ""]
    for label, key in (("Role", "role"), ("Source", "source"), ("Skill", "skill"), ("Replaces", "replaces"), ("Guidance", "guidance"), ("Runs", "run"), ("Runs in", "runs_in"),
                       ("Needs", "needs"), ("Reads", "reads"), ("Touches", "touches"), ("Takes", "takes"), ("Defaults", "defaults"),
                       ("Used by", "used_by")):
        value = c[key]
        if isinstance(value, dict):
            value = ", ".join(f"{k} {v}" for k, v in value.items())
        elif isinstance(value, list):
            value = ", ".join(value)
        lines.append(f"  {label + ':':<10} {value or '—'}")
    return "\n".join(lines)


def validate_process(project: Project, pid: str, process: dict[str, Any]) -> list[str]:
    """What is wrong with `process` as the project's `pid`, as `check` would say it; [] when it is valid."""
    if not ID.fullmatch(pid):
        return [f"`{pid}`: a process id is lowercase letters, digits and dashes"]
    events = set(project.catalog.events) | emitted(process_steps(project, pid, process), project.blocks)
    for other, proc in project.processes.items():
        if other != pid:
            events |= emitted(process_steps(project, other, proc), project.blocks)
    return process_problems(process, project, events, pid)


def write_process(project: Project, pid: str, process: dict[str, Any]) -> Path:
    """The one writer of a process file: validated first, then written whole (temp file, then rename)."""
    if problems := validate_process(project, pid, process):
        raise SdlcError(f"{pid}: " + "; ".join(problems))
    folder = project.dir / "processes"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{pid}.json"
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=f".{pid}.", suffix=".json")
    with os.fdopen(fd, "w") as f:
        f.write(json.dumps(process, indent=2) + "\n")
    os.replace(tmp, target)
    return target


def run_data(pairs: list[str]) -> dict[str, str]:
    """`--data NAME=VALUE` pairs: what a session run is given, named as the action's inputs are."""
    data = {}
    for pair in pairs:
        name, sep, value = pair.partition("=")
        if not sep or not INPUT.fullmatch(name):
            raise SdlcError(f"--data takes NAME=VALUE with a lower-case name, not `{pair}`")
        data[name] = value
    return data


def main(argv: list[str], cfg: Config) -> int:
    ap = argparse.ArgumentParser(prog="factory sdlc", description="the project's SDLC: blocks and processes")
    sub = ap.add_subparsers(dest="action", required=True)
    sub.add_parser("check", help="validate the project's blocks and processes")
    sub.add_parser("commands", help="every command every flow runs directly can be found here (a run checks its own flow's)")
    sub.add_parser("blocks", help="every block this project can use").add_argument("--json", action="store_true")
    bp = sub.add_parser("block", help="one block's card")
    bp.add_argument("ref")
    bp.add_argument("--json", action="store_true")
    sp = sub.add_parser("show", help="a process with each step's settings resolved and their source")
    sp.add_argument("process")
    sp.add_argument("--json", action="store_true")
    sp.add_argument("--spend", action="store_true", help="tokens and cost per step, from the usage store and runs")
    sp.add_argument("--since", default="all", help="the spend window: 30d, 24h, 2w, a date or all (default all)")
    rl = sub.add_parser("ruler", help="per flow over a window: each task's time (machine, waiting for a person, in a "
                        "queue), failed runs by class, rework, failed rollouts, each step's time and failures, and the "
                        "settings changes that landed (the engine's /projects/{project}/ruler, from the run log)")
    rl.add_argument("--process", default="", help="one flow only")
    rl.add_argument("--since", default="all", help="the window's start: 7d, 24h, 2w, a date or all (default all)")
    rl.add_argument("--until", default="", help="the window's end: a date (default now)")
    rl.add_argument("--json", action="store_true")
    pp = sub.add_parser("plan", help="a process's steps in the order they run, with how each runs")
    pp.add_argument("process")
    pp.add_argument("--json", action="store_true")
    st = sub.add_parser("set", help="change one setting of one step (validated; --pr: as a PR on the default branch)")
    st.add_argument("process")
    st.add_argument("step")
    st.add_argument("setting", help="KEY=VALUE, e.g. model=sonnet (VALUE as JSON when it parses)")
    st.add_argument("--pr", action="store_true", help="branch off origin's default branch and open a PR")
    dp = sub.add_parser("diff", help="what a change does to the SDLC: settings only, or what runs (F-62)")
    dp.add_argument("base", help="e.g. origin/main")
    dp.add_argument("head", nargs="?", default="HEAD")
    dp.add_argument("--json", action="store_true")
    dp.add_argument("--require", choices=["settings", "runs"], help="exit 1 when the change does more than this")
    ip = sub.add_parser("init", help="set up a flow from the repo's own skills, in order (--pr: as a PR)")
    ip.add_argument("--steps", default="", help="in order, e.g. design-task,review-design:opus,approve,"
                    "implement-feature:opus,factory:skillcheck,verify (skill:model = its own context on that model; "
                    "factory:<id> or repo:<id> = a script block: what code can do is a script, never an agent)")
    ip.add_argument("--process", default="", help="the flow's id (default: the flow the project starts a task with, its "
                    "`task.start` binding or the catalog's)")
    ip.add_argument("--name", default="", help="its name (default from the id)")
    ip.add_argument("--pr", action="store_true", help="branch off origin's default branch and open a PR")
    rp = sub.add_parser("run", help="run a process in this session, step by step (the /factory:run skill drives it)")
    rs = rp.add_subparsers(dest="run_action", required=True)
    r1 = rs.add_parser("start", help="start a run of a process, as merged on the default branch")
    r1.add_argument("process")
    for target in targets.TARGETS:
        if target.data:
            r1.add_argument(f"--{target.data}", default="", help=f"the run is on {target.label}: {target.names}")
    r1.add_argument("--billing", choices=["plan", "billed"], default="plan")
    r1.add_argument("--session", default=os.environ.get("CLAUDE_CODE_SESSION_ID", ""))
    r1.add_argument("--data", action="append", default=[], metavar="NAME=VALUE",
                    help="what the run is given, as an engine run is given an action's inputs ($FACTORY_DATA_<NAME>)")
    for name, help_text in (("next", "what the run does next"), ("status", "the run and its recorded steps"),
                            ("outputs", "what each step left: result, commit, files by kind, kept files"),
                            ("stop", "end the run where it is")):
        rs.add_parser(name, help=help_text).add_argument("run")
    rb = rs.add_parser("begin", help="an agent step starts: its `before` actions run")
    rb.add_argument("run")
    rb.add_argument("step")
    rb.add_argument("--model", default="", help="the conversation's model, for a step that runs in it")
    rb.add_argument("--session", default=os.environ.get("CLAUDE_CODE_SESSION_ID", ""))
    re_ = rs.add_parser("end", help="an agent step ends: its `after` actions run when it is ok; blocked, it waits for a "
                        "person's answer with the step open")
    re_.add_argument("run")
    re_.add_argument("step")
    re_.add_argument("--result", choices=["ok", "failed", "blocked"], required=True)
    re_.add_argument("--question", default="", help="with blocked: the one question only a person can answer")
    rx = rs.add_parser("exec", help="a script step: its commands run, then what it announces")
    rx.add_argument("run")
    rx.add_argument("step")
    ra = rs.add_parser("answer", help="a human step's answer, or `answered` to the question a blocked agent step asks")
    ra.add_argument("run")
    ra.add_argument("step")
    ra.add_argument("outcome")
    ra.add_argument("--note", default="", help="what to change (revise, changes), or a note for later steps with an approval")
    ra.add_argument("--ticked", action="store_true", help="you ticked every box of the decision's form")
    sub.add_parser("starters", help="the factory's ready-made flows")
    np = sub.add_parser("new", help="start a flow from a starter: a copy (--from), or a patch that keeps following it (--extends)")
    np.add_argument("process")
    source = np.add_mutually_exclusive_group(required=True)
    source.add_argument("--from", dest="starter", help="copy a starter: the flow is then yours, and `check` says when the factory's moves on")
    source.add_argument("--extends", help="a flow that patches a shipped one (`factory:<id>`) or another flow of the project: "
                        "change a step or add or drop one with `factory sdlc set`, and every fix of the base still reaches it")
    dp = sub.add_parser("detach", help="turn a flow that extends another into a copy of what it is today")
    dp.add_argument("process")
    tp = sub.add_parser("templates", help="every document template: the factory's, overridden here, or the project's")
    tp.add_argument("--json", action="store_true")
    t1 = sub.add_parser("template", help="one document template: show it, or override the factory's here")
    t1.add_argument("template_action", choices=["show", "override"])
    t1.add_argument("name")
    t1.add_argument("--pr", action="store_true", help="override: as a PR, opened by the engine's settings.change run")
    sub.add_parser("sources", help="the sources a step can be given as an input")
    args = ap.parse_args(argv)
    if args.action == "diff":
        from . import sdlcdiff

        try:
            result = sdlcdiff.diff(cfg, args.base, args.head)
        except ValueError as e:
            print(f"factory sdlc: {e}", file=sys.stderr)
            return 2
        print(json.dumps(result, indent=2, default=str) if args.json else sdlcdiff.text(result))
        if args.require and sdlcdiff.ORDER[result["verdict"]] > sdlcdiff.ORDER[args.require]:
            return 1
        return 0
    if args.action == "ruler":
        return _ruler_main(args, cfg)
    project = load(cfg)
    if args.action in ("plan", "set", "run", "init") or (args.action == "show" and args.spend):
        return _flow_main(args, cfg, project)

    if args.action == "commands":
        from . import runenv

        problems = runenv.preflight(cfg, cfg.root, dict(os.environ))
        for line in problems:
            print(f"error: {line}")
        print(f"{len(problems)} command(s) cannot be found" if problems else "every command every flow runs can be found")
        return 1 if problems else 0
    if args.action == "check":
        report = check(cfg)
        for line in report.errors:
            print(f"error: {line}")
        for line in report.warnings:
            print(f"warning: {line}")
        counts = f"{len(project.processes)} processes, {sum(b.ref.startswith('repo:') for b in project.blocks.values())} own blocks"
        for pid in sorted(project.processes):
            if (read := trigger_read(project, pid)) is not None:
                print(f"decides at its trigger: {pid} (its step `{read['id']}` reads; `{IDLE}` starts no run)")
        if not report.ok:
            print(f"sdlc check FAILED: {len(report.errors)} problems ({counts})", file=sys.stderr)
            return 1
        print(f"sdlc check passed: {counts}")
        return 0
    if args.action == "blocks":
        cards = [card(project, ref) for ref in sorted(project.blocks)]
        if args.json:
            print(json.dumps(cards, indent=2))
        else:
            for c in cards:
                print(f"{c['ref']:<28} {c['kind']:<8} {c['name']}")
        return 0
    if args.action == "block":
        if args.ref not in project.blocks:
            print(f"no block `{args.ref}` (see `factory sdlc blocks`)", file=sys.stderr)
            return 1
        c = card(project, args.ref)
        print(json.dumps(c, indent=2) if args.json else _card_text(c))
        return 0
    if args.action == "show":
        proc = project.processes.get(args.process)
        if proc is None:
            print(f"no process `{args.process}` in {project.dir / 'processes'}", file=sys.stderr)
            return 1
        steps = step_rows(project, proc, args.process)
        if args.json:
            print(json.dumps({"process": args.process, "name": proc.get("name"), "steps": steps}, indent=2))
        else:
            from . import starts

            default = "" if proc.get("runs_in") else " (project default)"
            print(f"{proc.get('name')} ({args.process}), runs in {', '.join(starts.allowed(cfg, proc))}{default}")
            for s in steps:
                settings = ", ".join(f"{k} {v['value']} ({v['from']})" for k, v in s["settings"].items())
                print(f"  {s['id']:<16} {s['type']:<8} {s['block'] or '':<26} {settings}")
                if s["replaced_by"]:
                    print(f"  {'':<16} replaced by {s['replaced_by']}")
                if s["guidance"]:
                    print(f"  {'':<16} guidance {s['guidance']}")
                for r in s["reads"]:
                    shown = r["value"] if r["set"] else "not set" + ("" if r["required"] else ", the default applies")
                    print(f"  {'':<16} reads {r['name']} = {shown}  ({r['where']})")
        return 0
    if args.action == "starters":
        for tid, path in starters().items():
            data, _ = _json(path)
            print(f"{tid:<20} {(data or {}).get('name', '')}: {(data or {}).get('description', '')}")
        return 0
    if args.action in ("templates", "template", "sources"):
        return _templates_main(args, cfg, project)
    if args.action == "detach":
        base = (f"factory:{args.process}" if args.process in project.factory_flows else project.patched.get(args.process, ""))
        if not base:
            print(f"`{args.process}` is a flow of its own: nothing to detach from", file=sys.stderr)
            return 1
        data = dict(project.processes[args.process])
        if base.startswith("factory:") and base.removeprefix("factory:") in starters():
            data["copied_from"] = f"{base.removeprefix('factory:')}@{flow_hash(base.removeprefix('factory:'))}"
        try:
            print(f"wrote {write_process(project, args.process, data)}")
        except SdlcError as e:
            print(e, file=sys.stderr)
            return 1
        return 0
    if args.action == "new" and args.extends:
        base = base_flow(project, args.extends)
        if base is None:
            print(f"`{args.extends}` is not a flow (factory:<id> or a flow of this project)", file=sys.stderr)
            return 1
        if args.process in project.processes and args.process not in project.factory_flows:
            print(f"process `{args.process}` already exists", file=sys.stderr)
            return 1
        try:
            print(f"wrote {write_patch_flow(project, args.process, args.extends, base)}")
        except SdlcError as e:
            print(e, file=sys.stderr)
            return 1
        return 0
    if args.action == "new":
        found = starters()
        if args.starter not in found:
            print(f"no starter `{args.starter}` (see `factory sdlc starters`)", file=sys.stderr)
            return 1
        if args.process in project.processes:
            print(f"process `{args.process}` already exists", file=sys.stderr)
            return 1
        try:
            data = {**shipped(args.starter), "copied_from": f"{args.starter}@{flow_hash(args.starter)}"}
        except SdlcError as e:
            print(e, file=sys.stderr)
            return 1
        try:
            print(f"wrote {write_process(project, args.process, data)}")
        except SdlcError as e:
            print(e, file=sys.stderr)
            return 1
        return 0
    return 2


def _ruler_main(args: argparse.Namespace, cfg: Config) -> int:
    """`ruler`: flow.ruler over the flows as merged on the default branch (as the engine reads them), printed."""
    from . import flow, flowstats
    from .ui import fmt

    try:
        since = flow.since_window(args.since)
        until = flow.since_window(args.until) if args.until else None
    except ValueError as e:
        print(f"factory sdlc ruler: {e}", file=sys.stderr)
        return 2
    try:
        with flow.at_ref(cfg.root, f"origin/{cfg.default_branch}") as project:
            if args.process and args.process not in project.processes:
                print(f"factory sdlc ruler: no flow `{args.process}` on origin/{cfg.default_branch}", file=sys.stderr)
                return 2
            data = flow.ruler(project, cfg.root, since, until, args.process)
    except (flow.FlowError, ValueError) as e:
        print(f"factory sdlc ruler: {e}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(data, indent=1))
        return 0

    def share(value: float | None) -> str:
        return fmt.share(value, 1) if value is not None else fmt.DASH

    def lost_words(of: dict[str, Any], head: str) -> None:
        """A window's or a task's time lost (flowstats.lost_said), when it had machine time."""
        said = flowstats.lost_said([flowstats.Part(**p) for p in of["lost_parts"]], of["machine"], fmt.duration)
        if said:
            print(head + said)

    print(f"{data['project']} · {data['since'][:16]} to {data['until'][:16]}")
    for pid, f in data["flows"].items():
        if not f["runs"]:
            continue
        print(f"\n{f['name']} ({pid}) · {fmt.plural(f['runs'], 'run')}")
        if "error" in f:
            print(f"  not measured: {f['error']}")
            continue
        m = f["median"]
        print(f"  tasks ended {f['tasks_ended']} of {len(f['tasks'])} · median elapsed {fmt.duration(m['seconds'])}: "
              f"machine {fmt.duration(m['machine'])}, waiting for a person {fmt.duration(m['person'])}, "
              f"in a queue {fmt.duration(m['queue'])}")
        classes = ", ".join(f"{k} {v}" for k, v in sorted(f["classes"].items(), key=lambda kv: (-kv[1], kv[0])))
        print(f"  runs failed {f['runs_failed']} of {f['runs_ended']} ({share(f['failed_share'])})"
              + (f" · by class: {classes}" if classes else "")
              + f" · stopped by a person mid-session {f['sessions_stopped']}")
        print(f"  machine time on repeated steps {share(f['repeated_share'])} · landings {f['landings']}, "
              f"rollout failed {f['rollouts_failed']} ({share(f['rollout_failed_share'])})")
        lost_words(f, "  time lost: ")
        for t in f["tasks"]:  # each task that lost time; a run on no task is in the flow's line only
            if t["unit"].startswith(flowstats.TASK_UNIT) and t["lost_parts"]:
                lost_words(t, f"    {t['unit']}: ")
        for sid, s in f["steps"].items():
            if not s["attempts"]:
                continue
            why = ", ".join(f"{k} {v}" for k, v in sorted(s["classes"].items()))
            spent = s["waited"] if s["kind"] == "human" else s["seconds"]
            print(f"    {sid:<22} {s['kind']:<6} {fmt.plural(s['attempts'], 'attempt'):>12}  "
                  f"{fmt.duration(spent):>14}  failed {s['failed']}" + (f" ({why})" if why else ""))
    changes = data["settings_changes"]
    print(f"\nSettings changes that landed in the window: {len(changes) or 'none'}")
    for c in changes:
        print(f"  {c['landed'][:16]} {fmt.commit(c['commit'])} {c['title']}")
    return 0


TEMPLATE_WORDS = {"factory": "factory", "overridden": "overridden here", "project": "this project only"}


def _templates_main(args: argparse.Namespace, cfg: Config, project: Project) -> int:
    """`templates`, `template show|override NAME`, `sources`: what a step can be given (templates.py, sources.py)."""
    from . import sources, templates

    if args.action == "sources":
        for name, source in sources.SOURCES.items():
            print(f"{name:<26} {source.does}")
        return 0
    found = templates.available(project.dir)
    if args.action == "templates":
        if args.json:
            print(json.dumps([{"name": t.name, "source": t.source, "purpose": t.purpose, "path": str(t.path),
                               "sections": [s.title for s in t.sections], "factory_changed": t.factory_changed,
                               "problems": list(t.problems)} for t in found.values()], indent=2))
            return 0
        for t in found.values():
            changed = " · the factory's version changed since it was copied" if t.factory_changed else ""
            print(f"{t.name:<18} {TEMPLATE_WORDS[t.source]:<18} {t.purpose[:80]}{changed}")
        return 0
    t = found.get(args.name)
    if t is None:
        print(f"no template `{args.name}` (see `factory sdlc templates`)", file=sys.stderr)
        return 1
    if args.template_action == "show":
        print(t.text, end="")
        return 0
    if t.source == "project":
        print(f"`{args.name}` is this project's own template: there is no factory one to override", file=sys.stderr)
        return 1
    rel = f"{cfg.sdlc.dir}/templates/{args.name}.md"
    if args.pr:  # a change is a flow run (CLAUDE.md rule 9): the engine's template-override action starts settings.change
        from . import engine

        answer = engine.do("template-override", {"project": cfg.project, "name": args.name})
        if "error" in answer:
            print(f"not opened: {answer['error'].get('message', '')}", file=sys.stderr)
            return 1
        made = answer.get("data") or {}
        if made.get("url"):
            print(f"opened {made['url']}: this project's copy of the factory's {args.name} template, once merged")
        else:  # its run still going after the short wait: it opens the PR
            print(f"started {made.get('workflow', '')}: its run opens the PR in a moment (the Desk's Runs shows it)")
        return 0
    target = cfg.root / rel
    if target.exists():
        print(f"{rel} exists already: edit it there", file=sys.stderr)
        return 1
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(templates.override_text(args.name))
    print(f"wrote {rel}: this project's copy of the factory's {args.name} template")
    return 0


def _entered(entries: list[dict[str, Any]], side: dict[str, Any]) -> str:
    """How the run reaches a side step, for the plan: the routes to it, or the side step before it."""
    froms = [f"{e['id']} ({w})" for e in entries for w, to in (e.get("exits") or {}).items() if to == side["id"]]
    froms += [f"{e['id']} (failure)" for e in entries
              if isinstance(e.get("on_fail"), dict) and e["on_fail"].get("back_to") == side["id"]]
    i = next(n for n, e in enumerate(entries) if e["id"] == side["id"])
    after = [f"after {entries[i - 1]['id']}"] if i and entries[i - 1].get("side") else []
    return ", ".join(after + ([f"from {', '.join(froms)}"] if froms else []))


def _flow_main(args: argparse.Namespace, cfg: Config, project: Project) -> int:
    """`plan`, `set`, `run …` and `show --spend`: the flow's commands (sfactory/flow.py). JSON out for `run`, which
    the /factory:run skill reads; exit 1 when a step or an action failed, or the request was refused."""
    from . import flow, runlog, starts

    def out(data: Any) -> None:
        print(json.dumps(data, indent=2, default=str))

    try:
        if args.action == "plan":
            entries = flow.plan(project, args.process)
            if args.json:
                out(entries)
            else:
                n = 0
                for e in entries:
                    n += not e.get("side")
                    if e["kind"] == "agent":
                        how = f"{e['runs']} · {e.get('model') or 'the conversation model'}"
                    elif e["kind"] == "human":
                        how = f"asks {e.get('asks')}"
                    else:
                        how = ", ".join(e.get("commands", []))
                    hooks = "".join(f"  · {ph}: {', '.join(h.get('name') or h.get('run') or h.get('script') for h in e[ph])}"
                                    for ph in HOOK_PHASES if e.get(ph))
                    ways = [", ".join(f"{k} = {' or '.join(v)}" for k, v in w.items())
                            for w in requirement_ways(e.get("requires"))]
                    hooks += f"  · needs {' or '.join(ways)}" if ways else ""
                    hooks += "".join(f"  · {w} → {to}" for w, to in (e.get("exits") or {}).items() if to != "next")
                    if e.get("side"):  # off the normal pass: say how the run gets there
                        hooks += "  · side: " + _entered(entries, e)
                    print(f"{' ↳' if e.get('side') else f'{n:>2}'} {e['id']:<14} {e['kind']:<7} "
                          f"{e.get('skill') or e['block']:<22} {how}{hooks}")
            return 0
        if args.action == "show":
            data = flow.project_spend(project, args.process, flow.since_window(args.since))
            if args.json:
                out(data)
            else:
                print(f"{data['name']} ({args.process}) · {data['project']} · since {data['since'][:10] or 'the first run'}")
                rows = [(f"{i}. {s['id']}", s["kind"], s["spend"]) for i, s in enumerate(data["steps"], 1)]
                rows += [("outside any step", "", data["outside"]), ("total", "", data["total"])]
                for label, kind, b in rows:
                    models = ", ".join(f"{m}" for m, _ in sorted(b["models"].items(), key=lambda x: -x[1])) or "—"
                    print(f"  {label:<20} {kind:<7} {b['tokens']:>13,} tokens  plan {flow.usd(b['cost']['plan']):>9}  "
                          f"billed {flow.usd(b['cost']['billed']):>9}  runs {b['runs']:>3}  sessions {b['sessions']:>3}  "
                          f"{models}")
            return 0
        if args.action == "init":
            if not args.steps:
                found = flow.skills_in(cfg.root, cfg.sdlc.skills_dirs)
                print("Give the steps in order with --steps. This repo's skills:", file=sys.stderr)
                for skill, does in found.items():
                    print(f"  {skill:<24} {does}", file=sys.stderr)
                for special, does in flow.SPECIAL_STEPS.items():
                    print(f"  {special:<24} {does}", file=sys.stderr)
                print("Scripts (what code can do is a script step, never an agent's):", file=sys.stderr)
                for ref, does in flow.script_blocks(load(cfg)).items():
                    print(f"  {ref:<24} {does}", file=sys.stderr)
                print("e.g. --steps design-task,review-design:opus,approve,implement-feature:opus,verify", file=sys.stderr)
                return 1
            steps = flow.parse_steps(args.steps)
            from . import bindings

            start = load_catalog().actions.get("task.start", {})
            process = args.process or bindings.load(cfg).flow("task.start", bindings.ANY, str(start.get("flow", "")))
            name = args.name or process.replace("-", " ").capitalize()
            if args.pr:
                made = flow.publish_init(cfg, process, name, steps)
                print(f"opened {made['url']} ({made['title']})")
            else:
                for path in flow.init_flow(cfg.root, process, name, steps):
                    print(f"wrote {path}")
            return 0
        if args.action == "set":
            key, sep, raw = args.setting.partition("=")
            if not sep or not key:
                raise flow.FlowError("give the setting as KEY=VALUE, e.g. model=sonnet")
            value = flow.parse_value(raw)
            change = flow.Change(args.step, key, value)
            if args.pr:
                made = flow.publish(cfg, args.process, [change])
                print(f"opened {made['url']} ({made['title']})")
            else:
                path, done = flow.apply(project, args.process, [change])
                print(f"{flow.change_words(done[0])} in {path}")
            return 0
        # run …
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
                run = flow.open_place(merged, run)  # its own worktree and branch, as an engine run has
                out({"run": run.id, "root": run.root, "branch": flow.branch_of(run), "plan": entries,
                     "next": flow.session_next(merged, run)})
            return 0
        run = runlog.get(args.run)
        if run is None:
            raise flow.FlowError(f"no run `{args.run}`")
        if args.run_action == "status":
            out(run.as_dict() | {"actions": runlog.hooks(run.id), "outputs": runlog.outputs(run.id)})
            return 0
        if args.run_action == "outputs":
            print(flow.outputs_text(run))
            return 0
        if args.run_action == "stop":  # read at the checkout: a stop holds even when the run's worktree has gone
            with flow.at_ref(cfg.root, f"origin/{cfg.default_branch}") as merged:
                ended = flow.close(merged, run.id, "stopped", who="cli")
            out(runlog.get(run.id).as_dict() | {"events": ended["events"]})
            return 0
        with flow.at_ref(Path(run.root), f"origin/{cfg.default_branch}") as merged:
            if args.run_action == "next":
                out(flow.session_next(merged, run))
                return 0
            if args.run_action == "begin":
                result = flow.begin(merged, run.id, args.step, args.model)
                if result["ok"] and args.session:
                    runlog.drive(run.id, args.session)
            elif args.run_action == "end" and args.result == "blocked":
                result = flow.block(merged, run.id, args.step, args.question)
            elif args.run_action == "end":
                result = flow.end(merged, run.id, args.step, args.result)
            elif args.run_action == "exec":
                result = flow.execute(merged, run.id, args.step)
            else:
                from . import brief

                if left := brief.unticked(merged, run.process, args.step, args.outcome, bool(args.ticked)):
                    raise flow.FlowError("tick every box of the form before you approve (then --ticked): "
                                         + "; ".join(left))
                if held := flow.inside_step():
                    raise flow.FlowError(f"a flow step (run {held}) can't answer a decision: a person answers it")
                if run.executor != "session":
                    raise flow.FlowError(f"run {run.id} runs in the {run.executor}: answer it on the Desk, or with "
                                         f"factory engine flow answer {run.id} {args.step} OUTCOME")
                result = flow.answer(merged, run.id, args.step, args.outcome, who="cli", person=True, note=args.note)
            fresh = runlog.get(run.id)
            assert fresh is not None
            out(result | {"next": flow.session_next(merged, fresh)})
            return 0 if result.get("ok") or result.get("waits") else 1  # waiting is no failure: the step stays open
    except (flow.FlowError, runlog.RunLogError, SdlcError) as e:
        print(f"factory sdlc: {e}", file=sys.stderr)
        return 1
