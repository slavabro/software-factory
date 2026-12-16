"""A report and a template as one page: a host document the factory owns, and the template in a locked frame inside it.

    host document (this module)             the notice, the line that a decision waits, the confirm for an answer, the footer
      └ frame: sandbox="allow-scripts"      the template, with the report as `window.REPORT`

The frame has no network, no storage, no forms, no way to navigate or to open anything, and it cannot reach the host
document: it can only send the host a message (`window.reportHost.answer(...)`, `.ask(...)`), and the host decides what
that message means. The host draws the notice, the open decision and the confirm *outside* the frame, so no template
can hide them or answer for the principal. A template is therefore free to draw whatever it likes, in any style, and
the most it can do is draw it wrongly. Standard library only.
"""

from __future__ import annotations

import copy
import html
import json
from typing import Any

from .. import overlay, status
from ..ui import tokens
from . import layout, model

# What both documents may do: run their own inline script and style, show data-URI images, and nothing else.
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; font-src data:; "
       "base-uri 'none'; form-action 'none'")
HOST_CSP = CSP + "; frame-src about:"

# Runs inside the frame before the template: the report, and the one door out.
RUNTIME = """<script>
window.REPORT = JSON.parse(document.getElementById("report-data").textContent);
window.reportHost = {
  send: function (m) { try { parent.postMessage(Object.assign({ source: "report" }, m), "*"); } catch (e) {} },
  answer: function (ask, option, words) { this.send({ type: "answer", ask: String(ask), option: String(option || ""), words: String(words || "") }); },
  ask: function (text) { this.send({ type: "ask", text: String(text) }); }
};
(function () { function h() { window.reportHost.send({ type: "height", value: Math.ceil(document.documentElement.getBoundingClientRect().height) }); }
  window.addEventListener("load", h); window.addEventListener("resize", h);
  if (window.ResizeObserver) new ResizeObserver(h).observe(document.documentElement); })();
</script>"""

# Runs in the host document: listens to the frame and to nobody else, and says what a message would do before it does it.
HOST_JS = """<script>
(function () {
  var data = JSON.parse(document.getElementById("host-data").textContent), frame = document.getElementById("frame"),
      box = document.getElementById("confirm"), mode = data.host.mode;
  function find(id) { return (data.decisions || []).filter(function (a) { return a.id === id; })[0]; }
  function say(parts) { box.textContent = ""; box.hidden = false; parts.forEach(function (p) { var e = document.createElement(p.tag || "p"); e.textContent = p.text; if (p.cls) e.className = p.cls; box.appendChild(e); }); }
  function buttons(onOk) { var row = document.createElement("div"), ok = document.createElement("button"), no = document.createElement("button");
    row.className = "acts"; ok.textContent = "Confirm"; no.textContent = "Cancel"; no.className = "quiet";
    function done() { box.hidden = true; frame.focus(); }
    ok.addEventListener("click", function () { done(); onOk(); }); no.addEventListener("click", done);
    row.appendChild(ok); row.appendChild(no); box.appendChild(row); ok.focus(); }
  function standalone() { say([{ text: "This page is a copy: it cannot act. Open it in the Desk to answer.", cls: "note" }]); }
  window.addEventListener("message", function (ev) {
    var m = ev.data;
    if (ev.source !== frame.contentWindow || !m || m.source !== "report") return;
    if (!box.hidden && m.type !== "height") return;  // while a confirm is showing, the frame cannot change what is being confirmed
    if (m.type === "height") { var v = Number(m.value); if (v > 200 && v < 20000) frame.style.height = Math.ceil(v) + "px"; return; }
    if (m.type === "answer") {
      var ask = find(m.ask), words = m.words == null ? "" : String(m.words).slice(0, 2000), option = m.option == null ? "" : String(m.option),
          opt = ask && (ask.options || []).filter(function (o) { return o.key === option; })[0];
      if (!ask || (option && !opt) || (!option && !words.trim())) return;
      say([{ text: opt ? (opt.confirm || opt.label) : "Send your own words?" }].concat(option ? [] : [{ text: words, cls: "quote" }]));
      if (mode === "standalone") { box.appendChild(Object.assign(document.createElement("p"), { className: "note", textContent: "This page is a copy: it cannot act. Open it in the Desk to answer." })); return; }
      buttons(function () { parent.postMessage({ source: "report-host", type: "answer", ask: m.ask, option: option, words: option ? "" : words }, "*"); });
    }
    if (m.type === "ask") { var t = String(m.text).trim().slice(0, 2000); if (!t) return; say([{ text: "Ask for more?" }, { text: t, cls: "quote" }]);
      if (mode === "standalone") { standalone(); return; } buttons(function () { parent.postMessage({ source: "report-host", type: "ask", text: t }, "*"); }); }
  });
  var go = document.getElementById("go"); if (go) go.addEventListener("click", function () { frame.scrollIntoView({ behavior: "smooth" }); frame.contentWindow.postMessage({ source: "report-host", type: "focus-decision" }, "*"); });
})();
</script>"""

HOST_CSS = """
body{margin:0;background:var(--bg);color:var(--fg);font:var(--size-body)/1.5 var(--sans)}
.chrome{max-width:1000px;margin:0 auto;padding:var(--space-m) var(--space-m) 0}
.crumbs{font-size:var(--size-note);color:var(--muted)}
.crumbs a{color:var(--ink)}
.notice{margin:var(--space-s) 0;padding:var(--space-s) var(--space-m);border:1px dashed var(--muted);border-radius:var(--radius-s);color:var(--fg);font-size:var(--size-note);font-weight:600}
.waits{display:flex;flex-wrap:wrap;gap:var(--space-xs) var(--space-m);align-items:center;margin:var(--space-s) 0;padding:var(--space-s) var(--space-m);border:2px solid var(--ink);border-radius:var(--radius-s)}
.waits b{color:var(--ink)}
button{font:inherit;min-height:var(--tap);padding:0 var(--space-m);border-radius:var(--radius-s);border:1.5px solid var(--ink);background:var(--ink);color:var(--bg);cursor:pointer;font-weight:600}
button.quiet{background:var(--bg);color:var(--fg);border-color:var(--border);font-weight:500}
iframe{display:block;width:100%;max-width:1000px;margin:0 auto;border:0;min-height:320px;background:transparent}
#confirm{max-width:968px;margin:var(--space-s) auto;padding:var(--space-m);border:2px solid var(--ink);border-radius:var(--radius-s);background:var(--card)}
#confirm .acts{display:flex;gap:var(--space-s);margin-top:var(--space-s)}
.quote{white-space:pre-wrap;border-left:3px solid var(--border);padding-left:var(--space-s)}
.note{color:var(--muted);font-size:var(--size-note)}
footer{max-width:1000px;margin:0 auto;padding:var(--space-m);font-size:var(--size-note);color:var(--muted)}
"""


def _json(value: Any) -> str:
    """JSON safe inside a script element: no `</script>`, no comment opener, no line separators."""
    return (json.dumps(value, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def enrich(report: dict[str, Any], **host: Any) -> dict[str, Any]:
    """The report as a template reads it: every state also carries its shape and its word from the one vocabulary
    (sfactory/status.py), so a template never needs to know the vocabulary and every state it draws has a shape."""
    out = copy.deepcopy(report)
    for s in out.get("states", []) or []:
        st = status.status(s["word"])
        s["glyph"], s["label"] = st.glyph, st.word
    for n in (out.get("parts") or {}).get("nodes", []):
        st = status.status(n["state"])
        n["glyph"], n["label"] = st.glyph, st.word
    out["host"] = host
    return out


def _waiting(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [a for a in report.get("decisions", []) or [] if isinstance(a, dict) and a.get("status") in ("open", "left-open")]


def _frame_document(data: dict[str, Any], template: str) -> str:
    body = template.lstrip()
    if body[:9].lower() == "<!doctype":  # the frame document has its own
        body = body[body.find(">") + 1:]
    return (f'<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="{html.escape(CSP)}">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"></head><body>'
            f'<script type="application/json" id="report-data">{_json(data)}</script>{RUNTIME}{body}</body></html>')


def render(report: dict[str, Any], template: str, *, file: str = "default.html", source: str = "the factory's",
           skipped: list[str] | None = None, mode: str = "standalone", back: tuple[str, str] | None = None) -> str:
    """The whole page. Refuses a report that breaks the contract and a template that fails the lint: the caller chooses
    what to draw instead (layout.usable does, and says which file it skipped)."""
    if problems := model.check(report):
        raise model.ReportError("; ".join(problems[:4]))
    _, template = overlay.split_marker(layout.KIND, template)  # an override's marker is not part of the page
    if problems := layout.lint(template):
        raise model.ReportError(f"the template {file}: " + "; ".join(problems[:3]))
    data = enrich(report, mode=mode, file=file)
    e = html.escape
    subject = report["subject"]
    waiting = _waiting(report)
    home = f'<a href="{e(back[0])}">{e(back[1])}</a> › ' if back else ""
    parts = [f'<div class="crumbs">{home}Reports › {e(subject["kind"].capitalize())}s › {e(subject["title"])}</div>']
    if report.get("stale"):
        parts.append(f'<div class="notice" role="status">◌ {e(str(report["stale"]))}</div>')
    for note in skipped or []:
        parts.append(f'<div class="notice" role="status">◆ Skipped {e(note)}; the factory\'s starter drew this page.</div>')
    if waiting:
        more = f" and {len(waiting) - 1} more" if len(waiting) > 1 else ""
        parts.append(f'<div class="waits"><span aria-hidden="true">{status.status("waiting").glyph}</span><b>{len(waiting)} decision{"s" if len(waiting) > 1 else ""} waits for you:</b> '
                     f'<span>{e(str(waiting[0].get("question", "")))}{more}</span> <button type="button" id="go">Go to it</button></div>')
    chrome = f'<div class="chrome">{"".join(parts)}</div>'
    foot = (f'<footer>Drawn by <code>{e(file)}</code>, {e(source)} version. '
            f'Updated {e(str(report.get("updated", "")))}. A copy of this page cannot act; the Desk can.</footer>')
    frame_doc = _frame_document(data, template)
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta http-equiv="Content-Security-Policy" content="{html.escape(HOST_CSP)}"><title>{e(subject["title"])}</title>'
            f'<style>{tokens.css_vars()}{HOST_CSS}</style></head><body>{chrome}'
            f'<iframe id="frame" title="{e(subject["title"])}" sandbox="allow-scripts" srcdoc="{html.escape(frame_doc, quote=True)}"></iframe>'
            f'<div id="confirm" role="alertdialog" aria-label="Confirm your answer" aria-live="polite" hidden></div>{foot}'
            f'<script type="application/json" id="host-data">{_json(data)}</script>{HOST_JS}</body></html>')
