"""Which template file a report gets, and the lint every template passes before it is used.

A template is one self-contained HTML file in `plugins/factory/reports/` (the factory's) or `<sdlc dir>/reports/` (a
project's, which wins by name). Which one: by file name, first match wins: the report's state (`failed`), then its
stage (`design`), then `default`. Nothing is configured: the files that exist are the configuration.

The lint is for the author: it names, early and readably, what the page's box would refuse anyway. The wall is the box
(page.py: a sandboxed frame with no network and no way to act); the lint is not what makes a template safe.
"""

from __future__ import annotations

import difflib
import re
from pathlib import Path
from typing import Any

from .. import overlay, status

FACTORY_REPORTS = Path(__file__).resolve().parents[2] / "reports"
KIND = overlay.register(overlay.Kind("report template", FACTORY_REPORTS, "reports", (".html",), "<!-- factory report template: {name} sha256:{hash} -->"))
STAGES = ("idea", "design", "build", "review", "merge", "live")  # the starter's stage names: a report's own `stages.items` are the rest

# What a template may not contain. The box refuses all of it; saying so here saves an author a blank page.
REFUSED = [
    (re.compile(r"<\s*(?:form|iframe|object|embed|meta|base|link|frame)\b", re.I), "a {} tag: a template is one self-contained page"),
    (re.compile(r"<\s*script[^>]*\bsrc\s*=", re.I), "a script loaded from a file or an address: the script is in the page"),
    (re.compile(r"\b(?:src|srcset|poster|action|formaction)\s*=\s*[\"']?\s*(?:https?:)?//", re.I), "something loaded from an address: embed it in the page"),
    (re.compile(r"url\(\s*[\"']?\s*(?:https?:)?//", re.I), "a style that loads from an address"),
    (re.compile(r"@import\b", re.I), "an @import"),
    (re.compile(r"\bfetch\s*\(|\b(?:XMLHttpRequest|WebSocket|EventSource)\b|\bsendBeacon\b|\bimportScripts\s*\("), "a network call ({}): the page has no network"),
    (re.compile(r"\bimport\s*\("), "a dynamic import"),
    (re.compile(r"\beval\s*\(|\bnew\s+Function\s*\(|\bFunction\s*\(\s*[\"'`]"), "eval or Function: code built from text"),
    (re.compile(r"\bdocument\s*\.\s*cookie\b|\blocalStorage\b|\bsessionStorage\b|\bindexedDB\b"), "browser storage: the page keeps nothing"),
    (re.compile(r"\breportHost\b|\bpostMessage\b"), "a way to talk to the page around it (the frame sends its height and nothing else)"),
    (re.compile(r"\b(?:window\.)?(?:top|parent)\.[A-Za-z_$]|\b(?:top|parent)\s*\[|\bwindow\s*\.\s*open\b|\blocation\s*(?:\.\s*(?:href|assign|replace)\s*=|=[^=])"), "a way out of the box"),
]


def lint(text: str) -> list[str]:
    """What is wrong with a template file, by what it holds; [] when it is fine."""
    problems = []
    if "REPORT" not in text:
        problems.append("it never reads the report: a template draws itself from `window.REPORT`")
    for pattern, said in REFUSED:
        if found := pattern.search(text):
            problems.append(f"it has {said.format(found.group().strip().split('(')[0][:30].lower())}")
    return problems


def primary_state(report: dict[str, Any]) -> str:
    """The state that decides the page: the most urgent one the report carries (by the tone sfactory/status.py gives it), the
    first of equals, else none."""
    words = [s.get("word", "") for s in report.get("states", []) or [] if isinstance(s, dict) and s.get("word") in status.STATUSES]
    return max(words, key=lambda w: status.URGENCY.index(status.status(w).tone), default="") if words else ""


def stage_name(report: dict[str, Any]) -> str:
    stages = report.get("stages")
    if isinstance(stages, dict) and isinstance(stages.get("items"), list) and isinstance(stages.get("at"), int) and 0 <= stages["at"] < len(stages["items"]):
        return re.sub(r"[^a-z0-9]+", "-", str(stages["items"][stages["at"]]).lower()).strip("-")
    return ""


def names_for(report: dict[str, Any]) -> list[str]:
    """The file names that could draw this report, best first."""
    return [n for n in dict.fromkeys([primary_state(report), stage_name(report), "default"]) if n]


def available(project_dir: Path | None) -> dict[str, overlay.Found]:
    return overlay.files(KIND, project_dir)


def choose(project_dir: Path | None, report: dict[str, Any]) -> overlay.Found | None:
    """The file that draws this report: the first name it matches, a project's file before the factory's."""
    found = available(project_dir)
    return next((found[n] for n in names_for(report) if n in found), None)


def usable(project_dir: Path | None, report: dict[str, Any]) -> tuple[overlay.Found | None, list[str]]:
    """The file that will draw this report, and what was skipped on the way: a file that fails the lint is never used and
    the next name (in the end the factory's `default`) draws the page, with the skipped file named so the page can say so."""
    found, skipped = available(project_dir), []
    for name in names_for(report):
        if name not in found:
            continue
        bad = lint(found[name].path.read_text(errors="replace"))
        if not bad:
            return found[name], skipped
        skipped.append(f"{found[name].path.name}: {bad[0]}")
    default = overlay.factory_files(KIND).get("default")
    return (overlay.Found("default", default, "factory") if default else None), skipped


def _slug(name: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")


def flow_stages(project: Any) -> set[str]:
    """The stage names the project's flows give their steps (`stage`), slugged as a file name would be."""
    from .. import sdlc

    return {_slug(s["stage"]) for proc in project.processes.values() if isinstance(proc, dict)
            for s in sdlc._all_steps(proc) if s.get("stage")}


def seen_stages() -> set[str]:
    """The stage names the reports on this machine actually use, slugged as a file name would be."""
    from . import model

    found: set[str] = set()
    for path in sorted(model.reports_dir().glob("*/*.json")) if model.reports_dir().is_dir() else []:
        if path.name.startswith("_"):  # the step times kept beside the reports are not a report
            continue
        report = model.read(path) or {}
        found |= {_slug(n) for n in (report.get("stages") or {}).get("items", [])}
    return found


def name_problems(project_dir: Path | None, stages: set[str] | None = None) -> list[str]:
    """Names that would never be chosen, or that are two things at once; with the nearest name that would work. A name is a
    stage when a stage of the project's flows or of a report here says so (`stages`, by default what `seen_stages`
    finds)."""
    stages = seen_stages() if stages is None else stages
    known = set(status.STATUSES) | stages | {"default"}
    problems = []
    for name, found in available(project_dir).items():
        if name in set(status.STATUSES) and name in stages:
            problems.append(f"{found.path.name}: `{name}` is both a state and a stage")
        if name not in known and found.source != "factory":
            near = difflib.get_close_matches(name, sorted(known), n=1, cutoff=0.6)
            problems.append(f"{found.path.name}: no state or stage is called `{name}`, so it is never chosen"
                            + (f"; did you mean `{near[0]}`?" if near else ""))
    return problems
