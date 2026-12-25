"""The Desk's words for a flow's timing figures: one figure's cell, the finding sentence, a step's "Time and rework"
section, the goals a flow's tasks set, and the page of the runs behind a figure. The arithmetic is
sfactory/flowstats.py's; a page calls these and writes no figure markup of its own.

Imports no Desk page module: `pages.py` and `flows_pages.py` import this one, never the reverse. A link to a run
comes in as `run_href` from the page that owns run URLs."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any
from urllib.parse import urlencode

from engine import ops
from engine.factory import flowstats, goals, ui, ui_fmt, ui_list

KIND_WORDS = {"agent": "an agent step", "script": "a script step", "human": "a person's step",
              "flow": "a step that runs another flow"}
ANSWER_WORDS = {"approved": "Approved", "changes": "Changes asked", "rejected": "Rejected"}
PROGRESS_WORDS = {"unknown": "No figure yet", "reached": "Target reached", "unchanged": "Not moved",
                  "worse": "Moved the other way"}
REASON_CHARS = 160
RunHref = Callable[[flowstats.Why], str]  # a reason's run, at its step (pages.run_url_of + "#step-N")
Href = Callable[[str], str]  # a metric key → the page of its runs; every figure link comes from the caller, so a
# sample on /design links to /design and no function here builds a live URL itself (the crawl opens every link)


def _a(href: str, html: str) -> str:
    return f'<a href="{ui.e(href)}">{html}</a>'


def number(metric: flowstats.Metric, value: float | None) -> str:
    """A figure's value as text: "—" for none, a duration, or a whole percent."""
    if value is None:
        return str(ui_fmt.DASH)
    return str(ui_fmt.duration(value) if metric.unit == "seconds" else ui_fmt.share(value, 1))


def behind_url(process: str, key: str, step: str = "", project: str = "", home: str = "",
               days: int | None = None) -> str:
    """Where the runs behind a figure are listed (`ops.runs_behind`): `project` for one project's figure (the flow page,
    a step's panel), `home` for a Flows list row (every project the catalogue flow is used by). Exactly one is given.
    `days`: the window the figure counted, as the person picked it (none: every run)."""
    where = {"project": project} if project else {"home": home}
    return "/runs?" + urlencode({**where, "process": process, "figure": key, **({"step": step} if step else {}),
                                 **({"days": str(days)} if days else {})})


def cell(metric: flowstats.Metric, times: Any, link_to: str = "") -> str:
    """A figure for a list or a fact row: the value (a link to its runs when `link_to`), and how few back it."""
    n = metric.backing(times)
    value = metric.value(times)
    text = ui.e(number(metric, value))
    shown = _a(link_to, text) if link_to and value is not None else text
    few = f' <span class="note">{ui.e(ui_fmt.plural(n, metric.noun))}</span>' if 0 < n < flowstats.MIN_RUNS else ""
    return shown + few


def finding_words(times: flowstats.FlowTimes, kinds: Mapping[str, str], names: Mapping[str, str],
                  window: int | None) -> str:
    """One plain sentence on where the time goes; says how few runs there are instead of guessing."""
    found = flowstats.finding(times, kinds)
    if found is None:
        if times.finished < flowstats.MIN_RUNS:
            return (f"Only {ui_fmt.plural(times.finished, 'run')} finished {ui_list.window_words(window)}; "
                    f"{flowstats.MIN_RUNS} are needed to say where the time goes.")
        return f"No step time was recorded {ui_list.window_words(window)}."
    said = (f"{names.get(found.step, found.step)}, {KIND_WORDS.get(found.kind, 'a step')}, takes "
            f"{ui_fmt.share(found.share, 1)} of the time spent in steps over {ui_fmt.plural(found.runs, 'run')} "
            f"{ui_list.window_words(window)}.")
    if found.kind != "human" and found.waiting >= 0.25:
        said += f" People's waiting is {ui_fmt.share(found.waiting, 1)} of all step time."
    return said


def reason_html(why: flowstats.Why, run_href: RunHref) -> str:
    """One attempt that went badly, with its words, or the plain fact that none were recorded."""
    word = {"failed": ("failed", "Failed"), "changes": ("degraded", "Changes asked"),
            "rejected": ("stopped", "Rejected")}[why.result]
    text = (ui.e(ui_fmt.clip(why.text, REASON_CHARS)) if why.text else '<span class="note">no reason recorded</span>')
    full = (f'<details><summary class="note">all of it</summary><pre class="text">{ui.e(why.text)}</pre></details>'
            if len(why.text) > REASON_CHARS else "")
    return f'<li>{ui.mark(*word)} {_a(run_href(why), f"<code>{ui.e(why.run)}</code>")}: {text}{full}</li>'


def step_section(entry: dict[str, Any], times: flowstats.StepTimes, fields: Sequence[ops.Field],
                 href: Href, run_href: RunHref, window: int | None) -> str:
    """The step's panel part, closed: the figures beside Spend, each linked to its runs, what was said about the bad
    ones, and the settings that move them. `fields`: `ops.step_fields` of the step. `href`: a metric key → its runs
    for this step (the panel passes `behind_url(process, key, step, project=...)`; `/design` passes its own URL).
    Which figures show is `Metric.kinds`. The closed fact is the step's first time and first share (median and
    failed; wait and sent back), so a failing step says so without opening."""
    if not times.runs:
        return str(ui.details("Time and rework", f'<p class="note">This step has not run {ui_list.window_words(window)}.</p>',
                              "no runs"))
    shown = flowstats.of_kind(entry["kind"])
    rows = [(m.label, cell(m, times, href(m.key))) for m in shown]
    if times.answered:
        back = href("step-sent-back")
        rows.append(("Answers", " · ".join(
            _a(back, f"{ui.e(ANSWER_WORDS[k])} {n}") if k == flowstats.SENT_BACK and n
            else f"{ui.e(ANSWER_WORDS[k])} {n}"
            for k, n in ((k, times.answers.get(k, 0)) for k in flowstats.ANSWERS))))  # fixed order, 0 where none
    lead = [m for u in ("seconds", "share") if (m := next((x for x in shown if x.unit == u), None))]
    fact = " · ".join(f"{m.label.lower()} {number(m, m.value(times))}" for m in lead)
    body = str(ui.facts(rows))
    if times.whys:
        items = "".join(reason_html(w, run_href) for w in times.whys[:flowstats.SHOWN_REASONS])
        more = (f'<p class="note">The latest {flowstats.SHOWN_REASONS} of {len(times.whys)}.</p>'
                if len(times.whys) > flowstats.SHOWN_REASONS else "")
        body += f'<h3>Why</h3><ul class="plain">{items}</ul>{more}'
    keys = {k for m in shown for k in m.moves}
    labels = [f.label.lower() for f in fields if f.key in keys]
    if labels:
        body += f'<p class="note">Settings that move these, just below: {ui.e(", ".join(labels))}.</p>'
    return str(ui.details("Time and rework", body, ui.e(fact)))


def flow_cells(times: flowstats.FlowTimes, href: Href) -> list[tuple[flowstats.Metric, str]]:
    """The flow's figures as linked cells, in registry order; `href`: a metric key → its runs (`behind_url`)."""
    return [(m, cell(m, times, href(m.key))) for m in flowstats.METRICS if not m.step]


def card_line(times: flowstats.FlowTimes, href: Href) -> str:
    """The card's figures line: each figure that has a value, linked, with its word ("43% finished"); "" when none."""
    return " · ".join(f"{c} {ui.e(m.label.lower())}" for m, c in flow_cells(times, href) if m.value(times) is not None)


def lost_words(account: Mapping[str, Any] | None) -> str:
    """Where machine time was lost, in one sentence (flowstats.lost_said over an `account`: a run's, or a flow's over
    its window); "" when there was no machine time to judge."""
    if not account:
        return ""
    found = [flowstats.Part(**p) for p in account.get("lost_parts", ())]
    said: str = flowstats.lost_said(found, float(account.get("machine") or 0.0), ui_fmt.duration)
    return said


def attempt_lost(account: Mapping[str, Any] | None, seq: int) -> str:
    """How one attempt of a run was lost, in words ("repeated: to a round sent back by bar"); "" when it was not."""
    found = next((a for a in (account or {}).get("attempts", ()) if a.get("seq") == seq), None)
    if found is None:
        return ""
    part = flowstats.Part(found["kind"], found["step"], found["about"], "", found["seconds"], 1)
    return f"{LOST_WORDS[found['kind']]}: {flowstats.part_words(part)}"


LOST_WORDS = {flowstats.FAILED: "Lost, failed", flowstats.ROUTE: "Lost, wrong route", flowstats.NOOP: "Lost, no-op",
              flowstats.REPEATED: "Lost, repeated"}  # how an attempt's class is said beside it


def flow_section(times: flowstats.FlowTimes, kinds: Mapping[str, str], names: Mapping[str, str],
                 rows: Sequence[ops.GoalView], unusable: Sequence[str], href: Href, window: int | None,
                 lost: Mapping[str, Any] | None = None) -> str:
    """The flow page's "Time and rework" part: where the time goes, where machine time was lost (`lost`: the flow's
    `account` over the window, flow.runs_lost; `window` None: every run), the flow's figures, and the goals tracking it.
    `href`: a metric key → its runs (the flow page passes `behind_url(process, key, project=...)`)."""
    body = f"<p>{ui.e(finding_words(times, kinds, names, window))}</p>"
    if said := lost_words(lost):
        body += f"<p>{f'In the last {window} days' if window else 'Over every run'}: {ui.e(said)}</p>"
    body += str(ui.facts([(m.label, c) for m, c in flow_cells(times, href)]))
    if rows or unusable:
        body += "<h3>Tracked by</h3>" + goals_html(rows) + "".join(
            f'<p class="note">{ui.mark("unknown")} {ui.e(why)}</p>' for why in unusable)
    return str(ui.section("Time and rework", body))


def goals_html(rows: Sequence[ops.GoalView]) -> str:
    """The tasks that track this flow, each with where its figure is now."""
    out = ""
    for g in rows:
        metric = flowstats.BY_KEY[g.goal.metric]
        state = goals.progress(g.goal, g.now)
        words = (f"Moved {ui_fmt.share(state.fraction or 0, 1)} of the way" if state.state == "moved"
                 else PROGRESS_WORDS[state.state])
        where = metric.label.lower() + (f" of {g.step_name}" if g.goal.step else "")
        title = f'{_a(g.url, ui.e(g.title) + " ↗")} <span class="note">{ui.e(where)}</span>'
        out += str(ui.goal(title, words, number(metric, g.goal.baseline), number(metric, g.now),
                           number(metric, g.goal.target), state.fraction))
    return out


def behind_body(metric: flowstats.Metric, step_name: str, runs: Sequence[Any], times: Any, all_runs: str) -> str:
    """The head of the runs-behind page: which figure, its value, and what the listed runs are, in words
    ("Finished 43% over 30 runs. Listed: 13 runs that did not finish."). `all_runs`: the URL of every run of the flow."""
    what = metric.label + (f" of {step_name}" if step_name else "")
    listed = f"{len(runs)} {metric.listed}" if not metric.listed.startswith("the ") else metric.listed
    return (f'<p>{ui.e(what)}: {ui.e(number(metric, metric.value(times)))} over '
            f'{ui.e(ui_fmt.plural(metric.backing(times), metric.noun))}. Listed: {ui.e(listed)}. '
            f'{_a(all_runs, "All runs of this flow")}</p>')
