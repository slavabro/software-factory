"""The skills review's inventory, made by code (`factory step skills-inventory`; engineering rules §7): every file
that loads into an agent's context in the repo (skills, commands, subagents, CLAUDE.md files, as `skillcheck` finds
them), what each costs in tokens with its references, which other files name each skill, and skillcheck's findings.
The review step judges from it; it does not list, measure or lint again.

    inventory(root) -> (markdown, record)
    write(root, out) -> summary          inventory.md and inventory.json into `out`
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from skillcheck import checks, cli as skillcheck_cli

TOKEN_BYTES = 4  # bytes of English text per token: a domain estimate, the cost column's unit, not a measured count
LOADS = ("skill", "command", "agent", "claude_md")  # what loads by itself; a reference loads only when its skill reads it


def _tokens(text: str) -> int:
    return len(text.encode()) // TOKEN_BYTES


def _names(text: str, name: str) -> bool:
    """Whether a file names the skill: as `/name`, `plugin:name` or `name` in code quotes."""
    return bool(re.search(rf"(?:[/:]|`){re.escape(name)}\b", text))


def inventory(root: Path) -> tuple[str, dict[str, Any]]:
    cfg, findings = skillcheck_cli.check_root(root, "project")
    docs = checks.discover(cfg)
    refs: dict[Path, int] = {}
    for d in docs:
        if d.kind == "reference" and d.owner is not None:
            refs[d.owner] = refs.get(d.owner, 0) + _tokens(d.text)
    loading = [d for d in docs if d.kind in LOADS]
    rows = []
    for d in loading:
        name = str(d.fm.data.get("name") or d.path.parent.name) if d.kind == "skill" and d.fm else ""
        rows.append({"path": d.rel, "kind": d.kind, "tokens": _tokens(d.text),
                     "reference_tokens": refs.get(d.owner, 0) if d.kind == "skill" and d.owner else 0,
                     "named_by": sorted(o.rel for o in loading if o is not d and name and _names(o.text, name))})
    rows.sort(key=lambda r: (-(r["tokens"] + r["reference_tokens"]), r["path"]))
    found = [{"rule": f.rule, "severity": f.severity, "path": f.path, "line": f.line, "message": f.message}
             for f in findings]
    total = sum(r["tokens"] for r in rows)
    lines = ["# Skills inventory", "",
             f"{len(rows)} files load into an agent's context here ({total} tokens by themselves; references load when "
             f"their skill reads them). Tokens are bytes / {TOKEN_BYTES}.", "",
             "| File | Kind | Tokens | References | Named by |", "|---|---|---|---|---|"]
    lines += [f"| `{r['path']}` | {r['kind']} | {r['tokens']} | {r['reference_tokens'] or '—'} | "
              f"{', '.join(f'`{p}`' for p in r['named_by']) or '—'} |" for r in rows]
    lines += ["", f"## skillcheck: {len(found)} findings", ""]
    lines += [f"- `{f['path']}:{f['line']}` {f['rule']} {f['severity']}: {f['message']}" for f in found] or ["None."]
    return "\n".join(lines) + "\n", {"files": rows, "findings": found}


def write(root: Path, out: Path) -> str:
    text, record = inventory(root)
    (out / "inventory.md").write_text(text)
    (out / "inventory.json").write_text(json.dumps(record, indent=1) + "\n")
    return f"{len(record['files'])} files load here; skillcheck found {len(record['findings'])}"
