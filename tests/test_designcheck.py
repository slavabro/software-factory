"""The shape of a task's design, checked by code (sfactory/designcheck.py): its sections in design-task's order, the
status line, every principle answered, and the files the checklist and the code examples change listed in the Files
table, the one list of what the build touches (designscope.read derives the Scope's files from it). A path named only
in the prose is listed as named, not in scope, and fails nothing.
Run: python3 -m unittest discover -s tests -p 'test_designcheck.py'"""

import sys
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import designcheck, designscope  # noqa: E402

IDS = ("principles.reuse", "principles.simple")


def whole(files: tuple[str, ...] = ("app.py", "tests/test_app.py"), *, checklist: str = "",
          example: str = "# app.py\nx = 1\n", prose: str = "", principles: str = "", status: str = "drafting",
          order: tuple[str, ...] = designcheck.SECTIONS, blocked: str = "", ids: tuple[str, ...] = IDS,
          title: str = "# #7: x", looks: str = "", criteria: str = "- [ ] `app.py` holds x") -> str:
    """A design in design-task's format; each part replaceable."""
    rows = "\n".join(f"| {n} | `{f}` | Modify | why |" for n, f in enumerate(files, 1))
    body = {
        "Description": f"What changes. {prose}",
        "Files to Create/Modify": f"| # | File | Action | Description |\n|---|---|---|---|\n{rows}",
        "Scope": f"```toml\n{blocked}\n```" if blocked else "",
        "Technical Design": f"How.\n\n```python\n{example}```",
        "Principles": principles or "\n".join(f"- {i}: met by the one table" for i in ids),
        "Constraints & Verification": "None new.",
        "Testing Approach": "| # | Test | File | Kind | Description |\n|---|---|---|---|---|\n"
                            + "".join(f"| 1 | t | `{f}` | unit | d |\n" for f in files[-1:]),
        "Looks": looks,
        "Implementation Checklist": checklist or "\n".join(f"{n}. Change `{f}`." for n, f in enumerate(files, 1)),
        "Acceptance Criteria": criteria,
        "Open Questions": "None.",
    }
    parts = [f"## {name}\n\n{body[name]}\n" for name in order if body.get(name)]
    return f"{title}\n\n**Design:** {status}\n\n" + "\n".join(parts)


class TheFilesTable(unittest.TestCase):
    def test_the_scope_files_are_the_tables_and_the_block_keeps_only_blockers(self):
        found, problems = designscope.read(whole(blocked='blocked_by = ["#12"]'))
        self.assertEqual(problems, [])
        self.assertEqual(found, designscope.Scope(("app.py", "tests/test_app.py"), ("12",)))
        self.assertEqual(designscope.read(whole())[0].blocked_by, ())  # no block: nothing to wait for

    def test_a_files_list_in_the_scope_block_is_refused_for_the_table(self):
        found, problems = designscope.read(whole(blocked='files = ["app.py"]'), strict=True)
        self.assertIsNone(found)
        self.assertIn("`files`: move these to the Files table: app.py", "; ".join(problems))

    def test_a_row_for_several_files_is_refused_for_one_row_per_file(self):
        found, problems = designscope.read(whole(("src/{a,b}.py",)), strict=True)
        self.assertIsNone(found)
        self.assertIn("`src/{a,b}.py` names several files: write one row per file", "; ".join(problems))

    def test_a_design_with_no_table_or_a_bad_row_says_what_to_fix(self):
        self.assertIn("no `## Files to Create/Modify` table", designscope.read("# x\n\n## Description\n\nx\n")[1][0])
        bad = whole().replace("| Modify |", "| Rewrite |", 1)
        self.assertIn("`app.py`: Action is Create, Modify or Delete", "; ".join(designscope.read(bad)[1]))


class TheShape(unittest.TestCase):
    def check(self, text: str) -> designcheck.Found:
        return designcheck.check(text, designscope.read(text)[0].files, IDS)

    def test_a_design_in_the_format_passes_and_names_nothing(self):
        self.assertEqual(self.check(whole()), designcheck.Found([], []))

    def test_the_sections_are_all_there_in_order(self):
        order = list(designcheck.SECTIONS)
        order.remove("Principles")
        self.assertIn("no `## Principles` section", "; ".join(self.check(whole(order=tuple(order))).problems))
        order = list(designcheck.SECTIONS)
        order[3], order[1] = order[1], order[3]
        self.assertIn("`## Files to Create/Modify` comes before `## Technical Design`",
                      "; ".join(self.check(whole(order=tuple(order))).problems))

    def test_the_status_line_is_drafting_until_the_approval_writes_approved(self):
        self.assertEqual(self.check(whole(status="approved")).problems, [])
        self.assertIn("`**Design:** drafting` under the title", "; ".join(self.check(whole(status="reviewed")).problems))

    def test_every_principle_is_answered_and_not_applicable_alone_is_no_answer(self):
        said = self.check(whole(principles="- principles.reuse: not applicable.")).problems
        self.assertIn("`principles.reuse`: say why it does not apply", "; ".join(said))
        self.assertIn("`principles.simple` has no answer", "; ".join(said))

    def test_a_file_the_checklist_or_an_example_changes_is_in_the_table(self):
        said = self.check(whole(checklist="1. Change `app.py`.\n2. Add `lib/new.py`.",
                                example="# lib/other.py\nx = 1\n")).problems
        self.assertIn("the checklist changes `lib/new.py`, which the Files table does not list", "; ".join(said))
        self.assertIn("a code example is for `lib/other.py`, which the Files table does not list", "; ".join(said))

    def test_a_path_named_only_in_the_prose_is_listed_and_fails_nothing(self):
        found = self.check(whole(prose="It reads `engine/desk/server.py` as it is; `server.py` and `test_app.py` too."))
        self.assertEqual(found.problems, [])
        self.assertEqual(found.named, ["engine/desk/server.py"])
        self.assertIn("Named, not in scope: `engine/desk/server.py`", designcheck.said(found, 2))


if __name__ == "__main__":
    unittest.main()
