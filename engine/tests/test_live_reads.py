"""A live region's refresh reads only what the Desk keeps (engine/readings.py), never what grows with history (audit
generic §4.10): every page of the Desk that draws a live region (`ui.live`) asks for the whole page again every few
seconds per open tab, so a read made per request is made per refresh. The walk is over every path the Desk answers
(test_desk_samples.desk_branches), with and without a project, so a page added later is held to the same rule."""

from __future__ import annotations

import collections
import unittest
from typing import Any
from unittest import mock

from engine import ops
from engine.factory import lane_queue, runlog
from engine.readings import Kept
from engine.settings import EngineSettings
from tests.repo_fixture import make_repo
from tests.test_desk import Isolated, Served
from tests.test_desk_samples import desk_branches

PROJECT = "local/demo"
# The reads behind the pages: the run log (every read of it opens it), the actions log, the lane and the machine
# registry, each of which grows with history or the fleet. A refresh takes them only through its reading.
KEPT = ((runlog, ("connect",)), (ops, ("read_actions", "fleet")), (lane_queue, ("entries",)))


class ARefreshReadsOnlyWhatIsKept(unittest.TestCase, Isolated, Served):
    def setUp(self) -> None:
        self.base = self.isolate(self)
        self.repo, _, tmp = make_repo(self, "true")
        self.addCleanup(tmp.cleanup)
        self.settings = EngineSettings(repos=(str(self.repo),), time_zone="UTC", server_port=1)
        self.serve(self, self.settings)
        self.sign_in()
        for n in range(30):  # history the pages must not read per request
            run = runlog.start(PROJECT, str(self.repo), "qa", target="task", subject=str(n))
            runlog.finish(run.id, "ok")

    def live_pages(self) -> list[str]:
        """Every address of the Desk whose page holds a live region, as a person would open it."""
        found = []
        for path in sorted(desk_branches()):
            for target in (path, f"{path}?project={PROJECT}"):
                status, _, page = self.get(target)
                if status == 200 and 'class="live"' in page:  # a region ui.live drew
                    found.append(target)
        return found

    def test_a_live_pages_refresh_runs_no_read_of_its_own(self) -> None:
        pages = self.live_pages()
        self.assertIn("/", pages)  # a walk that finds nothing proves nothing
        made: collections.Counter[str] = collections.Counter()

        def counted(module: Any, name: str) -> Any:
            real = getattr(module, name)

            def call(*a: Any, **kw: Any) -> Any:
                made[f"{module.__name__.rsplit('.', 1)[-1]}.{name}"] += 1
                return real(*a, **kw)
            return call

        real_read = Kept._read

        def read(kept: Kept[Any], key: Any, fetch: Any) -> Any:
            made[f"reading {kept.reader.kind}"] += 1
            return real_read(kept, key, fetch)

        for target in pages:
            self.get(target)  # its readings warm, as an open tab's are
            made.clear()
            patches = [mock.patch.object(m, n, counted(m, n)) for m, names in KEPT for n in names]
            patches.append(mock.patch.object(Kept, "_read", read))
            for p in patches:
                p.start()
            try:
                self.get(target)
            finally:
                for p in patches:
                    p.stop()
            with self.subTest(target):
                self.assertEqual(dict(made), {}, "a refresh read this itself; take it through its reading")


if __name__ == "__main__":
    unittest.main()
