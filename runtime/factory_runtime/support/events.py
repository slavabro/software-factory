"""The module's event names (modules.md §6)."""

REPORTED = "support.reported"  # in: anything says a cause is broken; data: key, title
CLEARED = "support.cleared"  # in: that cause is fixed; data: key
ESCALATED = "support.escalated"  # out: a case waits for a person
TICKET_FILED = "support.ticket_filed"  # out: a case waits for a code change
