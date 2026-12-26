"""`.factory.toml` `[ci]`: which CI system the project uses, the places its jobs can run, and the order to try them.

    [ci]
    provider = "github-actions"     # the CI system (sfactory/ci/providers.py PROVIDERS)
    order = ["pool", "hosted"]      # the first healthy target runs CI; the next takes over while it is down
    gate = "CI OK"                  # the job merge and deploy wait for (shown as the gate)
    fail_over_minutes = 10          # how long the target in use may be down before CI moves to the next
    stall_minutes = 10              # a job queued this long is stuck when nothing can take it
    refused_retry_minutes = 180     # a target the CI system refused (billing) is tried again after this long
    listed_hours = 24               # finished runs this recent are listed (every run still going always is)

    [ci.targets.pool]
    kind = "pool"                   # runners on the project's machines, found by their label
    label = "app-ci"       # default: "<repo>-ci"

    [ci.targets.hosted]
    kind = "hosted"                 # the CI system's own runners
    light = "ubuntu-slim"           # short, single-threaded jobs
    heavy = "ubuntu-latest"         # test tiers and multi-threaded jobs

    # What a run means, in the project's words (sfactory/ci/view.py); all optional, with names inferred without them.
    plumbing = ["CI retry"]         # workflows or jobs (globs) that only run CI itself: folded away, never a stage
    [[ci.stages]]                   # stages in order, each claiming jobs by name (globs); the rest are inferred
    name = "Checks"
    jobs = ["SDLC", "skills / *"]
    [ci.checks]                     # what a job proves, by name (glob): shown beside it
    "Python Lint*" = "lint, then the standalone tests"

    # A check that is a test suite, split across parallel jobs by measured time (docs/designs/test-sharding.md).
    [ci.suites.engine]
    check = "Engine (Temporal workflows)"   # the job it is; its shards are its variants
    kind = "unittest"               # how units are found and some run (sfactory/ci/suites.py ADAPTERS)
    workdir = "engine"
    budget_seconds = 90             # what one shard may take: the shard count follows from it
    max_shards = 6                  # the ceiling: each shard also pays its setup

Without `[ci]` a project has one target, `hosted`, with the labels above. The live order (set from the Desk or
`factory ci use`) overrides `order` until it is reset; reference: docs/factory-toml.md#ci.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .. import identity
from .model import Kind, Target
from .suites import ADAPTERS, Suite

PROVIDER = "github-actions"
HOSTED_LIGHT, HOSTED_HEAVY = "ubuntu-slim", "ubuntu-latest"
KEYS = {"provider", "order", "gate", "fail_over_minutes", "stall_minutes", "refused_retry_minutes", "listed_hours", "targets", "stages", "checks", "plumbing",
        "suites"}
TARGET_KEYS = {Kind.HOSTED: {"kind", "light", "heavy"}, Kind.POOL: {"kind", "label"}}
NAME = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
LABEL = re.compile(r"^[A-Za-z0-9._-]{1,41}$")
RESERVED_LABELS = {"self-hosted", "linux", "macos", "windows", "x64", "arm64"}


class CiSettingsError(ValueError):
    pass


def hosted(light: str = HOSTED_LIGHT, heavy: str = HOSTED_HEAVY, name: str = "hosted") -> Target:
    return Target(name, Kind.HOSTED, (light,), (heavy,))


def pool(label: str, name: str = "pool") -> Target:
    labels = ("self-hosted", label)
    return Target(name, Kind.POOL, labels, labels, label=label)


@dataclass(frozen=True)
class CiSettings:
    provider: str = PROVIDER
    order: tuple[str, ...] = ("hosted",)
    gate: str = ""
    # chosen: a blip or a pool rebuilding its image looks like down; how long to wait it out before moving is a person's
    fail_over_minutes: int = 10
    # chosen: a runner restarting looks like nothing can take the job; how long before a re-run is a person's call
    stall_minutes: int = 10
    # a target the CI system refused (billing) stays refused until a run there starts, a person sets the order, or
    # this long has passed, when it is tried once
    # chosen: GitHub does not tell when a spending limit is raised or a billing cycle resets
    refused_retry_minutes: int = 180
    # chosen: how far back a person wants finished runs listed is theirs; every run still going is listed regardless
    listed_hours: int = 24
    targets: dict[str, Target] = field(default_factory=lambda: {"hosted": hosted()})
    stages: tuple[tuple[str, tuple[str, ...]], ...] = ()  # (name, job globs), in order
    checks: tuple[tuple[str, str], ...] = ()  # (job glob, what it proves), first match wins
    plumbing: tuple[str, ...] = ()  # workflow or job globs that only run CI itself
    suites: dict[str, Suite] = field(default_factory=dict)  # the checks that are test suites, split in shards
    declared: bool = False  # the project has a [ci] table

    def target(self, name: str) -> Target:
        return self.targets[name]

    def check_order(self, order: tuple[str, ...] | list[str]) -> tuple[str, ...]:
        """An order of this project's targets: each known and named once, at least one; else the reason."""
        order = tuple(order)
        if not order:
            raise CiSettingsError("the order names no target")
        unknown = [t for t in order if t not in self.targets]
        if unknown:
            raise CiSettingsError(f"no target {', '.join(unknown)} (this project has: {', '.join(self.targets)})")
        if len(set(order)) != len(order):
            raise CiSettingsError("the order names a target twice")
        return order


def default_label(project: str) -> str:
    """A pool's runner label when `[ci.targets.<pool>] label` is not set: the repository's own name, `-ci`."""
    return re.sub(r"[^a-z0-9._-]", "-", identity.label(project).lower())[:38] + "-ci"


def _strings(value: object, where: str) -> tuple[str, ...]:
    if isinstance(value, str) and value.strip():
        return (value.strip(),)
    if isinstance(value, list) and value and all(isinstance(v, str) and v.strip() for v in value):
        return tuple(v.strip() for v in value)
    raise CiSettingsError(f"{where} must be a label or a list of labels")


def parse(raw: object, path: Path | str, project: str) -> CiSettings:
    """`[ci]` as read from TOML (None when absent); CiSettingsError names the file and the key."""
    if raw is None:
        return CiSettings()
    if not isinstance(raw, dict):
        raise CiSettingsError(f"{path}: [ci] must be a table")
    for key in raw:
        if key not in KEYS:
            raise CiSettingsError(f"{path}: unknown key ci.{key} (known: {', '.join(sorted(KEYS))})")
    from .providers import PROVIDERS  # the registry lives with the providers

    provider = raw.get("provider", PROVIDER)
    if provider not in PROVIDERS:
        raise CiSettingsError(f"{path}: ci.provider must be one of {', '.join(sorted(PROVIDERS))}")
    targets = _targets(raw.get("targets"), path, project)
    order_raw = raw.get("order", ["hosted"] if "hosted" in targets else list(targets)[:1])
    if not isinstance(order_raw, list) or not all(isinstance(t, str) for t in order_raw):
        raise CiSettingsError(f"{path}: ci.order must be a list of target names")
    settings = CiSettings(provider=provider, targets=targets, declared=True)
    try:
        order = settings.check_order(order_raw)
    except CiSettingsError as e:
        raise CiSettingsError(f"{path}: ci.order: {e}") from None
    gate = raw.get("gate", "")
    if not isinstance(gate, str):
        raise CiSettingsError(f"{path}: ci.gate must be a job's name")
    minutes = {}
    for key, low, high in (("fail_over_minutes", 1, 24 * 60), ("stall_minutes", 1, 24 * 60)):
        value = raw.get(key, getattr(CiSettings, key))
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise CiSettingsError(f"{path}: ci.{key} must be a whole number of minutes from {low} to {high}")
        minutes[key] = value
    for key, unit in (("refused_retry_minutes", "minutes"), ("listed_hours", "hours")):
        value = raw.get(key, getattr(CiSettings, key))
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise CiSettingsError(f"{path}: ci.{key} must be a whole number of {unit}, at least 1")
        minutes[key] = value
    return CiSettings(provider=provider, order=order, gate=gate.strip(), targets=targets, declared=True,
                      stages=_stages(raw.get("stages", []), path), checks=_checks(raw.get("checks", {}), path),
                      plumbing=_globs(raw.get("plumbing", []), f"{path}: ci.plumbing"),
                      suites=_suites(raw.get("suites", {}), path), **minutes)


SUITE_KEYS = {"check", "kind", "workdir", "start", "top", "list", "run", "setup", "budget_seconds", "max_shards"}
SUITE_KIND_KEYS = {"unittest": {"start", "top"}, "command": {"list", "run"}}  # what only one kind takes


def _inside(value: object, where: str) -> str:
    """A folder inside the project: relative, never `..` (a suite runs where its project is)."""
    if not isinstance(value, str) or not value.strip() or value.startswith("/") or ".." in Path(value).parts:
        raise CiSettingsError(f"{where} must be a folder inside the project (relative, without ..)")
    return value.strip()


def _suites(raw: object, path: Path | str) -> dict[str, Suite]:
    if not isinstance(raw, dict):
        raise CiSettingsError(f"{path}: ci.suites must be [ci.suites.<name>] tables")
    out: dict[str, Suite] = {}
    for name, body in raw.items():
        where = f"{path}: ci.suites.{name}"
        if not NAME.match(name):
            raise CiSettingsError(f"{where}: a suite's name is lowercase letters, digits and dashes")
        if not isinstance(body, dict):
            raise CiSettingsError(f"{where} must be a table")
        extra = set(body) - SUITE_KEYS
        if extra:
            raise CiSettingsError(f"{where}: {', '.join(sorted(extra))} is not a key of a suite (known: {', '.join(sorted(SUITE_KEYS))})")
        check = body.get("check")
        if not isinstance(check, str) or not check.strip():
            raise CiSettingsError(f"{where}.check is required: the job (check) this suite is")
        if check.strip() in {s.check for s in out.values()}:
            raise CiSettingsError(f"{where}.check: another suite is already {check.strip()!r}")
        kind = body.get("kind", "unittest")
        if kind not in ADAPTERS:
            raise CiSettingsError(f"{where}.kind must be one of {', '.join(sorted(ADAPTERS))}")
        foreign = (set().union(*SUITE_KIND_KEYS.values()) - SUITE_KIND_KEYS[kind]) & set(body)
        if foreign:
            raise CiSettingsError(f"{where}: {', '.join(sorted(foreign))} is not a key of a {kind} suite")
        if kind == "command":
            for key in ("list", "run"):
                if not isinstance(body.get(key), str) or not body[key].strip():
                    raise CiSettingsError(f"{where}.{key} is required for a command suite")
            if "{units}" not in body["run"]:
                raise CiSettingsError(f"{where}.run must say where the shard's units go: {{units}}")
        setup = body.get("setup", [])
        if not isinstance(setup, list) or not all(isinstance(c, str) and c.strip() for c in setup):
            raise CiSettingsError(f"{where}.setup must be a list of commands")
        numbers = {}
        for key, low, high in (("budget_seconds", 10, 3600), ("max_shards", 1, 32)):
            value = body.get(key, Suite.__dataclass_fields__[key].default)  # its one owner: the declaration
            if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                raise CiSettingsError(f"{where}.{key} must be a whole number from {low} to {high}")
            numbers[key] = value
        out[name] = Suite(name, check.strip(), kind, _inside(body.get("workdir", "."), f"{where}.workdir"),
                          _inside(body.get("start", "tests"), f"{where}.start"), _inside(body.get("top", "."), f"{where}.top"),
                          str(body.get("list", "")).strip(), str(body.get("run", "")).strip(),
                          tuple(c.strip() for c in setup), **numbers)
    return out


def _globs(value: object, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise CiSettingsError(f"{where} must be a list of names or globs")
    return tuple(v.strip() for v in value)


def _stages(raw: object, path: Path | str) -> tuple[tuple[str, tuple[str, ...]], ...]:
    if not isinstance(raw, list):
        raise CiSettingsError(f"{path}: ci.stages must be [[ci.stages]] tables")
    out, names = [], set()
    for i, stage in enumerate(raw, 1):
        where = f"{path}: ci.stages[{i}]"
        if not isinstance(stage, dict) or set(stage) - {"name", "jobs"}:
            raise CiSettingsError(f"{where} has a name and jobs, nothing else")
        name = stage.get("name")
        if not isinstance(name, str) or not name.strip():
            raise CiSettingsError(f"{where}.name is required")
        name = name.strip()
        if name in names:
            raise CiSettingsError(f"{where}.name {name!r} names another stage too")
        names.add(name)
        out.append((name, _globs(stage.get("jobs", []), f"{where}.jobs")))
    return tuple(out)


def _checks(raw: object, path: Path | str) -> tuple[tuple[str, str], ...]:
    if not isinstance(raw, dict) or not all(isinstance(k, str) and isinstance(v, str) and v.strip()
                                            for k, v in raw.items()):
        raise CiSettingsError(f"{path}: ci.checks maps a job name (or glob) to what it proves, in words")
    return tuple((k, v.strip()) for k, v in raw.items())


def _targets(raw: object, path: Path | str, project: str) -> dict[str, Target]:
    if raw is None:
        return {"hosted": hosted()}
    if not isinstance(raw, dict) or not raw:
        raise CiSettingsError(f"{path}: ci.targets must have at least one [ci.targets.<name>] table")
    out: dict[str, Target] = {}
    labels: set[str] = set()
    for name, body in raw.items():
        where = f"{path}: ci.targets.{name}"
        if not NAME.match(name):
            raise CiSettingsError(f"{where}: a target's name is lowercase letters, digits and dashes")
        if not isinstance(body, dict):
            raise CiSettingsError(f"{where} must be a table")
        try:
            kind = Kind(body.get("kind", ""))
        except ValueError:
            raise CiSettingsError(f"{where}.kind must be one of {', '.join(Kind)}") from None
        extra = set(body) - TARGET_KEYS[kind]
        if extra:
            raise CiSettingsError(f"{where}: {', '.join(sorted(extra))} is not a key of a {kind} target "
                                  f"(known: {', '.join(sorted(TARGET_KEYS[kind]))})")
        if kind is Kind.HOSTED:
            light = _strings(body.get("light", HOSTED_LIGHT), f"{where}.light")
            heavy = _strings(body.get("heavy", HOSTED_HEAVY), f"{where}.heavy")
            out[name] = Target(name, kind, light, heavy)
            continue
        label = body.get("label", default_label(project))
        if not isinstance(label, str) or not LABEL.match(label) or label.lower() in RESERVED_LABELS:
            raise CiSettingsError(f"{where}.label: letters, digits, '.', '_' or '-', at most 41 characters, and not "
                                  f"one of {', '.join(sorted(RESERVED_LABELS))}")
        if label in labels:
            raise CiSettingsError(f"{where}.label: another pool already has the label {label}")
        labels.add(label)
        out[name] = pool(label, name)
    return out
