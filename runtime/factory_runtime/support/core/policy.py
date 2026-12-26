"""The numbers support works by. The composition reads them from wherever the product keeps them."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

AUTO, ASK, OFF = "auto", "ask", "off"  # what support may do with an operation


@dataclass(frozen=True)
class Policy:
    # cases support works at once (a setting, as every "how many at once")
    # chosen: one keeps each fix landed before the next case is read; a person widens it for a product that can take more
    max_handling: int = 1
    # how long an operation must hold when nothing says it worked: the failure not coming back is its only proof
    # chosen: no event says "it will not come back", and a person weighs a case closed early against one held open
    verify_minutes: int = 30
    # the same cause within this time is the same case again; after it, a new case
    # chosen: no event says when a closed cause's next failure is a new one, and a person decides how long it is the same
    reopen_hours: int = 24
    modes: Mapping[str, str] = field(default_factory=dict)  # operation id -> mode; unnamed: its own default
