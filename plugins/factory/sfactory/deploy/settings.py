"""`[deploy]` in .factory.toml: a product's environments and the rules every instance of each follows, and the policy
into each environment (docs/designs/deployments.md §3, docs/designs/instances.md). The instances themselves are live,
in the record: setup joins one and teardown retires it (inventory.py). The policy's settings (release, gate,
soak_minutes, yes_within_days, replay_check) are declared, with their words, in policy.py.

    [deploy]
    record = "github-deployments"   # where rollouts and instances are read from: github-deployments | factory-engine
    release = "merges"              # what becomes a release: each merge to the default branch that passes CI
    order = ["production"]          # the promotion order; each name has its table below

    [deploy.services]               # the parts of an instance; `data = true` for the ones that hold data
    api = {}
    db = { data = true }

    [deploy.environments.production]
    gate = "auto"                   # auto | ask: a release goes out by itself, or waits for a person's yes
    replay_check = "report"         # report | enforce (what the deployer does with a failing check)
    soak_minutes = 30               # healthy this long before the next wave starts
    waves = [["label:canary"], ["*"]]   # selectors: "*", "label:<l>", a count (1), a share ("25%"), an instance's name
    places = [{ kind = "machine" }] # where an instance may join from; { kind = "machine", machine = "m1" } pins one
    min_instances = 1               # fewer answering is a finding (a floor, not a controller)
    silent_after_minutes = 15       # an instance not seen this long is silent: rollouts skip it, the Desk offers Retire
    yes_within_days = 7             # a wave waiting for a person's yes this long: the rollout stops, saying so
    max_instances = 0               # 0: no limit
    url = "https://{machine}.example.ts.net"     # each instance's address: {machine}, {instance}, {environment}
    health = { path = "/health", expect = 200, parts = "services" }   # at that address (timeout_seconds: the liveness bound)

    [deploy.environments.production.groups.canary]   # the policy of the instances labelled canary
    gate = "ask"
"""

from __future__ import annotations

import math
import re
import string
from dataclasses import dataclass, field
from http import HTTPStatus
from pathlib import Path
from typing import Any

from . import policy


def record_gives_address(record: str) -> bool:
    """Whether the record names each instance's address itself (capability `address`): the engine's does, so a health
    path needs no `url` for it. The registry is the one owner of what a record can do."""
    from .records import RECORDS  # as known_records: read when asked, never at import

    return "address" in RECORDS[record].can


def known_records() -> tuple[str, ...]:
    """The records a product may name: the registry's own keys (records.RECORDS), the one owner of what exists."""
    from .records import RECORDS  # records builds on this module's types: read when asked, never at import

    return tuple(RECORDS)


PLACE_KINDS = {"machine": {"machine"}, "kubernetes": {"cluster", "namespace"}, "cloud": {"provider", "service", "region"}}
NAME = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
RECORD_NAME = re.compile(r"^[A-Za-z0-9._/-]{1,100}$")  # an environment's name in the record: a URL-safe word
TEMPLATE_KEYS = {"machine", "instance", "environment"}
KEYS = {"record", "order", "services", "environments"} | {s.key for s in policy.at(policy.PROJECT)}
ENV_KEYS = ({"waves", "places", "url", "health", "min_instances", "max_instances", "silent_after_minutes", "groups"}
            | {s.key for s in policy.at(policy.ENVIRONMENT)})
GROUP_KEYS = {s.key for s in policy.at(policy.GROUP)}
HEALTH_KEYS = {"path", "expect", "parts", "timeout_seconds"}


class DeploySettingsError(ValueError):
    pass


@dataclass(frozen=True)
class Place:
    kind: str  # machine | kubernetes | cloud
    where: dict[str, str]  # machine: {machine}; kubernetes: {cluster, namespace}; cloud: {provider, service, region}
    serving: bool = True  # false while it warms up during a move

    @property
    def machine(self) -> str:
        return self.where.get("machine", "")

    def words(self) -> str:
        if self.kind == "machine":
            return self.machine
        return " · ".join(v for v in self.where.values() if v)


@dataclass(frozen=True)
class HealthProbe:
    url: str
    expect: int = HTTPStatus.OK  # what a healthy answer is
    parts: str = ""  # the key of the JSON object that holds each part's state
    timeout_seconds: float | None = None  # unanswered that long, it is down (none: the liveness bound)


@dataclass(frozen=True)
class HealthRule:
    """How every instance of an environment is checked: a path on its address."""

    path: str
    expect: int = HTTPStatus.OK  # what a healthy answer is
    parts: str = ""
    timeout_seconds: float | None = None  # none: the liveness bound, heartbeat_timeout_seconds

    def at(self, url: str) -> HealthProbe | None:
        return HealthProbe(url.rstrip("/") + self.path, self.expect, self.parts, self.timeout_seconds) if url else None


@dataclass(frozen=True)
class Instance:
    """One running copy, as the record keeps it (inventory.py) with its environment's rules applied."""

    environment: str
    name: str
    places: tuple[Place, ...]
    record_name: str
    url: str = ""
    health: HealthProbe | None = None
    gate: str = str(policy.GATE.default)
    replay_check: str = str(policy.REPLAY_CHECK.default)
    labels: tuple[str, ...] = ()
    holder: str = ""  # the machine that holds it now
    generation: int = 0  # up each time it changes hands: the fencing token its deployer checks
    since: str = ""  # when its holder took it (ISO)
    seen: str = ""  # when its deployer last checked in (ISO), "" when it never has
    silent: bool = False  # not seen (nor joined) within its environment's silent_after_minutes

    @property
    def key(self) -> str:
        return f"{self.environment}/{self.name}"


@dataclass(frozen=True)
class Group:
    """The policy of every instance with one label, overriding its environment's for the settings it names."""

    label: str
    values: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Environment:
    name: str
    gate: str = str(policy.GATE.default)
    replay_check: str = str(policy.REPLAY_CHECK.default)
    waves: tuple[tuple[str, ...], ...] = (("*",),)
    soak_minutes: int = int(policy.SOAK.default)
    places: tuple[Place, ...] = (Place("machine", {}),)  # where an instance may join from; a field given must match
    url: str = ""  # the address template
    health: HealthRule | None = None
    min_instances: int = 0
    max_instances: int = 0  # 0: no limit
    groups: tuple[Group, ...] = ()
    # not seen this long: silent (rollouts skip it; it doesn't count toward the floor). An instance's deployer checks
    # in at its own pace, which the factory is never told
    # chosen: no event says an instance is gone, and a person decides how long a quiet one still counts
    silent_after_minutes: int = 15
    yes_within_days: int = int(policy.YES_WITHIN.default)

    def group(self, label: str) -> Group | None:
        return next((g for g in self.groups if g.label == label), None)

    def setting(self, key: str, labels: tuple[str, ...] = ()) -> Any:
        """A policy setting for an instance with these labels: the first of its groups that sets it, else the
        environment's."""
        for label in labels:
            g = self.group(label)
            if g and key in g.values:
                return g.values[key]
        return getattr(self, key)

    def admits(self, place: Place) -> bool:
        """Whether an instance may join from this place: a rule of its kind whose given fields all match."""
        return any(r.kind == place.kind and all(place.where.get(k) == v for k, v in r.where.items())
                   for r in self.places)

    def address(self, machine: str, instance: str) -> str:
        return self.url.format(machine=machine, instance=instance, environment=self.name) if self.url else ""


@dataclass(frozen=True)
class DeploySettings:
    declared: bool = False
    record: str = "github-deployments"
    release: str = str(policy.RELEASE.default)
    services: dict[str, bool] = field(default_factory=dict)  # service → holds data
    environments: tuple[Environment, ...] = ()

    def environment(self, name: str) -> Environment | None:
        return next((e for e in self.environments if e.name == name), None)


def record_name(environment: str, instance: str) -> str:
    """An instance's environment in the record: one per instance, so each has its own history, pause and hold."""
    return f"{environment}/{instance}"


def waves(env: Environment, instances: list[Instance]) -> list[list[Instance]]:
    """The environment's waves over the instances it has now, in join order: each wave takes the instances not taken
    before that any of its selectors match; an empty wave is dropped and the ones no wave took go last. A count takes
    that many; a share takes that part of the environment, at least one."""
    left = sorted(instances, key=lambda i: (i.since, i.name))
    total, out = len(left), []
    for wave in env.waves:
        took: list[Instance] = []
        for sel in wave:
            if sel == "*":
                took += [i for i in left if i not in took]
            elif sel.startswith("label:"):
                took += [i for i in left if sel[6:] in i.labels and i not in took]
            elif sel.isdigit() or sel.endswith("%"):
                n = int(sel) if sel.isdigit() else max(1, math.ceil(total * int(sel[:-1]) / 100))
                took += [i for i in left if i not in took][:n]
            else:
                took += [i for i in left if i.name == sel and i not in took]
        left = [i for i in left if i not in took]
        if took:
            out.append(took)
    if left:
        out.append(left)
    return out


def _err(path: Path | str, where: str, says: str) -> DeploySettingsError:
    return DeploySettingsError(f"{path}: deploy.{where}: {says}" if where else f"{path}: [deploy] {says}")


def _known(raw: dict[str, Any], keys: set[str], path: Path | str, where: str) -> None:
    unknown = sorted(set(raw) - keys)
    if unknown:
        raise _err(path, where, f"unknown key {', '.join(unknown)} (known: {', '.join(sorted(keys))})")


def _choice(raw: dict[str, Any], key: str, allowed: tuple[str, ...], default: str, path: Path | str, where: str) -> str:
    value = str(raw.get(key, default))
    if value not in allowed:
        raise _err(path, f"{where}.{key}" if where else key, f"{value!r}: one of {', '.join(allowed)}")
    return value


def _policy(raw: dict[str, Any], setting: policy.Setting, default: Any, path: Path | str, where: str) -> Any:
    """A delivery setting (policy.py), checked by its own entry; `default` is what it inherits."""
    try:
        return setting.check(raw.get(setting.key, default))
    except ValueError as e:
        raise _err(path, f"{where}.{setting.key}" if where else setting.key, str(e)) from None


def _count(raw: dict[str, Any], key: str, path: Path | str, where: str) -> int:
    value = raw.get(key, 0)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise _err(path, f"{where}.{key}", "a whole number, 0 or more")
    return value


def parse(raw: object, path: Path | str) -> DeploySettings:
    """`[deploy]` as read from TOML (None when absent); DeploySettingsError names the file and the key."""
    if raw is None:
        return DeploySettings()
    if not isinstance(raw, dict):
        raise _err(path, "", "must be a table")
    _known(raw, KEYS, path, "")
    record = _choice(raw, "record", known_records(), "github-deployments", path, "")
    release = _policy(raw, policy.RELEASE, policy.RELEASE.default, path, "")
    services: dict[str, bool] = {}
    for name, body in (raw.get("services") or {}).items():
        if not NAME.match(name) or not isinstance(body, dict) or set(body) - {"data"}:
            raise _err(path, f"services.{name}", "a service is { data = true|false } under a lowercase name")
        services[name] = bool(body.get("data", False))
    tables = raw.get("environments") or {}
    order = [str(x) for x in raw.get("order", list(tables))]
    if sorted(order) != sorted(tables) or len(set(order)) != len(order):
        raise _err(path, "order", f"must name each environment once: {', '.join(order) or 'none'} vs tables "
                                  f"{', '.join(tables) or 'none'}")
    return DeploySettings(True, record, release, services,
                          tuple(_environment(name, tables[name], path, record_gives_address(record)) for name in order))


def selector(sel: str) -> bool:
    # source: a percent's whole is 100
    return (sel == "*" or sel.isdigit() and int(sel) > 0 or (sel.endswith("%") and sel[:-1].isdigit()
            and 0 < int(sel[:-1]) <= 100) or sel.startswith("label:") and bool(NAME.match(sel[6:])) or bool(NAME.match(sel)))


def _environment(name: str, raw: object, path: Path | str, addressed: bool = False) -> Environment:
    """`addressed`: its record gives each instance its address, so the environment needs no `url`."""
    where = f"environments.{name}"
    if not NAME.match(name) or not isinstance(raw, dict):
        raise _err(path, where, "an environment is a table under a lowercase name")
    _known(raw, ENV_KEYS, path, where)
    gate = _policy(raw, policy.GATE, policy.GATE.default, path, where)
    check = _policy(raw, policy.REPLAY_CHECK, policy.REPLAY_CHECK.default, path, where)
    soak = _policy(raw, policy.SOAK, policy.SOAK.default, path, where)
    yes_days = _policy(raw, policy.YES_WITHIN, policy.YES_WITHIN.default, path, where)
    waves_raw = raw.get("waves", [["*"]])
    if not isinstance(waves_raw, list) or not waves_raw or not all(isinstance(w, list) and w for w in waves_raw):
        raise _err(path, f"{where}.waves", 'a list of waves, each a list of selectors: [["label:canary"], ["*"]]')
    wave_list = tuple(tuple(str(x) for x in w) for w in waves_raw)
    bad = [s for w in wave_list for s in w if not selector(s)]
    if bad:
        raise _err(path, f"{where}.waves", f"{', '.join(bad)}: a selector is \"*\", \"label:<label>\", a count (1), "
                                           "a share (\"25%\") or an instance's name")
    places = []
    for i, p in enumerate(raw.get("places") or [{"kind": "machine"}]):
        kind = str(p.get("kind", "")) if isinstance(p, dict) else ""
        if kind not in PLACE_KINDS:
            raise _err(path, f"{where}.places[{i}]", f"kind is one of {', '.join(PLACE_KINDS)}")
        given = {k: str(v) for k, v in p.items() if k != "kind"}
        if set(given) - PLACE_KINDS[kind]:
            raise _err(path, f"{where}.places[{i}]", f"a {kind} place may name {', '.join(sorted(PLACE_KINDS[kind]))}")
        places.append(Place(kind, given))
    url = str(raw.get("url", ""))
    if url:
        if not url.startswith(("http://", "https://")):
            raise _err(path, f"{where}.url", "an http(s) address, with {machine}, {instance} or {environment} in it")
        used = {f for _, f, _, _ in string.Formatter().parse(url) if f is not None}
        if used - TEMPLATE_KEYS:
            raise _err(path, f"{where}.url", f"{{{', '.join(sorted(used - TEMPLATE_KEYS))}}}: a template fills only "
                                             "{machine}, {instance} and {environment}")
    health = None
    if (h := raw.get("health")) is not None:
        if not isinstance(h, dict):
            raise _err(path, f"{where}.health", "a table: { path = \"/health\", expect = 200 }")
        _known(h, HEALTH_KEYS, path, f"{where}.health")
        if not url and not addressed:
            raise _err(path, f"{where}.health", "is a path on each instance's address: give the environment a url")
        if not str(h.get("path", "")).startswith("/"):
            raise _err(path, f"{where}.health.path", "a path on the instance's address, starting with /")
        expect, timeout = h.get("expect", HealthRule.expect), h.get("timeout_seconds", HealthRule.timeout_seconds)
        # source: RFC 9110, 15: a status code is three digits, 100 to 599
        if isinstance(expect, bool) or not isinstance(expect, int) or not 100 <= expect <= 599:
            raise _err(path, f"{where}.health.expect", "an HTTP status, e.g. 200")
        if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0):
            raise _err(path, f"{where}.health.timeout_seconds", "seconds, more than 0")
        health = HealthRule(str(h["path"]), expect, str(h.get("parts", "")), None if timeout is None else float(timeout))
    least, most = _count(raw, "min_instances", path, where), _count(raw, "max_instances", path, where)
    if most and least > most:
        raise _err(path, f"{where}.min_instances", f"more than max_instances ({most})")
    silent = raw.get("silent_after_minutes", Environment.silent_after_minutes)
    if isinstance(silent, bool) or not isinstance(silent, int) or silent < 1:
        raise _err(path, f"{where}.silent_after_minutes", "a whole number of minutes, at least 1")
    groups = []
    for label, body in (raw.get("groups") or {}).items():
        gw = f"{where}.groups.{label}"
        if not NAME.match(label) or not isinstance(body, dict):
            raise _err(path, gw, "a group is a table under a lowercase label")
        _known(body, GROUP_KEYS, path, gw)
        groups.append(Group(label, {s.key: _policy(body, s, None, path, gw)
                                    for s in policy.at(policy.GROUP) if s.key in body}))
    return Environment(name, gate, check, wave_list, soak, tuple(places), url, health, least, most, tuple(groups),
                       silent, yes_days)
