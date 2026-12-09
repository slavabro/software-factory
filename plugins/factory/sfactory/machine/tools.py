"""The tools a part needs on a machine, and their installing (docs/designs/machines.md §5): setup's `tools` stage
finds each one and installs what is missing with the machine's package manager. How a tool is found and installed is
data (tools.toml), changed by a project's `[machine.tools.<name>]` and by this machine's own `[machine.tools.<name>]`
in ~/.config/software-factory/factory.toml. No tool, package manager or platform is named in this code."""

from __future__ import annotations

import shlex
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .core import Host, MachineError, Step, StepFailed, must

CATALOG = Path(__file__).with_name("tools.toml")
SPEC_KEYS = ("check", "package", "default", "hint")


@dataclass(frozen=True)
class Catalog:
    """The factory's entries with a project's and a machine's changes on top; `manager` forces a package manager."""

    order: dict[str, list[str]]
    managers: dict[str, dict[str, str]]
    tools: dict[str, dict[str, str]] = field(default_factory=dict)
    manager: str = ""

    def spec(self, name: str) -> dict[str, str]:
        return self.tools.get(name, {})

    def check(self, name: str) -> str:
        return self.spec(name).get("check") or f"command -v {shlex.quote(name)}"

    def install(self, name: str, manager: str | None) -> str:
        spec = self.spec(name)
        if manager and spec.get(manager):
            return spec[manager]
        if spec.get("default"):
            return spec["default"]
        if manager:
            return self.managers[manager]["install"].format(package=shlex.quote(spec.get("package") or name))
        return ""


def base() -> Catalog:
    raw = tomllib.loads(CATALOG.read_text())
    return Catalog({k: list(v) for k, v in raw["order"].items()}, raw["managers"], raw.get("tools", {}))


def parse(raw: object, where: str) -> dict[str, dict[str, str]]:
    """`[machine.tools]`: one table per tool, each key a string; a key is one of SPEC_KEYS or a package manager."""
    if raw is None:
        return {}
    if not isinstance(raw, dict) or not all(isinstance(v, dict) for v in raw.values()):
        raise MachineError(f"{where}: one table per tool ([machine.tools.<name>])")
    known = set(SPEC_KEYS) | set(base().managers)
    out = {}
    for name, spec in raw.items():
        bad = sorted(set(spec) - known)
        if bad:
            raise MachineError(f"{where}.{name}: unknown {', '.join(bad)} (known: {', '.join(sorted(known))})")
        if not all(isinstance(v, str) and v.strip() for v in spec.values()):
            raise MachineError(f"{where}.{name}: each key is a non-empty command or name")
        out[name] = dict(spec)
    return out


def catalog(*changes: dict[str, dict[str, str]], manager: str = "") -> Catalog:
    """The factory's catalog with each layer of changes applied in turn, key by key."""
    cat = base()
    tools = {name: dict(spec) for name, spec in cat.tools.items()}
    for layer in changes:
        for name, spec in layer.items():
            tools.setdefault(name, {}).update(spec)
    if manager and manager not in cat.managers:
        raise MachineError(f"package_manager {manager!r} is not one the factory knows ({', '.join(cat.managers)})")
    return Catalog(cat.order, cat.managers, tools, manager)


def manager(cat: Catalog, host: Host) -> str | None:
    """This machine's package manager: the one forced, else the first of its platform's found on PATH."""
    if cat.manager:
        return cat.manager
    for name in cat.order.get(host.platform, []):
        if host.which(cat.managers[name]["find"]):
            return name
    return None


def ensure(names: list[str], cat: Catalog, host: Host) -> None:
    """Every tool ready: each one missing is installed, then checked again."""
    pm = manager(cat, host)
    for name in names:
        if host.ok(cat.check(name)):
            continue
        command = cat.install(name, pm)
        if not command:
            raise StepFailed(f"{name} is missing and this machine has no package manager the factory knows "
                             f"({', '.join(cat.order.get(host.platform, [])) or 'none for ' + host.platform}): "
                             f"install it, or give [machine.tools.{name}] default = \"<install command>\"")
        print(f"    installing {name}: {command}", flush=True)
        must(host.sh(command), f"installing {name}")
        if not host.ok(cat.check(name)):
            hint = cat.spec(name).get("hint", "")
            raise StepFailed(f"{name} is installed but `{cat.check(name)}` still fails" + (f": {hint}" if hint else ""))


def step(names: list[str], cat: Catalog) -> Step:
    names = list(dict.fromkeys(names))
    return Step("tools", f"tools here: {', '.join(names)} (each missing one is installed)",
                lambda host: ensure(names, cat, host))
