"""`.factory.toml` `[ci]`: which CI system the project uses, the places its jobs can run, and the order to try them.

    [ci]
    provider = "github-actions"     # the CI system (sfactory/ci/providers.py PROVIDERS)
    order = ["pool", "hosted"]      # the first healthy target runs CI; the next takes over while it is down
    gate = "CI OK"                  # the job merge and deploy wait for (shown as the gate)
    fail_over_minutes = 10          # how long the target in use may be down before CI moves to the next
    stall_minutes = 10              # a job queued this long is stuck when nothing can take it

    [ci.targets.pool]
    kind = "pool"                   # runners on the project's machines, found by their label
    label = "familyoffice-ci"       # default: "<repo>-ci"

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

Without `[ci]` a project has one target, `hosted`, with the labels above. The live order (set from the Desk or
`factory ci use`) overrides `order` until it is reset; reference: docs/factory-toml.md#ci.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .. import identity
from .model import Kind, Target

PROVIDER = "github-actions"
HOSTED_LIGHT, HOSTED_HEAVY = "ubuntu-slim", "ubuntu-latest"
KEYS = {"provider", "order", "gate", "fail_over_minutes", "stall_minutes", "targets", "stages", "checks", "plumbing"}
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
    fail_over_minutes: int = 10
    stall_minutes: int = 10
    targets: dict[str, Target] = field(default_factory=lambda: {"hosted": hosted()})
    stages: tuple[tuple[str, tuple[str, ...]], ...] = ()  # (name, job globs), in order
    checks: tuple[tuple[str, str], ...] = ()  # (job glob, what it proves), first match wins
    plumbing: tuple[str, ...] = ()  # workflow or job globs that only run CI itself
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
    return CiSettings(provider=provider, order=order, gate=gate.strip(), targets=targets, declared=True,
                      stages=_stages(raw.get("stages", []), path), checks=_checks(raw.get("checks", {}), path),
                      plumbing=_globs(raw.get("plumbing", []), f"{path}: ci.plumbing"), **minutes)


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
