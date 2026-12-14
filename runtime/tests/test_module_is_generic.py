"""A runtime module names no product and no product's domain (CLAUDE.md: "code, skills, hooks and checks never name a
project's domain, paths or people"). This reads the decisions module's source, its tests and the payloads inside its
recorded histories, and fails on a word that belongs to a consumer.

The words are assembled from fragments so this file does not name the products it keeps out; a product that joins the
factory adds its own words here."""

import base64
import re
import unittest
from pathlib import Path

import factory_runtime

ROOT = Path(factory_runtime.__file__).parent
TESTS = Path(__file__).parent
FORBIDDEN = [
    "family" + "office", "family" + "_" + "office", "family " + "office",   # the first adopter
    r"\bmatters?\b", r"\bmemos?\b", r"\bdocket", r"\bthesis\b", r"\binvestment", r"\bportfolio", r"\brebalanc",
    r"\btax lot", r"\blot_", r"\bcos\b", r"\bdepartment",                         # its domain
    r"\btask 1\.\d", r"\(1\.\d{3}[a-z]\)",                                        # its task numbers
]
PATTERN = re.compile("|".join(FORBIDDEN), re.IGNORECASE)


def source_files():
    yield from (ROOT / "decisions").rglob("*.py")
    for name in ("test_decisions_module.py", "test_decisions_step.py", "test_module_contract.py"):
        yield TESTS / name


class GenericTest(unittest.TestCase):
    def test_no_source_line_names_a_product_or_its_domain(self):
        hits = []
        for path in source_files():
            for number, line in enumerate(path.read_text().splitlines(), 1):
                if PATTERN.search(line):
                    hits.append(f"{path.name}:{number}: {line.strip()[:100]}")
        self.assertEqual(hits, [])

    def test_no_recorded_payload_names_one_either(self):
        hits = set()
        for path in sorted((TESTS / "fixtures" / "decisions").glob("*.json")):
            raw = path.read_text()
            for m in re.finditer(r'"data":\s*"([A-Za-z0-9+/=]+)"', raw):
                try:
                    text = base64.b64decode(m.group(1)).decode("utf-8")
                except Exception:  # noqa: BLE001 - binary payloads carry no words
                    continue
                hits |= {f"{path.name}: {w}" for w in PATTERN.findall(text)}
            hits |= {f"{path.name}: {w}" for w in PATTERN.findall(raw)}
        self.assertEqual(sorted(hits), [])


if __name__ == "__main__":
    unittest.main()
