"""Images added to an action (engine/attachments.py): checked by type and size, written for the run and never kept in
its data or the action log as bytes, removed when the run ends; the same on the CLI's --image and the Desk's form."""

from __future__ import annotations

import base64
import json
import tempfile
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

from engine import attachments, hooks
from engine.desk import act_pages

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 20
JPEG = b"\xff\xd8\xff" + b"y" * 20


class Images(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name).resolve()
        self.settings = SimpleNamespace(state=self.state)

    def test_an_image_is_read_by_its_type_and_what_is_not_one_is_refused_in_words(self):
        value = attachments.encode([("a.png", "image/png", PNG), ("b.jpg", "image/jpeg", JPEG)])
        self.assertEqual([(n, t) for n, t, _ in attachments.read(value)], [("a.png", "image/png"), ("b.jpg", "image/jpeg")])
        for bad, why in ((attachments.encode([("a.txt", "text/plain", b"hi")]), "an image of"),
                         (attachments.encode([("a.png", "image/png", JPEG)]), "it is not image/png"),
                         (attachments.encode([("a.png", "image/png", b"")]), "it is empty"),
                         ("not json", "not a list"),
                         (json.dumps([{"name": "a", "type": "image/png", "data": "***"}]), "not an image")):
            with self.assertRaises(ValueError) as caught:
                attachments.read(bad)
            self.assertIn(why, str(caught.exception))

    def test_a_mark_is_swapped_in_whole_so_a_reader_never_sees_a_part(self):
        folder = Path(json.loads(attachments.stage(
            self.settings, attachments.encode([("a.png", "image/png", PNG)]), "wf"))[0]["path"]).parent
        seen = []
        real = Path.write_text

        def write(path, *args, **kwargs):
            seen.append(path.name)
            if path.name == attachments.START:  # a write in place would truncate the mark a sweep reads
                self.fail("the mark was written in place")
            return real(path, *args, **kwargs)

        data = {"i": json.dumps([{"path": str(folder / "1.png")}])}
        with unittest.mock.patch.object(Path, "write_text", write):
            attachments.settle(self.settings, data, ["i"])
        self.assertTrue(seen)
        self.assertNotIn("pending", json.loads((folder / attachments.START).read_text()))
        self.assertEqual(sorted(p.name for p in folder.iterdir()), sorted([attachments.START, "1.png"]))

    def test_more_than_a_request_holds_is_refused(self):
        big = PNG + b"z" * hooks.BODY_LIMIT
        with self.assertRaises(ValueError) as caught:
            attachments.read(attachments.encode([("big.png", "image/png", big)]))
        self.assertIn("more than a request holds", str(caught.exception))

    def test_staging_keeps_files_and_their_names_never_the_bytes_and_forgetting_removes_them(self):
        kept = attachments.stage(self.settings, attachments.encode([("a.png", "image/png", PNG)]))
        self.assertNotIn(base64.b64encode(PNG).decode(), kept)
        [image] = attachments.listed(kept)
        self.assertEqual((image["name"], image["type"], image["size"]), ("a.png", "image/png", len(PNG)))
        self.assertEqual(Path(str(image["path"])).read_bytes(), PNG)
        attachments.forget(self.settings, {"images": kept, "ask": "words"}, ["images", "ask"])
        self.assertFalse(Path(str(image["path"])).exists())
        self.assertFalse(Path(str(image["path"])).parent.exists())

    def test_forgetting_removes_only_a_folder_made_for_an_action(self):
        outside = self.state / "elsewhere"
        outside.mkdir()
        (outside / "keep.png").write_bytes(PNG)
        data = {"images": json.dumps([{"name": "x", "type": "image/png", "size": 1, "path": str(outside / "keep.png")}])}
        attachments.forget(self.settings, data, ["images"])
        self.assertTrue((outside / "keep.png").exists())

    def test_the_cli_reads_image_files_by_what_they_are_not_by_their_name(self):
        path = self.state / "shot.jpg"
        path.write_bytes(PNG)  # a PNG under a .jpg name
        [(name, kind, raw)] = attachments.read(attachments.from_files([str(path)]))
        self.assertEqual((name, kind, raw), ("shot.jpg", "image/png", PNG))
        path.write_bytes(b"plain words")
        with self.assertRaises(SystemExit):
            attachments.from_files([str(path)])

    def test_the_desk_form_has_a_plus_a_status_and_a_list_that_a_page_without_script_does_not_show(self):
        field = SimpleNamespace(name="images", label="Images", type="images", required=False, help="Pictures.",
                                options=(), value="")
        html = act_pages.input_html(field, "")
        for part in ('data-images', 'aria-label="Add an image"', 'name="in.images"', 'role="status"',
                     'class="images-list"', f'data-limit="{hooks.BODY_LIMIT}"', "image/png"):
            self.assertIn(part, html)
