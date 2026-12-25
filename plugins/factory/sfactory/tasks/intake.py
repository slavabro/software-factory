"""A task from the person's own words (the `task-intake` flow): what the drafting agent reads, the check of what it
drafted, and the task made from the checked draft once the person approved it. The agent only writes `draft.json`;
these steps are the deterministic parts around it.

    backlog_text(...)     what the agent reads: the words, the choices a task has, the tasks, the open PRs
    check(draft, ...)     the draft's problems: an unknown kind or plan, a key no task has, a missing title
    page(draft, ...)      the draft as the person reads it before answering
    fields(draft)         the draft as task.create's inputs
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from .model import PRIORITIES, SIZES, Task

FIELDS = ("title", "kind", "bucket", "priority", "size", "parent", "body")
FOUND = ("duplicates", "conflicts")  # lists of {"task": key} or {"pr": number}, each with "why"


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.lower()))


def near(ask: str, tasks: Sequence[Task]) -> set[str]:
    """The keys of the tasks that share a telling word with the ask. A word in more than half the tasks tells none
    apart (the backlog's own common words, in any language), so it is not one."""
    words = {t.key: _words(f"{t.title} {t.body}") for t in tasks}
    asked = _words(ask)
    telling = {w for w in asked if 2 * sum(w in found for found in words.values()) <= len(words)}
    return {key for key, found in words.items() if telling & found}


def backlog_text(ask: str, tasks: Sequence[Task], kinds: Sequence[str], buckets: Sequence[str],
                 prs: str, waiting: Iterable[str] = ()) -> str:
    """The words to draft from, then what the draft must fit and be compared with. No count is fixed: an open task
    that shares a telling word with the ask is read whole, every other open task by its title, a closed one only
    when it shares one; what is left out is said with its count. So the text grows with the open backlog and with
    what the ask touches, never with history."""
    touched = near(ask, tasks)
    open_ = [t for t in tasks if not t.is_closed]
    closed = sorted((t for t in tasks if t.is_closed and t.key in touched), key=lambda t: t.updated or "", reverse=True)
    unrelated = sum(1 for t in tasks if t.is_closed and t.key not in touched)
    lines = ["# The words to draft a task from", "", ask.strip(), "", "# What a task's fields may hold", "",
             f"- kind: {', '.join(kinds) or '(none named: leave it empty)'}",
             f"- bucket (the plan): {', '.join(buckets) or '(none: leave it empty)'}",
             f"- priority: {', '.join(PRIORITIES)}", f"- size: {', '.join(SIZES)}", "", f"# Open tasks ({len(open_)})", ""]
    for t in (t for t in open_ if t.key in touched):
        lines.append(f"## {t.key}: {t.title}")
        lines.append(f"{t.status} · kind {t.kind or '-'} · {t.bucket or 'no plan'} · {t.priority or '-'}")
        if body := t.body.strip():
            lines.append(body)
        lines.append("")
    if others := [t for t in open_ if t.key not in touched]:
        lines += [f"Those that share no word with the ask, by title ({len(others)}):", ""]
        lines += [f"- {t.key}: {t.title}" for t in others] + [""]
    lines += [f"# Closed tasks that share a word with the ask ({len(closed)})", ""]
    lines += [f"- {t.key} ({t.status}): {t.title}" for t in closed]
    if unrelated:
        lines.append(f"({unrelated} closed tasks share no word with the ask and are not listed.)")
    lines += ["", "# Open pull requests", "", prs.strip() or "(none)", ""]
    if others_waiting := [w for w in waiting if w.strip()]:
        lines += ["# Other drafts waiting for an answer", ""] + [f"- {' '.join(w.split())}" for w in others_waiting]
    return "\n".join(lines) + "\n"


def read(text: str) -> dict[str, Any]:
    """The agent's draft.json; ValueError says why it can't be read."""
    try:
        got = json.loads(text)
    except ValueError as e:
        raise ValueError(f"draft.json is not JSON: {e}") from None
    if not isinstance(got, dict):
        raise ValueError("draft.json must hold one object")
    return got


def check(draft: Mapping[str, Any], tasks: Sequence[Task], kinds: Sequence[str], buckets: Sequence[str]) -> list[str]:
    problems = []
    wrong = [k for k in FIELDS if not isinstance(draft.get(k, ""), str)]
    if wrong:
        return [f"{', '.join(wrong)}: text"]
    title = draft.get("title", "").strip()
    if not title:
        problems.append("title is required")
    elif "\n" in title:  # a title is a line, the rest is the body
        problems.append("title: one line (the rest is the body)")
    if not draft.get("body", "").strip():
        problems.append("body is required: the problem, the outcome, how we know it's done")
    for name, allowed in (("kind", kinds), ("bucket", buckets), ("priority", PRIORITIES), ("size", SIZES)):
        value = draft.get(name, "")
        if value and value not in allowed:
            problems.append(f"{name}: one of {', '.join(allowed) or 'nothing (leave it empty)'}, not {value!r}")
    keys = {t.key for t in tasks}
    if (parent := draft.get("parent", "").lstrip("#")) and parent not in keys:
        problems.append(f"parent: no task {parent}")
    for name in FOUND:
        for entry in _entries(draft, name, problems):
            key = str(entry.get("task", "")).lstrip("#")
            if not str(entry.get("why", "")).strip() or not (key or str(entry.get("pr", ""))):
                problems.append(f"{name}: each entry names a task or a pr, and why")
            elif key and key not in keys:
                problems.append(f"{name}: no task {key}")
    questions = draft.get("questions", [])
    if not isinstance(questions, list) or not all(isinstance(q, str) for q in questions):
        problems.append("questions: a list of text")
    return problems


def _entries(draft: Mapping[str, Any], name: str, problems: list[str]) -> list[Mapping[str, Any]]:
    value = draft.get(name, [])
    if not isinstance(value, list) or not all(isinstance(v, dict) for v in value):
        problems.append(f"{name}: a list of objects")
        return []
    return value


def page(draft: Mapping[str, Any], tasks: Sequence[Task]) -> str:
    """The draft in the order a person decides in: what may already exist, then the task as it would be made."""
    titles = {t.key: t for t in tasks}

    def named(entry: Mapping[str, Any]) -> str:
        if key := str(entry.get("task", "")).lstrip("#"):
            t = titles.get(key)
            what = f"task {key}" + (f" ({t.status.replace('_', ' ')}): {t.title}" if t else "")
        else:
            what = f"PR {entry.get('pr')}"
        return f"- {what}\n  {str(entry.get('why', '')).strip()}"

    lines = [f"# {draft.get('title', '').strip()}", ""]
    for name, head in (("duplicates", "Possible duplicates"), ("conflicts", "Conflicts")):
        found = draft.get(name, [])
        lines += [f"## {head}: {len(found) or 'none found'}", ""] + [named(x) for x in found] + [""]
    if questions := draft.get("questions", []):
        lines += ["## Open questions", ""] + [f"- {q}" for q in questions] + [""]
    lines += ["## The task", ""]
    lines += [f"- {name}: {draft.get(name) or '-'}" for name in ("kind", "bucket", "priority", "size", "parent")]
    lines += ["", draft.get("body", "").strip(), "",
              "Approve makes this task. Ask for changes, with a note, drafts it again. Reject makes nothing.", ""]
    return "\n".join(lines)


def fields(draft: Mapping[str, Any]) -> dict[str, str]:
    return {name: str(draft.get(name, "")).strip() for name in FIELDS}
