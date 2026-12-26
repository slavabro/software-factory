"""Changing a project's `[ci]` from a form (the Desk, or anything that edits settings): the form's fields applied to
the settings, validated by the same reader every run uses (settings.parse), and written back into `.factory.toml`
with everything outside `[ci]` untouched and each kept key's comment kept.

    fields = {"order": "pool,hosted", "fail_over_minutes": "40", "target.pool.label": "app-ci",
              "stages": "Checks: SDLC, skills / Skills\\nTests: *Tests", "checks": "SDLC = the flows are valid",
              "plumbing": "CI retry", "gate": "CI OK", "stall_minutes": "10"}
    text, settings, changes = apply(toml_text, repo_name, fields)

`changes` is what differs, as (what, before, after) in words, for a review before anything is written.
"""

from __future__ import annotations

import json
import re
import tomllib
from typing import Any

from .. import tomledit
from .model import Kind
from .settings import HOSTED_HEAVY, HOSTED_LIGHT, CiSettings, CiSettingsError, parse

HEADER = re.compile(r"^\s*\[\[?\s*([^\]]+?)\s*\]\]?\s*(#.*)?$")
KEYLINE = re.compile(r'^\s*("(?:[^"\\]|\\.)*"|[A-Za-z0-9_-]+)\s*=\s*(.*)$')


# The [ci] keys CI's own form changes (from_fields): the router follows them. The rest of [ci] (its suites) the
# project's settings form changes as its TOML.
NUMBERS = ("fail_over_minutes", "stall_minutes", "refused_retry_minutes", "listed_hours")  # whole numbers, each its unit
FORM_KEYS = ("provider", "order", "gate", *NUMBERS, "plumbing", "targets", "stages", "checks")


def to_raw(s: CiSettings) -> dict[str, Any]:
    """The settings as the TOML table they were read from (only what differs from nothing: every key written)."""
    raw: dict[str, Any] = {"provider": s.provider, "order": list(s.order), **{k: getattr(s, k) for k in NUMBERS}}
    if s.gate:
        raw["gate"] = s.gate
    if s.plumbing:
        raw["plumbing"] = list(s.plumbing)
    targets: dict[str, Any] = {}
    for name, t in s.targets.items():
        if t.kind is Kind.POOL:
            targets[name] = {"kind": "pool", "label": t.label}
        else:
            targets[name] = {"kind": "hosted", "light": _one(t.light), "heavy": _one(t.heavy)}
    raw["targets"] = targets
    if s.stages:
        raw["stages"] = [{"name": n, "jobs": list(js)} for n, js in s.stages]
    if s.checks:
        raw["checks"] = dict(s.checks)
    return raw


def _one(labels: tuple[str, ...]) -> str | list[str]:
    return labels[0] if len(labels) == 1 else list(labels)


def _split(value: str) -> list[str]:
    return [v.strip() for v in value.replace("\n", ",").split(",") if v.strip()]


def from_fields(base: dict[str, Any], fields: dict[str, str]) -> dict[str, Any]:
    """The form's fields over the current table. A field left out keeps its value; one sent empty clears it."""
    raw = json.loads(json.dumps(base))
    if "provider" in fields:
        from .providers import PROVIDERS

        if fields["provider"].strip() not in PROVIDERS:
            raise CiSettingsError(f"provider: one of {', '.join(PROVIDERS)}")
        raw["provider"] = fields["provider"].strip()
    for key in ("gate",):
        if key in fields:
            raw[key] = fields[key].strip()
    for key in NUMBERS:
        if key in fields:
            try:
                raw[key] = int(fields[key].strip())
            except ValueError:
                raise CiSettingsError(f"{key.replace('_', ' ')}: a whole number of {key.rsplit('_', 1)[1]}") from None
    if "order" in fields:
        raw["order"] = _split(fields["order"])
    if "plumbing" in fields:
        raw["plumbing"] = _split(fields["plumbing"])
    for key, value in fields.items():
        if key.startswith("target."):
            _, name, part = key.split(".", 2)
            if name not in raw["targets"] or part not in ("label", "light", "heavy"):
                raise CiSettingsError(f"{key}: no such setting of a target")
            raw["targets"][name][part] = value.strip()
    if "stages" in fields:
        stages = []
        for line in fields["stages"].splitlines():
            if not line.strip():
                continue
            name, sep, jobs = line.partition(":")
            if not sep or not name.strip():
                raise CiSettingsError(f"stages: “{line.strip()}” is not “Name: job, job”")
            stages.append({"name": name.strip(), "jobs": _split(jobs)})
        raw["stages"] = stages
    if "checks" in fields:
        checks = {}
        for line in fields["checks"].splitlines():
            if not line.strip():
                continue
            glob, sep, words = line.partition("=")
            if not sep or not glob.strip() or not words.strip():
                raise CiSettingsError(f"checks: “{line.strip()}” is not “job = what it proves”")
            checks[glob.strip()] = words.strip()
        raw["checks"] = checks
    for key in ("gate", "plumbing", "stages", "checks"):
        if key in raw and not raw[key]:
            del raw[key]
    return raw


def to_fields(s: CiSettings) -> dict[str, str]:
    """The settings as the form shows them (the inverse of from_fields)."""
    out = {"provider": s.provider, "order": ", ".join(s.order), "gate": s.gate,
           **{k: str(getattr(s, k)) for k in NUMBERS}, "plumbing": ", ".join(s.plumbing),
           "stages": "\n".join(f"{n}: {', '.join(js)}" for n, js in s.stages),
           "checks": "\n".join(f"{g} = {w}" for g, w in s.checks)}
    for name, t in s.targets.items():
        if t.kind is Kind.POOL:
            out[f"target.{name}.label"] = t.label
        else:
            out[f"target.{name}.light"] = ", ".join(t.light)
            out[f"target.{name}.heavy"] = ", ".join(t.heavy)
    return out


def changes(before: CiSettings, after: CiSettings) -> list[tuple[str, str, str]]:
    """(what, before, after) for each thing that differs, item by item, in the form's words; "—" for none."""
    a, b = to_fields(before), to_fields(after)
    out = []
    for key, word in (("provider", "Provider"), ("order", "Order"), ("gate", "Gate"), ("fail_over_minutes", "Fail over after (minutes)"),
                      ("stall_minutes", "Stuck after (minutes)"),
                      ("refused_retry_minutes", "Try a refused target again after (minutes)"),
                      ("listed_hours", "Finished runs listed (hours)"), ("plumbing", "Plumbing")):
        if a[key] != b[key]:
            out.append((word, a[key] or "—", b[key] or "—"))
    for key in sorted(k for k in set(a) | set(b) if k.startswith("target.")):
        if a.get(key) != b.get(key):
            _, name, part = key.split(".", 2)
            out.append((f"Target {name}: {part}", a.get(key) or "—", b.get(key) or "—"))
    old_stages, new_stages = dict(before.stages), dict(after.stages)
    for name in [*old_stages, *(n for n in new_stages if n not in old_stages)]:
        x, y = ", ".join(old_stages.get(name, ())), ", ".join(new_stages.get(name, ()))
        if x != y:
            out.append((f"Stage “{name}”", x or "—", y or "—"))
    if [n for n, _ in before.stages] != [n for n, _ in after.stages] and set(old_stages) == set(new_stages):
        out.append(("Stage order", " → ".join(n for n, _ in before.stages), " → ".join(n for n, _ in after.stages)))
    old_checks, new_checks = dict(before.checks), dict(after.checks)
    for glob in [*old_checks, *(g for g in new_checks if g not in old_checks)]:
        if old_checks.get(glob) != new_checks.get(glob):
            out.append((f"What “{glob}” proves", old_checks.get(glob) or "—", new_checks.get(glob) or "—"))
    return out


# ---- writing it back ---------------------------------------------------------------------------------------------

def _value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, list):
        return "[" + ", ".join(_value(x) for x in v) + "]"
    raise TypeError(v)


def _key(k: str) -> str:
    return k if re.fullmatch(r"[A-Za-z0-9_-]+", k) else json.dumps(k, ensure_ascii=False)


def _old(block: str) -> tuple[dict[tuple[str, str], tuple[str, Any]], dict[str, list[str]]]:
    """From the old [ci] block: each (table, key)'s line as written and its value, and the comment lines above each
    table. `[[ci.stages]]` tables are told apart by their place (`ci.stages#1`, …); a table's own line is key ""."""
    lines: dict[tuple[str, str], tuple[str, Any]] = {}
    above: dict[str, list[str]] = {}
    table, pending, stage = "ci", [], 0
    for line in block.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            pending.append(stripped)
            continue
        if m := HEADER.match(line):
            name = m.group(1)
            if name == "ci.stages":
                stage += 1
                name = f"ci.stages#{stage}"
            table = name
            above.setdefault(table, pending)
            lines[(table, "")] = (line.rstrip(), None)
            pending = []
            continue
        if m := KEYLINE.match(line):
            key = m.group(1)
            key = json.loads(key) if key.startswith('"') else key
            try:
                value = tomllib.loads(f"x = {m.group(2)}")["x"]
            except tomllib.TOMLDecodeError:
                continue
            lines[(table, key)] = (line.rstrip(), value)
            if table == "ci" and pending:
                above.setdefault(f"ci.{key}", pending)
        pending = [] if stripped else pending
    return lines, above


DEFAULTS = {"provider": CiSettings.provider, **{k: getattr(CiSettings, k) for k in NUMBERS}}
TARGET_DEFAULTS = {"light": HOSTED_LIGHT, "heavy": HOSTED_HEAVY}  # what the reader takes when a target leaves them out


def render(raw: dict[str, Any], old_block: str = "") -> str:
    """The [ci] table and its sub-tables as TOML. A line whose value is unchanged is kept exactly as written (its
    spacing, quoting and comment); a default that was never written is not added; comments above tables stay."""
    old, above = _old(old_block)

    def line(table: str, k: str, v: Any) -> str:
        kept = old.get((table, k))
        if kept is not None and kept[1] == v:
            return kept[0]
        text = f"{_key(k)} = {_value(v)}"
        comment = _trailing(kept[0]) if kept else ""
        return f"{text}  {comment}" if comment else text

    def head(name: str, shown: str) -> list[str]:
        kept = old.get((name, ""))
        return list(above.get(name, [])) + [kept[0] if kept else shown]

    lines = head("ci", "[ci]")
    for k in ("provider", "order", "gate", "plumbing", *NUMBERS):
        if k not in raw or (k in DEFAULTS and raw[k] == DEFAULTS[k] and ("ci", k) not in old):
            continue
        lines += above.get(f"ci.{k}", []) + [line("ci", k, raw[k])]
    for name, t in raw.get("targets", {}).items():
        table = f"ci.targets.{name}"
        kept = [(k, v) for k, v in t.items()
                if not (k in TARGET_DEFAULTS and v == TARGET_DEFAULTS[k] and (table, k) not in old)]
        lines += [""] + head(table, f"[{table}]") + [line(table, k, v) for k, v in kept]
    for n, stage in enumerate(raw.get("stages", []), 1):
        table = f"ci.stages#{n}"
        lines += [""] + head(table, "[[ci.stages]]") + [line(table, "name", stage["name"]),
                                                        line(table, "jobs", stage["jobs"])]
    if raw.get("checks"):
        lines += [""] + head("ci.checks", "[ci.checks]") + [line("ci.checks", k, v) for k, v in raw["checks"].items()]
    if raw.get("suites"):  # no field of the form: written back as read (the settings form changes it as its TOML)
        lines += [""] + tomledit.table_text(("ci", "suites"), raw["suites"]).rstrip("\n").splitlines()
    return "\n".join(lines) + "\n"


def _trailing(line: str) -> str:
    """A key line's trailing comment, when its # is outside the value."""
    m = KEYLINE.match(line)
    if not m or "#" not in m.group(2):
        return ""
    value, _, comment = m.group(2).rpartition("#")
    try:
        tomllib.loads(f"x = {value}")
    except tomllib.TOMLDecodeError:
        return ""
    return "# " + comment.strip()


def split(text: str) -> tuple[str, str, str]:
    """(before [ci], the [ci] block with its sub-tables and the comments just above it, after it)."""
    lines = text.splitlines(keepends=True)
    start = end = None
    for i, raw in enumerate(lines):
        m = HEADER.match(raw)
        if m and (m.group(1) == "ci" or m.group(1).startswith("ci.")):
            if start is None:
                start = i
            end = i
        elif m and start is not None:
            break
    if start is None or end is None:
        body = text if text.endswith("\n") or not text else text + "\n"
        return body + ("\n" if body.strip() else ""), "", ""
    while start > 0 and lines[start - 1].lstrip().startswith("#"):
        start -= 1
    stop = len(lines)
    for i in range(end + 1, len(lines)):
        m = HEADER.match(lines[i])
        if m and not (m.group(1) == "ci" or m.group(1).startswith("ci.")):
            stop = i
            while stop > end + 1 and lines[stop - 1].lstrip().startswith("#"):
                stop -= 1  # a comment above the next table is that table's
            break
    block = "".join(lines[start:stop])
    trail = re.search(r"\n\s*$", block)
    gap = block[trail.start() + 1:] if trail else ""
    return "".join(lines[:start]), block.rstrip("\n") + "\n", gap + "".join(lines[stop:])


def apply(text: str, repo_name: str, fields: dict[str, str]) -> tuple[str, CiSettings, list[tuple[str, str, str]]]:
    """`.factory.toml`'s text with `[ci]` changed by `fields`: (new text, the settings it gives, what changed).
    Validated by the reader every run uses, then read back from the new text: what is written is what runs."""
    whole = tomllib.loads(text) if text.strip() else {}
    before = parse(whole.get("ci"), ".factory.toml", repo_name)
    raw = from_fields(to_raw(before), fields)
    after = parse(raw, ".factory.toml", repo_name)
    if to_raw(after) == to_raw(before):
        return text, after, []  # nothing changed: nothing is rewritten
    head, block, tail = split(text)
    suites = (whole.get("ci") or {}).get("suites")
    new = head + render({**to_raw(after), **({"suites": suites} if suites else {})}, block) + (
        ("\n" + tail.lstrip("\n")) if tail.strip() else "")
    written = tomllib.loads(new).get("ci")
    again = parse(written, ".factory.toml", repo_name)
    if to_raw(again) != to_raw(after) or (written or {}).get("suites") != suites:  # the writer and the reader must
        # agree, or nothing is written
        raise CiSettingsError("the [ci] table could not be written back as read; nothing changed")
    return new, after, changes(before, after)
