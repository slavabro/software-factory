"""The numbers support works by. The composition reads them from wherever the product keeps them."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

AUTO, ASK, OFF = "auto", "ask", "off"  # what support may do with an operation


@dataclass(frozen=True)
class Policy:
    max_handling: int = 1
    attempts: int = 2
    verify_minutes: int = 30
    reopen_hours: int = 24
    modes: Mapping[str, str] = field(default_factory=dict)  # operation id -> mode; unnamed: its own default
