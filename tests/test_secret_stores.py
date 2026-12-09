"""Secret stores (plugins/factory/sfactory/machine/secrets.py): every store keeps an item, gives it back as it was,
replaces it and says when it has none, the same way (a conformance suite, run for each); Bitwarden against a
stand-in `bw` that answers as the real one does."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory.machine import secrets  # noqa: E402
from sfactory.machine.core import Host, MachineError, StepFailed  # noqa: E402

# The Bitwarden CLI as far as the store uses it: status, login/unlock --raw, sync, list items --search, create item
# and edit item (base64 JSON on stdin). Its vault is a JSON file; it refuses every call but status without a session.
FAKE_BW = r'''#!/usr/bin/env python3
import base64, json, os, sys
vault = os.environ["FAKE_BW_VAULT"]
data = json.load(open(vault)) if os.path.exists(vault) else {"status": "unauthenticated", "items": []}
def save(): json.dump(data, open(vault, "w"))
a = sys.argv[1:]
if a == ["status"]:
    print(json.dumps({"status": data["status"]})); sys.exit(0)
if a[:1] == ["config"]:
    data["server"] = a[2]; save(); sys.exit(0)
if a in (["login", "--raw"], ["unlock", "--raw"]):
    data["status"] = "unlocked"; data.setdefault("logins", 0); data["logins"] += 1; save(); print("sess"); sys.exit(0)
if os.environ.get("BW_SESSION") != "sess":
    print("Vault is locked.", file=sys.stderr); sys.exit(1)
if a == ["sync"]:
    sys.exit(0)
if a[:3] == ["list", "items", "--search"]:
    print(json.dumps([i for i in data["items"] if a[3].lower() in i["name"].lower()])); sys.exit(0)
if a[:2] in (["create", "item"], ["edit", "item"]):
    body = json.loads(base64.b64decode(sys.stdin.read()))
    if a[0] == "create":
        body["id"] = "id%d" % len(data["items"]); data["items"].append(body)
    else:
        data["items"] = [body if i["id"] == a[2] else i for i in data["items"]]
    save(); sys.exit(0)
print("unknown command", a, file=sys.stderr); sys.exit(2)
'''


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        bin_ = self.tmp / "bin"
        bin_.mkdir()
        (bin_ / "bw").write_text(FAKE_BW)
        (bin_ / "bw").chmod(0o755)
        self.vault = self.tmp / "bw.json"
        env = {"PATH": f"{bin_}:{os.environ['PATH']}", "FAKE_BW_VAULT": str(self.vault)}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("BW_SESSION", None)
        p = mock.patch.dict(secrets.STORES, {"bitwarden": secrets.Bitwarden()})  # a fresh run: not signed in
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch("builtins.print")
        p.start()
        self.addCleanup(p.stop)
        self.host = Host()

    def configured(self) -> dict[str, secrets.Store]:
        kept = self.tmp / "kept"
        raw = {
            "bitwarden": {"kind": "bitwarden"},
            "command": {"kind": "command", "get": f'cat "{kept}"/{{item}} 2>/dev/null',
                        "put": f'mkdir -p "$(dirname "{kept}"/{{item}})" && cat > "{kept}"/{{item}}'},
            "folder": {"kind": "folder", "path": str(self.tmp / "folder")},
        }
        return {name: secrets.parse(r, "test") for name, r in raw.items()}


class Conformance(StoreTest):
    def test_every_store_is_tested_here(self):
        self.assertEqual(sorted(self.configured()), sorted(secrets.STORES))

    def test_a_store_has_none_then_keeps_gives_back_and_replaces_an_item(self):
        value = "A=1\nPASSWORD='p#$ \"x\"'\n\nZ=end"
        for name, store in self.configured().items():
            with self.subTest(store=name):
                impl, s, item = store.impl, store.settings, "o/app:production/.env.prod"
                self.assertIsNone(impl.get(s, item, self.host))
                impl.put(s, item, value, self.host)
                self.assertEqual(impl.get(s, item, self.host), value)
                impl.put(s, item, "B=2\n", self.host)
                self.assertEqual(impl.get(s, item, self.host), "B=2\n")
                self.assertIsNone(impl.get(s, "o/app:production/.env.other", self.host))


class BitwardenTest(StoreTest):
    def test_it_signs_in_once_per_run_and_makes_a_secure_note(self):
        store = secrets.parse({"kind": "bitwarden", "server": "https://vault.example"}, "test")
        store.impl.put(store.settings, "o/app:dev/.env", "X=1\n", self.host)
        store.impl.get(store.settings, "o/app:dev/.env", self.host)
        data = json.loads(self.vault.read_text())
        self.assertEqual((data["logins"], data["server"]), (1, "https://vault.example"))
        [item] = data["items"]
        self.assertEqual((item["type"], item["name"], item["notes"]), (2, "o/app:dev/.env", "X=1\n"))

    def test_a_shared_vault_makes_items_in_its_collection_and_reads_only_its_own(self):
        store = secrets.parse({"kind": "bitwarden", "organization": "org1", "collection": "c1"}, "test")
        store.impl.put(store.settings, "o/app:dev/.env", "X=1\n", self.host)
        [item] = json.loads(self.vault.read_text())["items"]
        self.assertEqual((item["organizationId"], item["collectionIds"]), ("org1", ["c1"]))
        mine = secrets.parse({"kind": "bitwarden"}, "test")
        self.assertEqual(mine.impl.get(mine.settings, "o/app:dev/.env", self.host), "X=1\n")
        other = secrets.parse({"kind": "bitwarden", "organization": "org2"}, "test")
        self.assertIsNone(other.impl.get(other.settings, "o/app:dev/.env", self.host))

    def test_two_notes_with_one_name_are_refused(self):
        store = secrets.parse({"kind": "bitwarden"}, "test")
        store.impl.put(store.settings, "dup", "1", self.host)
        data = json.loads(self.vault.read_text())
        data["items"].append(dict(data["items"][0], id="other"))
        self.vault.write_text(json.dumps(data))
        with self.assertRaises(StepFailed) as caught:
            store.impl.get(store.settings, "dup", self.host)
        self.assertIn("2 Bitwarden notes are named dup", str(caught.exception))


class Settings(unittest.TestCase):
    def test_an_item_is_named_from_the_project_role_and_file(self):
        from sfactory.machine.core import Part
        store = secrets.parse({"kind": "folder", "path": "~/s", "item": "factory/{project}/{role}/{file}"}, "t")
        self.assertEqual(store.item(Part("o/app:production"), ".env.prod"), "factory/o/app/production/.env.prod")
        self.assertEqual(secrets.parse({"kind": "folder", "path": "~/s"}, "t").item(Part("o/app:dev"), ".env"),
                         "o/app:dev/.env")

    def test_mistakes_are_named(self):
        for raw, says in (({"kind": "safe"}, "kind: one of"),
                          ({"kind": "folder"}, "path: required"),
                          ({"kind": "folder", "path": "rel"}, "starting with ~/"),
                          ({"kind": "folder", "path": "~/s", "where": 1}, "unknown where"),
                          ({"kind": "folder", "path": "~/s", "item": "{project}"}, "has {file}"),
                          ({"kind": "folder", "path": "~/s", "item": "{host}/{file}"}, "only {project}"),
                          ({"kind": "bitwarden", "collection": "c"}, "goes with organization"),
                          ({"kind": "command", "get": "x"}, "put: required")):
            with self.subTest(says=says), self.assertRaises(MachineError) as caught:
                secrets.parse(raw, "t")
            self.assertIn(says, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
