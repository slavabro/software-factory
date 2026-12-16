"""The report's data contract: what the factory hands a template, what is checked, and who may write which part.

One report per *subject* of a project (`task-300`, `session-<id>`): a JSON file, the source; every face reads it. Each part is a *block*
with one owner, and a writer may change only the blocks it owns:

    engine     states, stages, timeline, proof, figures, details       deterministic facts from the run record
    assistant  finding, words, context, parts, unknown, extra          what an assistant writes
    principal  the answer to a decision, a question for more           only through `answer` and `ask` (a flow), never written by
                                                                        a layer writer, so the principal's words are never mixed
                                                                        into text an assistant produced

A report is checked on write and on render; a part that fails is refused with the reason, never drawn half.

Why writing here is not a change of factory state (CLAUDE.md rule 9): a report is a *kept output*, like the brief and a step's
files: what an assistant or the engine wrote about the work, read by every face. `set_block` is that write. The four functions
for the principal's side (`apply_answer`, `undo_answer`, `add_question`, `answer_question`) are the *rules* of an answer, kept
here as pure functions with their tests; a face never calls them: the flows `report.answer` and `report.ask` (the engine, with
the Desk) do, and tests/test_reports.py holds that nothing else in `sfactory/` imports them.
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

SCHEMA = 1
SUBJECT_KIND = re.compile(r"[a-z][a-z0-9]*")
SUBJECT_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
ASK_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}")

OWNER = {"states": "engine", "stages": "engine", "timeline": "engine", "proof": "engine", "figures": "engine",
         "details": "engine", "runs": "engine", "finding": "assistant", "words": "assistant", "context": "assistant", "parts": "assistant", "unknown": "assistant",
         "extra": "assistant", "decisions": "assistant"}
EXTRA_KINDS = ("words", "parts", "list")  # what an assistant may add on request: never an engine fact, never a decision
LIMITS = {"report": 200_000, "words": 2_000, "terms": 40, "pieces": 30, "why": 1_500, "extra_blocks": 8, "extra_bytes": 8_000, "asks": 12, "details": 40, "rows": 60}
ASK_STATUS = ("open", "answered", "left-open", "withdrawn", "answered-elsewhere")
COMPARE = ("before", "usual", "target", "share")
UNDO_SECONDS = 120

# A bare reference is a number or a hash with no name beside it: the principal does not remember what each one is. A
# reference is a title with its tag, never `#300` alone in text.
BARE_NUMBER = re.compile(r"(?<![\w/&])#\d{1,7}\b")
BARE_HASH = re.compile(r"\b[0-9a-f]{12,40}\b")
MEASURED_FAILURE = re.compile(r"\b\d+\s+(?:[\w-]+\s+){0,3}(?:fail(?:s|ed|ing|ures?)?|errors?)\b", re.I)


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

def _texts(value: Any, where: str) -> list[tuple[str, str]]:
    """Every free text in a block, with where it is."""
    if isinstance(value, str):
        return [(where, value)]
    if isinstance(value, list):
        return [t for i, v in enumerate(value) for t in _texts(v, f"{where}[{i}]")]
    if isinstance(value, dict):
        return [t for k, v in value.items() if k not in ("tag", "kind", "id", "key", "word", "from", "to", "role", "flag", "state", "answer", "undo", "where")
                for t in _texts(v, f"{where}.{k}")]
    return []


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
        if key not in OWNER and key not in ("schema", "subject", "updated", "stale", "asks_for_more"):
            problems.append(f"{key}: not a block of the contract")
    for state in report.get("states", []) or []:
        if not (isinstance(state, dict) and isinstance(state.get("word"), str) and isinstance(state.get("text"), str)):
            problems.append("states: each is {word, text}")
        elif state["word"] not in status.STATUSES:
            problems.append(f"states: `{state['word']}` is not a status word (sfactory/status.py has: {', '.join(sorted(status.STATUSES))})")
    if (stages := report.get("stages")) is not None:
        if not (isinstance(stages, dict) and isinstance(stages.get("items"), list) and isinstance(stages.get("at"), int)
                and 0 <= stages["at"] < len(stages["items"])):
            problems.append("stages: {items: [names], at: the index of where the work is}")
    for i, fig in enumerate(report.get("figures", []) or []):
        if not isinstance(fig, dict) or not {"label", "value"} <= set(fig):
            problems.append(f"figures[{i}]: needs label and value")
        elif any(c.isdigit() for c in str(fig.get("value", ""))) and not (isinstance(fig.get("compare"), dict) and fig["compare"].get("kind") in COMPARE):
            problems.append(f"figures[{i}]: a number needs `compare` {{kind: {', '.join(COMPARE)}}}: a figure says compared to what")
    if (parts := report.get("parts")) is not None:
        if not (isinstance(parts, dict) and isinstance(parts.get("claim"), str) and isinstance(parts.get("nodes"), list) and isinstance(parts.get("edges"), list)):
            problems.append("parts: {claim, nodes, edges}")
        else:
            ids = {n.get("id") for n in parts["nodes"] if isinstance(n, dict)}
            for e in parts["edges"]:
                if not (isinstance(e, dict) and e.get("from") in ids and e.get("to") in ids and isinstance(e.get("label"), str)):
                    problems.append("parts.edges: each is {from, to, label} between known nodes")
                    break
            for n in parts["nodes"]:
                if not (isinstance(n, dict) and isinstance(n.get("name"), str) and n.get("state") in status.STATUSES and _num(n.get("col")) and _num(n.get("row"))):
                    problems.append("parts.nodes: each is {id, name, note, state (a status word), col, row}")
                    break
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
        if not (isinstance(proof, dict) and all(isinstance(b, dict) and _num(b.get("ok")) and _num(b.get("bad")) and _num(b.get("total")) for b in proof.get("bars", []))):
            problems.append("proof: {bars: [{label, ok, bad, total, note}], facts: [text]}")
    for i, u in enumerate(report.get("unknown", []) or []):
        if not isinstance(u, str):
            problems.append(f"unknown[{i}]: text")
        elif MEASURED_FAILURE.search(u):
            problems.append(f"unknown[{i}]: a measured failure (“{u[:50]}”) is known, not unknown: it belongs in a proof bar")
    problems += _check_context(report.get("context"))
    problems += _check_decisions(report.get("decisions"))
    extra = report.get("extra", []) or []
    if len(extra) > LIMITS["extra_blocks"]:
        problems.append(f"extra: at most {LIMITS['extra_blocks']} blocks")
    for i, block in enumerate(extra):
        if not (isinstance(block, dict) and block.get("kind") in EXTRA_KINDS and isinstance(block.get("key"), str) and isinstance(block.get("title"), str)):
            problems.append(f"extra[{i}]: {{key, kind (one of {', '.join(EXTRA_KINDS)}), title, data}}: an assistant adds plain words, a mechanism or a list, never an engine fact or a decision")
        elif len(json.dumps(block)) > LIMITS["extra_bytes"]:
            problems.append(f"extra[{i}]: over {LIMITS['extra_bytes'] // 1000} KB")
    if isinstance(report.get("words"), str) and len(report["words"]) > LIMITS["words"]:
        problems.append(f"words: over {LIMITS['words']} characters")
    # `details` is where the mechanics live (IDs, builds, hashes), folded away: the one block exempt from the bare-reference rule
    for block in ("finding", "words", "context", "states", "figures", "stages", "parts", "timeline", "proof", "unknown", "decisions", "extra"):
        if block in report:
            for where, text in _texts(report[block], block):
                if BARE_NUMBER.search(text) or BARE_HASH.search(text):
                    problems.append(f"{where}: a bare number or hash (“{(BARE_NUMBER.search(text) or BARE_HASH.search(text)).group()}”): name the item and put the number beside it as a tag")
    return problems


def _check_context(context: Any) -> list[str]:
    """What a reader needs to follow the page without remembering anything: what this is, the words it uses explained, and how the
    work is built (what each piece does and where it is), for the reader who wants to comment on that."""
    if context is None:
        return []
    if not isinstance(context, dict) or set(context) - {"about", "terms", "built"}:
        return ["context: {about, terms, built}"]
    problems = []
    if "about" in context and not (isinstance(context["about"], str) and 0 < len(context["about"]) <= LIMITS["words"] * 2):
        problems.append("context.about: plain words saying what this work is and why it matters")
    terms = context.get("terms", [])
    if not (isinstance(terms, list) and len(terms) <= LIMITS["terms"] and all(
            isinstance(t, dict) and isinstance(t.get("term"), str) and isinstance(t.get("meaning"), str) and t["term"].strip() and t["meaning"].strip()
            for t in terms)):
        problems.append(f"context.terms: at most {LIMITS['terms']} of {{term, meaning}}: every word the page uses that a reader may not know")
    built = context.get("built")
    if built is not None and not (isinstance(built, dict) and isinstance(built.get("summary"), str) and isinstance(built.get("pieces", []), list)
                                  and len(built.get("pieces", [])) <= LIMITS["pieces"]
                                  and all(isinstance(x, dict) and isinstance(x.get("name"), str) and isinstance(x.get("what"), str) for x in built.get("pieces", []))):
        problems.append(f"context.built: {{summary, pieces: [{{name, what, where}}]}}, at most {LIMITS['pieces']} pieces")
    return problems


def _check_decisions(asks: Any) -> list[str]:
    if asks is None:
        return []
    if not (isinstance(asks, list) and len(asks) <= LIMITS["asks"]):
        return [f"decisions: a list of at most {LIMITS['asks']} asks"]
    problems, seen = [], set()
    for i, ask in enumerate(asks):
        where = f"decisions[{i}]"
        if not (isinstance(ask, dict) and isinstance(ask.get("id"), str) and ASK_ID.fullmatch(ask["id"]) and isinstance(ask.get("question"), str)
                and ask.get("status") in ASK_STATUS):
            problems.append(f"{where}: {{id (letters, digits, dashes), question, status ({', '.join(ASK_STATUS)}), options}}")
            continue
        if ask["id"] in seen:
            problems.append(f"{where}: the id {ask['id']} is used twice")
        seen.add(ask["id"])
        if "why" in ask and not (isinstance(ask["why"], str) and len(ask["why"]) <= LIMITS["why"]):
            problems.append(f"{where}: `why` is plain words, at most {LIMITS['why']} characters: what this decision is about, in full")
        options = ask.get("options")
        keys = [o.get("key") for o in options if isinstance(o, dict)] if isinstance(options, list) else []
        if not options or len(keys) != len(options) or len(set(keys)) != len(keys):
            problems.append(f"{where}: options with unique keys")
        if ask["status"] == "answered" and not (isinstance(ask.get("answer"), dict) and (ask["answer"].get("option") in keys or ask["answer"].get("words"))):
            problems.append(f"{where}: answered needs the option chosen or the principal's words")
        if any(not isinstance(o.get("undo", False), bool) for o in options or [] if isinstance(o, dict)):
            problems.append(f"{where}: `undo` is true or false (whether an answer by this option can be taken back); `reversible` is only its words")
        if sum(1 for o in options or [] if isinstance(o, dict) and o.get("recommended")) > 1:
            problems.append(f"{where}: at most one option is recommended")
    return problems


# ---- reading and writing: one file, many writers ----------------------------------------------------------------

def _empty(kind: str, key: str, title: str) -> dict[str, Any]:
    return {"schema": SCHEMA, "subject": {"kind": kind, "key": key, "title": title}, "updated": _now()}


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def read(path: Path) -> dict[str, Any] | None:
    """The report, or None when there is none (or it cannot be read: `update` tells those apart)."""
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


@contextlib.contextmanager
def _locked(path: Path):
    """One writer at a time per report, across processes (the engine, a session, an answer)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_suffix(".lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def update(path: Path, change: Callable[[dict[str, Any]], None], *, create: tuple[str, str, str] | None = None) -> dict[str, Any]:
    """Read, change, check and replace the report atomically (a temp file renamed over it) under the lock, so two writers
    changing different blocks both land. A change that breaks the contract is refused and nothing is written."""
    with _locked(path):
        report = read(path)
        if report is None:
            if path.exists():  # present but not readable: never replaced with an empty one, the answers in it are the principal's
                raise ReportError(f"{path} exists but cannot be read; fix or move it, it is not overwritten")
            if create is None:
                raise ReportError(f"no report at {path}")
            report = _empty(*create)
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


def set_blocks(path: Path, owner: str, blocks: dict[str, Any], *, create: tuple[str, str, str] | None = None) -> dict[str, Any]:
    """Replace blocks, only ones `owner` owns, in one atomic write (so the engine refreshing six blocks is one change that
    an assistant writing a seventh cannot interleave with). A decision's answer and a question are not blocks: they have their
    own functions, so a layer writer can never put words in the principal's mouth."""
    for block in blocks:
        if block not in OWNER:
            raise ReportError(f"{block} is not a block (the blocks: {', '.join(sorted(OWNER))})")
        if OWNER[block] != owner:
            raise ReportError(f"{block} is written by the {OWNER[block]}, not by the {owner}")

    def change(report: dict[str, Any]) -> None:
        for block, value in blocks.items():
            if block == "decisions":
                _keep_answers(report.get("decisions") or [], value)
            if value is None:
                report.pop(block, None)
            else:
                report[block] = value

    return update(path, change, create=create)


def set_block(path: Path, owner: str, block: str, value: Any, *, create: tuple[str, str, str] | None = None) -> dict[str, Any]:
    """Replace one block (see `set_blocks`)."""
    return set_blocks(path, owner, {block: value}, create=create)


def _shape(ask: dict[str, Any]) -> tuple[Any, tuple[tuple[Any, Any], ...]]:
    return ask.get("question"), tuple((o.get("key"), o.get("label")) for o in ask.get("options", []) if isinstance(o, dict))


def _keep_answers(old: list[Any], new: Any) -> None:
    """An assistant writes the asks; it never writes what was answered. An ask that has an answer (or was left open on purpose)
    stays exactly as it was asked: the answer belongs to *that* question and *those* options, so rewording either, or dropping
    the ask, is refused (a new question is a new ask). An ask that is still open may be changed freely."""
    if not isinstance(new, list):
        return
    kept = {a["id"]: a for a in old if isinstance(a, dict) and a.get("status") in ("answered", "left-open", "answered-elsewhere", "withdrawn")}
    seen = set()
    for ask in new:
        if not isinstance(ask, dict):
            continue
        before = kept.get(ask.get("id"))
        if before is not None:
            seen.add(before["id"])
            if _shape(before) != _shape(ask):
                raise ReportError(f"decisions: {before['id']} was answered; it cannot be reworded, add a new ask")
            ask["status"], ask["answer"] = before["status"], before.get("answer")
        elif ask.get("answer") or ask.get("status") not in ("open", "withdrawn", None):  # an assistant may withdraw an ask that is no longer needed
            raise ReportError("decisions: a new ask is open (or withdrawn) and has no answer; only an answer records one")
    if gone := sorted(set(kept) - seen):
        raise ReportError(f"decisions: {', '.join(gone)} was answered; it cannot be removed")


# ---- the principal's words: the only way an answer or a question enters ------------------------------------------

def apply_answer(path: Path, ask_id: str, *, option: str = "", words: str = "", who: str = "you", now: float | None = None) -> dict[str, Any]:
    """The principal answers a decision. One answer only; an option that is `later` leaves the ask open; words are the
    principal's own and are kept apart (`answer.words`), capped and never treated as text an assistant wrote."""
    moment = time.time() if now is None else now
    words = words.strip()
    if len(words) > LIMITS["words"]:
        raise ReportError(f"your words are over {LIMITS['words']} characters")

    def change(report: dict[str, Any]) -> None:
        ask = next((a for a in report.get("decisions", []) if a.get("id") == ask_id), None)
        if ask is None:
            raise ReportError(f"no decision {ask_id}")
        if ask["status"] in ("answered", "answered-elsewhere"):
            by = (ask.get("answer") or {}).get("who", "someone")
            raise ReportError(f"already answered by {by}")
        chosen = next((o for o in ask["options"] if o["key"] == option), None) if option else None
        if option and chosen is None:
            raise ReportError(f"no option {option}")
        if not chosen and not words:
            raise ReportError("answer with an option or with your own words")
        if chosen and chosen.get("later"):
            ask["status"], ask["answer"] = "left-open", {"option": option, "who": who, "at": moment}
            return
        ask["status"] = "answered"
        ask["answer"] = {"option": option, "words": words, "who": who, "at": moment,
                         "undo": bool(chosen and chosen.get("undo", False))}  # words may already be acted on: no undo

    return update(path, change)


def record_answered_elsewhere(path: Path, ask_id: str, *, option: str, who: str, now: float | None = None) -> dict[str, Any]:
    """A decision answered by someone else or by a flow: kept as its own status, with who and when, so the page shows it and
    no button is left for the principal."""
    moment = time.time() if now is None else now

    def change(report: dict[str, Any]) -> None:
        ask = next((a for a in report.get("decisions", []) if a.get("id") == ask_id), None)
        if ask is None:
            raise ReportError(f"no decision {ask_id}")
        if ask["status"] in ("answered", "answered-elsewhere"):
            raise ReportError(f"already answered by {(ask.get('answer') or {}).get('who', 'someone')}")
        ask["status"], ask["answer"] = "answered-elsewhere", {"option": option, "words": "", "who": who, "at": moment, "undo": False}

    return update(path, change)


def undo_answer(path: Path, ask_id: str, *, now: float | None = None) -> dict[str, Any]:
    """Take an answer back, within the window and while its option is still reversible."""
    moment = time.time() if now is None else now

    def change(report: dict[str, Any]) -> None:
        ask = next((a for a in report.get("decisions", []) if a.get("id") == ask_id), None)
        if ask is None or ask["status"] != "answered":
            raise ReportError("nothing to take back")
        answer = ask["answer"]
        if not answer.get("undo", False):
            raise ReportError("that answer cannot be taken back")
        if moment - float(answer.get("at", 0)) > UNDO_SECONDS:
            raise ReportError(f"too late: an answer can be taken back for {UNDO_SECONDS} seconds")
        ask["status"], ask["answer"] = "open", None

    return update(path, change)


def add_question(path: Path, text: str, *, who: str = "you") -> dict[str, Any]:
    """The principal asks for more. Kept as its own record (never inside an assistant's block); an assistant answers it
    by adding an `extra` block whose key is the question's id, so a retry replaces its block instead of adding another."""
    text = text.strip()
    if not text or len(text) > LIMITS["words"]:
        raise ReportError(f"a question is 1 to {LIMITS['words']} characters")

    def change(report: dict[str, Any]) -> None:
        asked = report.setdefault("asks_for_more", [])
        if len(asked) >= LIMITS["extra_blocks"]:
            raise ReportError(f"at most {LIMITS['extra_blocks']} questions on one page: each is answered with one block")
        asked.append({"id": f"q{len(asked) + 1}", "text": text, "who": who, "at": time.time(), "status": "open"})

    return update(path, change)


def answer_question(path: Path, question_id: str, block: dict[str, Any]) -> dict[str, Any]:
    """An assistant answers a question: one `extra` block keyed by the question's id (a second call replaces it)."""
    def change(report: dict[str, Any]) -> None:
        q = next((x for x in report.get("asks_for_more", []) if x.get("id") == question_id), None)
        if q is None:
            raise ReportError(f"no question {question_id}")
        extra = [b for b in report.get("extra", []) if b.get("key") != question_id]
        extra.append({**block, "key": question_id})
        report["extra"], q["status"] = extra, "answered"

    return update(path, change)
