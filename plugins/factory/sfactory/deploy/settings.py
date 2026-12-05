"""`[deploy]` in .factory.toml: a product's environments, their instances, where each runs, how it is checked, and the
policy into each environment (docs/designs/deployments.md §3).

    [deploy]
    record = "github-deployments"   # where rollouts are read from: github-deployments | factory-engine
    deployer = "polls"              # requests | polls: whether the product's deployer acts on requests it is sent
    order = ["production"]          # the promotion order; each name has its table below

    [deploy.services]               # the parts of an instance; `data = true` for the ones that hold data
    api = {}
    db = { data = true }

    [deploy.environments.production]
    gate = "auto"                   # auto | ask: the step into this environment
    replay_check = "report"         # report | enforce (what the deployer does with a failing check)
    waves = [["default"]]           # instances in order; "*" is every instance not named before
    soak_minutes = 30               # healthy this long before the next wave starts

    [deploy.environments.production.instances.default]
    places = [{ kind = "machine", machine = "home-mbp", serving = true }]
    record_name = "production"      # its environment's name in the record; default "<environment>/<instance>"
    url = "https://app.example"     # as its users reach it

    [deploy.environments.production.instances.default.health]
    url = "https://app.example/health"
    expect = 200
    parts = "services"              # where in its JSON each service's state is; absent: the status alone
    timeout_seconds = 5
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

RECORDS = ("github-deployments", "factory-engine")
DEPLOYERS = ("polls", "requests")
GATES = ("auto", "ask")
CHECKS = ("report", "enforce")
PLACE_KINDS = {"machine": {"machine"}, "kubernetes": {"cluster", "namespace"}, "cloud": {"provider", "service", "region"}}
NAME = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
RECORD_NAME = re.compile(r"^[A-Za-z0-9._/-]{1,100}$")  # an environment's name in the record: a URL-safe word
KEYS = {"record", "deployer", "order", "services", "environments"}
ENV_KEYS = {"gate", "replay_check", "waves", "soak_minutes", "instances"}
INSTANCE_KEYS = {"places", "record_name", "url", "health", "gate", "replay_check"}
HEALTH_KEYS = {"url", "expect", "parts", "timeout_seconds"}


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
    expect: int = 200
    parts: str = ""  # the key of the JSON object that holds each part's state
    timeout_seconds: float = 5.0


@dataclass(frozen=True)
class Instance:
    environment: str
    name: str
    places: tuple[Place, ...]
    record_name: str
    url: str = ""
    health: HealthProbe | None = None
    gate: str = "auto"
    replay_check: str = "report"

    @property
    def key(self) -> str:
        return f"{self.environment}/{self.name}"


@dataclass(frozen=True)
class Environment:
    name: str
    instances: tuple[Instance, ...]
    gate: str = "auto"
    replay_check: str = "report"
    waves: tuple[tuple[str, ...], ...] = ()
    soak_minutes: int = 30


@dataclass(frozen=True)
class DeploySettings:
    declared: bool = False
    record: str = "github-deployments"
    deployer: str = "polls"
    services: dict[str, bool] = field(default_factory=dict)  # service → holds data
    environments: tuple[Environment, ...] = ()

    def instances(self) -> list[Instance]:
        return [i for env in self.environments for i in env.instances]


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


def parse(raw: object, path: Path | str) -> DeploySettings:
    """`[deploy]` as read from TOML (None when absent); DeploySettingsError names the file and the key."""
    if raw is None:
        return DeploySettings()
    if not isinstance(raw, dict):
        raise _err(path, "", "must be a table")
    _known(raw, KEYS, path, "")
    record = _choice(raw, "record", RECORDS, "github-deployments", path, "")
    deployer = _choice(raw, "deployer", DEPLOYERS, "polls", path, "")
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
    envs = tuple(_environment(name, tables[name], services, path) for name in order)
    out = DeploySettings(True, record, deployer, services, envs)
    names = [i.record_name for i in out.instances()]
    if len(set(names)) != len(names):
        raise _err(path, "environments", "two instances share a record_name: each is its own environment in the record")
    if deployer == "polls":  # gates and waves need a deployer that acts on requests (deployments.md §4)
        for env in envs:
            if env.gate == "ask" or len(env.instances) > 1 or any(i.gate == "ask" for i in env.instances):
                raise _err(path, f"environments.{env.name}", "a gate that asks, or more than one instance, needs "
                                                              'deployer = "requests": a deployer that polls main '
                                                              "ships every merge, whatever the factory says")
    return out


def _environment(name: str, raw: object, services: dict[str, bool], path: Path | str) -> Environment:
    where = f"environments.{name}"
    if not NAME.match(name) or not isinstance(raw, dict):
        raise _err(path, where, "an environment is a table under a lowercase name")
    _known(raw, ENV_KEYS, path, where)
    gate = _choice(raw, "gate", GATES, "auto", path, where)
    check = _choice(raw, "replay_check", CHECKS, "report", path, where)
    inst_raw = raw.get("instances") or {}
    if not inst_raw:
        raise _err(path, where, "needs at least one instance ([deploy.environments.<env>.instances.<name>])")
    instances = tuple(_instance(name, n, body, gate, check, services, path) for n, body in inst_raw.items())
    names = [i.name for i in instances]
    waves_raw = raw.get("waves", [names])
    waves: list[tuple[str, ...]] = []
    seen: set[str] = set()
    for wave in waves_raw:
        members = tuple(str(x) for x in wave)
        expanded = [n for n in names if n not in seen] if members == ("*",) else list(members)
        unknown = [m for m in expanded if m not in names]
        if unknown or not expanded:
            raise _err(path, f"{where}.waves", f"names no instance: {', '.join(unknown) or 'an empty wave'}")
        twice = [m for m in expanded if m in seen or expanded.count(m) > 1]
        if twice:
            raise _err(path, f"{where}.waves", f"{', '.join(sorted(set(twice)))} in more than one wave")
        seen |= set(expanded)
        waves.append(tuple(expanded))
    if seen != set(names):
        raise _err(path, f"{where}.waves", f"leaves out {', '.join(sorted(set(names) - seen))}")
    soak = raw.get("soak_minutes", 30)
    if isinstance(soak, bool) or not isinstance(soak, int) or soak < 0:
        raise _err(path, f"{where}.soak_minutes", "a whole number of minutes")
    return Environment(name, instances, gate, check, tuple(waves), soak)


def _instance(env: str, name: str, raw: object, gate: str, check: str, services: dict[str, bool],
              path: Path | str) -> Instance:
    where = f"environments.{env}.instances.{name}"
    if not NAME.match(name) or not isinstance(raw, dict):
        raise _err(path, where, "an instance is a table under a lowercase name")
    _known(raw, INSTANCE_KEYS, path, where)
    places = []
    for i, p in enumerate(raw.get("places") or []):
        kind = str(p.get("kind", "")) if isinstance(p, dict) else ""
        if kind not in PLACE_KINDS:
            raise _err(path, f"{where}.places[{i}]", f"kind is one of {', '.join(PLACE_KINDS)}")
        given = {k: str(v) for k, v in p.items() if k not in ("kind", "serving")}
        if set(given) != PLACE_KINDS[kind]:
            raise _err(path, f"{where}.places[{i}]", f"a {kind} place names {', '.join(sorted(PLACE_KINDS[kind]))}")
        places.append(Place(kind, given, bool(p.get("serving", True))))
    if not places:
        raise _err(path, where, "needs places = [{ kind = ..., ... }]: where it runs")
    health = None
    if isinstance(h := raw.get("health"), dict):
        _known(h, HEALTH_KEYS, path, f"{where}.health")
        if not str(h.get("url", "")).startswith(("http://", "https://")):
            raise _err(path, f"{where}.health.url", "an http(s) URL")
        expect, timeout = h.get("expect", 200), h.get("timeout_seconds", 5)
        if isinstance(expect, bool) or not isinstance(expect, int) or not 100 <= expect <= 599:
            raise _err(path, f"{where}.health.expect", "an HTTP status, e.g. 200")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 0 < timeout <= 60:
            raise _err(path, f"{where}.health.timeout_seconds", "seconds, more than 0 and at most 60")
        health = HealthProbe(str(h["url"]), expect, str(h.get("parts", "")), float(timeout))
    record_name = str(raw.get("record_name", f"{env}/{name}"))
    if not RECORD_NAME.match(record_name):
        raise _err(path, f"{where}.record_name", "letters, digits and . _ / -")
    return Instance(env, name, tuple(places), record_name, str(raw.get("url", "")),
                    health, _choice(raw, "gate", GATES, gate, path, where),
                    _choice(raw, "replay_check", CHECKS, check, path, where))
