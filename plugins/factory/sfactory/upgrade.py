"""The deterministic half of the upgrade capability: what can move, how far, and where its notes are (`scan`), and
the run's plan (`plan`): less what an open PR already moves, each package's class from the facts, and which of them
this run's one PR takes.

The judgement half (read the notes against our code, change the code, verify) is the `/factory:upgrade` skill.
"""

from __future__ import annotations

import functools
import json
import os
import re
import subprocess
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from fnmatch import fnmatch

from . import deprecations, gh, manifests, registries, runenv, versions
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


ADVISORY_ECOSYSTEMS = {"pip": "pip", "npm": "npm"}  # ours -> GitHub's advisory database's; an image has none there


def open_prs(root) -> list[dict]:
    """Every open pull request, each page of them (`--paginate --slurp`: no count to guess)."""
    pages = gh.api(root, "--paginate", "--slurp", "repos/{owner}/{repo}/pulls?state=open") or []
    return [pr for page in pages for pr in page]


def advisories(root, ecosystem: str, pins: list[str]) -> list[dict]:
    """GitHub's reviewed advisories affecting any of `pins` (`name@version`) for the ecosystem, every page of them."""
    pages = gh.api(root, "--paginate", "--slurp", "/advisories?" + "&".join(
        (f"ecosystem={ADVISORY_ECOSYSTEMS[ecosystem]}", "affects=" + ",".join(pins)))) or []
    return [adv for page in pages for adv in page]


def _fixed(v: dict) -> str:
    got = v.get("first_patched_version")
    return str(got.get("identifier", "") if isinstance(got, dict) else got or "")


def plan(root, scan_result: ScanResult, open_prs: Callable = open_prs, advisories: Callable = advisories) -> dict:
    """The run's plan from the scan (the skill's class table and one-PR rule, in code):

    - in_flight: a package an open PR's title or body names, left to that PR;
    - tasks: `risky` (the `[upgrade] risky` glob): a task with a migration plan, never a PR;
    - security: an advisory affects the version we have; breaking: a major bump or a runtime image; else safe;
    - this_run: the security and safe ones together; with none, the first breaking one alone. waits: the rest.

    `outcome` is `nothing` when nothing is left for an agent (all up to date or moving already). A lookup that fails is
    said in `errors` and the rest planned: without advisories every package is classed by its version alone."""
    errors = list(scan_result.errors)
    try:
        prs = open_prs(root)
    except gh.GhError as e:
        prs, errors = [], errors + [f"open pull requests: {e}"]
    found: dict[tuple[str, str], list[dict]] = {}
    for eco in sorted({c.ecosystem for c in scan_result.candidates} & set(ADVISORY_ECOSYSTEMS)):
        pins = sorted(f"{c.name}@{c.current}" for c in scan_result.candidates if c.ecosystem == eco)
        try:
            for adv in advisories(root, eco, pins):
                for v in adv.get("vulnerabilities") or []:
                    name = str((v.get("package") or {}).get("name", "")).lower()
                    found.setdefault((eco, name), []).append({"id": adv.get("ghsa_id", ""), "severity":
                                                              adv.get("severity", ""), "summary": adv.get("summary", ""),
                                                              "fixed_in": _fixed(v)})
        except gh.GhError as e:
            errors.append(f"advisories ({eco}): {e}; every {eco} package is classed by its version alone")
    made: dict = {"this_run": [], "waits": [], "tasks": [], "in_flight": [], "up_to_date": scan_result.up_to_date,
                  "errors": errors}
    breaking = []
    for c in scan_result.candidates:
        moving = next((pr for pr in prs if re.search(rf"(?<![\w.-]){re.escape(c.name)}(?![\w-])",
                                                     f"{pr.get('title', '')}\n{pr.get('body', '')}", re.I)), None)
        if moving:
            made["in_flight"].append({"name": c.name, "pr": moving.get("number")})
            continue
        item = {**asdict(c), "advisories": found.get((c.ecosystem, c.name.lower()), [])}
        if c.risky:
            made["tasks"].append({**item, "class": "risky"})
        elif item["advisories"]:
            made["this_run"].append({**item, "class": "security"})
        elif c.bump == "major" or c.ecosystem == "docker":  # a runtime image changes what every test runs on
            breaking.append({**item, "class": "breaking"})
        else:
            made["this_run"].append({**item, "class": "safe"})
    breaking.sort(key=lambda p: (p["ecosystem"] == "docker", p["ecosystem"], p["name"]))  # the same first every run;
    # a library before a runtime image, which changes what every test runs on
    if not made["this_run"] and breaking:
        made["this_run"].append(breaking.pop(0))
    made["waits"] = breaking
    made["this_run"].sort(key=lambda p: (p["class"] != "security", p["ecosystem"], p["name"]))
    made["outcome"] = "planned" if made["this_run"] or made["tasks"] or made["waits"] else "nothing"
    return made


PLAN_PARTS = (("this_run", "In this run's PR"), ("waits", "Waits for a later run"),
              ("tasks", "Tasks, never a PR"))


def write_plan(made: dict, out) -> str:
    """plan.json (for code) and plan.md (for the agent and the person) into `out`; the step's summary."""
    from pathlib import Path

    out = Path(out)
    (out / "plan.json").write_text(json.dumps(made, indent=1) + "\n")
    lines = ["# Upgrade plan", ""]
    for key, heading in PLAN_PARTS:
        lines += [f"## {heading}", ""]
        rows = made[key]
        if not rows:
            lines += ["None.", ""]
            continue
        lines += ["| Package | Ecosystem | Now | Latest | Class | Advisories | Moves with | Notes |",
                  "|---|---|---|---|---|---|---|---|"]
        lines += [f"| {p['name']} | {p['ecosystem']} | {'>= ' if p['floor'] else ''}{p['current']} | {p['latest']} | "
                  f"{p['class']} | {', '.join(a['id'] + (' (fixed in ' + a['fixed_in'] + ')' if a['fixed_in'] else '') for a in p['advisories']) or '—'} | "
                  f"{', '.join(p['required_by']) or '—'} | {p['notes'][0] if p['notes'] else '—'} |" for p in rows]
        lines.append("")
    if made["in_flight"]:
        lines += ["## Already moving", ""] + [f"- {m['name']}: PR #{m['pr']}" for m in made["in_flight"]] + [""]
    lines.append(f"{made['up_to_date']} up to date.")
    if made["errors"]:
        lines += ["", "## Lookups that failed", ""] + [f"- {e}" for e in made["errors"]]
    (out / "plan.md").write_text("\n".join(lines) + "\n")
    return (f"{len(made['this_run'])} in this run, {len(made['waits'])} wait, {len(made['tasks'])} as tasks, "
            f"{len(made['in_flight'])} already moving" + (f"; {len(made['errors'])} lookups failed" if made["errors"]
                                                          else ""))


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
