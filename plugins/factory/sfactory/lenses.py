"""Lenses: which reviewers a change or a design calls for. Standard library only.

The delivery flow reviews a design and a diff with fresh-context reviewers: the factory's general ones (sdlc/lenses.toml) and
the project's own (`[[lens]]` in .factory.toml; one of the same `name` replaces fields of the shipped one, `enabled = false`
switches it off). Which of them a change calls for is matching, so it is code that answers it, once and the same for every
run, and a skill reads the answer instead of re-judging a table in prose:

    factory lenses --changed [--base BRANCH]   the lenses the branch's diff against BRANCH (default branch) calls for
    factory lenses --design FILE               the lenses a design file calls for, by its Scope (else the paths and words it holds)
    factory lenses --check-report FILE         the review gate's report (review.json) keeps its contract: exit 1 says why
    factory lenses --render FILE [--fix BAR]   the `## Review gate` block of a report, for a PR's body

**Unknown means all**: when the diff cannot be computed, or a design names no paths, a lens that needs that knowledge runs,
and the answer says `complete: false` and why. A reviewer is never skipped for want of information.
"""

from __future__ import annotations

import json
import re
import subprocess
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import config as config_mod
from . import practices as practices_mod
from .config import Lens, glob_match

SHIPPED = Path(__file__).resolve().parents[1] / "sdlc" / "lenses.toml"
# A path a design names: in backticks, with a folder (`common/data/x`) or a file's extension (`x.py`, `*.sql`); `Makefile` has
# neither, and `self.render` is a name, not a path: its "extension" is no file's
FILE_EXTENSIONS = frozenset("py js jsx ts tsx mjs cjs json toml yaml yml md txt sql sh bash zsh html css scss vue svelte go rs java kt "
                            "swift rb php c h cc cpp hpp cs xml ini cfg lock env ipynb".split())
NAMED = re.compile(r"`([\w.*\-]+(?:/[\w.*\-]+)+|[\w.*\-]+\.([A-Za-z0-9]{1,8}))`")


def matching(globs: list[str], paths: list[str]) -> list[str]:
    """The paths some glob matches (`**` crosses folders, `*` does not cross `/`)."""
    return [p for p in paths if any(glob_match(p, g) for g in globs)]


def named_paths(text: str) -> list[str]:
    """The paths a design names, each once, in order."""
    return list(dict.fromkeys(m.group(1) for m in NAMED.finditer(text) if "/" in m.group(1) or m.group(2).lower() in FILE_EXTENSIONS))


def shipped() -> list[dict[str, Any]]:
    """The factory's lenses as tables, checked: the factory is broken when one is not."""
    raw = tomllib.loads(SHIPPED.read_text()).get("lens", [])
    found = [p for n, body in enumerate(raw, 1) for p in config_mod.lens_problems(n, body)]
    if found:
        raise ValueError(f"{SHIPPED}: {'; '.join(found)}")
    return [dict(body) for body in raw]


def effective(cfg: config_mod.Config) -> list[Lens]:
    """The lenses that apply to the project: the factory's in order, then one per applicable practice (docs/designs/practice-rules.md),
    each updated by the project's table of its name, then the project's own; disabled ones are kept (a card shows them) and skipped
    by `calls_for`. An entry naming a practice sets only its `enabled`, `mode` and triggers; one naming a practice that does not
    apply here is inert; one that also names a `skill` is the project's own reviewer and shadows the practice, so a practice the
    factory adds later never breaks a project that already has a reviewer of that name."""
    tables = shipped()
    known, derived = practices_mod.lens_tables(cfg)
    tables += derived
    for own in cfg.lenses:
        for table in tables:
            if table["name"] == own["name"]:
                table.update({k: v for k, v in own.items() if not table.get("practice") or k in PRACTICE_KEYS})
                break
        else:
            if own["name"] not in known or own.get("skill"):  # a project's own reviewer, also when it shadows a practice
                tables.append(dict(own))
    for table in tables:  # `when_also` adds to what the lens already covers, so a project never restates the factory's globs
        table["when"] = [*table.get("when", []), *(g for g in table.pop("when_also", []) if g not in table.get("when", []))]
    return [Lens(**table) for table in tables]


PRACTICE_KEYS = ("name", "mode", "when", "when_also", "when_text", "when_added", "enabled")


def shown(cfg: config_mod.Config) -> list[dict[str, Any]]:
    """Each lens that applies to the project (`effective`) as the faces show it, with where it comes from: the
    factory's (sdlc/lenses.toml), a practice's, or the project's own `[[lens]]`; a project's entry of the same name
    changes the first two, and is shown and changed as `[[lens]]` on its Settings page."""
    factory = {t["name"] for t in shipped()}
    changed = {t["name"] for t in cfg.lenses}
    out = []
    for lens in effective(cfg):
        source = (f"practice {lens.practice}" if lens.practice else "the factory" if lens.name in factory
                  else "the project ([[lens]])")
        if lens.name in changed and source != "the project ([[lens]])":
            source += ", changed by the project ([[lens]])"
        out.append({"name": lens.name, "skill": lens.skill, "mode": lens.mode, "when": list(lens.when),
                    "when_text": list(lens.when_text), "when_added": list(lens.when_added), "enabled": lens.enabled,
                    "practice": lens.practice, "from": source})
    return out


def problems(cfg: config_mod.Config, skill_exists: Callable[[str], bool]) -> list[str]:
    """What `factory sdlc check` reports about the project's lenses: a new one names a skill, and every skill exists; an entry that
    names a practice does not change its skill."""
    found = []
    known = {t["name"] for t in shipped()} | practices_mod.all_practices(cfg)[0].keys()
    for own in cfg.lenses:
        if own["name"] not in known and not own.get("skill"):
            found.append(f"[[lens]] `{own['name']}` is new here, so it names the `skill` it runs")
    for lens in effective(cfg):
        if lens.enabled and lens.skill and not skill_exists(lens.skill):
            found.append(f"[[lens]] `{lens.name}`: skill `{lens.skill}` not found")
    return found + practices_mod.problems(cfg)


def _says(lens: Lens, hits: list[str]) -> str:
    return "reviews every change" if not hits else "; ".join(hits)


def calls_for(cfg: config_mod.Config, mode: str, *, paths: list[str] | None = None, text: str | None = None,
              added: list[str] | None = None, guidance: Callable[[str], str] = lambda skill: "",
              scoped: bool = False) -> dict[str, Any]:
    """The lenses of `mode` the input calls for, each with its reason; `None` for an input means it could not be had, and
    a lens that needs it runs (`complete` is then false). `scoped`: the paths are a design's declared Scope, the whole of
    what it touches, so its words decide nothing. `at_once`: how many a review runs at once."""
    called, skipped, complete = [], [], True
    for lens in effective(cfg):
        if not lens.enabled:
            skipped.append({"name": lens.name, "skill": lens.skill, "why": "switched off (enabled = false)"})
            continue
        if lens.mode not in (mode, "both"):
            continue  # another mode's lens: not a skip, not this review's concern
        if not (lens.when or lens.when_text or lens.when_added):
            called.append({"name": lens.name, "skill": lens.skill, "mode": lens.mode, "why": "reviews every change",
                           "guidance": guidance(lens.skill), **({"practice": lens.practice} if lens.practice else {})})
            continue
        hits: list[str] = []
        unknown: list[str] = []
        # a design is read for paths and words, a diff for paths and added lines: the other mode's trigger is not "unknown", it
        # does not apply (a lens with only that trigger runs in this mode only for the triggers it has)
        words, lines = mode == "design" and not scoped, mode == "code"
        if not (lens.when or (lens.when_text and words) or (lens.when_added and lines)):
            called.append({"name": lens.name, "skill": lens.skill, "mode": lens.mode, "why": "reviews every change",
                           "guidance": guidance(lens.skill), **({"practice": lens.practice} if lens.practice else {})})
            continue
        if lens.when:
            # a diff that changed nothing is known; a design that names no path tells nothing about what it touches
            if paths is None or (mode == "design" and not paths and not (lens.practice and lens.when_text)):
                unknown.append("no paths are known to match it against")
            elif found := matching(lens.when, paths):
                hits.append("covers " + ", ".join(found[:3]) + (f" and {len(found) - 3} more" if len(found) > 3 else ""))
        if lens.when_text and words:
            if text is None:
                unknown.append("the design's words are not known")
            elif sum(bool(re.search(rx, text, re.I)) for rx in lens.when_text) >= (2 if lens.practice and len(lens.when_text) > 1 else 1):
                hits.append("the design's words call for it")
        if lens.when_added and lines:
            if added is None:
                unknown.append("the diff's added lines are not known")
            elif any(re.search(rx, line) for rx in lens.when_added for line in added):
                hits.append("an added line calls for it")
        if hits:
            called.append({"name": lens.name, "skill": lens.skill, "mode": lens.mode, "why": _says(lens, hits),
                           "guidance": guidance(lens.skill), **({"practice": lens.practice} if lens.practice else {})})
        elif unknown:
            complete = False
            called.append({"name": lens.name, "skill": lens.skill, "mode": lens.mode,
                           "why": "runs because it cannot be ruled out: " + "; ".join(unknown), "guidance": guidance(lens.skill), **({"practice": lens.practice} if lens.practice else {})})
        else:
            skipped.append({"name": lens.name, "skill": lens.skill, "why": "nothing it covers is in this change"})
    at_once = cfg.review.lenses_at_once if cfg.review.lenses_at_once is not None else len(called)  # [review] lenses_at_once
    return {"mode": mode, "complete": complete, "lenses": called, "skipped": skipped, "at_once": at_once}


def for_design(cfg: config_mod.Config, text: str, guidance: Callable[[str], str] = lambda skill: "") -> dict[str, Any]:
    """The lenses a design calls for. A design that declares its `## Scope` (designscope.read) is matched by those files
    alone: they are what it touches, checked and approved, while its words may only mention a page or a schema. One that
    declares none is matched by the paths it names and its words."""
    from . import designscope

    scope, _ = designscope.read(text)
    if scope is not None and scope.files:
        return calls_for(cfg, "design", paths=list(scope.files), text=text, guidance=guidance, scoped=True)
    return calls_for(cfg, "design", paths=named_paths(text), text=text, guidance=guidance)


def _git(root: Path, *args: str) -> str | None:
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    return done.stdout if done.returncode == 0 else None


def added_lines(patch: str) -> list[str]:
    """The lines a `git diff -U0` adds. Only a hunk's own lines count: the `+++ b/path` header above the first `@@` is not one, and
    an added line that itself starts with `++` is."""
    lines, inside = [], False
    for line in patch.splitlines():
        if line.startswith("diff --git "):
            inside = False
        elif line.startswith("@@"):
            inside = True
        elif inside and line.startswith("+"):
            lines.append(line[1:])
    return lines


def diff(root: Path, base: str, work_tree: bool = False) -> tuple[list[str], list[str]] | None:
    """(changed paths, added lines) of the branch against `base` (the remote's copy first), or None when git cannot tell.
    Paths are NUL-separated and renames are listed as a delete and an add, so a path with a space or a moved file is not lost.
    `work_tree`: also what is not committed yet (edits and new files), for a builder asking what applies to the work in hand."""
    for ref in (f"origin/{base}", base):
        if work_tree:
            start = _git(root, "merge-base", ref, "HEAD")
            if start is None:
                continue
            start = start.strip()
            names = _git(root, "diff", "--name-only", "-z", "--no-renames", start)
            patch = _git(root, "diff", "-U0", "--no-renames", start)
            fresh = _git(root, "ls-files", "-z", "--others", "--exclude-standard")
            if names is None or patch is None or fresh is None:
                continue
            paths = [p for p in names.split("\0") if p]
            added = added_lines(patch)
            for rel in (p for p in fresh.split("\0") if p):
                paths.append(rel)
                try:
                    added += (root / rel).read_text(errors="replace").splitlines()[:5000]
                except OSError:
                    pass
            return paths, added
        names = _git(root, "diff", "--name-only", "-z", "--no-renames", f"{ref}...HEAD")
        patch = _git(root, "diff", "-U0", "--no-renames", f"{ref}...HEAD")
        if names is not None and patch is not None:
            return [p for p in names.split("\0") if p], added_lines(patch)
    return None


def judging_skills(cfg: config_mod.Config) -> list[str]:
    """The repo-relative folders of the skills that judge a change in this project: its own lenses and the blocks it has put in
    place of the factory's. A step that keeps skills true to the code (`edits_rules`) may not rewrite the reviewer that reads it."""
    names = [lens.skill for lens in effective(cfg) if lens.enabled and lens.skill and not lens.skill.startswith("factory:")]
    names += [v.partition(":")[2] for v in cfg.sdlc.replace.values() if v.startswith("skill:")]
    found = []
    for name in dict.fromkeys(names):
        homes = [d for d in cfg.sdlc.skills_dirs if (cfg.root / d / name).exists()] or cfg.sdlc.skills_dirs[:1]
        found += [f"{d}/{name}" for d in homes]
    return found


# ---- the review gate's report: the data the factory reads, and the block it renders for people --------------------

REPORT = "review.json"  # what the review gate keeps (review-code, "The report"): each lens it chose and its findings
SEVERITIES = ("blocking", "major", "minor")


def chosen(cfg: config_mod.Config, root: Path) -> list[str]:
    """The lenses the branch in `root` calls for against the default branch, as `factory lenses --changed` gives them to
    the review gate: what its block must report on."""
    found = diff(root, cfg.default_branch)
    paths, added = found if found is not None else (None, None)
    return [lens["name"] for lens in calls_for(cfg, "code", paths=paths, added=added)["lenses"]]


def plan_review(chosen: list[dict[str, Any]], *, earlier: dict[str, Any] | None, asked_full: bool,
                moved: list[str] | None, moved_calls: set[str], rules_moved: bool,
                bar: tuple[str, ...]) -> dict[str, Any]:
    """What a review gate that runs again reviews, decided from state, never by the reviewer: {review: full or
    incremental, why, lenses: each chosen lens with `rerun` and why}. Full when no earlier review ended ok (`earlier`:
    its report), the person asked for one (`asked_full`), or what moved since cannot be told (`moved` None). Otherwise
    incremental: nothing moved carries every lens forward; else a lens runs again when it was not in the earlier
    report, had a finding at the bar there (`bar`: what goes back to the build; one below it was filed, not fixed),
    covers what moved (`moved_calls`: the lenses the branch's own move calls for), or the move changes the project's
    rules (`rules_moved`); every other lens is carried forward as the earlier report has it."""
    full = ("no earlier review ended ok" if earlier is None else
            "the person asked for a full review" if asked_full else
            "what moved since the last review cannot be told" if moved is None else "")
    if full:
        return {"review": "full", "why": full,
                "lenses": [{"name": c["name"], "rerun": True, "why": c.get("why", "")} for c in chosen]}
    assert earlier is not None and moved is not None
    if not moved:
        return {"review": "incremental", "why": "nothing moved since the last review",
                "lenses": [{"name": c["name"], "rerun": False, "why": "nothing moved since the last review"}
                           for c in chosen]}
    reported = {e.get("name") for e in earlier.get("lenses", []) if isinstance(e, dict) and e.get("reported") is True}
    planned = []
    for c in chosen:
        name = c["name"]
        found = sum(name in f.get("lenses", []) for f in at_bar(earlier, bar))
        why = ("it was not in the last review" if name not in reported else
               f"it had {found} finding{'s' if found != 1 else ''} at the bar at the last review" if found else
               "the move changes the project's rules" if rules_moved else
               f"what moved is in its area ({c.get('why', '')})" if name in moved_calls else "")
        planned.append({"name": name, "rerun": bool(why),
                        "why": why or "no finding at the last review, and nothing it covers moved"})
    return {"review": "incremental", "why": "an earlier review ended ok and the branch moved since", "lenses": planned}


def read_report(path: Path) -> tuple[dict[str, Any] | None, str]:
    """(the report, "") or (None, why it cannot be read)."""
    try:
        found = json.loads(path.read_text())
    except OSError:
        return None, f"there is no {path.name} in {path.parent}"
    except ValueError as e:
        return None, f"{path.name} is not JSON ({e})"
    return (found, "") if isinstance(found, dict) else (None, f"{path.name} is not an object")


def report_problems(report: dict[str, Any], chose: list[str]) -> list[str]:
    """Why a review report does not keep the gate's contract, [] when it does: `lenses` has an entry with `reported`
    true for every lens the factory chose for the branch (`chose`, as `chosen` gives it) and every lens a finding
    names, and each finding names its lenses, a severity, a place and what it found. A gate whose lenses did not report
    has not reviewed."""
    found: list[str] = []
    listed = report.get("lenses")
    entries = [e for e in listed if isinstance(e, dict) and isinstance(e.get("name"), str)] \
        if isinstance(listed, list) else []
    if not isinstance(listed, list) or len(entries) != len(listed):
        found.append("`lenses` is a list of objects, each with its `name`")
    findings = report.get("findings", [])
    if not isinstance(findings, list) or not all(isinstance(f, dict) for f in findings):
        found.append("`findings` is a list of objects")
        findings = []
    told = {e["name"] for e in entries if e.get("reported") is True}
    named = [n for f in findings for n in (f.get("lenses") if isinstance(f.get("lenses"), list) else [])]
    if silent := [n for n in dict.fromkeys([*chose, *(e["name"] for e in entries), *named]) if n not in told]:
        found.append(f"no report from {', '.join(silent)}: run each in the foreground, wait for its report and "
                     "record it (`reported`: true)")
    for n, item in enumerate(findings, 1):
        lens_names = item.get("lenses")
        if not (isinstance(lens_names, list) and lens_names and all(isinstance(x, str) for x in lens_names)):
            found.append(f"finding {n}: `lenses` names the lenses that raised it")
        if item.get("severity") not in SEVERITIES:
            found.append(f"finding {n}: `severity` is one of {', '.join(SEVERITIES)}")
        for key in ("place", "finding"):
            if not (isinstance(item.get(key), str) and item[key].strip()):
                found.append(f"finding {n}: `{key}` says it")
    return found


def bar_of(words: str) -> tuple[str, ...]:
    """The severities a bar holds (`fix`, e.g. "blocking major"), in order; blocking always."""
    named = set(words.replace(",", " ").split())
    return tuple(s for s in SEVERITIES if s == "blocking" or s in named)


def at_bar(report: dict[str, Any], bar: tuple[str, ...]) -> list[dict[str, Any]]:
    """The report's findings at the bar: what goes back to the build."""
    return [f for f in report.get("findings", []) if f.get("severity") in bar]


def below_bar(report: dict[str, Any], bar: tuple[str, ...]) -> list[dict[str, Any]]:
    """The report's findings below the bar: what is left for a task."""
    return [f for f in report.get("findings", []) if f.get("severity") not in bar]


def lines(findings: list[dict[str, Any]]) -> list[str]:
    """Each finding as one line: `- [lens, severity] `place`: finding. Fix: fix.`"""
    return [f"- [{'+'.join(f['lenses'])}, {f['severity']}] `{f['place']}`: {f['finding'].rstrip('.')}."
            + (f" Fix: {f['fix'].rstrip('.')}." if f.get("fix") else "") for f in findings]


def verdict(report: dict[str, Any], name: str) -> str:
    """What one lens reported, in words: `no findings`, `2 findings (0 blocking, 1 major, 1 minor)`, or `no report`."""
    entry = next((e for e in report.get("lenses", []) if e.get("name") == name), {})
    if entry.get("reported") is not True:
        return "no report" + (f" ({entry['why']})" if entry.get("why") else "")
    mine = [f for f in report.get("findings", []) if name in f.get("lenses", [])]
    if not mine:
        return "no findings"
    counts = ", ".join(f"{sum(f['severity'] == s for f in mine)} {s}" for s in SEVERITIES)
    return f"{len(mine)} finding{'s' if len(mine) != 1 else ''} ({counts})"


def ran_at(reports: list[tuple[int, dict[str, Any]]]) -> dict[str, int]:
    """The attempt each lens last ran at, from the gate's reports in the run (attempt, report), oldest first: the run's
    record says when, never a report's own word. A lens carried forward keeps the attempt it ran at before."""
    found: dict[str, int] = {}
    for attempt, report in sorted(reports, key=lambda r: r[0]):
        for e in report.get("lenses", []):
            if isinstance(e, dict) and e.get("reported") is True and not e.get("carried"):
                found[str(e.get("name"))] = attempt
    return found


def render(report: dict[str, Any], bar: tuple[str, ...], open_at_bar: bool = False,
           ran_at: dict[str, int] | None = None) -> str:
    """The `## Review gate` block the PR's body carries, from the report: what was reviewed, each lens's verdict,
    the findings at the bar and those left. `open_at_bar`: the same findings at the bar came back after a build and
    remain, so they lead the block, for the person to decide at the merge question. `ran_at`: the attempt each lens
    ran at, from the run (`ran_at`); without it (outside a run) no attempt is named."""
    at, below = at_bar(report, bar), below_bar(report, bar)
    head, base = report.get("head", "?"), report.get("base", "?")
    why = str(report.get("why") or "").strip().rstrip(".")
    how = (f" {str(report['review']).capitalize()}" + (f", because {why}" if why else "") + "."
           if report.get("review") else "")
    when = ran_at or {}
    out = ["## Review gate", ""]
    if open_at_bar:
        out += ["**Open at the bar:** these findings came back the same after a build, and remain. You decide at "
                "the merge question.", "", *lines(at), ""]
    out += [f"Reviewed `{head}` against `{base}`.{how} The bar: {', '.join(bar)}.", "", "**Lenses:**"]
    for e in report.get("lenses", []):
        ran = "carried forward" if e.get("carried") else "ran"
        if e["name"] in when:
            ran += f" {'from' if e.get('carried') else 'at'} attempt {when[e['name']]}"
        out.append(f"- {e['name']}: {ran}: {verdict(report, e['name'])}")
    skipped = "; ".join(f"{s.get('name')}: {s.get('why', '')}" for s in report.get("skipped", []) if isinstance(s, dict))
    out.append(f"**Lenses skipped:** {skipped or 'none'}")
    if report.get("complete") is False:
        out.append("**The lens list was incomplete: every lens of the mode ran.**")
    out += ["", "### Verdict", "", ("Request changes: findings at the bar remain." if at else
                                    "Approve: no finding at the bar.")]
    if report.get("summary"):
        out += ["", "### What it changes", "", str(report["summary"])]
    if not open_at_bar:
        out += ["", "### At the bar", "", *(lines(at) or ["none"])]
    out += ["", "### Left, filed", "", *(lines(below) or ["none"])]
    return "\n".join(out) + "\n"


def as_reviewed(root: Path, report: dict[str, Any]) -> list[str]:
    """Why the work is not as the report reviewed it, [] when it is: the report names the commit it read (`head`), that
    is HEAD, and the worktree holds no change on it. The gate changes nothing: the build fixes what it finds."""
    head = (_git(root, "rev-parse", "HEAD") or "").strip()
    if not head:
        return []
    found: list[str] = []
    named = report.get("head") if isinstance(report.get("head"), str) else ""
    if len(named) < 7 or not head.startswith(named):
        found.append(f"`head` is {named or 'missing'}, and the branch's head is {head[:10]}: name the commit you "
                     "reviewed (`git rev-parse --short HEAD`)")
    if changed := (_git(root, "status", "--porcelain", "--untracked-files=all") or "").splitlines():
        found.append("the work changed during the review (" + ", ".join(c[3:] for c in changed[:8])
                     + (" …" if len(changed) > 8 else "") + "): undo it, as `git status` shows; the review changes "
                     "nothing, and the build fixes what it finds")
    return found


def check_report(cfg: config_mod.Config, path: Path, out: Callable[[str], None]) -> int:
    """`factory lenses --check-report FILE`, the review gate's `after` check: 0 when the report keeps the contract and
    the work is as it reviewed it (`as_reviewed`)."""
    report, why = read_report(path)
    problems = [why] if report is None else [*report_problems(report, chosen(cfg, cfg.root)),
                                             *as_reviewed(cfg.root, report)]
    if not problems:
        out(f"{path.name}: every lens the branch calls for reported")
        return 0
    out(f"{path.name} does not keep the review gate's contract:")
    for problem in problems:
        out(f"- {problem}")
    out(f"Save {path.name} again as review-code's \"The report\" says, then say you are done.")
    return 1


def guidance_for(cfg: config_mod.Config) -> Callable[[str], str]:
    """A lens skill's guidance file (`<sdlc dir>/guidance/<skill>.md`), when the project has one: the orchestrator hands it to
    the reviewer, which a subagent would not otherwise be given. Read as the default branch has it, never the branch's own."""
    def of(skill: str) -> str:
        rel = f"{cfg.sdlc.dir}/guidance/{skill.removeprefix('factory:')}.md"
        ref = f"origin/{cfg.default_branch}"
        if _git(cfg.root, "rev-parse", "--verify", "-q", ref) is not None:
            return rel if _git(cfg.root, "cat-file", "-e", f"{ref}:{rel}") is not None else ""
        return rel if (cfg.root / rel).is_file() else ""
    return of


def main(argv: list[str], cfg: config_mod.Config, out: Callable[[str], None] = print) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="factory lenses", description=__doc__.split("\n\n")[0])
    what = ap.add_mutually_exclusive_group(required=True)
    what.add_argument("--changed", action="store_true", help="the branch's diff against --base")
    what.add_argument("--design", type=Path, help="a design file: the paths and words it holds")
    what.add_argument("--check-report", type=Path, metavar="FILE",
                      help=f"the review gate's {REPORT}: every lens the branch calls for reported, in its fields")
    what.add_argument("--render", type=Path, metavar="FILE", help=f"print the `## Review gate` block of a {REPORT}")
    ap.add_argument("--fix", default="", help="with --render: the severities at the bar besides blocking, e.g. major")
    ap.add_argument("--base", default=cfg.default_branch, help="the branch the diff is against (default: the default branch)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if args.check_report:
        return check_report(cfg, args.check_report, out)
    if args.render:
        report, why = read_report(args.render)
        if report is None:
            out(f"factory lenses: {why}")
            return 1
        out(render(report, bar_of(args.fix)).rstrip("\n"))
        return 0
    guidance = guidance_for(cfg)
    if args.design:
        if not args.design.is_file():
            out(f"factory lenses: no design file {args.design}")
            return 1
        text = args.design.read_text()
        found = for_design(cfg, text, guidance)
    else:
        got = diff(cfg.root, args.base)
        found = (calls_for(cfg, "code", paths=got[0], added=got[1], guidance=guidance) if got
                 else calls_for(cfg, "code", guidance=guidance))
        if plan := _rereview(cfg, found["lenses"]):  # a gate that runs again: what it reviews, decided here
            found["plan"] = plan
    if args.json:
        out(json.dumps(found, indent=2))
        return 0
    for lens in found["lenses"]:
        out(f"runs     {lens['name']} ({lens['skill']}): {lens['why']}")
    for lens in found["skipped"]:
        out(f"skipped  {lens['name']}: {lens['why']}")
    if not found["complete"]:
        out("incomplete: what the change touches could not be fully known, so the reviewers that need it run")
    if plan := found.get("plan"):
        out(f"{plan['review']}: {plan['why']}")
        for lens in plan["lenses"]:
            out(f"{'again' if lens['rerun'] else 'carried'}  {lens['name']}: {lens['why']}")
    return 0


def _rereview(cfg: config_mod.Config, chosen: list[dict[str, Any]]) -> dict[str, Any] | None:
    """In a flow's step that ran before (FACTORY_RUN, FACTORY_STEP): what it reviews again (`flow.review_plan`)."""
    import os

    from . import flow, runlog

    run = runlog.get(os.environ.get("FACTORY_RUN", ""))
    step = os.environ.get("FACTORY_STEP", "")
    if run is None or not step:
        return None
    with flow.at_ref(cfg.root, config_mod.governing_ref(cfg.root, cfg.default_branch, run.id)) as project:
        return flow.review_plan(project, run, step, cfg.root, chosen)
