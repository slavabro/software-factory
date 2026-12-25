"""`[support]` in .factory.toml, parsed. What it means is the module's (factory_runtime.support), composed by the
engine; this is stdlib only, so the config check and the settings page read it without the runtime."""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

NUMBERS = ("max_handling", "attempts", "verify_minutes", "reopen_hours", "stuck_minutes", "log_lines")
MODES = ("auto", "ask", "off")
LIGHT_FLOW, AGENT_FLOW = "support", "support-diagnose"  # an operation or a question; a triage and a diagnosis
# support's own flows: their signals are ignored (no loops), and their questions are a person's
OWN_FLOWS = frozenset({LIGHT_FLOW, AGENT_FLOW, "support-sync", "support-close"})
# The factory's own signal kinds and operations (support.toml, the one list): the engine's catalog is built from it, and
# the config check and a settings change refuse a name nothing has before it is merged.
OWN: Mapping[str, Any] = tomllib.loads(Path(__file__).with_name("support.toml").read_text())
OWN_KINDS: tuple[str, ...] = tuple(k["name"] for k in OWN["kind"])
OWN_OPERATIONS: tuple[str, ...] = tuple(o["id"] for o in OWN["operation"])
OWN_EVENTS: frozenset[str] = frozenset(e for k in OWN["kind"] for e in (*k["raises"], *k.get("clears", ())))


class SupportSettingsError(ValueError):
    pass


@dataclass(frozen=True)
class Extra:
    """A project's own signal: `raise_` opens a case, `clear` closes it; `key` names the data that tells causes apart;
    `kind` is what operations name it by."""
    kind: str
    says: str
    raise_: str
    clear: str = ""
    key: tuple[str, ...] = ()


@dataclass(frozen=True)
class Command:
    """A project's own operation."""
    id: str
    says: str
    kinds: tuple[str, ...]
    run: tuple[str, ...]
    when: str = "always"
    mode: str = "auto"


@dataclass(frozen=True)
class SupportSettings:
    enabled: bool = False
    max_handling: int = 1
    attempts: int = 2
    verify_minutes: int = 30
    reopen_hours: int = 24
    stuck_minutes: int = 240
    log_lines: int = 150
    modes: Mapping[str, str] = field(default_factory=dict)
    flows: Mapping[str, str] = field(default_factory=dict)
    signals: tuple[Extra, ...] = ()
    commands: tuple[Command, ...] = ()

    def flow(self, kind: str, triage: bool) -> str:
        return self.flows.get(kind, AGENT_FLOW if triage else LIGHT_FLOW)

    def takes(self, flow: str | None) -> bool:
        """Whether support takes a run of `flow`: it is on, and the flow is none of its own (no loops). What a run's
        signals go by, and whose question about failing the same way again is support's, not the inbox's."""
        return self.enabled and flow not in OWN_FLOWS and flow not in self.flows.values()


def _words(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) and v for v in value)


def _command(item: Any, where: str) -> Command:
    ok = (isinstance(item, dict) and set(item) <= {"id", "says", "kinds", "run", "when", "mode"}
          and isinstance(item.get("id"), str) and isinstance(item.get("says"), str)
          and _words(item.get("kinds")) and _words(item.get("run")) and item.get("run")
          and item.get("when", "always") in ("always", "triage") and item.get("mode", "auto") in MODES)
    if not ok:
        raise SupportSettingsError(f"{where}: [[support.operation]] takes id, says, kinds (list), run (a command as a "
                                   "list), when (always | triage), mode (auto | ask | off)")
    return Command(item["id"], item["says"], tuple(item["kinds"]), tuple(item["run"]), item.get("when", "always"),
                   item.get("mode", "auto"))


def parse(raw: Any, where: str) -> SupportSettings:
    if not isinstance(raw, dict):
        raise SupportSettingsError(f"{where}: [support] must be a table")
    known = {"enabled", "operations", "flows", "signal", "operation", *NUMBERS}
    if unknown := sorted(set(raw) - known):
        raise SupportSettingsError(f"{where}: unknown key support.{unknown[0]} (known: {', '.join(sorted(known))})")
    values: dict[str, Any] = {}
    if "enabled" in raw:
        if not isinstance(raw["enabled"], bool):
            raise SupportSettingsError(f"{where}: support.enabled must be true or false")
        values["enabled"] = raw["enabled"]
    for name in NUMBERS:
        if name in raw:
            value = raw[name]
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise SupportSettingsError(f"{where}: support.{name} must be a whole number above 0")
            values[name] = value
    modes = raw.get("operations", {})
    if not isinstance(modes, dict) or not all(v in MODES for v in modes.values()):
        raise SupportSettingsError(f"{where}: support.operations is operation = \"auto\" | \"ask\" | \"off\"")
    flows = raw.get("flows", {})
    if not isinstance(flows, dict) or not all(isinstance(v, str) for v in flows.values()):
        raise SupportSettingsError(f"{where}: [support.flows] is kind = \"flow id\"")
    signals = []
    for item in raw.get("signal", []):
        ok = (isinstance(item, dict) and set(item) <= {"kind", "says", "raise", "clear", "key"}
              and all(isinstance(item.get(k), str) and item[k].strip() for k in ("kind", "says", "raise"))
              and isinstance(item.get("clear", ""), str) and _words(item.get("key", [])))
        if not ok:
            raise SupportSettingsError(f"{where}: [[support.signal]] takes kind, says (a sentence), raise (an event), "
                                       "clear, key (names)")
        signals.append(Extra(item["kind"], item["says"], item["raise"], item.get("clear", ""),
                             tuple(item.get("key", []))))
    commands = tuple(_command(item, where) for item in raw.get("operation", []))
    return SupportSettings(modes=dict(modes), flows=dict(flows), signals=tuple(signals), commands=commands, **values)


def problems(settings: SupportSettings) -> list[str]:
    """What the parse cannot see, in words: names that clash with the factory's, or that nothing has. Said by the config
    check and refused by a settings change; the engine acts on no case of a project whose settings have one."""
    ids = [*OWN_OPERATIONS, *(c.id for c in settings.commands)]
    named = set(OWN_KINDS) | {s.kind for s in settings.signals}
    return [*(f"support.signal: {s.kind} is one of the factory's own kinds" for s in settings.signals
              if s.kind in OWN_KINDS),
            *(f"support.signal {s.kind}: {e} is read by the factory's own kinds first, so it would never reach it"
              for s in settings.signals for e in (s.raise_, s.clear) if e in OWN_EVENTS),
            *(f"support.operation: {i} is defined twice" for i in sorted({i for i in ids if ids.count(i) > 1})),
            *(f"support.operation {c.id}: nothing raises {k}" for c in settings.commands for k in c.kinds
              if k not in named),
            *(f"support.operations: there is no operation {i}" for i in settings.modes if i not in ids),
            *(f"support.flows: there is no signal kind {k}" for k in settings.flows if k not in named)]
