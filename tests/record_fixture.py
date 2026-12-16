"""A deploy record that only reads: the fixture for what the factory does with a record that takes no requests. The
engine's own record takes requests since D-49, so it is no longer the example."""

from __future__ import annotations

import unittest
from dataclasses import dataclass
from unittest import mock


def read_only_record(case: unittest.TestCase) -> str:
    """Register a record named `read-only` for this test (a request, a pause: none); its name."""
    from sfactory.deploy import records

    @dataclass(frozen=True)
    class ReadOnly(records.EngineBuilds):
        name: str = "read-only"
        can: frozenset[str] = frozenset()

    patch = mock.patch.dict(records.RECORDS, {"read-only": ReadOnly()})
    patch.start()
    case.addCleanup(patch.stop)
    return "read-only"
