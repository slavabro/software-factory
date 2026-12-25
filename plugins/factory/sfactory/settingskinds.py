"""The kinds of settings a face may change, and the one way they change: the `settings.change` action's flow
(plugins/factory/sdlc/flows/settings-change.json) runs `factory step settings-change`, which publishes the kind's
change as one PR off the default branch (CLAUDE.md rule 9: a face checks and previews, the flow changes).

A kind takes fields, never a file's content or a path: it decides which files it touches, and `flow.publish_change`
refuses any other, so the action can't write an arbitrary file. Each reads the file from the tree off origin's default
branch and applies the fields to that, never to a copy a face read earlier.

    tasks          the project's tasks.toml, from the Tasks page's fields (sfactory/tasks/form.py)
    ci             [ci] in .factory.toml, and the router workflow when it must follow (sfactory/ci/control.py)
    deploy-policy  the delivery policy in .factory.toml (sfactory/deploy/write.py)
    verify         [verify] commands in .factory.toml, one per line (`commands`)
    template       a copy of one of the factory's document templates, for the project to change (`name`)
    executors      [sdlc] runs_in in .factory.toml: where a flow that does not say may run (`runs_in`, space-separated)
    support        [support] in .factory.toml: `enabled` (yes or no), its numbers, and `operations` (id=mode,
                   space-separated)
    dispatch       [dispatch] in .factory.toml: what the dispatch flow may start (numbers, max_parallel empty for
                   the machine's alone; lists space-separated)
    limits         [limits] in .factory.toml: the stop rule's window and its limit on each of the ruler's numbers
    landing        [landing] in .factory.toml: the lane onto the default branch (numbers; ask_after_repair a word;
                   unasked flow ids, space-separated)
    review         [review] in .factory.toml: what a "You decide" step shows, and `lenses_at_once` (empty: every
                   lens a review chose)
    settings       any one-value setting of .factory.toml, by `<section>.<key>` (`writable`): the project's settings
                   form (a list one item per line; empty: back to its default)
"""

from __future__ import annotations

import dataclasses
import fnmatch
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import config as config_mod
from . import flow as flow_mod
from . import identity, practices, supportsettings, templates, tomledit
from . import sdlc as sdlc_mod
from .ci import control as ci_control
from .ci import write as ci_write
from .ci.settings import CiSettingsError
from .config import CONFIG_NAME, Config
from .deploy import write as deploy_write
from .deploy.settings import DeploySettingsError
from .tasks import form as tasks_form
from .tasks import settings as tasks_settings

Change = Callable[[Path], tuple[list[str], str, str]]  # (tree) -> (paths it may touch, title, body)


class KindError(ValueError):
    """A change that can't be made: an unknown kind or name, a bad field, nothing to change; the reason in words."""


@dataclass(frozen=True)
class Kind:
    key: str  # "tasks", "ci", "deploy-policy", "template"
    prefix: str  # its branch prefix: "factory/tasks-settings", ...
    change: Callable[[Config, str, dict[str, str]], Change]  # (cfg, name, fields)


def _no_name(kind: str, name: str) -> None:
    if name:
        raise KindError(f"a {kind} change takes no name (given {name!r})")


def _tasks(cfg: Config, name: str, fields: dict[str, str]) -> Change:
    _no_name("tasks", name)
    rel = f"{cfg.sdlc.dir}/{tasks_settings.FILE}"

    def change(tree: Path) -> tuple[list[str], str, str]:
        target = tree / rel
        before = target.read_text() if target.is_file() else None
        now = tasks_settings.parse(before, rel) if before is not None else None
        text = tasks_form.render_settings(tasks_form.settings_from_form(now, rel, fields))
        if text == before:
            raise KindError(f"nothing to change: the form matches {rel}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        return [rel], f"tasks: {rel} from the Desk", (
            f"The project's task settings, changed on the Desk's Tasks page.\n\n```toml\n{text}```\n")
    return change


def _deploy_policy(cfg: Config, name: str, fields: dict[str, str]) -> Change:
    _no_name("delivery policy", name)

    def change(tree: Path) -> tuple[list[str], str, str]:
        path = tree / CONFIG_NAME
        text, changes = deploy_write.apply(path.read_text() if path.is_file() else "", fields)
        if not changes:
            raise KindError("nothing to change: the form matches the project's [deploy]")
        path.write_text(text)
        said = [c.words() for c in changes]
        lines = "\n".join(f"- **{w['where']} · {w['setting']}:** {w['before']} → {w['after']}"
                          + (f" ({w['means']})" if w["means"] else "") for w in said)
        title = (f"deploy({said[0]['where']}): {said[0]['setting'].lower()} → {said[0]['after'].lower()}"
                 if len(said) == 1 else f"deploy: {len(said)} changes to the delivery policy")
        body = (f"Changes how releases reach {identity.label(cfg.project)}'s environments, from the Solo Desk:\n\n"
                f"{lines}\n\nOnly `.factory.toml` changes. Delivery reads the default branch, so it applies once "
                "this merges.")
        return [CONFIG_NAME], title, body
    return change


def _template(cfg: Config, name: str, fields: dict[str, str]) -> Change:
    if name not in templates.factory_templates():
        raise KindError(f"no factory template {name!r} (the factory's: {', '.join(sorted(templates.factory_templates()))})")
    if fields:
        raise KindError(f"a template override takes no fields (given {', '.join(sorted(fields))})")
    rel = f"{cfg.sdlc.dir}/templates/{name}.md"

    def change(tree: Path) -> tuple[list[str], str, str]:
        target = tree / rel
        if target.exists():
            raise KindError(f"nothing to change: {rel} is the project's own already; change it in the repo")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(templates.override_text(name))
        return [rel], f"sdlc: override the {name} template", (
            f"A copy of the factory's `{name}` template in `{rel}`, for this project to change. It names the factory "
            "version it was copied from, so the Desk can say when that one changes.")
    return change


def _verify(cfg: Config, name: str, fields: dict[str, str]) -> Change:
    _no_name("verify", name)
    if set(fields) - {"commands"}:
        raise KindError(f"a verify change takes only `commands` (given {', '.join(sorted(set(fields) - {'commands'}))})")
    commands = [line.strip() for line in fields.get("commands", "").splitlines() if line.strip()]
    if not commands:
        raise KindError("verify: give at least one command, one per line")

    def change(tree: Path) -> tuple[list[str], str, str]:
        path = tree / CONFIG_NAME
        text = path.read_text() if path.is_file() else ""
        new = tomledit.set_key(text, ("verify",), "commands", commands, create=True)
        config_mod.parse(tree, new, path)  # what is written is what every run reads
        if new == text:
            raise KindError("nothing to change: [verify] commands already says that")
        path.write_text(new)
        shown = "\n".join(commands)
        return [CONFIG_NAME], "verify: the commands that prove the code works", (
            f"Sets `[verify] commands` in `{CONFIG_NAME}`:\n\n```\n{shown}\n```\n\nRuns read the default branch, "
            "so it applies once this merges.")
    return change


def _executors(cfg: Config, name: str, fields: dict[str, str]) -> Change:
    _no_name("executors", name)
    if set(fields) - {"runs_in"}:
        raise KindError(f"an executors change takes only `runs_in` (given {', '.join(sorted(set(fields) - {'runs_in'}))})")
    chosen = fields.get("runs_in", "").split()
    known = sdlc_mod.load_catalog().executors  # the one list of executors
    if not chosen or set(chosen) - set(known):
        raise KindError(f"executors: give runs_in as one or both of {', '.join(known)}, space-separated")

    def change(tree: Path) -> tuple[list[str], str, str]:
        path = tree / CONFIG_NAME
        text = path.read_text() if path.is_file() else ""
        new = tomledit.set_key(text, ("sdlc",), "runs_in", chosen, create=True)
        config_mod.parse(tree, new, path)  # what is written is what every run reads
        if new == text:
            raise KindError("nothing to change: [sdlc] runs_in already says that")
        path.write_text(new)
        return [CONFIG_NAME], f"sdlc: flows with no runs_in run in {' and '.join(chosen)}", (
            f"Sets `[sdlc] runs_in` in `{CONFIG_NAME}`: where a flow that does not say may run.\n\n"
            "Runs already open finish where they started; a start reads the default branch, so it applies once this merges.")
    return change


def _support(cfg: Config, name: str, fields: dict[str, str]) -> Change:
    _no_name("support", name)
    known = ("enabled", "operations", *supportsettings.NUMBERS)
    if unknown := sorted(set(fields) - set(known)):
        raise KindError(f"a support change takes only {', '.join(known)} (given {', '.join(unknown)})")
    changes: list[tuple[tuple[str, ...], str, str | int | bool]] = []
    if "enabled" in fields:
        if fields["enabled"] not in ("yes", "no"):
            raise KindError("support: enabled is yes or no")
        changes.append((("support",), "enabled", fields["enabled"] == "yes"))
    for number in supportsettings.NUMBERS:
        if number in fields:
            if not (fields[number].isascii() and fields[number].isdigit()):
                raise KindError(f"support: {number} is a whole number above 0")
            changes.append((("support",), number, int(fields[number])))
    for item in fields.get("operations", "").split():
        id, _, mode = item.partition("=")
        if not id or mode not in supportsettings.MODES:
            raise KindError(f"support: operations are id=mode, space-separated, each mode one of "
                            f"{', '.join(supportsettings.MODES)} (given {item!r})")
        changes.append((("support", "operations"), id, mode))

    def change(tree: Path) -> tuple[list[str], str, str]:
        path = tree / CONFIG_NAME
        text = path.read_text() if path.is_file() else ""
        new, said = text, []
        for table, key, value in changes:
            after = tomledit.set_key(new, table, key, value, create=True)
            if after != new:
                said.append(f"{'.'.join((*table, key))} = {tomledit.value(value)}")
            new = after
        support = config_mod.parse(tree, new, path).support  # what is written is what support reads
        if wrong := supportsettings.problems(support):
            raise KindError(f"support: {'; '.join(wrong)}")
        if new == text:
            raise KindError("nothing to change: [support] already says that")
        path.write_text(new)
        shown = "\n".join(said)
        return [CONFIG_NAME], f"support: {said[0]}" if len(said) == 1 else f"support: {len(said)} settings", (
            f"Changes `[support]` in `{CONFIG_NAME}`:\n\n```\n{shown}\n```\n\nSupport reads the default branch, so it "
            "applies once this merges.")
    return change


def _ci(cfg: Config, name: str, fields: dict[str, str]) -> Change:
    return ci_control.settings_change(cfg, name, fields)


def _dispatch(cfg: Config, name: str, fields: dict[str, str]) -> Change:
    _no_name("dispatch", name)
    numbers, lists, words = ("max_parallel",), ("kinds", "flows", "ask_kinds"), ("auto_approve",)
    if not fields or set(fields) - {*numbers, *lists, *words}:
        raise KindError(f"a dispatch change takes {', '.join((*numbers, *lists, *words))}")
    values: dict[str, object] = {}
    for key, text in fields.items():
        if key in numbers:
            if text.strip() and not text.strip().isdigit():
                raise KindError(f"dispatch: {key} is a whole number, or nothing for the machine's alone")
            values[key] = int(text) if text.strip() else None
        else:
            values[key] = text.split() if key in lists else text.strip()

    def change(tree: Path) -> tuple[list[str], str, str]:
        path = tree / CONFIG_NAME
        before = path.read_text() if path.is_file() else ""
        text = before
        for key, value in values.items():
            try:
                text = tomledit.set_key(text, ("dispatch",), key, value, create=True)
            except tomledit.TomlEditError:  # nothing to remove: no [dispatch] says it
                pass
        config_mod.parse(tree, text, path)  # what is written is what every run reads
        if text == before:
            raise KindError("nothing to change: [dispatch] already says that")
        path.write_text(text)
        lines = "\n".join(f"- `{k}` = `{v}`" for k, v in values.items())
        return [CONFIG_NAME], "dispatch: what the dispatch flow may start", (
            f"Changes `[dispatch]` in `{CONFIG_NAME}`:\n\n{lines}\n\nRuns read the default branch, so it applies "
            "once this merges.")
    return change


def _section(section: str, cls: type, what: str, reader: str) -> Callable[[Config, str, dict[str, str]], Change]:
    """A kind that writes one section of .factory.toml whose keys are the fields of `cls`, each as its default's type:
    a whole number, a word, or a list (space-separated); a count with no default of its own (None) is a whole number,
    or empty to take the key out (its derived default again)."""
    def kind(cfg: Config, name: str, fields: dict[str, str]) -> Change:
        _no_name(section, name)
        defaults = cls()
        known = [f.name for f in dataclasses.fields(cls)]
        if not fields or set(fields) - set(known):
            raise KindError(f"a {section} change takes {', '.join(known)}")
        optional = [key for key in fields if getattr(defaults, key) is None and not fields[key].strip()]
        numbers = [key for key in fields if key not in optional and (isinstance(getattr(defaults, key), int)
                                                                    or getattr(defaults, key) is None)]
        if bad := [key for key in numbers if not (fields[key].strip().isascii() and fields[key].strip().isdigit())]:
            raise KindError(f"{section}: {bad[0]} is a whole number")
        values: dict[str, object] = {key: None if key in optional else int(text) if key in numbers else text.split()
                                     if isinstance(getattr(defaults, key), list) else text.strip()
                                     for key, text in fields.items()}

        def change(tree: Path) -> tuple[list[str], str, str]:
            path = tree / CONFIG_NAME
            before = path.read_text() if path.is_file() else ""
            text = before
            for key, value in values.items():
                try:
                    text = tomledit.set_key(text, (section,), key, value, create=True)
                except tomledit.TomlEditError:  # nothing to take out: no [section] says it
                    pass
            config_mod.parse(tree, text, path)  # what is written is what its readers read
            if text == before:
                raise KindError(f"nothing to change: [{section}] already says that")
            path.write_text(text)
            lines = "\n".join(f"- `{k}` = `{v}`" for k, v in values.items())
            return [CONFIG_NAME], f"{section}: {what}", (
                f"Changes `[{section}]` in `{CONFIG_NAME}`:\n\n{lines}\n\n{reader} read the default branch, so it "
                "applies once this merges.")
        return change
    return kind


# Settings another kind writes, for what it changes beyond the one key: [ci] rewrites the router workflow with it, and the
# delivery policy is said in its own words. The project's settings form leaves them to those kinds' forms.
ELSEWHERE = (*(f"ci.{k}" for k in ci_write.FORM_KEYS), "deploy.release")  # CI's own form, the delivery policy


def writable(name: str) -> bool:
    """Whether the `settings` kind writes this setting: one of config.declared(), and no other kind's. A table
    (config.TABLES) is written as its TOML (tomledit.set_table), the rest as one value."""
    return name in config_mod.declared() and not any(fnmatch.fnmatchcase(name, p) for p in ELSEWHERE)


def _typed(name: str, text: str, default: object) -> object:
    """What a form typed for `name`, as its default's type: yes or no, a whole number, a list (one item per line), a
    line; a setting with no default takes a number when it is one. "" is None: the key goes, and its default holds."""
    text = text.strip()
    if not text:
        return None
    if isinstance(default, bool):
        if text not in ("yes", "no", "true", "false"):
            raise KindError(f"{name}: yes or no")
        return text in ("yes", "true")
    if isinstance(default, int):
        if not (text.isascii() and text.isdigit()):
            raise KindError(f"{name}: a whole number")
        return int(text)
    if isinstance(default, (list, tuple)):
        items = [line.strip() for line in text.splitlines() if line.strip()]
        if default and all(isinstance(v, int) for v in default):
            if not all(i.isascii() and i.isdigit() for i in items):
                raise KindError(f"{name}: whole numbers, one per line")
            return [int(i) for i in items]
        return items
    if default is None:
        try:
            return int(text) if text.isdigit() else float(text)
        except ValueError:
            return text
    return text


def apply(cfg: Config, text: str, fields: dict[str, str]) -> tuple[str, list[tuple[str, str, str]]]:
    """`.factory.toml`'s text with the form's settings written (each `<section>.<key>`, writable), checked by the
    reader every run uses, and (setting, before, after) for each that changes. KindError when a field can't be."""
    if not fields:
        raise KindError("give at least one setting, as <section>.<key>")
    if bad := sorted(n for n in fields if not writable(n)):
        why = ("no such setting (`factory engine get settings`)" if bad[0] not in config_mod.declared()
               else "its own form sets it (CI's settings, the delivery policy)")
        raise KindError(f"{bad[0]} can't be set here: {why}")
    defaults = Config(root=cfg.root)
    new, rows = text, []
    for name, typed in fields.items():
        if name in config_mod.TABLES:
            written = config_mod.as_written(new, name)
            try:
                after = tomledit.set_table(new, tuple(name.split(".")), typed)
            except tomledit.TomlEditError as e:
                raise KindError(str(e)) from None
            now = config_mod.as_written(after, name)
            if now != written:
                rows.append((name, "default" if written is None else tomledit.inline(written),
                             "default" if now is None else tomledit.inline(now)))
                new = after
            continue
        table, _, key = name.rpartition(".")
        value = _typed(name, typed, config_mod.in_force(defaults, name))
        written = config_mod.as_written(new, name)
        if (value is None and written is None) or (
                value is not None and value == config_mod.plain(config_mod.in_force(cfg, name, written))):
            continue  # the form says what holds already (a whole form is sent, each field as it was shown)
        after = tomledit.set_key(new, tuple(table.split(".")), key, value, create=True)  # type: ignore[arg-type]
        if after != new:
            before = config_mod.as_written(new, name)
            rows.append((name, "default" if before is None else tomledit.value(before),
                         "default" if value is None else tomledit.value(value)))  # type: ignore[arg-type]
        new = after
    parsed = config_mod.parse(cfg.root, new, cfg.root / CONFIG_NAME)  # what is written is what every run reads
    if wrong := supportsettings.problems(parsed.support):
        raise KindError(f"support: {'; '.join(wrong)}")
    return new, rows


def _practice(cfg: Config, name: str, fields: dict[str, str]) -> Change:
    """The project's addendum to one of the factory's practices, its waivers among it (practices.addendum_change)."""
    if set(fields) != {"addendum"}:
        raise KindError(f"a practice change takes only `addendum` (given {', '.join(sorted(fields)) or 'nothing'})")
    rel, text = practices.addendum_change(cfg, name, fields["addendum"])  # refused here, before a run makes a tree

    def change(tree: Path) -> tuple[list[str], str, str]:
        target = tree / rel
        before = target.read_text() if target.is_file() else ""
        if before == text:
            raise KindError(f"nothing to change: {rel} already says that")
        if text:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        else:
            target.unlink()
        waivers = practices.waivers_of(text)
        said = ("\n\nIts waivers:\n\n" + "\n".join(f"- `{w.rule}`: {w.reason}" for w in waivers)) if waivers else ""
        return [rel], f"practice: the project's addendum to {name}", (
            (f"Sets `{rel}`, this project's addendum to the factory's `{name}` practice: the builders and the "
             f"`{name}` reviewer read it after the practice.{said}" if text else
             f"Takes out `{rel}`: the factory's `{name}` practice holds here as it ships.")
            + "\n\nRuns read the default branch, so this applies once it merges.")
    return change


def _settings(cfg: Config, name: str, fields: dict[str, str]) -> Change:
    _no_name("settings", name)
    apply(cfg, "", fields)  # a field it can't take is refused here, before a run makes a tree

    def change(tree: Path) -> tuple[list[str], str, str]:
        path = tree / CONFIG_NAME
        text, rows = apply(cfg, path.read_text() if path.is_file() else "", fields)
        if not rows:
            raise KindError("nothing to change: .factory.toml already says that")
        path.write_text(text)
        lines = "\n".join(f"- `{n}`: {b} → {a}" for n, b, a in rows)
        title = f"settings: {rows[0][0]} → {rows[0][2]}" if len(rows) == 1 else f"settings: {len(rows)} changes"
        return [CONFIG_NAME], title, (f"Changes `{CONFIG_NAME}`, from the project's settings:\n\n{lines}\n\n"
                                      "Runs read the default branch, so it applies once this merges.")
    return change


_limits = _section("limits", config_mod.Limits, "the stop rule's limits", "Dispatch and support")
_landing = _section("landing", config_mod.Landing, "the lane onto the default branch", "The lane and the delivery flows")
_review = _section("review", config_mod.Review, "what a review shows, and how many lenses it runs at once", "Reviews")


KINDS: dict[str, Kind] = {k.key: k for k in (
    Kind("tasks", "factory/tasks-settings", _tasks),
    Kind("ci", "factory/ci-settings", _ci),
    Kind("deploy-policy", "factory/deploy-policy", _deploy_policy),
    Kind("verify", "factory/verify-settings", _verify),
    Kind("template", "factory/template", _template),
    Kind("executors", "factory/executors-settings", _executors),
    Kind("support", "factory/support-settings", _support),
    Kind("dispatch", "factory/dispatch-settings", _dispatch),
    Kind("limits", "factory/limits-settings", _limits),
    Kind("landing", "factory/landing-settings", _landing),
    Kind("review", "factory/review-settings", _review),
    Kind("settings", "factory/settings", _settings),
    Kind("practice", "factory/practice", _practice),
)}

REFUSALS = (KindError, practices.PracticeError, flow_mod.FlowError, tasks_settings.SettingsError, CiSettingsError, DeploySettingsError,
            ci_control.ProviderError, config_mod.ConfigError, tomledit.TomlEditError, tomllib.TOMLDecodeError)  # what a kind refuses with: publish says each as a KindError


def publish(cfg: Config, kind: str, name: str, fields: dict[str, str], key: str, *, gh: str = "gh") -> dict[str, str]:
    """The kind's change as one PR off the default branch, on `<prefix>[-<name>]-<key>` (the run's id: a retry opens
    no second PR). {url, branch, title}; KindError with the reason when it can't be made."""
    found = KINDS.get(kind)
    if found is None:
        raise KindError(f"no kind of settings {kind!r} (one of {', '.join(KINDS)})")
    try:
        change = found.change(cfg, name, dict(fields))
        prefix = f"{found.prefix}-{name}" if name else found.prefix
        return flow_mod.publish_change(cfg, prefix, change, key, gh=gh)
    except REFUSALS as e:
        raise KindError(str(e)) from None
