"""Inputs, settings and forms: one grid, one field, tick boxes, one sticky action row, the busy state of a submit. Tokens only (sfactory/ui/tokens.py); a
text box is TAP high and SIZES["input"] on a phone (ui.CSS), so no page sizes an input."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from . import html as ui


def field(label: str, control: str, *, help: str = "", wide: bool = False, for_id: str = "") -> str:
    """One labelled setting: its label above, its control (HTML the caller built, carrying `id=for_id`), its help below.
    With `for_id` the label is tied to the control, so tapping it focuses the control and a screen reader names it;
    without, the label is a heading for a group (tick boxes). `wide` takes the row."""
    tag = "label" if for_id else "div"
    target = f' for="{ui.e(for_id)}"' if for_id else ""
    note = f'<span class="help">{ui.e(help)}</span>' if help else ""
    return f'<div class="setting{" wide" if wide else ""}"><{tag}{target}>{ui.e(label)}</{tag}>{control}{note}</div>'


def form_grid(fields: Iterable[str], action: str = "", token_field: str = "", submit: str = "") -> str:
    """Fields in as many columns as fit, one column on a phone, then the submit row. With `action`, a POST form."""
    inner = f'<div class="settings">{"".join(fields)}</div>{submit}'
    if not action:
        return inner
    return f'<form class="settings-form" method="post" action="{ui.e(action)}">{token_field}{inner}</form>'


@dataclass(frozen=True)
class Choice:
    value: str
    name: str
    does: str


def choice_grid(group: str, legend: str, choices: Sequence[Choice], picked: str = "", find: str = "",
                required: bool = False) -> str:
    """Pick one of a few by name and one line of what it does (the add-step page). Radio inputs, so no script to pick.
    `find` (a label, e.g. "Find a step") adds the search box desk.js already serves (`data-filter`): it hides the
    choices that do not match with the `hidden` attribute, which FORM_CSS keeps honoured on a grid cell. `required`:
    the form is not sent until one is picked (several grids of one `group` are one choice)."""
    need = " required" if required else ""
    cells = "".join(
        f'<label class="choice"><input type="radio" name="{ui.e(group)}" value="{ui.e(c.value)}"{need}'
        f'{" checked" if c.value == picked else ""}><span class="choice-name">{ui.e(c.name)}</span>'
        f'<span class="choice-does">{ui.e(c.does)}</span></label>' for c in choices)
    box = (f'<input type="search" class="filter" aria-label="{ui.e(find)}" placeholder="{ui.e(find)}" data-filter="label.choice">'
           if find else "")
    return (f'<fieldset class="choices"><legend>{ui.e(legend)}</legend>{box}'
            f'<div class="choice-grid">{cells}</div></fieldset>')


def checks(group: str, legend: str, items: Sequence[tuple[str, str, bool]], named: bool = False) -> str:
    """Tick boxes (value, word, ticked): one TAP-high row each, the box 20 px, the whole row the target. `named`: each
    item's first part is its own field's name instead of a value of `group` (a form that needs every box ticked)."""
    rows = "".join(f'<label class="check"><input type="checkbox" name="{ui.e(v if named else group)}"'
                   + ("" if named else f' value="{ui.e(v)}"')
                   + f'{" checked" if on else ""}>{ui.e(w)}</label>' for v, w, on in items)
    return f'<fieldset class="checks"><legend>{ui.e(legend)}</legend>{rows}</fieldset>'


def inline_form(action: str, token_field: str, controls: str) -> str:
    """A one-line POST form beside other content (move a step, pick a place): its controls TAP high."""
    return f'<form class="inline" method="post" action="{ui.e(action)}">{token_field}{controls}</form>'


def add_link(href: str, label: str) -> str:
    """"+ Add …": a quiet link that adds a thing where it shows, TAP high."""
    return f'<a class="add" href="{ui.e(href)}">+ {ui.e(label)}</a>'


def danger_zone(body: str) -> str:
    """The destructive action of a panel or form (remove, delete), set apart below a rule."""
    return f'<div class="danger-zone">{body}</div>'


def pending_changes(head: str, items: Iterable[str], actions: str) -> str:
    """Changes made but not yet published (the flow designer's draft): a sticky bar with how many, the list folded,
    and its actions (Review, Publish, Discard). `head` and `items` are HTML the caller escaped."""
    return (f'<section class="pending" aria-label="Changes not published"><div class="pending-head">{head}{actions}'
            f'</div><details><summary>Show the changes</summary><ul class="plain">{"".join(items)}</ul></details>'
            f'</section>')


def sticky_actions(*buttons: str) -> str:
    """The submit row of a long form: stays in view, above the phone's bottom bar."""
    return f'<div class="sticky-actions">{"".join(buttons)}</div>'


FORM_CSS = """
form.settings-form{margin:0 0 var(--space-m)}
.settings{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:var(--space-m) var(--space-l);
margin:var(--space-xs) 0}
.setting{display:flex;flex-direction:column;gap:var(--space-xs);min-width:0}
.setting.wide{grid-column:1/-1}
.setting>label,.setting>div:first-child{font-size:var(--size-note);color:var(--muted)}
.setting select,.setting input[type=text],.setting textarea{width:100%}
.setting .help{font-size:var(--size-label);color:var(--muted);max-width:60ch}
fieldset.choices{border:0;padding:0;margin:0 0 var(--space-m)}
fieldset.choices legend{font-size:var(--size-label);font-weight:600;color:var(--muted);margin-bottom:var(--space-s)}
.choice-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:var(--space-s)}
label.choice{display:grid;grid-template-columns:auto 1fr;gap:2px var(--space-s);align-items:start;
padding:var(--space-s) var(--space-m);border:1px solid var(--border);border-radius:var(--radius);cursor:pointer;
background:var(--card);min-height:var(--tap)}
label.choice:has(input:checked){border-color:var(--ink)}
label.choice input{grid-row:1/3}
label.choice[hidden]{display:none}
.choice-name{font-weight:600}
.choice-does{font-size:var(--size-note);color:var(--muted);grid-column:2}
.sticky-actions{position:sticky;bottom:0;display:flex;flex-wrap:wrap;align-items:center;gap:var(--space-m);
padding:var(--space-m) 0;background:var(--bg);border-top:1px solid var(--border)}
fieldset.checks{border:0;padding:0;margin:0}
fieldset.checks legend{font-size:var(--size-note);color:var(--muted)}
label.check{display:flex;gap:var(--space-s);align-items:center;min-height:var(--tap)}
label.check input{width:20px;height:20px}
form.inline{display:inline-flex;flex-wrap:wrap;align-items:center;gap:var(--space-xs);margin:0}
form.inline select,form.inline button{min-height:var(--tap)}
a.add{display:inline-flex;align-items:center;min-height:var(--tap);font-size:var(--size-note)}
.danger-zone{margin-top:var(--space-m);padding-top:var(--space-s);border-top:1px solid var(--border)}
section.pending{position:sticky;top:0;z-index:20;background:var(--card);border:1px solid var(--ink);
border-radius:var(--radius);padding:var(--space-s) var(--space-m);margin-bottom:var(--space-m)}
.pending-head{display:flex;flex-wrap:wrap;align-items:center;gap:var(--space-s) var(--space-m)}
button[aria-busy="true"]::before{content:"";display:inline-block;width:.8em;height:.8em;margin-right:.45em;
vertical-align:-.1em;border:2px solid currentColor;border-right-color:transparent;border-radius:50%;
animation:spin .8s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}
@media (prefers-reduced-motion:reduce){button[aria-busy="true"]::before{animation:none;border-right-color:currentColor}}
@media (max-width:900px){.sticky-actions{bottom:var(--top-height)}}
@media (max-width:640px){.settings{grid-template-columns:1fr}}
"""
