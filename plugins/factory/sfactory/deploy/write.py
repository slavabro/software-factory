"""A change to a product's delivery policy (policy.py) as new `.factory.toml` text, with what it changes in words.

A change is fields named `<where>.<key>` (`release` at the project's level): `production.gate = "ask"`,
`production/eu.gate = ""` (an instance's own value removed: it follows its environment again). Each is checked by its
setting's own entry, then the whole `[deploy]` is read back by the reader every run uses: what is written is what
runs, or nothing is.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import tomledit
from . import policy
from .settings import DeploySettings, DeploySettingsError, parse


@dataclass(frozen=True)
class Change:
    where: str  # "" (the project), an environment, or environment/instance
    setting: policy.Setting
    before: Any
    after: Any

    @property
    def field(self) -> str:
        return f"{self.where}.{self.setting.key}" if self.where else self.setting.key

    def words(self) -> dict[str, str]:
        """The change as a person reads it before saying yes: where, what, before → after, and what it will mean."""
        s = self.setting
        return {"where": self.where or "the project", "setting": s.label, "before": s.words(self.before),
                "after": s.words(self.after), "means": s.means(self.after), "field": self.field,
                "was": str(self.before)}


def current(deploy: DeploySettings, where: str, setting: policy.Setting) -> Any:
    """A setting's value at a place, as runs read it (an instance's own, else its environment's)."""
    if not where:
        return getattr(deploy, setting.key)
    env_name, _, inst_name = where.partition("/")
    env = next((e for e in deploy.environments if e.name == env_name), None)
    if env is None:
        raise DeploySettingsError(f"no environment {env_name!r}")
    if not inst_name:
        return getattr(env, setting.key)
    inst = next((i for i in env.instances if i.name == inst_name), None)
    if inst is None:
        raise DeploySettingsError(f"no instance {where!r}")
    return getattr(inst, setting.key)


def _table(where: str) -> tuple[str, ...]:
    if not where:
        return ("deploy",)
    env, _, inst = where.partition("/")
    return ("deploy", "environments", env) + (("instances", inst) if inst else ())


def _level(where: str) -> str:
    return policy.PROJECT if not where else policy.INSTANCE if "/" in where else policy.ENVIRONMENT


def _value(setting: policy.Setting, raw: str) -> Any:
    if setting.options:
        return raw
    try:
        return int(raw)
    except ValueError:
        raise DeploySettingsError(f"{setting.label}: a whole number of {setting.unit or 'units'}") from None


def apply(text: str, fields: dict[str, str], path: Path | str = ".factory.toml") -> tuple[str, list[Change]]:
    """`.factory.toml`'s text with the policy fields applied: (new text, what changed). An instance given "", or its
    environment's value, keeps no value of its own (it follows its environment). DeploySettingsError says what is
    wrong."""
    before = parse(tomllib.loads(text).get("deploy"), path)
    if not before.declared:
        raise DeploySettingsError(f"{path} declares no [deploy]")
    new, changes = text, []
    for name, raw in sorted(fields.items()):
        where, _, key = name.rpartition(".")
        setting = policy.BY_KEY.get(key)
        if setting is None or _level(where) not in setting.levels:
            raise DeploySettingsError(f"{name}: not a setting that can be set there "
                                      f"(settings: {', '.join(s.key for s in policy.SETTINGS)})")
        now = parse(tomllib.loads(new).get("deploy"), path)  # as changed so far: an environment's change comes first
        was = current(now, where, setting)
        inherited = current(now, where.partition("/")[0], setting) if _level(where) == policy.INSTANCE else None
        try:
            after = inherited if raw == "" and inherited is not None else setting.check(_value(setting, raw))
        except ValueError as e:
            raise DeploySettingsError(f"{setting.label}: {e}") from None
        if after == was:
            continue  # already so
        try:  # an instance's value equal to its environment's is not kept: it follows the environment again
            new = tomledit.set_key(new, _table(where), key, None if after == inherited else after)
        except tomledit.TomlEditError as e:
            raise DeploySettingsError(str(e)) from None
        changes.append(Change(where, setting, was, after))
    got = parse(tomllib.loads(new).get("deploy"), path)
    for c in changes:  # read back as written: the reader and the writer agree, or nothing is written
        if current(got, c.where, c.setting) != c.after:
            raise DeploySettingsError(f"{c.field} could not be written as read; nothing changed")
    return new, changes

