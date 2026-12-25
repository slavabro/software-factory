"""The report's data contract: the facts the engine keeps about one piece of work, and what is checked.

One report per *subject* of a project (`task-300`): a JSON file every face reads (the Desk's page, the API, the terminal). Only the
engine writes it (fill.py, after every change to a run), so each block is a fact from the run record and nothing in it is a person's
or an assistant's word:

    states    what the work is doing now, each a status word and its text
    stages    the flow's stages and which one the work is in
    timeline  each step against what it usually takes
    proof     how many steps and checks passed
    details   the ids and times, folded away on the page
    runs      the runs on this subject, newest first

What the principal reads before a decision is a page a step makes (`brief.html`, skill `report`), not a block here.

A report is a projection of the run record: it is rebuilt by reading again. A file of another schema is not read, and the next
refresh replaces it. A report is checked on write and on render; a part that fails is refused with the reason, never drawn half.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import identity, outputs, status

# source: the report file's format, defined here and in its design (docs/designs/368-*/design.md)
SCHEMA = 2
SUBJECT_KIND = re.compile(r"[a-z][a-z0-9]*")
SUBJECT_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
BLOCKS = ("states", "stages", "timeline", "proof", "details", "runs")
LIMITS = {"report": 200_000, "details": 40, "rows": 60}


class ReportError(ValueError):
    """The report, or a change to it, breaks the contract; the message names where."""


# ---- where reports live ------------------------------------------------------------------------------------------

def reports_dir(project: str = "") -> Path:
    """Where reports live: one folder per project (two projects can both have a task 300), or all of them when `project` is empty."""
    root = outputs.root() / "reports"
    if not project:
        return root
    try:
        return root / identity.slug(project)
    except ValueError as e:  # not an `owner/repo` id: a report has no home there
        raise ReportError(f"{project!r} is not a project id: {e}") from None


def subject_id(kind: str, key: str) -> str:
    if not SUBJECT_KIND.fullmatch(kind) or not SUBJECT_KEY.fullmatch(key):
        raise ReportError(f"a subject is `<kind>-<key>` (a word, then letters, digits, dots or dashes): {kind!r} {key!r}")
    return f"{kind}-{key}"


def path_of(project: str, kind: str, key: str) -> Path:
    """The one file of a piece of work's report: `<outputs>/reports/<project>/<kind>-<key>.json`."""
    if not project:
        raise ReportError("a report belongs to a project")
    return reports_dir(project) / f"{subject_id(kind, key)}.json"


def parse_subject(text: str) -> tuple[str, str]:
    """`task-300` -> ("task", "300")."""
    kind, _, key = text.partition("-")
    subject_id(kind, key)
    return kind, key


# ---- the checks --------------------------------------------------------------------------------------------------

def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def check(report: Any) -> list[str]:
    """Everything wrong with a report, by where; [] when it holds."""
    if not isinstance(report, dict):
        return ["a report is a JSON object"]
    problems: list[str] = []
    if report.get("schema") != SCHEMA:
        problems.append(f"schema must be {SCHEMA}")
    subject = report.get("subject")
    if not (isinstance(subject, dict) and all(isinstance(subject.get(k), str) and subject[k].strip() for k in ("kind", "key", "title"))):
        problems.append("subject needs kind, key and title")
    if len(json.dumps(report)) > LIMITS["report"]:
        problems.append(f"the report is over {LIMITS['report'] // 1000} KB")
    for key in report:
        if key not in BLOCKS and key not in ("schema", "subject", "updated"):
            problems.append(f"{key}: not a block of the contract (the blocks: {', '.join(BLOCKS)})")
    for state in report.get("states", []) or []:
        if not (isinstance(state, dict) and isinstance(state.get("word"), str) and isinstance(state.get("text"), str)):
            problems.append("states: each is {word, text}")
        elif state["word"] not in status.STATUSES:
            problems.append(f"states: `{state['word']}` is not a status word (sfactory/status.py has: {', '.join(sorted(status.STATUSES))})")
    if (stages := report.get("stages")) is not None:
        if not (isinstance(stages, dict) and isinstance(stages.get("items"), list) and isinstance(stages.get("at"), int)
                and 0 <= stages["at"] < len(stages["items"])):
            problems.append("stages: {items: [names], at: the index of where the work is}")
    if (tl := report.get("timeline")) is not None:
        rows = tl.get("rows") if isinstance(tl, dict) else None
        if not (isinstance(rows, list) and len(rows) <= LIMITS["rows"] and _num(tl.get("total")) and tl["total"] > 0):
            problems.append("timeline: {claim, total (more than 0), rows: [{step, start, duration, usual (a number, or null when there is none yet), flag}]}")
        else:
            for r in rows:
                if not (isinstance(r, dict) and isinstance(r.get("step"), str) and _num(r.get("start")) and _num(r.get("duration"))
                        and (r.get("usual") is None or _num(r.get("usual")))):
                    problems.append("timeline.rows: step, start, duration; `usual` is a number or null, never 0 for missing")
                    break
    if (proof := report.get("proof")) is not None:
        bars = proof.get("bars") if isinstance(proof, dict) else None
        if not (isinstance(bars, list) and all(isinstance(b, dict) and _num(b.get("ok")) and _num(b.get("bad")) and _num(b.get("total")) for b in bars)):
            problems.append("proof: {bars: [{label, ok, bad, total, note}]}")
    details = report.get("details")
    if details is not None and not (isinstance(details, list) and len(details) <= LIMITS["details"]
                                    and all(isinstance(d, dict) and isinstance(d.get("k"), str) and isinstance(d.get("v"), str) for d in details)):
        problems.append(f"details: at most {LIMITS['details']} of {{k, v}}")
    return problems


# ---- reading and writing: one writer ------------------------------------------------------------------------------

def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def read(path: Path) -> dict[str, Any] | None:
    """The report, or None when there is none, it cannot be read or it is of another schema: none of those is shown, and the
    next refresh replaces the file."""
    try:
        report = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return report if isinstance(report, dict) and report.get("schema") == SCHEMA else None


@contextlib.contextmanager
def _locked(path: Path):
    """One writer at a time per file, across processes (two runs of one subject finishing together; the step times kept beside the reports)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_suffix(".lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def update(path: Path, change: Callable[[dict[str, Any]], None], *, create: tuple[str, str, str]) -> dict[str, Any]:
    """Read (or begin) the report, change it, check it and replace the file atomically (a temp file renamed over it) under the lock.
    A change that breaks the contract is refused and nothing is written."""
    with _locked(path):
        report = read(path)
        if report is None:
            kind, key, title = create
            report = {"schema": SCHEMA, "subject": {"kind": kind, "key": key, "title": title}}
        change(report)
        report["updated"] = _now()
        problems = check(report)
        if problems:
            raise ReportError("; ".join(problems[:4]))
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.stem + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(report, f, indent=1, ensure_ascii=False)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return report


def set_blocks(path: Path, blocks: dict[str, Any], *, create: tuple[str, str, str]) -> dict[str, Any]:
    """Replace blocks (a value of None removes one) in one atomic write: the engine refreshing six blocks is one change."""
    for block in blocks:
        if block not in BLOCKS:
            raise ReportError(f"{block} is not a block (the blocks: {', '.join(BLOCKS)})")

    def change(report: dict[str, Any]) -> None:
        for block, value in blocks.items():
            if value is None:
                report.pop(block, None)
            else:
                report[block] = value

    return update(path, change, create=create)
