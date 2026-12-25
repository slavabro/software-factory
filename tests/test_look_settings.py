"""sfactory/look/settings.py: the project's `[look]` section, and the one owner of what a width, a scheme and a settle
time may be (the design's `## Looks` block is checked by the same functions: tests/test_look_spec.py)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
from sfactory import config  # noqa: E402
from sfactory.look import settings  # noqa: E402


class LookSettingsTest(unittest.TestCase):
    def test_no_section_gives_the_defaults(self):
        self.assertEqual(settings.parse(None, "x"), settings.LookSettings())
        d = settings.LookSettings()
        self.assertEqual((d.serve, d.ready, d.widths, d.schemes, d.settle_ms), ("", "/", (1280, 390), ("light", "dark"), 700))

    def test_a_full_section_is_read(self):
        got = settings.parse({"serve": " python3 -m http.server $PORT ", "ready": "/health", "start_seconds": 5,
                              "widths": [800], "schemes": ["dark"], "settle_ms": 0, "browser": "chromium"}, "x")
        self.assertEqual(got, settings.LookSettings("python3 -m http.server $PORT", "/health", 5, (800,), ("dark",), 0,
                                                    "chromium"))

    def test_each_bad_value_names_its_key(self):
        for raw, key in [({"widths": [0]}, "widths"), ({"widths": []}, "widths"), ({"widths": [True]}, "widths"),
                         ({"schemes": ["sepia"]}, "schemes"), ({"settle_ms": -1}, "settle_ms"),
                         ({"ready": "health"}, "ready"), ({"start_seconds": 0}, "start_seconds"),
                         ({"serve": 3}, "serve"), ({"colour": "x"}, "colour")]:
            with self.subTest(key=key, raw=raw), self.assertRaises(settings.LookSettingsError) as caught:
                settings.parse(raw, ".factory.toml")
            self.assertIn(key, str(caught.exception))
            self.assertIn(".factory.toml", str(caught.exception))
        with self.assertRaises(settings.LookSettingsError):
            settings.parse("serve", "x")

    def test_a_width_and_a_settle_are_the_persons_to_choose(self):
        got = settings.parse({"widths": [100, 5000], "settle_ms": 20000}, "x")
        self.assertEqual((got.widths, got.settle_ms), ((100, 5000), 20000))

    def test_the_shared_value_checks(self):
        self.assertEqual(settings.widths_problem([200, 4000]), "")
        self.assertTrue(settings.widths_problem([0]))
        self.assertTrue(settings.widths_problem("390"))
        self.assertEqual(settings.schemes_problem(("light",)), "")
        self.assertTrue(settings.schemes_problem([]))
        self.assertEqual(settings.settle_problem(0), "")
        self.assertTrue(settings.settle_problem(1.5))

    def test_config_parse_fills_config_look(self):
        cfg = config.parse(Path("."), '[look]\nserve = "make serve"\nwidths = [390]\n', Path("x"), "p")
        self.assertEqual(cfg.look.serve, "make serve")
        self.assertEqual(cfg.look.widths, (390,))
        self.assertEqual(config.parse(Path("."), "", Path("x"), "p").look, settings.LookSettings())
        with self.assertRaises(config.ConfigError) as caught:
            config.parse(Path("."), '[look]\nschemes = ["sepia"]\n', Path("x"), "p")
        self.assertIn("schemes", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
