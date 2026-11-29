"""What a change does to a project's SDLC (`factory sdlc diff BASE [HEAD]`): settings only, or what runs.

A product's gate uses the verdict (F-62). A change that only moves a step's model, time budget, name or description
is **settings**: the flow still runs the same commands in the same order, behind the same people, so it needs only
`factory sdlc check`. Anything else in the SDLC folder (a command, a script, an action before or after an agent, the
steps or their order, triggers, who is asked and when, autonomy, tools, gates, a block's commands) is **runs**: it is
code and takes the product's full review. A file outside the SDLC folder is **outside**. When in doubt, it is runs.
"""

from __future__ import annotations

import json
import subprocess
import tomllib
from pathlib import Path
from typing import Any

from .config import Config

SETTINGS_STEP_KEYS = frozenset({"model", "budget_minutes", "timeout_hours", "description"})
SETTINGS_PROCESS_KEYS = frozenset({"name", "description"})
SETTINGS_BLOCK_KEYS = frozenset({"name", "does"})
ORDER = {"none": 0, "settings": 1, "runs": 2, "outside": 3}


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)


def _show(root: Path, ref: str, rel: str) -> str | None:
    shown = _git(root, "show", f"{ref}:{rel}")
    return shown.stdout if shown.returncode == 0 else None


def _steps(process: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for step in process.get("steps", []) if isinstance(process.get("steps"), list) else []:
        if isinstance(step, dict):
            out.append(step)
            out += [s for s in step.get("steps", []) if isinstance(s, dict)] if step.get("type") == "parallel" else []
    return out


def _process_changes(rel: str, old: Any, new: Any) -> list[dict[str, Any]]:
    if not isinstance(old, dict) or not isinstance(new, dict):
        return [{"file": rel, "what": "the flow is added, removed or not an object", "kind": "runs"}]
    changes = []
    for key in sorted(set(old) | set(new) - {"steps"}):
        if key != "steps" and old.get(key) != new.get(key):
            kind = "settings" if key in SETTINGS_PROCESS_KEYS else "runs"
            changes.append({"file": rel, "what": key, "from": old.get(key), "to": new.get(key), "kind": kind})
    old_steps, new_steps = _steps(old), _steps(new)
    if [s.get("id") for s in old_steps] != [s.get("id") for s in new_steps]:
        changes.append({"file": rel, "what": "the steps or their order", "kind": "runs",
                        "from": [s.get("id") for s in old_steps], "to": [s.get("id") for s in new_steps]})
        return changes
    for a, b in zip(old_steps, new_steps):
        for key in sorted(set(a) | set(b)):
            if a.get(key) != b.get(key) and not (key == "steps" and a.get("type") == "parallel"):
                kind = "settings" if key in SETTINGS_STEP_KEYS else "runs"
                changes.append({"file": rel, "step": a.get("id"), "what": key, "from": a.get(key), "to": b.get(key),
                                "kind": kind})
    return changes


def _block_changes(rel: str, old: str | None, new: str | None) -> list[dict[str, Any]]:
    try:
        a, b = tomllib.loads(old or ""), tomllib.loads(new or "")
    except tomllib.TOMLDecodeError:
        return [{"file": rel, "what": "not valid TOML", "kind": "runs"}]
    if old is None or new is None:
        return [{"file": rel, "what": "a block is added or removed", "kind": "runs"}]
    return [{"file": rel, "what": key, "from": a.get(key), "to": b.get(key),
             "kind": "settings" if key in SETTINGS_BLOCK_KEYS else "runs"}
            for key in sorted(set(a) | set(b)) if a.get(key) != b.get(key)]


def diff(cfg: Config, base: str, head: str = "HEAD") -> dict[str, Any]:
    """Every change between `base` and `head`, each `settings`, `runs` or `outside`, and the verdict: the heaviest."""
    root, folder = cfg.root, cfg.sdlc.dir.rstrip("/")
    listed = _git(root, "diff", "--name-only", base, head)
    if listed.returncode:
        raise ValueError(f"git diff {base} {head} failed: {listed.stderr.strip()}")
    changes: list[dict[str, Any]] = []
    for rel in [r for r in listed.stdout.splitlines() if r]:
        old, new = _show(root, base, rel), _show(root, head, rel)
        if not rel.startswith(folder + "/"):
            changes.append({"file": rel, "what": "a file outside the SDLC folder", "kind": "outside"})
        elif rel.startswith(f"{folder}/processes/") and rel.endswith(".json"):
            try:
                a = json.loads(old) if old is not None else None
                b = json.loads(new) if new is not None else None
            except ValueError:
                changes.append({"file": rel, "what": "not valid JSON", "kind": "runs"})
                continue
            changes += _process_changes(rel, a, b)
        elif rel.startswith(f"{folder}/blocks/") and rel.endswith(".toml"):
            changes += _block_changes(rel, old, new)
        else:
            changes.append({"file": rel, "what": "a file in the SDLC folder that holds no settings", "kind": "runs"})
    verdict = max((c["kind"] for c in changes), key=ORDER.__getitem__, default="none")
    return {"base": base, "head": head, "verdict": verdict, "changes": changes}


def text(result: dict[str, Any]) -> str:
    words = {"none": "no change", "settings": "settings only: the SDLC check is enough",
             "runs": "changes what runs: review it as code", "outside": "touches files outside the SDLC folder"}
    lines = [f"{words[result['verdict']]} ({result['base']}..{result['head']})"]
    for c in result["changes"]:
        where = f"{c['file']}" + (f" · step {c['step']}" if c.get("step") else "")
        moved = f": {c.get('from')} → {c.get('to')}" if "from" in c or "to" in c else ""
        lines.append(f"  {c['kind']:<8} {where} · {c['what']}{moved}")
    return "\n".join(lines)
