"""A page an agent keeps for a person (sfactory/keptpage.py): what the check names, the pictures inlined when it is
served, and `factory page check|style`. Every page here is synthetic.
Run: python3 -m unittest discover -s tests"""

import base64
import contextlib
import io
import re
import sys
import tempfile
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import cli, keptpage  # noqa: E402

VIEWPORT = '<meta name="viewport" content="width=device-width,initial-scale=1">'
PNG = b"\x89PNG\r\n\x1a\nsmall"
PNG_URL = "data:image/png;base64," + base64.b64encode(PNG).decode()
SOUND = f"""<!doctype html><html><head>{VIEWPORT}<style>
@font-face{{font-family:x;src:url(data:font/woff2;base64,AAAA)}} .a{{fill:url(#g)}}</style></head>
<body><h1 id="top">Export the table</h1><svg viewBox="0 0 9 9"><defs><linearGradient id="g"/></defs>
<rect fill="url(#g)" width="9" height="9"/><use href="#top"/></svg><details><summary>More</summary>x</details>
<a href="#top">Up</a> <a href="https://example.com/pull/1" target="_blank" rel="noopener">The change</a></body></html>"""


class KeptPage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.out = self.base / "out"
        self.out.mkdir()

    def page(self, body: str, head: str = VIEWPORT) -> Path:
        path = self.out / "brief.html"
        path.write_text(f"<!doctype html><html><head>{head}</head><body>{body}</body></html>")
        return path

    def picture(self, path: Path, data: bytes = PNG) -> Path:
        path.write_bytes(data)
        return path

    def link_out(self) -> None:
        """A picture outside the page's folder, and a symlink inside it that leads there."""
        self.picture(self.base / "x.png")
        (self.out / "out.png").symlink_to(self.base / "x.png")

    def run_cli(self, *args: str) -> tuple[int, str]:
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            code = cli.main(["page", *args])
        return code, said.getvalue()

    def test_a_sound_page_has_no_problems(self):
        path = self.out / "brief.html"
        path.write_text(SOUND)
        self.assertEqual(keptpage.problems(path), [])

    def test_each_thing_that_would_not_draw_is_named(self):
        cases = {
            "<script>x()</script>": "<script> does not run",
            '<p onclick="x()">a</p>': "<p onclick>",
            '<link rel="stylesheet" href="a.css">': "<link> does not run",
            "<style>@import 'a.css';</style>": "<style>: nothing loads",
            "<style>p{background:url(http://a.example/b.png)}</style>": "<style>: nothing loads",
            "<style>p{background:image-set('https://a.example/b.png' 1x)}</style>": "<style>: nothing loads",
            '<img src="https://a.example/b.png">': "picture `https://a.example/b.png` is not drawn",
            '<a href="https://a.example/">a</a>': 'target="_blank"',
            '<a href="https://a.example/" target="_blank" rel="opener">a</a>': "rel=opener is not allowed",
            '<a href="http://a.example/" target="_blank">a</a>': "link `http://a.example/`",
            '<a href="REVIEW.md" target="_blank">a</a>': "link `REVIEW.md`",
            '<meta http-equiv="refresh" content="1">': "http-equiv=refresh",
            '<svg><rect fill="url(https://a.example/#g)"/></svg>': "<rect fill>",
            '<svg><rect filter="url(https://a.example/#g)"/></svg>': "<rect filter>",
        }
        for body, named in cases.items():
            with self.subTest(body):
                found = keptpage.problems(self.page(body))
                self.assertEqual(len(found), 1, found)
                self.assertIn(named, found[0])

    def test_an_unquoted_picture_and_a_body_background_are_named(self):
        self.picture(self.out / "a.png")
        self.assertIn("picture `a.png` is not drawn", keptpage.problems(self.page("<img src=a.png>"))[0])
        path = self.out / "brief.html"
        path.write_text(f'<html><head>{VIEWPORT}</head><body background="a.png">x</body></html>')
        self.assertIn("<body background>", keptpage.problems(path)[0])

    def test_no_viewport_a_page_too_big_and_no_page_are_named(self):
        self.assertIn('add <meta name="viewport"', keptpage.problems(self.page("x", head=""))[0])
        big = self.out / "big.html"
        big.write_bytes(b" " * (keptpage.LIMIT + 1))
        self.assertEqual(keptpage.problems(big), ["over 8 MB"])
        self.assertEqual(keptpage.problems(self.out / "none.html"), ["no such file"])

    def test_a_picture_that_cannot_be_inlined_is_named_and_a_good_one_is_not(self):
        self.link_out()
        self.picture(self.out / "good.png")
        self.picture(self.out / "huge.png", b"x" * (keptpage.LIMIT * 3 // 4 + 1))  # base64 takes it over
        for name in ("missing.png", "../x.png", "out.png", "huge.png"):
            with self.subTest(name):
                found = keptpage.problems(self.page(f'<img src="good.png"><img src="{name}">'))
                self.assertEqual(len(found), 1, found)
                self.assertIn(f"picture `{name}` is not drawn", found[0])

    def test_shown_inlines_the_pictures_beside_the_page_and_no_others(self):
        self.link_out()
        self.picture(self.out / "good.png")
        path = self.page('<img alt="a > b" src="good.png"><img src="../x.png"><img src="out.png">')
        shown = keptpage.shown(path).decode()
        self.assertIn(f'<img alt="a > b" src="{PNG_URL}">', shown)
        self.assertIn('<img src="../x.png"><img src="out.png">', shown)
        self.assertEqual(shown.count("data:"), 1)
        size = path.stat().st_size
        self.assertEqual(keptpage.shown(path, size + 5), path.read_bytes())  # it would pass the limit: left as written
        self.assertEqual(len(keptpage.shown(path, size - 5)), size - 5)

    def test_the_command_is_silent_when_sound_and_names_the_page_when_not(self):
        (self.out / "brief.md").write_text("# An older flow's report\n")
        self.assertEqual(self.run_cli("check", str(self.out)), (0, ""))
        path = self.out / "brief.html"
        path.write_text(SOUND)
        self.assertEqual(self.run_cli("check", str(path)), (0, ""))
        self.assertEqual(self.run_cli("check", str(self.out)), (0, ""))
        (self.out / "second.html").write_text(f"{VIEWPORT}<script></script>")
        code, said = self.run_cli("check", str(self.out))
        self.assertEqual(code, 1)
        self.assertEqual([line.split(":")[0] for line in said.splitlines()], ["second.html"])
        with self.assertRaises(SystemExit) as stopped, contextlib.redirect_stderr(io.StringIO()):
            self.run_cli("check")
        self.assertEqual(stopped.exception.code, 2)

    def test_the_style_fits_in_a_page_and_defines_the_ink_for_light_and_dark(self):
        code, css = self.run_cli("style")
        self.assertEqual(code, 0)
        self.assertEqual(keptpage.problems(self.page("x", head=f"{VIEWPORT}<style>{css}</style>")), [])
        light, dark = css.split("@media (prefers-color-scheme:dark)")
        inks = [re.search(r"--ink:([^;}]+)", part) for part in (light, dark)]
        self.assertTrue(all(inks))
        self.assertNotEqual(inks[0][1], inks[1][1])


if __name__ == "__main__":
    unittest.main()
