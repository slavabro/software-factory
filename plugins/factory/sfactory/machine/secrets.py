"""Where a project's secrets live between machines (docs/designs/machines.md §5): a secret store. The project names
the files it needs (`[machine.<role>] secrets`); the store keeps each one as an item. Setup fetches a missing file
from it; teardown makes sure the store has what this machine ran with before anything stops, so leaving a machine
never loses a secret and none travels by hand.

Which store is configuration: `[machine.secret_store]` in the project's .factory.toml (the team's), or in this
machine's ~/.config/solo/factory.toml (a person's, which wins). A store is one class here, registered in
STORES, that passes the conformance suite (tests/test_secret_stores.py): `bitwarden`, `command` (any other store:
1Password, sops, Vault, pass, through its own commands) and `folder` (a directory: an encrypted or synced volume).
"""

from __future__ import annotations

import base64
import json
import os
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from .core import Host, MachineError, Part, Step, StepFailed, must, strings, text

ITEM = "{project}:{role}/{file}"  # an item's name in the store, by default
COMMON = {"kind": "which store", "item": f"an item's name, from {{project}} {{role}} {{file}} (default {ITEM})"}

SECURE_NOTE = 2  # source: Bitwarden CLI, item types: 1 login, 2 secure note, 3 card, 4 identity


class SecretStore(Protocol):
    name: str
    keys: dict[str, str]  # its own settings and what each means

    def parse(self, raw: dict[str, Any], where: str) -> dict[str, Any]: ...

    def tools(self, s: dict[str, Any]) -> list[str]:
        """What it needs on the machine (setup's tools stage installs them)."""
        ...

    def get(self, s: dict[str, Any], item: str, host: Host) -> str | None:
        """The item's value; None when the store has no such item. Raises StepFailed when it can't be read."""
        ...

    def put(self, s: dict[str, Any], item: str, value: str, host: Host) -> None:
        """Keep `value` as the item, made or replaced."""
        ...


class Bitwarden:
    """A secure note per item, in a person's vault or an organization's collection (a shared vault). Signs in once
    per run when locked (`bw login` / `bw unlock`), or uses BW_SESSION when it is set."""

    name = "bitwarden"
    keys = {"server": "the server's address, when not bitwarden.com (a self-hosted or EU server)",
            "organization": "an organization's id: items are made there (a shared vault)",
            "collection": "the organization's collection id items are made in",
            "folder": "a folder id items are made in (a personal vault)"}

    def __init__(self) -> None:
        self.session: dict[str, str] = {}  # this run's BW_SESSION, once signed in

    def parse(self, raw: dict[str, Any], where: str) -> dict[str, Any]:
        got = {k: text(raw, k, where) for k in self.keys}
        if got["collection"] and not got["organization"]:
            raise MachineError(f"{where}.collection: goes with organization")
        return got

    def tools(self, s: dict[str, Any]) -> list[str]:
        return ["bw"]

    def _env(self, s: dict[str, Any], host: Host) -> dict[str, str]:
        if os.environ.get("BW_SESSION") or self.session:
            return dict(self.session)
        status = json.loads(must(host.run(["bw", "status"]), "bw status").out or "{}").get("status", "")
        if status == "unauthenticated":
            if s["server"]:
                must(host.run(["bw", "config", "server", s["server"]]), "bw config server")
            print("    sign in to Bitwarden:", flush=True)
            signed = host.run(["bw", "login", "--raw"], tty=True)
        else:
            print("    unlock Bitwarden:", flush=True)
            signed = host.run(["bw", "unlock", "--raw"], tty=True)
        must(signed, "signing in to Bitwarden")
        self.session["BW_SESSION"] = signed.out.strip()
        must(host.run(["bw", "sync"], env=self.session), "bw sync")
        return dict(self.session)

    def _find(self, s: dict[str, Any], item: str, host: Host) -> dict[str, Any] | None:
        env = self._env(s, host)
        listed = json.loads(must(host.run(["bw", "list", "items", "--search", item], env=env), "bw list items").out)
        named = [i for i in listed if i.get("name") == item and i.get("type") == SECURE_NOTE
                 and (not s["organization"] or i.get("organizationId") == s["organization"])]
        if len(named) > 1:
            raise StepFailed(f"{len(named)} Bitwarden notes are named {item}: keep one")
        return named[0] if named else None

    def get(self, s: dict[str, Any], item: str, host: Host) -> str | None:
        found = self._find(s, item, host)
        return None if found is None else found.get("notes") or ""

    def put(self, s: dict[str, Any], item: str, value: str, host: Host) -> None:
        found = self._find(s, item, host)
        if found is not None:
            body, argv = dict(found, notes=value), ["bw", "edit", "item", found["id"]]
        else:
            body = {"type": 2, "secureNote": {"type": 0}, "name": item, "notes": value, "favorite": False,
                    "organizationId": s["organization"] or None, "folderId": s["folder"] or None,
                    "collectionIds": [s["collection"]] if s["collection"] else None}
            argv = ["bw", "create", "item"]
        encoded = base64.b64encode(json.dumps(body).encode()).decode()  # on stdin: never in argv, never in ps
        must(host.run(argv, env=self._env(s, host), input=encoded), f"keeping {item} in Bitwarden")


class Command:
    """Any store, through its own commands: `get` prints the item's value (and fails when there is none), `put`
    reads it on stdin. `{item}` in either is the item's name, quoted for the shell."""

    name = "command"
    keys = {"get": "prints the item's value; fails when the store has none",
            "put": "keeps the value it reads on stdin as the item",
            "tools": "what the commands need on the machine (the tools stage installs them)"}

    def parse(self, raw: dict[str, Any], where: str) -> dict[str, Any]:
        return {"get": text(raw, "get", where, required=True), "put": text(raw, "put", where, required=True),
                "tools": strings(raw, "tools", where)}

    def tools(self, s: dict[str, Any]) -> list[str]:
        return list(s["tools"])

    def get(self, s: dict[str, Any], item: str, host: Host) -> str | None:
        done = host.run(["sh", "-c", s["get"].replace("{item}", shlex.quote(item))], tty=True)
        return done.out if done.code == 0 else None

    def put(self, s: dict[str, Any], item: str, value: str, host: Host) -> None:
        must(host.run(["sh", "-c", s["put"].replace("{item}", shlex.quote(item))], input=value), f"keeping {item}")


class Folder:
    """A file per item under a directory: an encrypted volume, a synced folder, a mounted share."""

    name = "folder"
    keys = {"path": "the directory (~/… or absolute)"}

    def parse(self, raw: dict[str, Any], where: str) -> dict[str, Any]:
        path = text(raw, "path", where, required=True)
        if not path.startswith(("~/", "/")):
            raise MachineError(f"{where}.path: a path starting with ~/ or /")
        return {"path": path}

    def tools(self, s: dict[str, Any]) -> list[str]:
        return []

    def _file(self, s: dict[str, Any], item: str) -> Path:
        if ".." in Path(item).parts or item.startswith("/"):
            raise StepFailed(f"{item!r} can't name a file under {s['path']}")
        return Path(s["path"]).expanduser() / item

    def get(self, s: dict[str, Any], item: str, host: Host) -> str | None:
        f = self._file(s, item)
        return f.read_text() if f.is_file() else None

    def put(self, s: dict[str, Any], item: str, value: str, host: Host) -> None:
        f = self._file(s, item)
        f.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as out:
            out.write(value)


STORES: dict[str, SecretStore] = {s.name: s for s in (Bitwarden(), Command(), Folder())}


@dataclass(frozen=True)
class Store:
    """A configured store: its kind, its settings and how it names an item."""

    kind: str
    settings: dict[str, Any]
    item_form: str = ITEM

    @property
    def impl(self) -> SecretStore:
        return STORES[self.kind]

    def item(self, part: Part, file: str) -> str:
        return self.item_form.format(project=part.project, role=part.role, file=file)

    def tools(self) -> list[str]:
        return self.impl.tools(self.settings)


def parse(raw: object, where: str) -> Store | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise MachineError(f"{where}: a table")
    kind = raw.get("kind")
    if kind not in STORES:
        raise MachineError(f"{where}.kind: one of {', '.join(STORES)}")
    impl = STORES[str(kind)]
    unknown = sorted(set(raw) - set(COMMON) - set(impl.keys))
    if unknown:
        raise MachineError(f"{where}: unknown {', '.join(unknown)} (known: {', '.join(sorted(set(COMMON) | set(impl.keys)))})")
    form = text(raw, "item", where, default=ITEM)
    try:
        form.format(project="p", role="r", file="f")
    except (KeyError, IndexError, ValueError):
        raise MachineError(f"{where}.item: only {{project}}, {{role}} and {{file}}") from None
    if "{file}" not in form:
        raise MachineError(f"{where}.item: names each file: has {{file}}")
    return Store(str(kind), impl.parse({k: v for k, v in raw.items() if k not in COMMON}, where), form)


def fetch(part: Part, files: tuple[str, ...], store: Store | None) -> Step:
    """Setup: each file there, else fetched from the store."""
    says = f"its secrets are there: {', '.join(files)}" + (f" (else from {store.kind})" if store else "")

    def run(host: Host) -> None:
        assert part.checkout is not None
        missing = [f for f in files if not host.exists(part.checkout / f)]
        absent = []
        for f in missing if store else []:
            value = store.impl.get(store.settings, store.item(part, f), host)
            if value is None:
                absent.append(store.item(part, f))
                continue
            _write(part.checkout / f, value)
            print(f"    {f}: from {store.kind}")
        if store and absent:
            raise StepFailed(f"not in {store.kind}: {', '.join(absent)}. Keep them there from the machine that has "
                             f"them (`factory machine secrets save {part.id}`, or its teardown does it), then run "
                             "setup again")
        if not store and missing:
            raise StepFailed(f"missing in {part.checkout}: {', '.join(missing)}. Copy them here, or give the project "
                             "a secret store ([machine.secret_store]) so setup fetches them, then run setup again")
    return Step("checkout", says, run)


def keep(part: Part, files: tuple[str, ...], store: Store, ensure_tools: Any) -> Step:
    """Teardown, before anything stops: the store has what this machine runs with. A file the store lacks is put
    there; one that differs stops the teardown (two versions: a person says which is right)."""
    def run(host: Host) -> None:
        assert part.checkout is not None
        ensure_tools(host)
        for f in files:
            here = part.checkout / f
            if not host.exists(here):
                continue
            mine, item = here.read_text(), store.item(part, f)
            theirs = store.impl.get(store.settings, item, host)
            if theirs == mine:
                continue
            if theirs is not None:
                raise StepFailed(f"{f} here differs from {item} in {store.kind}. Keep this machine's with "
                                 f"`factory machine secrets save {part.id}`, or delete {here} if the store's is the "
                                 "right one, then run teardown again")
            store.impl.put(store.settings, item, mine, host)
            if store.impl.get(store.settings, item, host) != mine:
                raise StepFailed(f"{item} in {store.kind} doesn't read back as kept")
            print(f"    {f}: kept in {store.kind} as {item}")
    return Step("backup", f"its secrets are kept in {store.kind}: {', '.join(files)}", run)


def save(part: Part, files: tuple[str, ...], store: Store, host: Host) -> list[str]:
    """Put this machine's files in the store, replacing what it has; the items kept."""
    assert part.checkout is not None
    kept = []
    for f in files:
        here = part.checkout / f
        if here.is_file():
            store.impl.put(store.settings, store.item(part, f), here.read_text(), host)
            kept.append(store.item(part, f))
    return kept


def _write(path: Path, value: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as out:
        out.write(value)
