"""The link a notification carries to one decision. Pure: workflow code calls it (a workflow cannot call a port).

Byte-compatible with FamilyOffice's `inbox_href(decision_ref=…)`: the activity argument is recorded in history."""

from urllib.parse import urlencode

INBOX_PATH = "/inbox"
DECISION_QUERY_KEY = "decision_id"
NEEDS_YOU = "needs_you"  # the notification severity of a decision that waits on a person


def decision_link(decision_ref: str) -> str:
    """The Inbox page, narrowed to one decision (its workflow id or uuid)."""
    return f"{INBOX_PATH}?{urlencode({DECISION_QUERY_KEY: decision_ref})}" if decision_ref else INBOX_PATH
