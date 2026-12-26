"""API tokens: who may read or act through /api/v1 (docs/designs/platform.md §3).

Issued by the control plane, each with a name (what it is for: a laptop, a script, a machine) and a scope: `read`,
`act` (read and act) or `machine` (only its own reports and work, step 4). Stored only as a hash in
`<state>/api.v<N>.db` (its name and version: sfactory/stores.py): the token itself is shown once, when it is made, and never again. Every action
records the token's name as who. No migrations: each schema has its own file, named by its version, and nothing reads
across versions.

Each token is a person's or a script's (its `kind`, said when it is made; a machine's is a machine's): a run a
person's token starts is a person's (the run log's `person`), which what only a person may do relies on.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from http import HTTPStatus
from pathlib import Path

from engine.factory import stores
from engine.settings import EngineSettings

SCOPES = {"read": "reads everything", "act": "reads and acts, as a person at the Desk would",
          "machine": "a joined machine: its own reports and work only"}
KINDS = {"person": "a person's: what it starts, a person started", "script": "a script's or another system's",
         "machine": "a joined machine's own"}
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
PREFIX = "sft_"  # recognisable in a leak scan, never a secret by itself
SCHEMA = """
CREATE TABLE IF NOT EXISTS tokens (name TEXT PRIMARY KEY, hash TEXT NOT NULL UNIQUE, scope TEXT NOT NULL,
                                   kind TEXT NOT NULL, made_at TEXT NOT NULL, used_at TEXT);
CREATE TABLE IF NOT EXISTS codes (hash TEXT PRIMARY KEY, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS done (token TEXT NOT NULL, key TEXT NOT NULL, action TEXT NOT NULL, asked TEXT NOT NULL,
                                 status INTEGER, body TEXT, at TEXT NOT NULL, PRIMARY KEY (token, key));
"""
KEEP_DONE = "-1 day"  # how long an Idempotency-Key's answer is kept


class TokenError(ValueError):
    pass


@dataclass(frozen=True)
class Token:
    name: str
    scope: str
    kind: str  # person, script or machine (KINDS)
    made_at: str
    used_at: str | None

    @property
    def person(self) -> bool:
        return self.kind == "person"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def db_path(settings: EngineSettings) -> Path:
    path: Path = stores.path(settings.state, "api")
    return path


@contextmanager
def _db(settings: EngineSettings) -> Iterator[sqlite3.Connection]:
    """One connection holding the write lock from its first read (BEGIN IMMEDIATE): a read that decides a write
    (a key already claimed, a name taken) never acts on what another request changed meanwhile."""
    settings.state.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path(settings), timeout=settings.heartbeat_timeout_seconds,
                          isolation_level=None)  # a writer holding the lock past the liveness bound is gone
    try:
        con.executescript(SCHEMA)
        con.execute("BEGIN IMMEDIATE")
        try:
            yield con
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
    finally:
        con.close()


COLUMNS = "name, scope, kind, made_at, used_at"


def make(settings: EngineSettings, name: str, scope: str, kind: str) -> str:
    """A new token named `name`, a person's, a script's or (scope machine) a machine's (`kind`); returns it, the one
    time it is ever shown."""
    if not NAME.fullmatch(name):
        raise TokenError(f"{name!r}: a token's name is lowercase letters, digits and hyphens")
    if scope not in SCOPES:
        raise TokenError(f"unknown scope {scope!r} (known: {', '.join(SCOPES)})")
    if (scope == "machine") != name.startswith("machine-"):  # a machine's name is reserved for its own token
        raise TokenError("machine-<id> names a joined machine's own token, and only that")
    if kind not in KINDS:
        raise TokenError(f"unknown kind {kind!r} (a token is a person's or a script's: person, script)")
    if (kind == "machine") != (scope == "machine"):
        raise TokenError("a machine's token, and only it, is of kind machine and scope machine")
    token = PREFIX + secrets.token_urlsafe(32)
    with _db(settings) as con:
        if con.execute("SELECT 1 FROM tokens WHERE name = ?", (name,)).fetchone():
            raise TokenError(f"a token named {name} exists: revoke it first")
        con.execute("INSERT INTO tokens VALUES (?, ?, ?, ?, ?, NULL)", (name, _hash(token), scope, kind, _now()))
    return token


def listed(settings: EngineSettings) -> list[Token]:
    with _db(settings) as con:
        return [Token(*r) for r in con.execute(f"SELECT {COLUMNS} FROM tokens ORDER BY name")]


def revoke(settings: EngineSettings, name: str) -> bool:
    with _db(settings) as con:
        return con.execute("DELETE FROM tokens WHERE name = ?", (name,)).rowcount > 0


def check(settings: EngineSettings, token: str) -> Token | None:
    """The token's record when `token` is one of them, else None."""
    if not token.startswith(PREFIX):
        return None
    with _db(settings) as con:  # looked up by its hash: what is compared is a digest, never the token
        row = con.execute(f"SELECT {COLUMNS} FROM tokens WHERE hash = ?", (_hash(token),)).fetchone()
        if row is None:
            return None
        con.execute("UPDATE tokens SET used_at = ? WHERE name = ?", (_now(), row[0]))
        return Token(*row)


class InProgress(TokenError):
    pass


def claim(settings: EngineSettings, token: str, key: str, action: str, asked: str) -> tuple[int, str] | None:
    """An action's Idempotency-Key, claimed before it acts: None when it is new (now claimed); the answer it gave
    when it was made already. The same key for another request is a TokenError; one still being made, InProgress.
    Keys are each token's own."""
    with _db(settings) as con:
        con.execute("DELETE FROM done WHERE at < datetime('now', ?)", (KEEP_DONE,))
        row = con.execute("SELECT action, asked, status, body FROM done WHERE token = ? AND key = ?",
                          (token, key)).fetchone()
        if row is None:
            con.execute("INSERT INTO done VALUES (?, ?, ?, ?, NULL, NULL, datetime('now'))", (token, key, action, asked))
            return None
    if (row[0], row[1]) != (action, asked):
        raise TokenError("that Idempotency-Key was used for another request")
    if row[2] is None:
        raise InProgress("that request is still being made")
    return int(row[2]), str(row[3])


def settle(settings: EngineSettings, token: str, key: str, status: int, body: str) -> None:
    """What the action answered, kept for its key; a 5xx (the engine down, a timeout) is not kept, so a retry acts."""
    with _db(settings) as con:
        if status >= HTTPStatus.INTERNAL_SERVER_ERROR:
            con.execute("DELETE FROM done WHERE token = ? AND key = ?", (token, key))
        else:
            con.execute("UPDATE done SET status = ?, body = ? WHERE token = ? AND key = ?", (status, body, token, key))


def join_code(settings: EngineSettings) -> str:
    """A one-time code a new machine joins the fleet with (factory fleet join … --code). It ends when it is used, when
    a newer one is made (one open code at a time), or after engine.toml's `join_minutes`."""
    code = "-".join(secrets.token_hex(3) for _ in range(3))
    with _db(settings) as con:
        con.execute("DELETE FROM codes")
        con.execute("INSERT INTO codes VALUES (?, ?)", (_hash(code), time.time() + settings.join_minutes * 60))
    return code


def redeem(settings: EngineSettings, code: str) -> bool:
    """Whether `code` is a live join code; it is used up either way."""
    with _db(settings) as con:
        gone = con.execute("DELETE FROM codes WHERE hash = ? AND expires >= ?", (_hash(code.strip()), time.time()))
        return gone.rowcount == 1


def machine_token(settings: EngineSettings, machine_id: str) -> str:
    """The token a joined machine reports with: scope machine, named after it."""
    revoke(settings, f"machine-{machine_id}")
    return make(settings, f"machine-{machine_id}", "machine", "machine")
