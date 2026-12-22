"""Sample data for every page that moved onto the design system, so a look (`[look]`, desk/preview.py) and a test
open the real page function with no engine. No figure is real. A sample is built from the real `ops` types: a page that
reads a field a type no longer has fails here, not on a screen."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from engine import ops
from engine.desk import pages
from engine.settings import EngineSettings

NOW = datetime(2026, 12, 1, 9, 30, tzinfo=timezone.utc)  # every sample's "now" and the base of its timestamps
PROJECT = "acme/shop"


def settings() -> pages.DeskSettings:
    """A fixed zone, so a look taken on any host at any time draws the same page."""
    return pages.framed(EngineSettings(time_zone="UTC"),
                        ops.FrameState(("acme/shop", "acme/site"), (("acme/shop", 1),)))


def _at(minutes: float) -> str:
    return (NOW + timedelta(minutes=minutes)).isoformat()


def _bucket(**over: Any) -> dict[str, Any]:
    """A step's spend as `flow.Usage` keeps it, empty unless told."""
    return {"tokens": 0, "input": 0, "output": 0, "cache_write": 0, "cache_read": 0,
            "cost": {"plan": 0.0, "billed": 0.0}, "models": {}, "sessions": 0, "runs": 0, **over}


def run_record(ended: bool = True, resumable: bool = False, executor: str = "session") -> dict[str, Any]:
    """A feature-delivery run on task T-7: design done, approval given, the build failed on its second attempt."""
    steps = [
        {"seq": 1, "step": "design", "attempt": 1, "begun": _at(-40), "ended": _at(-31), "result": "ok",
         "model": "opus", "cost": 0.84, "tokens": 412000, "seconds": 540.0,
         "outputs": {"summary": "Designed the checkout total: one owner of rounding.", "links": [],
                     "files": [{"path": "docs/designs/7-checkout/design.md", "kind": "docs", "change": "added",
                                "added": 120, "removed": 0}],
                     "commit_sha": "6a21797c0ffee0d1", "head": "", "note": "",
                     "kept": [{"name": "REVIEW.md", "bytes": 4200}]}},
        {"seq": 2, "step": "approve", "attempt": 1, "begun": _at(-31), "ended": _at(-22), "result": "approved",
         "model": "", "cost": 0.0, "tokens": 0, "seconds": 540.0},
        {"seq": 3, "step": "build", "attempt": 1, "begun": _at(-22), "ended": _at(-12), "result": "failed",
         "model": "sonnet", "cost": 0.41, "tokens": 238000, "seconds": 600.0},
        {"seq": 4, "step": "build", "attempt": 2, "begun": _at(-12), "ended": _at(-2) if ended else None,
         "result": "failed" if ended else None, "model": "sonnet", "cost": 0.37, "tokens": 221000,
         "seconds": 600.0 if ended else None},
    ]
    return {"id": "feature-delivery-20261201-085000-1a2b", "target": "task", "subject": "T-7", "who": "desk",
            "started": _at(-40), "ended": _at(-2) if ended else None, "result": "failed" if ended else None,
            "billing": "plan", "executor": executor, "cost": 1.62, "tokens": 871000, "steps": steps,
            "why": "The build's tests failed twice: test_checkout_total expected 42.00, got 41.99." if ended else "",
            "started_because": "Approved in the backlog by the owner.", "resumable": resumable}


def flow_view() -> ops.FlowView:
    """Feature delivery in `acme/shop`: design, approve, build; one run on record."""
    plan: list[dict[str, Any]] = [
        {"id": "design", "kind": "agent", "face": "agent", "name": "Design", "skill": "design-task",
         "runs": "conversation", "block": "factory:design", "does": "Designs the task.", "model": "opus",
         "settings": {}, "before": [], "after": [], "calls": (), "group": ""},
        {"id": "approve", "kind": "human", "face": "gate", "name": "Approve the design", "asks": "always",
         "exits": {"changes": "design"}, "block": "factory:approve", "settings": {}, "calls": (), "group": ""},
        {"id": "build", "kind": "agent", "face": "agent", "name": "Build", "skill": "implement-feature",
         "runs": "subagent", "block": "factory:build", "does": "Builds the design.", "model": "sonnet",
         "settings": {"model": {"value": "sonnet", "from": "step"}}, "before": [],
         "after": [{"name": "skills check", "run": "make skills-check", "blocking": False}], "calls": (), "group": ""},
    ]
    spent = _bucket(tokens=871000, input=600000, output=271000, cost={"plan": 1.62, "billed": 0.0},
                    models={"claude-sonnet-5-5": 459000, "claude-opus-5-5": 412000}, sessions=3, runs=1)
    spend = {"steps": [{"id": "design", "spend": _bucket()}, {"id": "approve", "spend": _bucket()},
                       {"id": "build", "spend": spent}],
             "outside": _bucket(), "total": spent, "runs": [run_record()]}
    return ops.FlowView(PROJECT, "/srv/acme/shop", "feature-delivery", "Feature delivery", "origin/main", plan, spend,
                        ("opus", "sonnet", "haiku"), stages=(("Design", ("design", "approve")), ("Build", ("build",))),
                        triggers=({"manual": True},), engine=True, default_runs_in=("engine",))


def run() -> str:
    """The run page for one finished run: four steps, the last that failed with a reason."""
    return pages.run_page(settings(), flow_view(), run_record(), [], None)


def run_going() -> str:
    """A run still going and resumable: the page shows Stop, Resume and the log behind "More actions"."""
    return pages.run_page(settings(), flow_view(), run_record(ended=False, resumable=True, executor="engine"), [], None)


# one entry per moved page; the build adds each as its page moves. A page that reads the clock takes NOW.
PAGES: dict[str, Callable[[], str]] = {"run": run, "run-going": run_going}
