"""A catalog action's pages on the Desk, for any target (sfactory/targets.py): its inputs as fields, what it would
run in words, and its confirm page, which goes back to the page that lists its target's flows (the target's `page`).
Nothing here knows one target from another: a new target is its registry entry."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlencode

from engine import attachments, hooks
from engine.actions import Plan
from engine.desk.pages import alert, e, flow_url, hidden, layout, link, mark, place_of, project_label
from engine.factory import targets as factory_targets, ui_form
from engine.settings import EngineSettings


def input_html(i: Any, value: str) -> str:
    """One input of an action as a form field (`in.<name>`), holding `value`; a flag is a tick box, ticked by "yes"."""
    fid, label = f"in-{i.name}", i.label if i.required else f"{i.label} (optional)"
    req = " required" if i.required else ""
    if i.type == attachments.KIND:
        return images_html(i, label)
    if i.type == "flag":
        control = (f'<input type="checkbox" id="{e(fid)}" name="in.{e(i.name)}" value="yes"'
                   f'{" checked" if value == "yes" else ""}>')
    elif i.type == "choice":
        opts = '<option value="">—</option>' + "".join(
            f'<option value="{e(v)}"{" selected" if v == value else ""}>{e(t)}</option>' for v, t in i.options)
        control = f'<select id="{e(fid)}" name="in.{e(i.name)}"{req}>{opts}</select>'
    elif i.type == "long":
        control = f'<textarea id="{e(fid)}" name="in.{e(i.name)}" rows="6"{req}>{e(value)}</textarea>'
    else:
        control = f'<input type="text" id="{e(fid)}" name="in.{e(i.name)}" value="{e(value)}"{req}>'
    return str(ui_form.field(label, control, help=i.help, wide=i.type != "choice", for_id=fid))


def images_html(i: Any, label: str) -> str:
    """An `images` input: a small "+" and a row of what was added (name, thumbnail, remove), the value in one hidden
    field; desk.js fills it. A page without script shows nothing of it. Dropping a file on the form's box adds it too."""
    types = ",".join(sorted(attachments.SIGNATURES))
    return (f'<div class="setting wide images-field" data-images data-limit="{hooks.BODY_LIMIT}" data-types="{e(types)}">'
            f'<div>{e(label)}</div><input type="hidden" name="in.{e(i.name)}" value="">'
            '<p class="images-bar"><button type="button" class="images-add" aria-label="Add an image">+</button> '
            f'<span class="help">{e(i.help)} Choose a file with + or drop it on the box above.</span></p>'
            '<input type="file" class="images-pick" accept="' + e(types) + '" multiple hidden>'
            '<p class="note" role="status" aria-live="polite" data-images-say></p>'
            '<ul class="images-list"></ul></div>')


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


def act_page(p: Plan) -> str:
    """The page to go back to: the one that lists the plan's target's flows."""
    return str(factory_targets.BY_KEY[p.target].url(p.project))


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
    return back if back.startswith("/") and not back.startswith("//") else act_page(p)


def subject_words(p: Plan) -> str:
    """The plan's subject as a page names it, with its title: "#12 Feeds", "production"; the project's label."""
    if not p.subject:
        return project_label(p.project)
    named = factory_targets.BY_KEY[p.target].display(p.subject)
    return f"{named} {p.subject_title}" if p.subject_title and p.subject_title != p.subject else named


def confirm_act(settings: EngineSettings, p: Plan, form: str, back: str) -> str:
    """What the action would run, with its inputs to fill, then the button; or why it can't run."""
    here, project = place_of(back)
    title = f"{p.action_name}: {subject_words(p)}?"
    lead = plan_words(p)
    if p.refused and not p.fillable:
        return layout(title, here, settings, None,
                      f'<section class="card confirm">{lead}{alert("failed", "Can’t run", e(p.refused))}'
                      f'{ui_form.sticky_actions(link(back, "Back"))}</section>', project=project)
    subject = {factory_targets.BY_KEY[p.target].data: p.subject} if p.subject else {}
    fields = {"project": p.project, "act": p.action, **subject, "flow": p.flow,
              "back": back, "form": form, "confirmed": "yes"}
    # each box holds what the subject has now; `was.<name>` says so, and only what you change is sent
    inputs = [input_html(i, p.given.get(i.name, i.value)) for i in p.inputs]
    fields |= {f"was.{i.name}": i.value for i in p.inputs if i.value}
    label = f"{p.action_name} · {p.flow_name}"
    go = ui_form.form_grid(inputs, "/act/act", hidden(fields), ui_form.sticky_actions(
        f'<button type="submit" data-busy="Starting…">{e(label)}</button>', link(back, "Cancel")))
    return layout(title, here, settings, None, f'<section class="card confirm">{lead}{go}</section>', project=project)
