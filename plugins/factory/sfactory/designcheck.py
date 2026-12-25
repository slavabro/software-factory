"""The shape of a task's design, checked by code rather than read by an agent (design-task's format, "Write the
design"): its sections in order, the status line, every principle answered, and every file the checklist or a code
example changes listed in the Files table (designscope.table, the one list of what the build touches). A path the
design names only in its prose is listed as "named, not in scope" and fails nothing: it may be context the design
reads, and a person sees it beside the result.

    check(text, files, principle_ids) -> Found    what is wrong, and what is named but not in scope
    said(found, files) -> str                      the result as a person reads it (the step keeps it as design-check.md)

The design's check after every step that writes it (`factory task step scope`) runs it and keeps what it said;
`factory task design-check KEY` prints the same for a person.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from .lenses import named_paths
from .look.spec import section

# design-task's mandatory sections, in its order; `Scope` and `Looks` only when the design has blockers or a page
SECTIONS = ("Description", "Files to Create/Modify", "Scope", "Technical Design", "Principles",
            "Constraints & Verification", "Testing Approach", "Looks", "Implementation Checklist",
            "Acceptance Criteria", "Open Questions")
OPTIONAL = frozenset({"Scope", "Looks"})
STATUS = re.compile(r"^\*\*Design:\*\*[ \t]*(.*)$", re.M)
STATUSES = ("drafting", "approved")  # design-task writes the first; the approval writes the second (tasks/steps.py)
FENCE = re.compile(r"^```[^\n]*\n(.*?)^```", re.M | re.S)
COMMENT = re.compile(r"^\s*(?:#|//|--|/\*|<!--)\s*(\S+)")  # a code example's first line: its target file
ANSWER = re.compile(r"^-\s+(\S+?):\s*(.*)$", re.M)
NO_ANSWER = re.compile(r"^(not applicable|n/?a)[.\s]*$", re.I)


@dataclass
class Found:
    problems: list[str] = field(default_factory=list)
    named: list[str] = field(default_factory=list)  # paths the prose names that the Files table does not list


def headings(text: str) -> list[str]:
    """The design's `##` headings in order, outside code fences."""
    return re.findall(r"^## (.+?)\s*$", FENCE.sub("", text), re.M)


def _heading(name: str) -> re.Pattern[str]:
    return re.compile(rf"^## {re.escape(name)}\s*$", re.M)


def _order(found: list[str]) -> list[str]:
    problems = [f"no `## {name}` section" for name in SECTIONS if name not in OPTIONAL and name not in found]
    known = [h for h in found if h in SECTIONS]
    for before, after in zip(known, known[1:]):
        if SECTIONS.index(before) > SECTIONS.index(after):
            problems.append(f"`## {after}` comes before `## {before}` (the order: {', '.join(SECTIONS)})")
    return problems


def _principles(text: str, ids: Iterable[str]) -> list[str]:
    answers = {m.group(1).strip("`"): m.group(2).strip() for m in ANSWER.finditer(section(text, _heading("Principles")))}
    problems = []
    for rule in ids:
        said = answers.get(rule)
        if not said:
            problems.append(f"`{rule}` has no answer under `## Principles` (`- {rule}: <how this design meets it>`)")
        elif NO_ANSWER.match(said):
            problems.append(f"`{rule}`: say why it does not apply to this design, in a few words")
    return problems


def _examples(text: str) -> list[str]:
    """The files the code examples are for: each block's first line names its target in a comment."""
    found = []
    for block in FENCE.findall(section(text, _heading("Technical Design"))):
        first = block.splitlines()[0] if block.strip() else ""
        if (m := COMMENT.match(first)) and named_paths(f"`{m.group(1).rstrip('*/->')}`"):
            found.append(m.group(1).rstrip("*/->"))
    return found


def check(text: str, files: Iterable[str], principle_ids: Iterable[str]) -> Found:
    listed = set(files)
    found = Found()
    found.problems += _order(headings(text))
    status = STATUS.search(text)
    if not status or status.group(1).strip() not in STATUSES:
        found.problems.append("the status line is `**Design:** drafting` under the title (the approval writes "
                              "`approved`); a review leaves it as it is")
    found.problems += _principles(text, principle_ids)
    checklist = named_paths(section(text, _heading("Implementation Checklist")))
    found.problems += [f"the checklist changes `{p}`, which the Files table does not list" for p in checklist
                       if p not in listed]
    examples = _examples(text)
    found.problems += [f"a code example is for `{p}`, which the Files table does not list" for p in examples
                       if p not in listed]
    prose = FENCE.sub("", text.replace(section(text, _heading("Files to Create/Modify")), ""))
    named = [p for p in named_paths(prose) if p not in listed and p not in checklist and p not in examples]
    # a short name for a longer path (`chrome.py` for `look/providers/chrome.py`) is that path, not another file
    found.named = [p for p in named if not any(o != p and o.endswith("/" + p) for o in (*listed, *named))]
    return found


def said(found: Found, files: int) -> str:
    """The result as a person reads it: what failed, or that it holds; then what is named but not in scope."""
    lines = ([f"- {p}" for p in found.problems] if found.problems
             else [f"The design holds: its sections, its status line, its principles and its {files} files."])
    if found.named:
        lines += ["", "Named, not in scope: " + ", ".join(f"`{p}`" for p in found.named)
                  + " (read, not changed; a file the build changes goes in the Files table)"]
    return "\n".join(lines) + "\n"
