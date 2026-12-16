"""A catalog action's pages on the Desk, for any target (sfactory/targets.py): its inputs as fields, what it would
run in words, and its confirm page, which goes back to the page that lists its target's flows (the target's `page`).
Nothing here knows one target from another: a new target is its registry entry."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlencode

from engine.actions import Plan
from engine.desk.pages import actions, e, flow_url, hidden, layout, link, mark, project_label
from engine.factory import targets as factory_targets
from engine.settings import EngineSettings


def input_html(i: Any, value: str) -> str:
    req = " required" if i.required else ""
    label = f'<label for="in-{e(i.name)}">{e(i.label)}{"" if i.required else " <span class=note>(optional)</span>"}</label>'
    help_ = f'<span class="help">{e(i.help)}</span>' if i.help else ""
    if i.type == "flag":
        box = (f'<input type="checkbox" id="in-{e(i.name)}" name="in.{e(i.name)}" value="yes"'
               f'{" checked" if value == "yes" else ""}>')
        help_ = f'<span class="help">{e(i.help)}</span>' if i.help else ""
        return f'<div class="setting wide"><label class="check" for="in-{e(i.name)}">{box} {e(i.label)}</label>{help_}</div>'
    if i.type == "choice":
        opts = '<option value="">—</option>' + "".join(
            f'<option value="{e(v)}"{" selected" if v == value else ""}>{e(t)}</option>' for v, t in i.options)
        field = f'<select id="in-{e(i.name)}" name="in.{e(i.name)}"{req}>{opts}</select>'
    elif i.type == "long":
        field = f'<textarea id="in-{e(i.name)}" name="in.{e(i.name)}" rows="6"{req}>{e(value)}</textarea>'
    else:
        field = f'<input type="text" id="in-{e(i.name)}" name="in.{e(i.name)}" value="{e(value)}"{req}>'
    return f'<div class="setting{" wide" if i.type != "choice" else ""}">{label}{field}{help_}</div>'


def plan_words(p: Plan) -> str:
    steps = " → ".join(e(s) for s in p.steps)
    who = (f"<strong>{e(p.flow_name)}</strong>, the factory&rsquo;s default" if p.flow_factory
           else f"<strong>{e(p.flow_name)}</strong>" + (f", {e(p.flow_department)}&rsquo;s flow" if p.flow_department else ""))
    how = "It starts at once (no step needs the code) and spends nothing." if p.light and not p.spends else (
        "It runs in a fresh worktree" + (" and its agents spend money." if p.spends else "."))
    held = (f' {mark("paused", "Waits")} It runs agents and the spend switch is off: its agent steps will wait until '
            "it is on (the Engine page)." if p.held_for_spend else "")
    prod = (f'<p>{mark("degraded", "Touches production")} {e(", ".join(p.production))}: '
            f"{'it changes' if len(p.production) == 1 else 'they change'} {e(p.subject or 'production')} through its "
            "deploy record, and only once you started the run or approved a step of it.</p>" if p.production else "")
    return (f"<p>{e(p.does[:1].upper() + p.does[1:])}. It runs {who}: {steps}. {how}{held}</p>" + prod
            + f'<p class="note">{link(flow_url(p.project, p.flow), "See the flow")}.</p>')


def act_page(p: Plan) -> tuple[str, str]:
    """(the nav entry, the page to go back to): the page that lists the plan's target's flows."""
    target = factory_targets.BY_KEY[p.target]
    return target.page, target.url(p.project)


def target_of(fields: Mapping[str, str]) -> factory_targets.Target:
    """The target an action's fields name a subject of (its data name: `task`, `environment`), else the project."""
    return next((t for t in factory_targets.TARGETS if t.data and fields.get(t.data, "").strip()),
                factory_targets.PROJECT)


def default_back(project: str, fields: Mapping[str, str]) -> str:
    """Where an action's pages go back to before its plan is known: the Desk page it came from, else the page of
    the target its fields name."""
    back = fields.get("back", "")
    return back if back.startswith("/") and not back.startswith("//") else target_of(fields).url(project)


def with_query(url: str, params: Mapping[str, str]) -> str:
    """`url` with `params` added to its query (a `?` or a `&`, whichever it needs), its #fragment dropped."""
    base = url.split("#")[0]
    return base + ("&" if "?" in base else "?") + urlencode(params)


def act_back(p: Plan, back: str) -> str:
    """Where a confirm page goes back to: the Desk page it came from, else the target's page."""
    _, url = act_page(p)
    return back if back.startswith("/") and not back.startswith("//") else url


def subject_words(p: Plan) -> str:
    """The plan's subject as a page names it, with its title: "#12 Feeds", "production"; the project's label."""
    if not p.subject:
        return project_label(p.project)
    named = factory_targets.BY_KEY[p.target].display(p.subject)
    return f"{named} {p.subject_title}" if p.subject_title and p.subject_title != p.subject else named


def confirm_act(settings: EngineSettings, p: Plan, form: str, back: str) -> str:
    """What the action would run, with its inputs to fill, then the button; or why it can't run."""
    nav, _ = act_page(p)
    title = f"{p.action_name}: {subject_words(p)}?"
    lead = plan_words(p)
    if p.refused and not p.fillable:
        return layout(title, nav, settings, None,
                      f'<section class="card confirm">{lead}<p class="alert">{mark("failed", "Can’t run")} '
                      f'{e(p.refused)}</p>{actions(link(back, "Back"))}</section>')
    subject = {factory_targets.BY_KEY[p.target].data: p.subject} if p.subject else {}
    fields = {"project": p.project, "act": p.action, **subject, "flow": p.flow,
              "back": back, "form": form, "confirmed": "yes"}
    # each box holds what the subject has now; `was.<name>` says so, and only what you change is sent
    inputs = "".join(input_html(i, p.given.get(i.name, i.value)) for i in p.inputs)
    fields |= {f"was.{i.name}": i.value for i in p.inputs if i.value}
    label = f"{p.action_name} · {p.flow_name}"
    go = (f'<form method="post" action="/act/act" class="act-form">{hidden(fields)}'
          + (f'<div class="settings act-inputs">{inputs}</div>' if inputs else "")
          + f'<div class="actions"><button type="submit" data-busy="Starting…">{e(label)}</button>'
            f'{link(back, "Cancel")}</div></form>')
    return layout(title, nav, settings, None, f'<section class="card confirm">{lead}{go}</section>')
