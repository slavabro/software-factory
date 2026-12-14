"""What a store reports, in the module's own words. An adapter maps its database's exceptions onto these, so the retry
behaviour a recorded history shows never depends on a product's exception classes."""


class DecisionNotFound(LookupError):
    """No decision with that id or workflow id (a permanent condition: the row was never written, or was deleted)."""


class ReferenceNotFound(LookupError):
    """A thing the decision points at is gone (the refused decision, a record it links to): a retry cannot bring it back."""


class StateConflict(RuntimeError):
    """The write does not fit the decision's state."""
