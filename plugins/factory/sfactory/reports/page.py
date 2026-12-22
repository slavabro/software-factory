"""A report and a template as one page: a host document the factory owns, and the template in a locked frame inside it.

    host document (this module)             the crumbs, the skipped-file notice, the footer
      └ frame: sandbox="allow-scripts"      the template, with the report as `window.REPORT`

The frame has no network, no storage, no forms, no way to navigate or to open anything, and it cannot reach the host document:
the only thing it sends the host is its own height. Nothing on the page acts: it shows facts the engine kept. A template is
therefore free to draw whatever it likes, in any style, and the most it can do is draw it wrongly. Standard library only.
"""

from __future__ import annotations

import copy
import html
import json
from typing import Any

from .. import overlay, status
from ..ui import html as ui, tokens
from . import layout, model

# What both documents may do: run their own inline script and style, show data-URI images, and nothing else.
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; font-src data:; "
       "base-uri 'none'; form-action 'none'")
HOST_CSP = CSP + "; frame-src about:"

# Runs inside the frame before the template: the report, and the frame's height for the host.
RUNTIME = """<script>
window.REPORT = JSON.parse(document.getElementById("report-data").textContent);
(function () { function h() { try { parent.postMessage({ source: "report", type: "height", value: Math.ceil(document.documentElement.getBoundingClientRect().height) }, "*"); } catch (e) {} }
  window.addEventListener("load", h); window.addEventListener("resize", h);
  if (window.ResizeObserver) new ResizeObserver(h).observe(document.documentElement); })();
</script>"""

# Runs in the host document: listens to the frame and to nobody else, for one thing.
HOST_JS = """<script>
(function () {
  var frame = document.getElementById("frame");
  window.addEventListener("message", function (ev) {
    var m = ev.data;
    if (ev.source !== frame.contentWindow || !m || m.source !== "report" || m.type !== "height") return;
    var v = Number(m.value); if (v > 200 && v < 20000) frame.style.height = Math.ceil(v) + "px";
  });
})();
</script>"""

# The shared report rules: the ground both documents stand on and the states' marks and pills (sfactory/status.py). The
# frame gets them with the tokens, so a template draws from `var(--…)` and a state through `.mark.pill`; a template's
# own rules come later in the frame and win (a project's copy that keeps its own `:root` still draws in its colours).
REPORT_CSS = tokens.css_vars() + ui.BASE_CSS + status.MARK_CSS

# The host's frame around the report: the crumbs, the skipped-file notice, the framed report, the footer.
HOST_CSS = """
.chrome{max-width:1000px;margin:0 auto;padding:var(--space-m) var(--space-m) 0}
.crumbs{font-size:var(--size-note);color:var(--muted)}
.notice{margin:var(--space-s) 0;padding:var(--space-s) var(--space-m);border:1px dashed var(--muted);border-radius:var(--radius);color:var(--fg);font-size:var(--size-note);font-weight:600}
iframe{display:block;width:100%;max-width:1000px;margin:0 auto;border:0;min-height:320px;background:transparent}
footer{max-width:1000px;margin:0 auto;padding:var(--space-m);font-size:var(--size-note);color:var(--muted)}
"""


def _json(value: Any) -> str:
    """JSON safe inside a script element: no `</script>`, no comment opener, no line separators."""
    return (json.dumps(value, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def enrich(report: dict[str, Any], **host: Any) -> dict[str, Any]:
    """The report as a template reads it: every state also carries its shape, its word and its tone from the one
    vocabulary (sfactory/status.py), so a template never needs to know the vocabulary, every state it draws has a shape,
    and its pill takes the system's rules (`mark pill <tone>`)."""
    out = copy.deepcopy(report)
    for s in out.get("states", []) or []:
        st = status.status(s["word"])
        s["glyph"], s["label"], s["tone"] = st.glyph, st.word, st.tone
    out["host"] = host
    return out


def _frame_document(data: dict[str, Any], template: str) -> str:
    body = template.lstrip()
    if body[:9].lower() == "<!doctype":  # the frame document has its own
        body = body[body.find(">") + 1:]
    return (f'<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="{html.escape(CSP)}">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><style>{REPORT_CSS}</style></head><body>'
            f'<script type="application/json" id="report-data">{_json(data)}</script>{RUNTIME}{body}</body></html>')


def render(report: dict[str, Any], template: str, *, file: str = "default.html", source: str = "the factory's",
           skipped: list[str] | None = None, back: tuple[str, str] | None = None) -> str:
    """The whole page. Refuses a report that breaks the contract and a template that fails the lint: the caller chooses
    what to draw instead (layout.usable does, and says which file it skipped)."""
    if problems := model.check(report):
        raise model.ReportError("; ".join(problems[:4]))
    _, template = overlay.split_marker(layout.KIND, template)  # an override's marker is not part of the page
    if problems := layout.lint(template):
        raise model.ReportError(f"the template {file}: " + "; ".join(problems[:3]))
    data = enrich(report, file=file)
    e = html.escape
    subject = report["subject"]
    home = f'<a href="{e(back[0])}">{e(back[1])}</a> › ' if back else ""
    parts = [f'<div class="crumbs">{home}Reports › {e(subject["kind"].capitalize())}s › {e(subject["title"])}</div>']
    for note in skipped or []:
        parts.append(f'<div class="notice" role="status">◆ Skipped {e(note)}; the factory\'s starter drew this page.</div>')
    foot = f'<footer>Drawn by <code>{e(file)}</code>, {e(source)} version. Updated {e(str(report.get("updated", "")))}.</footer>'
    frame_doc = _frame_document(data, template)
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta http-equiv="Content-Security-Policy" content="{html.escape(HOST_CSP)}"><title>{e(subject["title"])}</title>'
            f'<style>{REPORT_CSS}{HOST_CSS}</style></head><body><div class="chrome">{"".join(parts)}</div>'
            f'<iframe id="frame" title="{e(subject["title"])}" sandbox="allow-scripts" srcdoc="{html.escape(frame_doc, quote=True)}"></iframe>'
            f'{foot}{HOST_JS}</body></html>')
