"""What is a signal, and which cause it belongs to. A new source of trouble is one Kind."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Signal:
    kind: str
    key: str
    event: str
    id: str
    at: str  # when it happened, by its source (UTC)
    clears: bool
    summary: str
    data: Mapping[str, str] = field(default_factory=dict)  # data["world"] == "yes": the world failed, not the work
    recurs: str = ""  # its kind's


def _never(event: str, data: Mapping[str, str]) -> bool:
    return False


@dataclass(frozen=True)
class Kind:
    name: str
    raises: tuple[str, ...]
    clears: tuple[str, ...]
    key: Callable[[Mapping[str, str]], str]  # "" when the data does not name a cause
    says: Callable[[str, Mapping[str, str]], str]  # a sentence for a person, never an event's name
    world: Callable[[str, Mapping[str, str]], bool] = _never
    recurs: str = ""  # "next run": the cause shows again only when that happens, so a fix is judged by it; "" otherwise


def stamp(when: dt.datetime) -> str:
    """One format for every time support keeps, so they compare as text."""
    return when.astimezone(dt.timezone.utc).isoformat(timespec="seconds")


def events(kinds: Sequence[Kind]) -> set[str]:
    return {e for k in kinds for e in (*k.raises, *k.clears)}


def read(kinds: Sequence[Kind], event: str, data: Mapping[str, str], id: str, at: dt.datetime) -> Signal | None:
    """The signal an event is, or None: no kind takes it, or it names no cause."""
    for kind in kinds:
        if event not in (*kind.raises, *kind.clears):
            continue
        cause = kind.key(data)
        if not cause:
            return None
        seen = {**data, "world": "yes" if kind.world(event, data) else ""}
        return Signal(kind.name, f"{kind.name}:{cause}", event, id, stamp(at), event in kind.clears,
                      kind.says(event, data), seen, kind.recurs)
    return None
