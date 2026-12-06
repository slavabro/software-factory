"""The kinds a machine's pieces can be (docs/designs/machines.md §4): one module each, every one passing the
conformance suite (tests/test_machine_kinds.py). A new framework is a new module here and one line below."""

from __future__ import annotations

from ..core import Kind
from .commands import Commands
from .compose import Compose
from .factory import Factory
from .host_service import HostService
from .postgres import Postgres

KINDS: dict[str, Kind] = {k.name: k for k in (Commands(), Compose(), Postgres(), HostService(), Factory())}
PROJECT_KINDS = tuple(k for k in KINDS if k != Factory.name)  # the factory's own kind is never a project's piece
