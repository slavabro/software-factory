"""What the CLI and a desktop notice say of a project's support board: off, not known, and a reason told to a person."""

from __future__ import annotations

import argparse
import contextlib
import io
import unittest
from typing import Any
from unittest import mock

from factory_runtime.support.core import model

from engine.factory import hostos
from engine.settings import EngineSettings
from engine.support import service  # first: adapters is reached through it
from engine.support import adapters, cli

AT = "2026-11-18T13:31:00+00:00"


def line(**kw: Any) -> service.Line:
    case = model.Case(id=1, project="owner/demo", key="k1", kind="run", summary="The bill bounced", opened=AT,
                      updated=AT)
    return service.Line(**{"case": case, "tried": "nothing yet", "asking": "", "busy": False, "spend": True,
                           "task_title": "", **kw})


class TheList(unittest.TestCase):
    """`factory engine support list` in words."""

    def listed(self, *boards: service.Board) -> str:
        out = io.StringIO()
        with mock.patch.object(cli, "boards", return_value=list(boards)), contextlib.redirect_stdout(out):
            cli._list(EngineSettings(), argparse.Namespace(all=False, json=False))
        return out.getvalue()

    def test_with_support_off_its_open_cases_stay_as_they_are_and_none_reads_as_moving(self) -> None:
        said = self.listed(service.Board("owner/demo", False, (), (line(on=False),)))
        self.assertIn("Support is off for owner/demo: its cases stay as they are until closed or support is on.", said)
        self.assertIn(service.OFF_WORDS, said)
        self.assertNotIn("next in line", said)

    def test_cases_that_could_not_be_read_are_not_known_never_none(self) -> None:
        said = self.listed(service.Board("owner/demo", True, ("its case log could not be read: locked",), None))
        self.assertEqual(said, "Support is not working for owner/demo: its case log could not be read: locked\n")
        said = self.listed(service.Board("owner/demo", True, (), None))
        self.assertIn("The open cases of owner/demo are not known: they could not be read.", said)
        self.assertNotIn("No open support cases", said)


class TheNotice(unittest.TestCase):
    """A desktop notice ends each sentence with a full stop and starts each with a capital."""

    def test_a_reason_is_a_sentence_of_its_own(self) -> None:
        sent: list[tuple[str, str]] = []
        with mock.patch.dict(hostos.NOTIFIERS, {hostos.PLATFORM: lambda title, message: (
                sent.append((title, message)), ["true"])[1]}):
            adapters.DesktopNotifier().send("The bill bounced", "support failed twice")
            adapters.DesktopNotifier().send("The bill bounced", "Support needs your answer.")
        self.assertEqual([m for _, m in sent], ["Support failed twice. Open the Inbox.",
                                                "Support needs your answer. Open the Inbox."])


if __name__ == "__main__":
    unittest.main()
