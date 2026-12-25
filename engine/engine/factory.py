"""The factory's standard-library package (`sfactory`, in plugins/factory) from this engine's checkout: the runner
and the config reader the activities reuse, so an engine run behaves like one in a session.

Loading it pins the process tree to this code (`install.CODE_VAR`): what the engine and the desk start (a step's
command, an agent's `factory`, a plugin hook) runs this build, not whatever clone PATH finds."""

from __future__ import annotations

import os
import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2] / "plugins" / "factory"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

from sfactory import agent, agentresult, agentsession, atonce, brief, causes, closed, designscope, enginedeploy, enginesource, excerpt, hostos, config, gh, cost, events, flow, identity, keptpage, outputs, rulesguard, runenv, runlog, runner, sdlc, sdlcdiff, sources, templates, usage  # noqa: E402,E501
from sfactory import engine as install  # noqa: E402
from sfactory import bindings, board, callflow, costconfig, delivery, dispatch, flowlib, flowstats, flowsteps, goals, lenses, limits, locks, org, practices, settingskinds, starts, status, stores, supportsettings, targets, terminals, usersettings, display  # noqa: E402
from sfactory.tasks import model as tasks_model, port as tasks_port, settings as tasks_settings  # noqa: E402
from sfactory.tasks import form as tasks_form, steps as tasks_steps, store as tasks_store  # noqa: E402
from sfactory.ci import cli as ci_words, control as ci, graph as ci_graph, model as ci_model  # noqa: E402
from sfactory.ci import providers as ci_providers, settings as ci_settings, view as ci_view, write as ci_write  # noqa: E402
from sfactory.ui import flowgraph, fmt as ui_fmt, html as ui, tokens as ui_tokens  # noqa: E402
from sfactory.ui import detail as ui_detail, form as ui_form, frame as ui_frame  # noqa: E402
from sfactory.ui import listview as ui_list  # noqa: E402
from sfactory.reports import fill as report_fill, layout as report_layout, model as report_model, page as report_page  # noqa: E402
from sfactory.deploy import health as deploy_health, model as deploy_model, records as deploy_records  # noqa: E402
from sfactory.deploy import policy as deploy_policy, releases as deploy_releases, write as deploy_write  # noqa: E402
from sfactory.deploy import inventory as deploy_inventory, settings as deploy_settings  # noqa: E402
from sfactory.merge import github as merge_github, queue as lane_queue, settings as merge_settings  # noqa: E402

os.environ[install.CODE_VAR] = str(PLUGIN)

__all__ = ["agent", "atonce", "agentresult", "agentsession", "causes", "excerpt", "locks", "terminals", "bindings", "board", "callflow", "delivery", "dispatch", "flowgraph", "flowlib", "flowstats", "flowsteps", "goals", "lenses", "practices", "costconfig", "usersettings", "lane_queue", "merge_github", "merge_settings", "limits", "targets", "org", "settingskinds", "starts", "gh", "deploy_health", "deploy_model", "deploy_records", "deploy_inventory", "deploy_settings", "deploy_policy", "deploy_releases", "deploy_write", "tasks_form", "tasks_model", "tasks_port", "tasks_settings", "tasks_steps", "tasks_store", "supportsettings", "ui", "ui_detail", "ui_fmt", "ui_form", "ui_frame", "ui_list", "ui_tokens", "ci", "ci_graph", "ci_model", "ci_providers", "ci_settings", "ci_view", "ci_words", "ci_write", "brief", "closed", "config", "designscope", "enginedeploy", "enginesource", "enginesource", "cost", "events", "flow", "hostos", "identity", "install", "keptpage", "outputs", "rulesguard", "runenv", "runlog", "runner", "sdlc", "sdlcdiff", "sources", "status", "stores", "display",
           "templates", "usage", "report_fill", "report_layout", "report_model", "report_page"]
