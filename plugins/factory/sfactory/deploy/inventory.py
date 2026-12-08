"""The live inventory (docs/designs/instances.md): which instances each environment has, where each runs and who holds
it, kept in the record. A machine joins an instance with `factory machine setup` and retires it with teardown; the
repository keeps only the rules each instance follows (settings.py). No PR adds, moves or removes an instance.

An instance's entry is a record's to keep (records.py: `entries`, `entry`, `put`); what an entry may be, how it is
joined, held and retired, and how it reads with its environment's rules is here, the same for every record.

The hold: one machine holds an instance at a time. `generation` goes up each time it changes hands, and the product's
deployer compares the generation it was given (`.factory-instance.json`, the product contract) with the record's
before every rollout: a deployer that is behind no longer holds the instance and ships nothing (a fencing token).
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from .settings import NAME, PLACE_KINDS, DeploySettings, Environment, Instance, Place, record_name

INSTANCE_FILE = ".factory-instance.json"  # in the product's checkout: which instance this machine runs, and its hold


class InventoryError(ValueError):
    """An instance can't join, be taken or retired, in words."""


@dataclass(frozen=True)
class Entry:
    """One instance as the record keeps it."""

    environment: str
    instance: str
    place: Place
    labels: tuple[str, ...] = ()
    url: str = ""  # its address, when given at join; else its environment's template fills it
    holder: str = ""  # the machine that holds it; "" once retired
    generation: int = 0
    since: str = ""  # when the holder took it, or when it was retired (ISO, UTC)
    retired: bool = False
    seen: str = ""  # when its deployer last checked in (ISO, UTC): kept apart in the record, never in to_json

    @property
    def record_name(self) -> str:
        return record_name(self.environment, self.instance)

    @property
    def key(self) -> str:
        return f"{self.environment}/{self.instance}"

    def to_json(self) -> str:
        d = asdict(self)
        d.pop("seen")
        d["place"] = {"kind": self.place.kind, **self.place.where}
        d["labels"] = list(self.labels)
        return json.dumps(d, sort_keys=True)

    @classmethod
    def from_json(cls, text: str) -> Entry | None:
        """An entry as written by to_json; None for one that doesn't read as one (it is left alone, never guessed)."""
        try:
            d = json.loads(text)
            p = dict(d["place"])
            kind = str(p.pop("kind"))
            if kind not in PLACE_KINDS or not NAME.match(str(d["instance"])):
                return None
            return cls(str(d["environment"]), str(d["instance"]), Place(kind, {k: str(v) for k, v in p.items()}),
                       tuple(str(x) for x in d.get("labels", [])), str(d.get("url", "")), str(d.get("holder", "")),
                       int(d.get("generation", 0)), str(d.get("since", "")), bool(d.get("retired", False)))
        except (ValueError, KeyError, TypeError):
            return None


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _at(stamp: str) -> float | None:
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def silent(env: Environment, e: Entry, at: float | None = None) -> bool:
    """Not seen within the environment's silent_after_minutes: neither its deployer's last check-in nor its joining
    is that recent. An entry with neither time is not called silent (nothing says how old it is)."""
    times = [t for t in (_at(e.seen), _at(e.since)) if t is not None]
    return bool(times) and (time.time() if at is None else at) - max(times) > env.silent_after_minutes * 60


def resolve(env: Environment, e: Entry, at: float | None = None) -> Instance:
    """The entry with its environment's rules: its address (given, else the template), its health check at that
    address, its policy (its groups', else the environment's), and whether it is silent."""
    url = e.url or env.address(e.place.machine or e.place.words(), e.instance)
    return Instance(env.name, e.instance, (e.place,), e.record_name, url, env.health.at(url) if env.health else None,
                    env.setting("gate", e.labels), env.setting("replay_check", e.labels), e.labels, e.holder,
                    e.generation, e.since, e.seen, silent(env, e, at))


def instances(deploy: DeploySettings, root: Path, record: Any, environment: str = "",
              with_silent: bool = False) -> list[Instance]:
    """The project's (or one environment's) instances that aren't retired, in environment order then join order:
    the ones that answer, or every one `with_silent` (a page shows the silent ones apart). Raises what the record
    raises when it can't be read."""
    out = []
    for env in deploy.environments:
        if environment and env.name != environment:
            continue
        live = [e for e in record.entries(root, env.name) if not e.retired]
        out += [i for e in sorted(live, key=lambda e: (e.since, e.instance))
                if (i := resolve(env, e)) and (with_silent or not i.silent)]
    return out


def short(deploy: DeploySettings, live: list[Instance]) -> list[str]:
    """The environments with fewer instances than their floor, in words: a finding, never an action."""
    return [f"{env.name} has {n} of at least {env.min_instances} instances"
            for env in deploy.environments if (n := sum(1 for i in live if i.environment == env.name)) < env.min_instances]


def join(deploy: DeploySettings, root: Path, record: Any, environment: str, name: str, place: Place, machine: str,
         labels: tuple[str, ...] | None = None, url: str = "", take: bool = False,
         alive: Callable[[Instance], bool] = lambda i: False) -> Entry:
    """Join (or keep holding) instance `name` of `environment` from `place`, held by `machine`. Refused when its
    environment doesn't admit the place, when it is full, or when another machine holds it (`take` takes it from a
    holder that is not `alive`). The hold is written, then read back: a machine that loses a race is told so."""
    env = deploy.environment(environment)
    if env is None:
        raise InventoryError(f"no environment {environment!r} in [deploy] (environments: "
                             f"{', '.join(e.name for e in deploy.environments) or 'none'})")
    if "join" not in record.can:
        raise InventoryError(f"its record ({deploy.record}) keeps no instances that join: it places them itself")
    if not NAME.match(name):
        raise InventoryError(f"{name!r} can't name an instance: lowercase letters, digits and -, from a letter")
    if not env.admits(place):
        rules = ", ".join(f"{p.kind}" + "".join(f" {k}={v}" for k, v in p.where.items()) for p in env.places)
        raise InventoryError(f"{environment} admits instances from {rules}, not {place.kind} {place.words()}")
    current = record.entry(root, record_name(environment, name))
    held = current is not None and not current.retired
    if held and current.holder != machine:
        if not take:
            raise InventoryError(f"{current.key} is held by {current.holder} since {current.since}: tear it down "
                                 "there first, or --take it when that machine is gone")
        if alive(resolve(env, current)):
            raise InventoryError(f"{current.key} answers healthy on {current.holder}: it is not gone, so it is not "
                                 "taken; tear it down there first")
    if not held and env.max_instances:
        live = [e for e in record.entries(root, environment) if not e.retired]
        if len(live) >= env.max_instances:
            raise InventoryError(f"{environment} already has {len(live)} of at most {env.max_instances} instances "
                                 f"({', '.join(e.instance for e in live)})")
    same = held and current.holder == machine
    entry = Entry(environment, name, place,
                  tuple(labels) if labels is not None else (current.labels if current else ()),
                  url or (current.url if same else ""), machine,
                  current.generation if same else (current.generation if current else 0) + 1,
                  current.since if same else now())
    if same and entry == current:
        return entry
    record.put(root, entry)
    back = record.entry(root, entry.record_name)
    if back is None or back.holder != machine or back.generation != entry.generation:
        raise InventoryError(f"{entry.key} changed hands while joining (now {back.holder if back else 'nobody'}): "
                             "another machine joined it at the same time")
    return entry


def retire(root: Path, record: Any, environment: str, name: str, machine: str, anyway: bool = False) -> Entry | None:
    """Retire the instance: nothing ships to it again and its history stays. Only its holder retires it, unless
    `anyway` (a machine that is gone, retired from elsewhere). None when there is nothing to retire."""
    current = record.entry(root, record_name(environment, name))
    if current is None or current.retired:
        return None
    if current.holder != machine and not anyway:
        raise InventoryError(f"{current.key} is held by {current.holder}, not {machine}: retire it there, or "
                             "--retire-only from anywhere once that machine is gone")
    gone = replace(current, holder="", retired=True, since=now())
    record.put(root, gone)
    return gone


def contract(instance: Instance, machine: str) -> dict[str, Any]:
    """What the product reads from `.factory-instance.json`: which instance it runs and the hold it was given."""
    return {"environment": instance.environment, "instance": instance.name, "record_name": instance.record_name,
            "machine": machine, "labels": list(instance.labels), "url": instance.url,
            "generation": instance.generation}
