"""A report for the Desk and the API: the stored report (what the engine and the assistants wrote), or, for a piece of work that
has none yet, the engine's facts as they stand, and the template that draws it (reports/layout.py: the project's by name, else the
factory's). Reads only: the engine writes a report as a run changes (activities/flows.py `report_current`)."""

from __future__ import annotations

from typing import Any

from engine import ops
from engine.activities import flows as flow_acts
from engine.factory import report_fill, report_layout, report_model, report_page
from engine.models import FlowRef
from engine.settings import EngineSettings


class Missing(ops.OpError):
    """No such piece of work."""


def _ref(settings: EngineSettings, project_id: str) -> FlowRef:
    root, _ = ops._sdlc_repo(settings, project_id)
    return FlowRef(repo=str(root), project_id=project_id, process="")


def report(settings: EngineSettings, project_id: str, subject: str) -> dict[str, Any]:
    """The report of a subject like `task-300`: the one file the engine and the assistants write. Nothing is looked up or worked
    out here: a piece of work that has none yet has none (its first run makes it)."""
    try:
        kind, key = report_model.parse_subject(subject)
    except report_model.ReportError as e:
        raise Missing(str(e)) from None
    stored = report_model.read(report_model.path_of(project_id, kind, key))
    if stored is None:
        raise Missing(f"No report for {subject} yet: it starts with the first run on it.")
    return dict(stored)


def page(settings: EngineSettings, project_id: str, subject: str) -> str:
    """The Desk's page for a subject: the template drawing the report, in its locked frame, under the host's notices."""
    data = report(settings, project_id, subject)
    with flow_acts.merged(_ref(settings, project_id)) as project:
        found, skipped = report_layout.usable(project.dir, data)
    if found is None:
        raise ops.OpError("the factory's default report template is missing")
    source = {"factory": "the factory's", "overridden": "your project's", "project": "your project's"}[found.source]
    return str(report_page.render(data, found.path.read_text(errors="replace"), file=found.path.name, source=source, skipped=skipped,
                              mode="desk", back=("/", "Desk")))
