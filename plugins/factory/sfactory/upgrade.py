"""The deterministic half of the upgrade capability: what can move, how far, and where its notes are.

The judgement half (read the notes, change the code, verify, land) is the `/factory:upgrade` skill.
"""

from __future__ import annotations

import functools
import os
import subprocess
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from fnmatch import fnmatch

from . import deprecations, manifests, registries, runenv, versions
from .config import Config


@dataclass
class Candidate:
    ecosystem: str
    name: str
    current: str
    latest: str
    bump: str  # patch | minor | major
    risky: bool
    newer_count: int
    locations: list[str] = field(default_factory=list)  # every manifest:line that pins or bounds it
    notes: list[str] = field(default_factory=list)
    required_by: list[str] = field(default_factory=list)  # other scanned packages that depend on it (move together)
    floor: bool = False  # `current` is a range's lower bound, not an installed version


@dataclass
class ScanResult:
    candidates: list[Candidate]
    up_to_date: int
    errors: list[str]

    def as_dict(self) -> dict:
        return {"candidates": [asdict(c) for c in self.candidates], "up_to_date": self.up_to_date, "errors": self.errors}


def _match(name: str, globs: list[str]) -> bool:
    return any(fnmatch(name, g) for g in globs)


def scan(cfg: Config, fetch: registries.Fetch = registries.fetch_json, workers: int = 8) -> ScanResult:
    up = cfg.upgrade
    deps = [d for d in manifests.read(cfg.root, up.manifests or None, up.ecosystems) if not _match(d.name, up.ignore)]
    pinned = {(d.ecosystem, d.name) for d in deps if not d.floor}
    # The pin is what is installed: a floor beside it is no candidate of its own, but its line stays in the
    # pin's locations, since a bump may have to move that range too (e.g. `>=1.36,<2` for a 2.x pin).
    # It joins every pin group of the package: which one a range serves is unknowable, and the playbook's rule
    # (a range moves only when the new version falls outside it) makes the extra location harmless.
    bounds: dict[tuple[str, str], list[str]] = {}
    for d in deps:
        if d.floor and (d.ecosystem, d.name) in pinned:
            bounds.setdefault((d.ecosystem, d.name), []).append(f"{d.manifest}:{d.line}")
    deps = [d for d in deps if not (d.floor and (d.ecosystem, d.name) in pinned)]
    unique = {(d.ecosystem, d.name) for d in deps}

    def look(key):
        eco, name = key
        try:
            return key, registries.LOOKUP[eco](name, fetch), None
        except Exception as exc:  # one registry hiccup must not lose the rest of the scan
            return key, None, f"{eco}:{name}: {exc}"

    with ThreadPoolExecutor(max_workers=workers) as pool:
        looked = list(pool.map(look, sorted(unique)))
    info = {k: v for k, v, _ in looked if v}
    errors = [e for _, _, e in looked if e]

    required_by: dict[str, list[str]] = {}
    for (eco, name), found in info.items():
        for req in found[2]:
            required_by.setdefault(req, []).append(name)

    grouped: dict[tuple[str, str, str], list] = {}
    for d in deps:
        grouped.setdefault((d.ecosystem, d.name, d.current), []).append(d)
    candidates, fresh = [], 0
    for (eco, name, current), group in grouped.items():
        found = info.get((eco, name))
        if not found:
            continue
        all_versions, notes, _ = found
        newer = versions.newer(current, all_versions, eco)
        if not newer:
            fresh += 1
            continue
        latest = newer[-1]
        candidates.append(Candidate(
            eco, name, current, latest, versions.bump(current, latest),
            risky=_match(name, up.risky), newer_count=len(newer),
            locations=[f"{d.manifest}:{d.line}" for d in group] + bounds.get((eco, name), []), notes=notes,
            required_by=sorted(set(required_by.get(name, [])) & {n for _, n in unique}) if eco == "pip" else [],
            floor=any(d.floor for d in group),
        ))
    order = {"major": 0, "minor": 1, "patch": 2}
    candidates.sort(key=lambda c: (c.risky, order.get(c.bump, 3), c.ecosystem, c.name))
    return ScanResult(candidates, fresh, errors)


def markdown(result: ScanResult) -> str:
    rows = ["| Package | Ecosystem | Now | Latest | Bump | Risky | Required by | Notes |", "|---|---|---|---|---|---|---|---|"]
    for c in result.candidates:
        rows.append(
            f"| {c.name} | {c.ecosystem} | {'>= ' if c.floor else ''}{c.current} | {c.latest} | {c.bump} | {'yes — task' if c.risky else 'no'} | "
            f"{', '.join(c.required_by) or '—'} | " + (c.notes[0] if c.notes else "—") + " |"
        )
    tail = f"\n{len(result.candidates)} can move · {result.up_to_date} up to date"
    if result.errors:
        tail += f" · {len(result.errors)} lookups failed: " + "; ".join(result.errors[:5])
    return "\n".join(rows) + tail


def check_deprecations(cfg: Config, out: Callable[[str], None] = functools.partial(print, flush=True)) -> str:
    """`[upgrade] deprecation_check`, command by command: what it found. ValueError when a command fails or warns of a
    deprecation raised from our code."""
    if not cfg.upgrade.deprecation_check:
        return "Not checked: this project sets no deprecation check ([upgrade] deprecation_check)"
    env = runenv.with_tools(cfg, cfg.root, dict(os.environ))
    ours: list[str] = []
    for line in cfg.upgrade.deprecation_check:
        out(f"$ {line}")
        said: list[str] = []
        with subprocess.Popen(line, shell=True, cwd=cfg.root, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, errors="replace") as proc:
            for text in proc.stdout or ():  # passed on as it comes: a run cut off by the step's limit keeps it
                said.append(text)
                out(text.rstrip("\n"))
        if proc.returncode:
            raise ValueError(f"`{line}` failed (exit {proc.returncode})")
        moved = [cwd for _, cwd in runenv.simple_commands(line) if cwd]  # the tool's paths are relative to its `cd`
        found = deprecations.parse("".join(said), cfg.root, cfg.root / moved[-1] if moved else None)
        ours += [f"{d.file}:{d.line}" for d in found if d.kind == "ours"]
    if ours:
        raise ValueError(f"deprecations in our code: {', '.join(dict.fromkeys(ours))}")
    return "No deprecations from our code"
