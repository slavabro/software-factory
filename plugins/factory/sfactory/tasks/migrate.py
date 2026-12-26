"""The move job's step (docs/designs/backlog.md §8): tasks from a JSON file into the project's tracker, so a project
leaves its old task records (files, a backlog document, another tracker) for one port.

    {"tasks": [{"marker": "F-75", "title": "…", "body": "…", "kind": "feature", "bucket": "M1", "priority": "P1",
                "size": "M", "status": "open", "parent": "<marker>", "blocked_by": ["<marker>", …]}, …]}

`marker` is the record's old id: it is left on the task as a hidden marker (the only place the old id is kept,
D-41), so a rerun skips what is already there. Tasks are made first, then parents and blocked-by once all exist.
Writes are paced for the tracker's rate limits. A file reader for each old source makes the JSON; the job is the
same for any two trackers.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from .model import Change, Draft, draft_problems
from .port import Tracker, TrackerError

FIELDS = {"marker", "title", "body", "kind", "bucket", "priority", "size", "status", "parent", "blocked_by"}


def read(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text())
    entries = data.get("tasks") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise ValueError(f"{path}: an object with `tasks`, a list")
    problems = []
    markers = [e.get("marker") for e in entries if isinstance(e, dict)]
    for n, e in enumerate(entries, 1):
        if not isinstance(e, dict) or set(e) - FIELDS or not e.get("marker") or not e.get("title"):
            problems.append(f"tasks[{n}]: marker and title, and only {', '.join(sorted(FIELDS))}")
            continue
        refs = [e.get("parent") or "", *(e.get("blocked_by") or [])]
        problems += [f"tasks[{n}] ({e['marker']}): no task {r} in the file" for r in refs if r and r not in markers]
    dupes = sorted({m for m in markers if markers.count(m) > 1})
    problems += [f"marker {m} is used twice" for m in dupes]
    if problems:
        raise ValueError(f"{path}: " + "; ".join(problems))
    return entries


def run(tracker: Tracker, entries: list[dict[str, Any]], *, dry_run: bool = False, pace: float | None = None,
        say: Any = print) -> dict[str, int]:
    """Each entry made once (by its marker), then its links; `pace`: seconds between writes, by default the tracker's
    own (Tracker.pace)."""
    pace = tracker.pace if pace is None else pace
    have = {t.marker: t for t in tracker.tasks() if t.marker}
    made = skipped = linked = 0
    keys = {m: t.key for m, t in have.items()}
    for e in entries:
        if e["marker"] in have:
            skipped += 1
            say(f"skipped {e['marker']}: already {have[e['marker']].key}")
            continue
        draft = Draft(title=e["title"], body=e.get("body", ""), kind=e.get("kind", ""), bucket=e.get("bucket", ""),
                      priority=e.get("priority", ""), size=e.get("size", ""), status=e.get("status", "open"),
                      marker=e["marker"])
        if problems := draft_problems(draft):
            raise TrackerError(f"{e['marker']}: " + "; ".join(problems))
        if dry_run:
            say(f"would make {e['marker']}: {e['title']} ({draft.kind or 'no kind'}, {draft.bucket or 'no bucket'}, "
                f"{draft.status})")
            made += 1
            continue
        task = tracker.create(draft)
        keys[e["marker"]] = task.key
        made += 1
        say(f"made {task.key} from {e['marker']}: {task.title}")
        time.sleep(pace)
    for e in entries:
        parent = keys.get(e.get("parent") or "", "")
        blocked = tuple(keys[b] for b in e.get("blocked_by") or [] if b in keys)
        if not parent and not blocked or dry_run:
            continue
        key = keys[e["marker"]]
        now = tracker.get(key)
        change: dict[str, Any] = {}
        if parent and now.parent != parent and "parent" in tracker.can:
            change["parent"] = parent
        if blocked and set(now.blocked_by) != set(blocked) and "blocked_by" in tracker.can:
            change["blocked_by"] = blocked
        if change:
            tracker.update(key, Change(change))
            linked += 1
            say(f"linked {key}: " + ", ".join(f"{k} {v}" for k, v in change.items()))
            time.sleep(pace)
    return {"made": made, "skipped": skipped, "linked": linked}


def main(tracker: Tracker, source: Path, *, dry_run: bool, pace: float | None = None) -> int:
    try:
        entries = read(source)
    except (OSError, ValueError) as e:
        print(f"factory task migrate: {e}", file=sys.stderr)
        return 1
    done = run(tracker, entries, dry_run=dry_run, pace=pace)
    summary = (f"{'would make' if dry_run else 'made'} {done['made']}, skipped {done['skipped']} already there, "
               f"linked {done['linked']}, into {tracker.where()}")
    print(summary)
    if result := os.environ.get("FACTORY_RESULT"):
        Path(result).write_text(json.dumps({"summary": summary}))
    return 0
