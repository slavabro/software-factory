"""Agent usage and its price: one record per assistant turn, from Claude Code's session transcripts, and the same
record format for a product's runtime model calls.

F-31's foundation: the one owner of usage records and model prices (the costs page, F-33, and the efficiency scout,
F-32, build on it; change the interface only additively).

    records(since=None, until=None, *, projects=None, db=None, org=None, prices=None, task_pattern=None,
            stage_skills=None)
        -> list[UsageRecord]   every assistant turn, oldest first, deduplicated by message id; department, process,
                               agent and task resolved now from the raw signals stored per turn (sfactory/org.py)
    runtime_records(command, project, since, *, cwd=None, prices=None) -> list[UsageRecord]
                               a product's runtime usage: its command prints USAGE_FIELDS rows as JSONL
    UsageRecord                one format for both (`as_row()` gives USAGE_FIELDS); `tokens` = all four kinds
    resolve_repo(cwd) -> Where project, capability (factory runs), main checkout
    Prices, Price, DEFAULT_PRICES, canonical_model

Where the numbers come from: Claude Code writes one JSONL file per session in ~/.claude/projects/<encoded cwd>/,
and one per subagent in <session>/subagents/agent-<id>.jsonl beside an agent-<id>.meta.json (its `agentType`).
Each assistant record carries message.id, message.model, message.usage and its content blocks; a message streamed in
several blocks is written once per block with the same usage, so turns merge by message id. Skills show up as a
`Skill` tool call or a typed `/<command>`; both are kept as events, so the stage a turn ran in can be worked out
later. Only metrics, names and ids are kept: never a prompt, a reply, a tool input or a tool output.

Store: SQLite at ~/.cache/solo/usage.db (stdlib sqlite3). Per transcript it keeps size, mtime and the
byte offset read so far: an unchanged file is not opened, a grown one is read from its offset. Prices and the org
apply at read time, so changing either needs no re-scan.
"""

from __future__ import annotations

import bisect
import datetime as dt
import fnmatch
import hashlib
import json
import os
import re
import shlex
import sqlite3
import subprocess
import sys
import tomllib
from collections import defaultdict
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Iterable

from . import identity, locks, runner, stores
from . import org as org_mod
from .runner import HOME

# Where factory runs work (one owner each: sfactory/runner.py `run`, engine/engine/activities/repo.py `resolve`).
RUNS = HOME / "runs"  # <project slug>/<capability>-<YYYYmmdd>-<HHMM>
ENGINE_WORKTREES = Path(os.environ.get("FACTORY_ENGINE_STATE", "~/.local/state/solo")).expanduser() / "worktrees"  # <project slug>/<team>/<run>
DB = HOME / "usage.db"
CACHE = HOME / "usage"  # the page and the saved budget state
PROJECTS = Path(os.environ.get("CLAUDE_CONFIG_DIR", "~/.claude")).expanduser() / "projects"
SCHEMA_VERSION = "5"  # 4: a project is its repository id (sfactory/identity.py); 5: each row says the scan that wrote it
_RUN_DIR = re.compile(r"^(?P<cap>.+)-\d{8}-\d{4}$")
_COMMAND = re.compile(r"<command-name>/?([^<\s]+)\s*</command-name>")
RESET_COMMANDS = {"clear"}  # a typed /clear starts a new context: the stage resets to Direct
# A task ID in a branch or worktree name: "PROJ-12", "f-33" (letters, a dash, digits) or "1.60a" (dotted);
# never a run stamp ("upgrade-20261109-0600") or an agent id ("agent-a1a4…"). [cost] task_pattern overrides it.
DEFAULT_TASK_PATTERN = r"(?i)(?<![a-z0-9.])([a-z]{1,5}-\d{1,5}[a-z]?|\d{1,3}\.\d{1,3}[a-z]?)(?![0-9.])"
NO_TASK = "no task"
INTERACTIVE = "interactive"


# ── Prices ──────────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Price:
    """USD per million tokens. `fast_multiplier` applies to every category when the turn ran in fast mode;
    `long_above` > 0 switches to `long` for a turn whose prompt (input + cache writes + cache reads) is larger."""

    input: float
    output: float
    cache_write_5m: float
    cache_write_1h: float
    cache_read: float
    fast_multiplier: float = 1.0
    long_above: int = 0
    long: "Price | None" = None


def _p(i: float, o: float, w5: float, w1: float, r: float, **kw) -> Price:
    return Price(i, o, w5, w1, r, **kw)


# Override any of them in [cost.prices] (docs/factory-toml.md).
# source: Anthropic's pricing page (platform.claude.com/docs/en/about-claude/pricing), checked 2026-11-17
DEFAULT_MODEL_PRICES: dict[str, Price] = {
    "claude-fable-5-2": _p(8, 40, 10, 16, 0.20, fast_multiplier=2.0),
    "claude-mythos-5-2": _p(8, 40, 10, 16, 0.20, fast_multiplier=2.0),
    "claude-fable-5-1": _p(10, 50, 12.5, 20, 0.25),
    "claude-mythos-5-1": _p(10, 50, 12.5, 20, 0.25),
    "claude-fable-5": _p(10, 50, 12.5, 20, 1.0),
    "claude-mythos-5": _p(10, 50, 12.5, 20, 1.0),
    "claude-opus-5-5": _p(4, 20, 5, 8, 0.20, fast_multiplier=2.0),
    "claude-opus-5": _p(5, 25, 6.25, 10, 0.50, fast_multiplier=2.0),
    "claude-opus-4-8": _p(5, 25, 6.25, 10, 0.50, fast_multiplier=2.0),
    "claude-opus-4-7": _p(5, 25, 6.25, 10, 0.50),
    "claude-opus-4-6": _p(5, 25, 6.25, 10, 0.50),
    "claude-opus-4-5": _p(5, 25, 6.25, 10, 0.50),
    "claude-opus-4-1": _p(15, 75, 18.75, 30, 1.50),
    "claude-opus-4": _p(15, 75, 18.75, 30, 1.50),
    "claude-sonnet-5-5": _p(2, 10, 2.5, 4, 0.10),
    "claude-sonnet-5": _p(2, 10, 2.5, 4, 0.20),
    "claude-sonnet-4-6": _p(3, 15, 3.75, 6, 0.30),
    "claude-sonnet-4-5": _p(3, 15, 3.75, 6, 0.30),
    "claude-sonnet-4": _p(3, 15, 3.75, 6, 0.30),
    "claude-haiku-5-5": _p(0.10, 0.50, 0.125, 0.20, 0.01, long_above=100_000, long=_p(0.50, 2.50, 0.625, 1.0, 0.05)),
    "claude-haiku-4-5": _p(1, 5, 1.25, 2, 0.10),
}
WEB_SEARCH_USD = 0.01  # source: the pricing page above: $10 per 1,000 searches
US_ONLY_MULTIPLIER = 1.1  # source: the pricing page above: US-only inference (usage.inference_geo == "us")
PRICE_KEYS = ("input", "output", "cache_write_5m", "cache_write_1h", "cache_read", "fast_multiplier")


@dataclass(frozen=True)
class Prices:
    models: dict[str, Price] = field(default_factory=lambda: dict(DEFAULT_MODEL_PRICES))
    web_search_usd: float = WEB_SEARCH_USD

    def with_overrides(self, overrides: dict[str, dict[str, float]] | None, web_search_usd: float | None = None) -> "Prices":
        """A model in `overrides` keeps every default it does not name; a new model needs all five token prices."""
        models = dict(self.models)
        for model, keys in (overrides or {}).items():
            name = canonical_model(model)
            base = models.get(name)
            if base is None:
                missing = [k for k in PRICE_KEYS[:5] if k not in keys]
                if missing:
                    raise ValueError(f"[cost.prices.{model}] is a new model: also set {', '.join(missing)}")
                base = Price(0, 0, 0, 0, 0)
            models[name] = replace(base, **{k: float(v) for k, v in keys.items()})
        return Prices(models, self.web_search_usd if web_search_usd is None else float(web_search_usd))

    def price(self, model: str) -> Price | None:
        return self.models.get(canonical_model(model))

    def cost(self, model: str, input: int, output: int, cw5: int, cw1h: int, cr: int, speed: str | None = None,
             geo: str | None = None, web_searches: int = 0) -> tuple[float, bool]:
        """(USD, priced). A model with no price costs 0 and comes back unpriced."""
        price = self.price(model)
        searches = web_searches * self.web_search_usd
        if price is None:
            return searches, False
        if price.long is not None and price.long_above and input + cw5 + cw1h + cr > price.long_above:
            price = price.long
        usd = (input * price.input + output * price.output + cw5 * price.cache_write_5m + cw1h * price.cache_write_1h
               + cr * price.cache_read) / 1_000_000
        if speed == "fast":
            usd *= price.fast_multiplier
        if geo == "us":
            usd *= US_ONLY_MULTIPLIER
        return usd + searches, True


DEFAULT_PRICES = Prices()


def newest(alias: str) -> str:
    """A catalog alias (opus, sonnet, haiku) as the newest model id the price table knows, e.g. claude-opus-5-5."""

    def version(name: str) -> tuple[int, ...]:
        return tuple(int(x) for x in name.split("-")[2:] if x.isdigit())

    known = [m for m in DEFAULT_PRICES.models if m.startswith(f"claude-{alias}-")]
    return max(known, key=version) if known else alias


_DATE_SUFFIX = re.compile(r"(-\d{8}|@\d{8}|-v\d+(:\d+)?)$")


def canonical_model(model: str) -> str:
    """The model's own name without provider prefixes, date snapshots or context tags."""
    name = (model or "").strip().lower()
    name = re.sub(r"\[.*?\]$", "", name)
    name = name.rsplit("/", 1)[-1]
    if "claude-" in name:
        name = name[name.index("claude-"):]
    return _DATE_SUFFIX.sub("", name)


# ── The record ──────────────────────────────────────────────────────────────────────────────────────────────────

# The one usage format: what `as_row()` gives and what a product's runtime usage command prints, one JSON object per
# line (required: ts, model). It is the efficiency scout's runtime schema with project added.
USAGE_FIELDS = {
    "ts": "ISO 8601 time of the call",
    "project": "the repo (a runtime row may leave it out: the repo whose config names the command)",
    "department": "the department that spent it (the factory's org for agent sessions, the app's own at runtime)",
    "agent": "who made the call: interactive | subagent:<type> | run:<capability>, or the app's agent or service",
    "process": "the skill, capability or app workflow it ran in ('' = none)",
    "task": "what for: a task ID, a job type",
    "run_id": "groups the calls of one session, job or run",
    "model": "the model that answered",
    "input_tokens": "int", "output_tokens": "int", "cache_write_tokens": "int", "cache_read_tokens": "int",
    "cost_usd": "float, or null in a runtime row = priced from the tokens",
}


@dataclass(frozen=True)
class UsageRecord:
    ts: dt.datetime  # aware, UTC
    project: str
    department: str
    agent: str
    process: str
    task: str
    model: str
    input_tokens: int
    output_tokens: int
    cache_write_tokens: int  # 5-minute and 1-hour writes together
    cache_read_tokens: int
    cost_usd: float
    session_id: str = ""  # also the run id: a session's subagents share it
    source: str = "session"  # "session" (agent work) | "runtime" (the product's own model calls)
    # Raw signals, for sessions: what the attribution above was worked out from.
    skill: str = ""  # the stage: the last mapped skill invoked before the turn
    subagent_type: str = ""
    capability: str | None = None  # a factory run's capability or engine team
    branch: str = ""
    cwd: str = ""
    is_subagent: bool = False
    tool_names: tuple[str, ...] = ()
    message_id: str = ""
    cache_write_1h: int = 0
    priced: bool = True
    speed: str = ""
    geo: str = ""
    web_searches: int = 0
    repo_root: str | None = None  # the project's main checkout, when known

    @property
    def tokens(self) -> int:
        return self.input_tokens + self.output_tokens + self.cache_write_tokens + self.cache_read_tokens

    @property
    def worktree(self) -> str:
        return Path(self.cwd).name if self.cwd else ""

    def as_row(self) -> dict:
        d = {k: getattr(self, k) for k in USAGE_FIELDS if k not in ("ts", "run_id")}
        d.update(ts=self.ts.isoformat(), run_id=self.session_id, cost_usd=round(self.cost_usd, 6))
        return {k: d[k] for k in USAGE_FIELDS}


# ── Where a turn ran ────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Where:
    repo: str
    capability: str | None = None
    root: str | None = None  # the main checkout


def _git_root(path: Path) -> Path | None:
    out = subprocess.run(["git", "-C", str(path), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                         capture_output=True, text=True)
    if out.returncode != 0:
        return None
    common = Path(out.stdout.strip())
    return common.parent if common.name == ".git" else None


def resolve_repo(cwd: str) -> Where:
    """A factory run's worktree gives project and capability from its path; anything else resolves through git (a
    worktree counts for its main checkout); a cwd that is gone resolves from its nearest existing ancestor."""
    path = Path(cwd)
    for base in (RUNS, ENGINE_WORKTREES):
        try:
            rel = path.relative_to(base).parts
        except ValueError:
            continue
        if len(rel) >= 2:
            cap = rel[1]
            if base == RUNS:
                m = _RUN_DIR.match(cap)
                cap = m.group("cap") if m else cap
            root = _git_root(path) if path.is_dir() else None
            return Where(identity.from_slug(rel[0]) or rel[0], cap, str(root) if root else None)
    probe = path
    while not probe.is_dir() and probe != probe.parent:
        probe = probe.parent
    root = _git_root(probe) if probe.is_dir() else None
    if root:
        return Where(identity.of(root), None, str(root))
    if probe == Path.home():
        return Where("home")
    return Where(probe.name or "/")


# ── The store ───────────────────────────────────────────────────────────────────────────────────────────────────

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, size INTEGER, mtime REAL, offset INTEGER, head TEXT,
    subagent INTEGER, agent_type TEXT, agent_id TEXT);
CREATE TABLE IF NOT EXISTS turns(message_id TEXT PRIMARY KEY, file TEXT, ts TEXT, session_id TEXT, agent_id TEXT,
    cwd TEXT, branch TEXT, model TEXT, input INTEGER, output INTEGER, cw5 INTEGER, cw1h INTEGER, cr INTEGER,
    speed TEXT, geo TEXT, web_searches INTEGER, tools TEXT, sidechain INTEGER, gen INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS turns_ts ON turns(ts);
CREATE INDEX IF NOT EXISTS turns_file ON turns(file);
CREATE INDEX IF NOT EXISTS turns_gen ON turns(gen);
CREATE INDEX IF NOT EXISTS turns_session ON turns(session_id);
CREATE TABLE IF NOT EXISTS events(file TEXT, session_id TEXT, agent_id TEXT, ts TEXT, kind TEXT, name TEXT,
    gen INTEGER NOT NULL, PRIMARY KEY(file, ts, kind, name));
CREATE INDEX IF NOT EXISTS events_gen ON events(gen);
CREATE INDEX IF NOT EXISTS events_session ON events(session_id);
CREATE TABLE IF NOT EXISTS repos(cwd TEXT PRIMARY KEY, repo TEXT, capability TEXT, root TEXT);
CREATE TABLE IF NOT EXISTS prs(root TEXT, branch TEXT, number INTEGER, merged_at TEXT, PRIMARY KEY(root, branch));
"""


def _version(con: sqlite3.Connection) -> str | None:
    try:
        row = con.execute("SELECT value FROM meta WHERE key='schema'").fetchone()
    except sqlite3.OperationalError:
        return None
    return row[0] if row else None


def connect(db: Path | None = None) -> sqlite3.Connection:
    """The usage store, created on first use. An older schema is dropped once, under the scan's lock (a process that
    finds it dropped already leaves it), and the next scan rebuilds it from the transcripts: until that scan ends the
    store says it is being rebuilt (`rebuilding`). Each store, new or rebuilt, has its own `made` mark, so a reader
    that kept what it read (Kept) knows its rows are from another store."""
    db = DB if db is None else db
    con = stores.open_db(db, f"{SCHEMA}\nINSERT OR REPLACE INTO meta VALUES('schema', '{SCHEMA_VERSION}');")
    con.execute("PRAGMA synchronous=NORMAL")
    if _version(con) != SCHEMA_VERSION:
        with locks.held(db.with_name(db.name + ".scan")):
            if _version(con) != SCHEMA_VERSION:
                for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                    con.execute(f'DROP TABLE IF EXISTS "{name}"')
                con.executescript(SCHEMA)
                con.execute("INSERT OR REPLACE INTO meta VALUES('schema', ?)", (SCHEMA_VERSION,))
                con.commit()
    con.execute("INSERT OR IGNORE INTO meta VALUES('made', ?)", (os.urandom(8).hex(),))
    con.commit()
    return con


def _meta(con: sqlite3.Connection, key: str) -> str:
    row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return str(row[0]) if row else ""


def rebuilding(db: Path | None = None) -> bool:
    """The store is new or was dropped for a new schema, and no scan has filled it yet: what it holds is not every
    turn, and a page says it is being rebuilt."""
    con = connect(db)
    try:
        return _meta(con, "filled") == ""
    finally:
        con.close()


def transcripts(projects: Path) -> list[Path]:
    """Every session and subagent transcript, in a stable order."""
    if not projects.is_dir():
        return []
    return sorted(projects.glob("*/*.jsonl")) + sorted(projects.glob("*/*/subagents/*.jsonl"))


def _agent_type(path: Path) -> str:
    try:
        return str(json.loads(path.with_suffix(".meta.json").read_text()).get("agentType") or "")
    except (OSError, ValueError, AttributeError):
        return ""


def _turn(d: dict, file: str, agent_id: str) -> tuple | None:
    m = d.get("message")
    if not isinstance(m, dict):
        return None
    u = m.get("usage") or {}
    model = m.get("model") or ""
    if not u or model.startswith("<"):  # "<synthetic>": written by the client, never billed
        return None
    cw = int(u.get("cache_creation_input_tokens") or 0)
    cw1h = min(cw, int((u.get("cache_creation") or {}).get("ephemeral_1h_input_tokens") or 0))
    tools = sorted({c.get("name", "") for c in m.get("content") or []
                    if isinstance(c, dict) and c.get("type") == "tool_use"} - {""})
    return (m.get("id") or d.get("requestId") or d.get("uuid") or "", file, d.get("timestamp") or "",
            d.get("sessionId") or "", agent_id or d.get("agentId") or "", d.get("cwd") or "", d.get("gitBranch") or "",
            model, int(u.get("input_tokens") or 0), int(u.get("output_tokens") or 0), cw - cw1h, cw1h,
            int(u.get("cache_read_input_tokens") or 0), u.get("speed") or "", u.get("inference_geo") or "",
            int((u.get("server_tool_use") or {}).get("web_search_requests") or 0), ",".join(tools),
            int(bool(d.get("isSidechain"))))


def _events(d: dict, file: str, agent_id: str) -> list[tuple]:
    """Skill invocations (a `Skill` tool call, a typed /command) and /clear, as (file, session, agent, ts, kind, name)."""
    out = []
    ts, sid, aid = d.get("timestamp") or "", d.get("sessionId") or "", agent_id or d.get("agentId") or ""
    content = (d.get("message") or {}).get("content")
    if d.get("type") == "assistant" and isinstance(content, list):
        for c in content:
            if isinstance(c, dict) and c.get("type") == "tool_use" and c.get("name") == "Skill":
                name = str((c.get("input") or {}).get("skill") or "").lstrip("/")
                if name:
                    out.append((file, sid, aid, ts, "skill", name))
    elif d.get("type") == "user":
        texts = [content] if isinstance(content, str) else [
            c.get("text", "") for c in content or [] if isinstance(c, dict) and c.get("type") == "text"]
        for name in _COMMAND.findall(" ".join(t for t in texts if isinstance(t, str))):
            out.append((file, sid, aid, ts, "clear" if name in RESET_COMMANDS else "skill", name))
    return out


_UPSERT = """INSERT INTO turns VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
ON CONFLICT(message_id) DO UPDATE SET input=max(input, excluded.input), output=max(output, excluded.output),
  cw5=max(cw5, excluded.cw5), cw1h=max(cw1h, excluded.cw1h), cr=max(cr, excluded.cr),
  web_searches=max(web_searches, excluded.web_searches),
  tools=CASE WHEN excluded.tools = '' THEN tools WHEN tools = '' THEN excluded.tools ELSE tools || ',' || excluded.tools END,
  gen=excluded.gen
WHERE turns.file = excluded.file"""


def scan_file(con: sqlite3.Connection, path: Path, known: tuple | None = None) -> bool:
    """Bring one transcript's turns and events up to date; True when anything was read. `known`: its row in the
    store (size, mtime, offset, head), when the caller read it already (`scan`); otherwise it is looked up."""
    st = path.stat()
    key = str(path)
    row = known if known is not None else con.execute(
        "SELECT size, mtime, offset, head FROM files WHERE path=?", (key,)).fetchone()
    if row and row[0] == st.st_size and row[1] == st.st_mtime:
        return False
    with open(path, "rb") as f:
        first = f.read(512)
        # A fingerprint of the file's start (its length and hash, never the bytes: they hold transcript text), so a
        # file rewritten in place is read again from the beginning.
        head = f"{len(first)}:{hashlib.sha256(first).hexdigest()}"
        start = 0
        if row and st.st_size > row[2] and row[0] <= st.st_size and row[3]:
            n = int(str(row[3]).split(":", 1)[0])
            if f"{n}:{hashlib.sha256(first[:n]).hexdigest()}" == row[3]:
                start = row[2]
        else:
            gone = con.execute("DELETE FROM turns WHERE file=?", (key,)).rowcount
            gone += con.execute("DELETE FROM events WHERE file=?", (key,)).rowcount
            if gone:  # rows went: a reader's kept rows may hold them, so it reads the store whole next (Kept)
                con.execute("INSERT OR REPLACE INTO meta VALUES('cut', ?)", (str(int(_meta(con, "cut") or 0) + 1),))
        f.seek(start)
        data = f.read()
    end = data.rfind(b"\n") + 1
    subagent = path.parent.name == "subagents"
    agent_id = path.stem.removeprefix("agent-") if subagent else ""
    turns: dict[str, tuple] = {}
    events: list[tuple] = []
    for line in data[:end].splitlines():
        is_turn = b'"type":"assistant"' in line or b'"type": "assistant"' in line
        if not is_turn and b"command-name" not in line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        events += _events(d, key, agent_id)
        if d.get("type") == "assistant":
            t = _turn(d, key, agent_id)
            if t is not None:
                old = turns.get(t[0])
                if old is not None:  # one message streamed as several blocks
                    t = (*t[:8], *(max(a, b) for a, b in zip(old[8:13], t[8:13])), *t[13:15], max(old[15], t[15]),
                         ",".join(sorted(set(filter(None, (old[16] + "," + t[16]).split(","))))), t[17])
                turns[t[0]] = t
    gen = int(_meta(con, "gen") or 0) + 1  # the scan under way: `scan` makes it the store's when it ends
    con.executemany(_UPSERT, [(*t, gen) for t in turns.values()])
    con.executemany("INSERT OR IGNORE INTO events VALUES(?,?,?,?,?,?,?)", [(*e, gen) for e in events])
    con.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?,?,?,?,?)",
                (key, st.st_size, st.st_mtime, start + end, head, int(subagent),
                 _agent_type(path) if subagent else "", agent_id))
    return True


def scan(projects: Path | None = None, db: Path | None = None, con: sqlite3.Connection | None = None) -> int:
    """Read what is new in every transcript; returns how many files were read. The store's row of every file it knows
    is read once, and a file whose size and modification time are those is not opened: the work is a stat per
    transcript plus the bytes appended since the last scan. Scans of one store take turns on its file lock, across
    threads and processes (the Desk, the engine, a CLI), so readers that refresh together share the parsing: the
    next finds the last one's rows."""
    projects = PROJECTS if projects is None else projects
    own = con is None
    store = DB if db is None else db
    # connected before the lock: dropping an older store takes this same lock (`connect`), and flock is per open file,
    # so taking it again inside would wait on itself
    con = connect(db) if con is None else con
    read = 0
    try:
        with locks.held(store.with_name(store.name + ".scan")):
            known = {r[0]: r[1:] for r in con.execute("SELECT path, size, mtime, offset, head FROM files")}
            for path in transcripts(projects):
                try:
                    read += scan_file(con, path, known.get(str(path), ()))
                except OSError:
                    continue  # vanished or unreadable between listing and reading
                if read and read % 50 == 0:
                    con.commit()
            if read:  # what this scan wrote is the store's newest generation: a reader past the last one reads it
                con.execute("INSERT OR REPLACE INTO meta VALUES('gen', ?)", (str(int(_meta(con, "gen") or 0) + 1),))
            con.execute("INSERT OR IGNORE INTO meta VALUES('filled', '1')")  # every transcript read once: whole
            con.commit()
    finally:
        if own:
            con.close()
    return read


def _where(con: sqlite3.Connection, cwds: Iterable[str]) -> dict[str, Where]:
    known = {r[0]: Where(r[1], r[2], r[3]) for r in con.execute("SELECT cwd, repo, capability, root FROM repos")}
    new = [(c, resolve_repo(c)) for c in set(cwds) - set(known)]
    con.executemany("INSERT OR REPLACE INTO repos VALUES(?,?,?,?)", [(c, w.repo, w.capability, w.root) for c, w in new])
    known.update(new)
    same = identity.canonical({w.repo for w in known.values()})
    return {c: Where(same.get(w.repo, w.repo), w.capability, w.root) for c, w in known.items()}


def known_projects(db: Path | None = None) -> dict[str, str | None]:
    """Every project the store has turns for, with its main checkout when known (so its config can be read)."""
    con = connect(db)
    try:
        where = _where(con, (r[0] for r in con.execute("SELECT DISTINCT cwd FROM turns")))
        con.commit()
    finally:
        con.close()
    out: dict[str, str | None] = {}
    for w in where.values():
        out[w.repo] = out.get(w.repo) or w.root
    return out


# ── Records ─────────────────────────────────────────────────────────────────────────────────────────────────────


def _ts(value: str) -> dt.datetime | None:
    try:
        t = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def _iso(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


class _Stages:
    """The stage of a turn: the last skill the org maps (or `stage_skills` names for its project: the skills a
    project's processes run as steps), invoked in its session before it (/clear resets it); a subagent with no stage
    of its own inherits its parent's when it was spawned."""

    def __init__(self, con: sqlite3.Connection, org: org_mod.Org, stage_skills: dict[str, set[str]] | None = None,
                 sessions: Iterable[str] = ()):
        """`sessions`: the sessions whose turns are staged; only their events are read."""
        self.org = org
        self.stage_skills = stage_skills or {}
        self.streams: dict[tuple[str, str], tuple[list[str], list[tuple[str, str]]]] = {}
        grouped: dict[tuple[str, str], list[tuple[str, str, str]]] = defaultdict(list)
        among = json.dumps(sorted(set(sessions)))
        for sid, aid, ts, kind, name in con.execute(
                "SELECT session_id, agent_id, ts, kind, name FROM events "
                "WHERE session_id IN (SELECT value FROM json_each(?)) ORDER BY ts", (among,)):
            grouped[(sid, aid)].append((ts, kind, name))
        for k, rows in grouped.items():
            self.streams[k] = ([r[0] for r in rows], [(r[1], r[2]) for r in rows])
        self.spawned = {(sid, aid): ts for sid, aid, ts in con.execute(
            "SELECT session_id, agent_id, min(ts) FROM turns WHERE agent_id != '' "
            "AND session_id IN (SELECT value FROM json_each(?)) GROUP BY session_id, agent_id", (among,))}

    def _walk(self, key: tuple[str, str], ts: str, project: str) -> tuple[bool, str]:
        """(decided, skill): decided is False when the stream holds nothing that sets or resets the stage."""
        stream = self.streams.get(key)
        if not stream:
            return False, ""
        i = bisect.bisect_left(stream[0], ts) - 1
        while i >= 0:
            kind, name = stream[1][i]
            if kind == "clear":
                return True, ""
            if self.org.skill(name, project) or name in self.stage_skills.get(project, ()):
                return True, name
            i -= 1
        return False, ""

    def at(self, sid: str, aid: str, ts: str, project: str) -> str:
        decided, skill = self._walk((sid, aid), ts, project)
        if decided or not aid:
            return skill
        spawned = self.spawned.get((sid, aid), ts)
        return self._walk((sid, ""), spawned, project)[1]


def task_of(branch: str, worktree: str, pattern: re.Pattern) -> str:
    """The task ID in the branch, else in the worktree's name; letter IDs in capitals ("f-33" → "F-33")."""
    for text in (branch, worktree):
        m = pattern.search(text or "")
        if m:
            found = m.group(1) if m.groups() and m.group(1) else m.group(0)
            return found.upper() if found[:1].isalpha() else found
    return NO_TASK


@dataclass
class Kept:
    """What a reader that reads again and again (a Desk reading, the engine) keeps of its last read, so the next one
    reads only what changed: the turns written by a later scan, and every turn of a session one of whose events was.
    A turn's record depends on its own row, its session's events and the reader's settings (`inputs`); when any of
    those can have changed some other way (the store rebuilt, rows cut from a rewritten transcript, other settings, a
    folder whose project is named otherwise now, an earlier window, an end to it) the read is whole again."""

    mark: tuple[str, str] = ("", "")  # the store's `made` and `cut`
    gen: int = -1  # the store's generation the last read saw
    inputs: object = None  # what the records were attributed by
    where: dict[str, Where] = field(default_factory=dict)  # each folder's project as the records name it (_where)
    since: dt.datetime | None = None
    records: dict[str, UsageRecord] = field(default_factory=dict)  # by message id
    built: int = 0  # turns the last read built a record of (what it cost)


def records(
    since: dt.datetime | None = None,
    until: dt.datetime | None = None,
    *,
    projects: Path | None = None,
    db: Path | None = None,
    org: org_mod.Org | None = None,
    prices: Prices | Callable[[Where], Prices] | None = None,
    task_pattern: re.Pattern | Callable[[str], re.Pattern] | None = None,
    rescan: bool = True,
    stage_skills: dict[str, set[str]] | None = None,
    kept: Kept | None = None,
    inputs: object = None,
    among: frozenset[str] | None = None,
) -> list[UsageRecord]:
    """Every assistant turn in [since, until), oldest first, attributed through `org` (default: the factory's).
    `stage_skills`: project -> skills that set a turn's stage besides the org's (its processes' steps). `kept`: what
    this reader read last, brought up to date with what changed since (Kept); `inputs`: what the attribution depends
    on besides the rows (the settings `org`, `prices` and `task_pattern` come from, `stage_skills` and `among`),
    compared with what `kept` was read by. `among`: only these projects' turns (None: every project's), so a reader
    keeps no record it does not show."""
    org = org_mod.load() if org is None else org
    price_for: Callable[[Where], Prices] = (
        (lambda _w: DEFAULT_PRICES) if prices is None else (lambda _w, p=prices: p) if isinstance(prices, Prices)
        else prices)
    default_pattern = re.compile(DEFAULT_TASK_PATTERN)
    pattern_for: Callable[[str], re.Pattern] = (
        (lambda _p: default_pattern) if task_pattern is None
        else (lambda _p, t=task_pattern: t) if isinstance(task_pattern, re.Pattern) else task_pattern)
    con = connect(db)
    try:
        if rescan:
            scan(projects, con=con)
        mark, gen = (_meta(con, "made"), _meta(con, "cut")), int(_meta(con, "gen") or 0)  # before the rows: a row a
        # scan writes meanwhile is newer than `gen`, and read again next time
        whole = (kept is None or inputs is None or kept.mark != mark or kept.inputs != inputs or until is not None
                 or (since is None) != (kept.since is None) or (since is not None and kept.since is not None
                                                                and since < kept.since))
        sql = ("SELECT t.message_id, t.ts, t.session_id, t.agent_id, t.cwd, t.branch, t.model, t.input, t.output, t.cw5,"
               " t.cw1h, t.cr, t.speed, t.geo, t.web_searches, t.tools, t.sidechain, f.subagent, f.agent_type"
               " FROM turns t JOIN files f ON f.path = t.file WHERE 1=1")
        # A coarse filter on the stored text, a second either side; the exact one is below.
        args: list = []
        if since:
            sql += " AND t.ts >= ?"
            args.append(_iso(since - dt.timedelta(seconds=1)))  # source: _iso writes whole seconds
        if until:
            sql += " AND t.ts < ?"
            args.append(_iso(until + dt.timedelta(seconds=1)))  # source: _iso writes whole seconds
        changed = (" AND (t.gen > ? OR t.session_id IN (SELECT DISTINCT session_id FROM events WHERE gen > ?))",
                   [kept.gen, kept.gen] if kept is not None else [])
        rows = con.execute(sql + ("" if whole else changed[0]) + " ORDER BY t.ts", args + ([] if whole else changed[1])
                           ).fetchall()
        where = _where(con, (r[4] for r in rows))
        if not whole and kept is not None and any(where.get(c) != w for c, w in kept.where.items()):
            whole = True  # a folder's project is named otherwise now (identity.canonical): every record is read again
            rows = con.execute(sql + " ORDER BY t.ts", args).fetchall()
            where = _where(con, (r[4] for r in rows))
        stages = _Stages(con, org, stage_skills, (r[2] for r in rows))
        con.commit()
    finally:
        con.close()
    built = _built(rows, since, until, org, where, stages, price_for, pattern_for, among)
    if kept is None:
        return built
    if whole:
        kept.records = {}
    kept.records.update((r.message_id, r) for r in built)
    if since is not None:
        kept.records = {m: r for m, r in kept.records.items() if r.ts >= since}
    kept.mark, kept.gen, kept.inputs, kept.since, kept.where, kept.built = mark, gen, inputs, since, where, len(rows)
    return sorted(kept.records.values(), key=lambda r: (r.ts, r.message_id))


def _one(value):
    """A value many records share as one object: a string interned, anything else (a missing NULL) as it is."""
    return sys.intern(value) if isinstance(value, str) else value


def _built(rows: list[tuple], since: dt.datetime | None, until: dt.datetime | None, org: org_mod.Org,
           where: dict[str, Where], stages: "_Stages", price_for: Callable[[Where], Prices],
           pattern_for: Callable[[str], re.Pattern], among: frozenset[str] | None = None) -> list[UsageRecord]:
    """A record of each turn row in [since, until) of a project `among` (None: any), attributed. A value many turns
    share (a session, a folder, a model, a tool set) is one object in all of them (sys.intern), since a reader may keep
    every record it read (Kept)."""
    out = []
    tool_sets: dict[str, tuple[str, ...]] = {}
    for (mid, ts_text, sid, aid, cwd, branch, model, inp, outp, cw5, cw1h, cr, speed, geo, ws, tools, side,
         subagent, agent_type) in rows:
        ts = _ts(ts_text)
        if ts is None or (since and ts < since) or (until and ts >= until):
            continue
        w = where[cwd]
        if among is not None and w.repo not in among:
            continue
        sid, aid, cwd, branch, model, speed, geo, agent_type = (
            _one(v) for v in (sid, aid, cwd, branch, model, speed, geo, agent_type))
        is_sub = bool(subagent or side)
        if w.capability:
            agent = f"run:{w.capability}"
        elif is_sub:
            agent = f"subagent:{agent_type or 'unknown'}"
        else:
            agent = INTERACTIVE
        agent = _one(agent)
        skill = stages.at(sid, aid, ts_text, w.repo)
        dept, process = None, ""
        if w.capability and (dept := org.capability(w.capability, w.repo)):
            process = w.capability
        elif is_sub and agent_type and (dept := org.agent(agent_type, w.repo)):
            process = agent_type
        elif skill:
            dept, process = org.skill(skill, w.repo), skill
        usd, priced = price_for(w).cost(model, inp, outp, cw5, cw1h, cr, speed, geo, ws)
        out.append(UsageRecord(
            ts=ts, project=w.repo, department=dept or org.direct, agent=agent, process=process,
            task=_one(task_of(branch, Path(cwd).name, pattern_for(w.repo))), model=model, input_tokens=inp,
            output_tokens=outp, cache_write_tokens=cw5 + cw1h, cache_read_tokens=cr, cost_usd=usd, session_id=sid,
            skill=skill, subagent_type=agent_type if is_sub else "", capability=w.capability, branch=branch, cwd=cwd,
            is_subagent=is_sub, message_id=mid,
            tool_names=tool_sets.setdefault(tools, tuple(sys.intern(t) for t in sorted(set(filter(None, tools.split(",")))))),
            cache_write_1h=cw1h, priced=priced, speed=speed, geo=geo, web_searches=ws, repo_root=w.root,
        ))
    return out


# ── Runtime usage: the product's own model calls ────────────────────────────────────────────────────────────────


class RuntimeUsageError(RuntimeError):
    pass


# Provider SDKs and aggregators: a project that depends on one calls models, so its spend is unknown, not zero, until
# it reports usage (practice llm.record-usage). The same list the llm practice's one-gateway check reads.
MODEL_SDKS = ("anthropic", "openai", "litellm", "google-genai", "google-generativeai", "langchain", "@anthropic-ai/sdk")
MANIFESTS = ("pyproject.toml", "requirements.txt", "requirements.lock", "package.json")


def model_sdk(root: Path) -> str:
    """The first provider SDK a repo's dependency manifests (top level and one folder down) name, or ""."""
    paths = [root / m for m in MANIFESTS]
    try:
        paths += [d / m for d in sorted(root.iterdir()) if d.is_dir() and not d.name.startswith(".") for m in MANIFESTS]
    except OSError:
        pass
    for path in paths:
        try:
            text = path.read_text(errors="replace").lower()
        except OSError:
            continue
        for sdk in MODEL_SDKS:
            if re.search(rf"(?<![\w@/.-]){re.escape(sdk)}(?![\w-])", text):
                return sdk
    return ""


def runtime_records(command: str, project: str, since: dt.datetime, *, cwd: Path | None = None,
                    prices: Prices | None = None) -> list[UsageRecord]:
    """Run the product's usage command (`{since}` = the window start, ISO 8601, shell-quoted) and read its JSONL
    rows (USAGE_FIELDS). A row without `cost_usd` is priced from its tokens. A failure is reported by exit code
    only: its output may hold private data."""
    prices = prices or DEFAULT_PRICES
    cmd = command.replace("{since}", shlex.quote(since.isoformat()))
    try:
        proc = subprocess.run(cmd, shell=True, cwd=cwd, capture_output=True, text=True, timeout=runner.liveness_bound())
    except subprocess.TimeoutExpired as e:
        raise RuntimeUsageError(f"{project}: the runtime usage command went unanswered for {e.timeout:g} s "
                                "(heartbeat_timeout_seconds)") from None
    if proc.returncode != 0:
        raise RuntimeUsageError(f"{project}: the runtime usage command exited {proc.returncode}")
    out = []
    for i, line in enumerate(proc.stdout.splitlines()):
        try:
            row = json.loads(line)
            ts = _ts(str(row["ts"]))
            model = str(row["model"])
        except (ValueError, KeyError, TypeError):
            continue
        if ts is None or ts < since:
            continue
        n = {k: int(row.get(k) or 0) for k in ("input_tokens", "output_tokens", "cache_write_tokens", "cache_read_tokens")}
        cost = row.get("cost_usd")
        priced = True
        if cost is None:
            cost, priced = prices.cost(model, n["input_tokens"], n["output_tokens"], n["cache_write_tokens"], 0,
                                       n["cache_read_tokens"])
        out.append(UsageRecord(
            ts=ts, project=str(row.get("project") or project), department=str(row.get("department") or ""),
            agent=str(row.get("agent") or ""), process=str(row.get("process") or ""), task=str(row.get("task") or ""),
            model=model, input_tokens=n["input_tokens"], output_tokens=n["output_tokens"],
            cache_write_tokens=n["cache_write_tokens"], cache_read_tokens=n["cache_read_tokens"], cost_usd=float(cost),
            session_id=str(row.get("run_id") or ""), source="runtime", message_id=f"runtime-{i}", priced=priced,
        ))
    return out


def matches(value: str | None, patterns: Iterable[str]) -> bool:
    """Whether `value` matches any of the globs (a missing value matches none)."""
    return value is not None and any(fnmatch.fnmatchcase(value, p) for p in patterns)


def encode_project_dir(path: Path | str) -> str:
    """Claude Code's directory name for a cwd under ~/.claude/projects."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


def spend_under(worktree: Path, projects: Path | None = None, prices: Prices | None = None) -> float:
    """What the sessions that ran in `worktree` (and below it) have cost so far: a running factory run's spend.
    Reads only that worktree's transcripts, so it is cheap to call every minute."""
    projects = PROJECTS if projects is None else projects
    prices = prices or DEFAULT_PRICES
    prefix = encode_project_dir(worktree)
    total = 0.0
    seen: set[str] = set()
    for d in projects.glob(f"{prefix}*"):
        for path in sorted(d.glob("*.jsonl")) + sorted(d.glob("*/subagents/*.jsonl")):
            turns: dict[str, tuple] = {}
            try:
                data = path.read_bytes()
            except OSError:
                continue
            for line in data.splitlines():
                if b'"type":"assistant"' not in line:
                    continue
                try:
                    t = _turn(json.loads(line), "", "")
                except ValueError:
                    continue
                if t and t[0] not in seen:
                    turns[t[0]] = t
            for t in turns.values():
                seen.add(t[0])
                total += prices.cost(t[7], t[8], t[9], t[10], t[11], t[12], t[13], t[14], t[15])[0]
    return total
