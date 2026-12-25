"""sfactory/look/ready.py and `factory look --ready`: a project with a UI (the `frontend` practice applies) must say how to
serve it (`[look] serve`); one without a UI, or with `serve` set, passes silently. Static: nothing is started.
Run: python3 -m unittest discover -s tests"""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
from sfactory import config  # noqa: E402
from sfactory.look import cli, ready  # noqa: E402

REACT = '{"name": "app", "dependencies": {"react": "^19.0.0"}}\n'
SERVE = "[look]\nserve = \"npm run preview -- --port $PORT\"\n"
ADOPT = '[[lens]]\nname = "frontend"\nenabled = true\n'
DROP = '[[lens]]\nname = "frontend"\nenabled = false\n'


def project(test: unittest.TestCase, toml: str = "", package: str | None = None) -> config.Config:
    root = Path(test.enterContext(tempfile.TemporaryDirectory())).resolve()
    (root / ".factory.toml").write_text(toml)
    if package is not None:
        (root / "package.json").write_text(package)
    return config.load(root)


class Problems(unittest.TestCase):
    def test_a_ui_with_no_serve_is_one_problem_naming_the_setting_and_the_doc(self):
        [problem] = ready.problems(project(self, package=REACT))
        self.assertIn("[look] serve", problem)
        self.assertIn("`factory doc show factory-toml`, its [look] section", problem)  # the doc, by name
        self.assertIn("dep:npm:react", problem)

    def test_a_ui_with_serve_has_none(self):
        self.assertEqual(ready.problems(project(self, SERVE, package=REACT)), [])

    def test_no_ui_and_no_serve_has_none(self):
        self.assertEqual(ready.problems(project(self, package='{"name": "lib"}\n')), [])
        self.assertEqual(ready.problems(project(self)), [])

    def test_a_ui_adopted_by_a_lens_entry_needs_serve(self):
        [problem] = ready.problems(project(self, ADOPT))
        self.assertIn("adopted here", problem)
        self.assertIn("[look] serve", problem)

    def test_a_ui_dropped_by_a_lens_entry_is_not_asked(self):
        self.assertEqual(ready.problems(project(self, DROP, package=REACT)), [])


class TheCommand(unittest.TestCase):
    def main(self, cfg: config.Config) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["--ready"], cfg)
        return code, out.getvalue(), err.getvalue()

    def test_not_ready_is_exit_1_with_the_line_on_stderr(self):
        code, said, err = self.main(project(self, package=REACT))
        self.assertEqual((code, said), (1, ""))
        self.assertTrue(err.startswith("factory look: this project has a UI"))
        self.assertIn("[look] serve", err)

    def test_ready_is_exit_0_and_silent_with_no_design_file(self):
        self.assertEqual(self.main(project(self, SERVE, package=REACT)), (0, "", ""))
        self.assertEqual(self.main(project(self)), (0, "", ""))


if __name__ == "__main__":
    unittest.main()
