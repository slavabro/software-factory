"""When a proposal is the same thing the principal refused. Pure: no I/O, no LLM, no similarity.

Lifted from FamilyOffice's `common/operations/refusals.py`. Callers pass the kept refusals and an `ActionCatalog`, the
one thing a product knows: which parameters of an action only describe it, and what an action applies to. An action the
catalog does not know compares every parameter and offers no "matching"."""

import json
from decimal import Decimal, InvalidOperation
from typing import Any, Optional, Sequence

from typing import Protocol

from .models import DecisionAction, HumanDecision, RefusalScope


class ActionCatalog(Protocol):
    """What the matcher needs to know about a product's actions (a port; the product's adapter reads its registry)."""

    def descriptive_params(self, action_type: str) -> frozenset[str]:
        """The parameters that only describe an action (display text), ignored when comparing. Empty if unknown."""

    def target_of(self, action_type: str, parameters: dict) -> Optional[str]:
        """What the action applies to, or None when it cannot say (an unknown action type)."""

    def may_be_withheld(self, origin: Optional[str]) -> bool:
        """Whether a proposal from this origin may be withheld by a kept refusal (a person's own never is)."""

EXACT_LABEL = "Don't propose this again"
MATCHING_LABEL = "Nothing like “{subject}”, whatever the details"
ONCE_LABEL = "Just not now. It may come back"


def _canonical(value: Any) -> Any:
    """One spelling per value: 10, 10.0 and "10" are one quantity; strings trimmed; dicts by key."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float, Decimal)):
        return format(Decimal(str(value)).normalize(), "f")
    if isinstance(value, str):
        text = value.strip()
        try:
            return format(Decimal(text).normalize(), "f") if text else text
        except InvalidOperation:
            return text
    if isinstance(value, dict):
        return {k: _canonical(v) for k, v in sorted(value.items())}
    if isinstance(value, (list, tuple)):
        return [_canonical(v) for v in value]
    return str(value)


def _defining(action: DecisionAction, catalog: ActionCatalog) -> str:
    """The action as compared: operation + parameters minus its descriptive ones, as one sortable string."""
    skip = set(catalog.descriptive_params(action.action_type))
    params = {k: v for k, v in action.parameters.items() if k not in skip}
    return json.dumps([action.action_type, _canonical(params)], sort_keys=True)


def _target(action: DecisionAction, catalog: ActionCatalog) -> Optional[tuple[str, str]]:
    """(operation, target id) when the operation can name what the action applies to."""
    target = catalog.target_of(action.action_type, action.parameters)
    return (action.action_type, target) if target else None


def refusal_options(actions: Sequence[DecisionAction], subject: str, catalog: ActionCatalog) -> list[dict]:
    """What the Reject panel offers, in order: exact (the default), matching (one action with a target), once.
    Empty for a decision without actions: a reject of it keeps nothing."""
    if not actions:
        return []
    options = [{"scope": RefusalScope.EXACT.value, "label": EXACT_LABEL}]
    if len(actions) == 1 and _target(actions[0], catalog):
        options.append(
            {"scope": RefusalScope.MATCHING.value, "label": MATCHING_LABEL.format(subject=subject)}
        )
    options.append({"scope": RefusalScope.ONCE.value, "label": ONCE_LABEL})
    return options


def offered_refusal(
    actions: Sequence[DecisionAction], subject: str, requested: Optional[str], catalog: ActionCatalog
) -> Optional[dict]:
    """The option a reject asking for `requested` gets: {scope, label}, or None when the decision does not offer it.
    No request, or `once`, is always offered (it keeps nothing). Chat's `decide` asks it; the reject route checks the
    decision view's `refusal_options`, built by `refusal_options` above — one offer either way."""
    scope = requested or RefusalScope.ONCE.value
    if scope == RefusalScope.ONCE.value:
        return {"scope": scope, "label": ONCE_LABEL}
    return next((o for o in refusal_options(actions, subject, catalog) if o["scope"] == scope), None)


def _refused_actions(refused: HumanDecision) -> list[DecisionAction]:
    return [DecisionAction.model_validate(a) for a in refused.content.data.get("actions") or []]


def refusal_matches(refused: HumanDecision, proposed: Sequence[DecisionAction], catalog: ActionCatalog) -> bool:
    """Exact: the same actions, in any order. Matching: every proposed action is the refused operation on the
    refused target (a refused action that no longer names a target compares as exact)."""
    if not refused.is_kept_refusal or not proposed:
        return False
    before = _refused_actions(refused)
    if (
        refused.kept_refusal == RefusalScope.MATCHING
        and len(before) == 1
        and (target := _target(before[0], catalog))
    ):
        return all(_target(a, catalog) == target for a in proposed)
    return sorted(_defining(a, catalog) for a in before) == sorted(_defining(a, catalog) for a in proposed)


def find_refusal(
    proposed: Sequence[DecisionAction], refused: Sequence[HumanDecision], catalog: ActionCatalog
) -> Optional[HumanDecision]:
    """The oldest kept refusal this proposal matches, or None. The caller checks `catalog.may_be_withheld(origin)`."""
    return next((r for r in refused if refusal_matches(r, proposed, catalog)), None)
