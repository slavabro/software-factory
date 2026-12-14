"""What every `DecisionStore` must do: the cases a product's adapter and the in-memory fake both pass. Subclass with
`make_store()`; the product's database tier runs them against its real schema.

The cases state the contract the workflow depends on (idempotent create, one atomic status write that merges content,
the module's own errors), not how any database does it."""

import unittest
from datetime import datetime, timezone
from uuid import uuid4

from factory_runtime.decisions.core import (
    DecisionContent,
    DecisionFilter,
    DecisionNotFound,
    DecisionStatus,
    ReferenceNotFound,
    StateConflict,
    HumanDecisionCreate,
    RefusalScope,
    StatusRecord,
)


def new(workflow_id: str | None = None, **kw) -> HumanDecisionCreate:
    base = dict(
        workflow_id=workflow_id or f"decision-{uuid4().hex[:8]}",
        origin="tests",
        process_name="proc",
        subject="Approve it",
        content=DecisionContent(type="actions", data={"actions": [], "summary": "s"}),
        insight="because",
    )
    return HumanDecisionCreate(**{**base, **kw})


class StoreCases:
    """Mixin: `class MyStoreTest(StoreCases, unittest.TestCase): def make_store(self): ...`"""

    def make_store(self):  # pragma: no cover - supplied by the subclass
        raise NotImplementedError

    def setUp(self):
        self.store = self.make_store()

    def test_create_is_idempotent_on_the_workflow_id(self):
        first = self.store.create(new("decision-a"))
        again = self.store.create(new("decision-a", subject="changed"))
        self.assertEqual(first.id, again.id)
        self.assertEqual(len(self.store.find(DecisionFilter())), 1)
        self.assertEqual(again.subject, "Approve it")

    def test_get_by_uuid_or_by_workflow_id(self):
        row = self.store.create(new("decision-b"))
        self.assertEqual(self.store.get(str(row.id)).workflow_id, "decision-b")
        self.assertEqual(self.store.get("decision-b").id, row.id)
        self.assertIsNone(self.store.get("decision-none"))

    def test_a_status_write_is_one_operation_that_merges_the_content(self):
        row = self.store.create(new("decision-c", content=DecisionContent(
            type="actions", data={"actions": [], "summary": "kept", "options": [{"key": "a"}]})))
        when = datetime(2026, 1, 2, tzinfo=timezone.utc)
        self.store.record(StatusRecord(ref="decision-c", status="APPROVED", user_comment="ok", decided_at=when,
                                       actions=[{"id": "1"}], chosen_option="a"))
        got = self.store.get(str(row.id))
        self.assertEqual((got.status, got.user_comment, got.decided_at), ("APPROVED", "ok", when))
        self.assertEqual(got.content.data["actions"], [{"id": "1"}])
        self.assertEqual(got.content.data["chosen_option"], "a")
        self.assertEqual(got.content.data["summary"], "kept")  # what the write did not name stays
        self.assertEqual(got.content.data["options"], [{"key": "a"}])

    def test_a_status_write_for_nothing_raises_the_modules_error(self):
        with self.assertRaises(DecisionNotFound):
            self.store.record(StatusRecord(ref="decision-none", status="REJECTED"))

    def test_a_refusal_is_written_only_when_the_record_carries_one(self):
        self.store.create(new("decision-d"))
        self.store.record(StatusRecord(ref="decision-d", status="REJECTED", has_refusal=True,
                                       kept_refusal=RefusalScope.EXACT))
        self.assertEqual([r.workflow_id for r in self.store.kept_refusals()], ["decision-d"])
        self.store.record(StatusRecord(ref="decision-d", status="REJECTED"))  # says nothing of refusals
        self.assertEqual([r.workflow_id for r in self.store.kept_refusals()], ["decision-d"])

    def test_find_narrows_by_status_topic_and_limit(self):
        for i, (status, topic) in enumerate([("PENDING", "t1"), ("PENDING", "t2"), ("APPROVED", "t1")]):
            self.store.create(new(f"decision-e{i}", topic_key=topic))
            self.store.record(StatusRecord(ref=f"decision-e{i}", status=status))
        ids = lambda **kw: [r.workflow_id for r in self.store.find(DecisionFilter(**kw))]  # noqa: E731
        self.assertEqual(ids(statuses=["PENDING"]), ["decision-e0", "decision-e1"])
        self.assertEqual(ids(statuses=["PENDING"], topic_key="t1"), ["decision-e0"])
        self.assertEqual(ids(topic_key="t1"), ["decision-e0", "decision-e2"])
        self.assertEqual(ids(limit=1), ["decision-e0"])

    def test_a_decision_born_withheld_keeps_its_status(self):
        refused = self.store.create(new("decision-f"))
        row = self.store.create(new("decision-g", status=DecisionStatus.WITHHELD, withheld_by_id=refused.id,
                                    decided_at=datetime(2026, 1, 3, tzinfo=timezone.utc)))
        self.assertEqual(self.store.get(str(row.id)).status, "WITHHELD")


    def test_a_status_write_overwrites_what_it_names_none_included(self):
        self.store.create(new("decision-h"))
        when = datetime(2026, 1, 2, tzinfo=timezone.utc)
        self.store.record(StatusRecord(ref="decision-h", status="APPROVED", user_comment="ok", decided_at=when,
                                       actions=[{"id": "1"}]))
        self.store.record(StatusRecord(ref="decision-h", status="EXECUTED", executed_at=when, actions=[{"id": "1", "s": "x"}]))
        got = self.store.get("decision-h")
        self.assertEqual((got.status, got.user_comment, got.decided_at, got.executed_at), ("EXECUTED", None, None, when))
        self.assertEqual(got.execution_data, {"actions": [{"id": "1", "s": "x"}]})

    def test_kept_refusals_come_oldest_decision_first(self):
        for name, day in (("decision-i1", 5), ("decision-i2", 3)):
            self.store.create(new(name))
            self.store.record(StatusRecord(ref=name, status="REJECTED", decided_at=datetime(2026, 1, day, tzinfo=timezone.utc),
                                           has_refusal=True, kept_refusal=RefusalScope.EXACT))
        self.store.create(new("decision-i3"))
        self.store.record(StatusRecord(ref="decision-i3", status="REJECTED"))  # rejected, nothing kept
        self.assertEqual([r.workflow_id for r in self.store.kept_refusals()], ["decision-i2", "decision-i1"])

    def test_a_refusal_is_kept_only_on_a_rejected_decision(self):
        self.store.create(new("decision-j"))
        with self.assertRaises(StateConflict):
            self.store.record(StatusRecord(ref="decision-j", status="APPROVED", has_refusal=True,
                                           kept_refusal=RefusalScope.EXACT))

    def test_a_withheld_decision_must_name_a_refused_one_that_exists(self):
        with self.assertRaises(ReferenceNotFound):
            self.store.create(new("decision-k", status=DecisionStatus.WITHHELD, withheld_by_id=uuid4(),
                                  decided_at=datetime(2026, 1, 3, tzinfo=timezone.utc)))

    def test_what_the_store_returns_is_a_copy(self):
        row = self.store.create(new("decision-l"))
        self.store.record(StatusRecord(ref="decision-l", status="REJECTED"))
        self.assertEqual(row.status, "PENDING")  # the earlier read does not change under a later write

    def test_a_decision_with_no_workflow_id_is_never_a_duplicate(self):
        one = self.store.create(new().model_copy(update={"workflow_id": None}))
        two = self.store.create(new().model_copy(update={"workflow_id": None}))
        self.assertNotEqual(one.id, two.id)

    def test_a_limit_of_zero_is_none_not_unlimited(self):
        self.store.create(new("decision-m"))
        self.assertEqual(self.store.find(DecisionFilter(limit=0)), [])


class _Unused(unittest.TestCase):  # keeps `unittest` imported for subclasses' convenience
    pass
