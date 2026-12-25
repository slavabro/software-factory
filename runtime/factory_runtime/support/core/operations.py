"""What support may do on its own, as data. Running one is the `Operator` port's work."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from .policy import AUTO, Policy

WORLD, ALWAYS, TRIAGE = "world", "always", "triage"  # when it runs with no model asked


@dataclass(frozen=True)
class Operation:
    id: str
    says: str  # "resume the run": reads after "Tried:" and "Approve:"
    kinds: tuple[str, ...]
    known: str = TRIAGE  # WORLD: the world failed; ALWAYS: the signal itself says what is wrong; TRIAGE: only chosen
    needs: tuple[str, ...] = ()  # data names the case must carry
    events: tuple[str, ...] = ()  # raising events it fits; () any of its kinds'
    when: Mapping[str, str] = field(default_factory=dict)  # data that must have these values
    default: str = AUTO
    flow: str = ""  # the flow it starts, when it starts one


@dataclass(frozen=True)
class Outcome:
    done: bool  # False: it cannot act here; the case moves up
    says: str
    watch: str = ""  # what to watch before judging it: the composition's own id, "next" (its next occurrence) or ""
    awaits: str = ""  # the same for a person: "the run to end"


def mode(op: Operation, policy: Policy) -> str:
    return policy.modes.get(op.id, op.default)


def applies(op: Operation, kind: str, event: str, data: Mapping[str, str]) -> bool:
    return (kind in op.kinds and (not op.events or event in op.events) and all(data.get(n) for n in op.needs)
            and all(data.get(k) == v for k, v in op.when.items()))


def known(op: Operation, data: Mapping[str, str]) -> bool:
    return op.known == ALWAYS or (op.known == WORLD and data.get("world") == "yes")
