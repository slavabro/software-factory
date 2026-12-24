"""Lenses: which reviewers a change or a design calls for. Standard library only.

The delivery flow reviews a design and a diff with fresh-context reviewers: the factory's general ones (sdlc/lenses.toml) and
the project's own (`[[lens]]` in .factory.toml; one of the same `name` replaces fields of the shipped one, `enabled = false`
switches it off). Which of them a change calls for is matching, so it is code that answers it, once and the same for every
run, and a skill reads the answer instead of re-judging a table in prose:

    factory lenses --changed [--base BRANCH]   the lenses the branch's diff against BRANCH (default branch) calls for
    factory lenses --design FILE               the lenses a design file calls for, by the paths and words it holds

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
              added: list[str] | None = None, guidance: Callable[[str], str] = lambda skill: "") -> dict[str, Any]:
    """The lenses of `mode` the input calls for, each with its reason; `None` for an input means it could not be had, and
    a lens that needs it runs (`complete` is then false)."""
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
        words, lines = mode == "design", mode == "code"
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
    return {"mode": mode, "complete": complete, "lenses": called, "skipped": skipped}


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


# ---- what the review gate says its lenses reported ----------------------------------------------------------------

GATE_BLOCK = "review-gate.md"  # the review gate's block, kept by the flow's gate step (review-code's step 7b)
_VERDICT = re.compile(r"\b(?:no findings|\d+ findings?(?: \([^)]*\))?)", re.I)
_LISTED = re.compile(r"-\s+`?([A-Za-z0-9][\w.-]*)`?(.*)")


def reports(block: str) -> dict[str, str]:
    """The lenses a review block lists under `**Lenses:**`, in order, each with its verdict as the line says it
    (`no findings`, `2 findings (0 blocking, 1 major, 1 minor)`), or "" when the line says none: a lens that did not
    report. A block with no such list lists none."""
    found: dict[str, str] = {}
    lines = iter(block.splitlines())
    for line in lines:
        if line.strip().startswith("**Lenses:**"):
            break
    for line in lines:
        if not line.startswith("- "):
            if line.startswith((" ", "\t")) and line.strip():
                continue  # a listed line wrapped onto the next
            break
        if (named := _LISTED.match(line)) is not None:
            verdict = _VERDICT.search(named.group(2))
            found[named.group(1)] = verdict.group(0) if verdict else ""
    return found


def unreported(block: str, chosen: list[str]) -> list[str]:
    """The lenses with no report: listed with no verdict, then chosen and not listed, each once."""
    listed = reports(block)
    return list(dict.fromkeys([*(n for n, v in listed.items() if not v), *(n for n in chosen if n not in listed)]))


def chosen(cfg: config_mod.Config, root: Path) -> list[str]:
    """The lenses the branch in `root` calls for against the default branch, as `factory lenses --changed` gives them to
    the review gate: what its block must report on."""
    found = diff(root, cfg.default_branch)
    paths, added = found if found is not None else (None, None)
    return [lens["name"] for lens in calls_for(cfg, "code", paths=paths, added=added)["lenses"]]


_MUST = re.compile(r"#{2,}\s+Must change\b", re.I)
_FIXED = re.compile(r"\bfixed in\b", re.I)
_REREAD = re.compile(r"\bre-read\b[^:\n]*:\s*resolved\b", re.I)
_FINDING = re.compile(r"-\s+\*\*\[([^\]]+)\]\*\*(?:\s*\([^)]*\))?\s*(`[^`]*`)?")


def bar_fixes(block: str) -> dict[str, bool]:
    """The findings at the bar a review block says were fixed (its `### Must change` items that say `fixed in`), each
    as `[lens, severity] `place``, with whether the lens that raised it read the fix again and found it resolved (the
    item says `re-read: resolved`). A fix the re-read found wrong is `unresolved`, so it is no fix here."""
    found: dict[str, bool] = {}
    items: list[list[str]] = []
    inside = False
    for line in block.splitlines():
        if line.startswith("#"):
            inside = bool(_MUST.match(line))
            continue
        if not inside:
            continue
        if line.startswith("- "):
            items.append([line])
        elif items and line.startswith((" ", "\t")) and line.strip():
            items[-1].append(line)
        elif line.strip():
            items.append([])  # a paragraph ends the item before it
    for item in filter(None, items):
        text = " ".join(part.strip() for part in item)
        if not _FIXED.search(text) or re.search(r"\bunresolved\b", text, re.I):
            continue
        named = _FINDING.match(item[0])
        name = " ".join(p for p in (f"[{named.group(1)}]", named.group(2) or "") if p) if named else item[0][2:62]
        found[name] = bool(_REREAD.search(text))
    return found


def unread(block: str) -> str:
    """What a block says of fixes at the bar no lens read again, in words ("" when every one was): (`bar_fixes`)."""
    fixes = bar_fixes(block)
    missed = [name for name, read in fixes.items() if not read]
    return f"{len(missed)} of {len(fixes)} fixes at the bar not re-read ({'; '.join(missed)})" if missed else ""


def gate_problem(block: str, chose: list[str]) -> str:
    """Why a review block does not keep the gate's contract, "" when it does: every lens it chose (`chose`, and every
    one it lists) reported, with its verdict, and the lens that raised each finding at the bar read its fix again
    (`bar_fixes`). A gate that ran no lens has not reviewed, whatever else it says; a fix no lens read is unreviewed."""
    listed, missing = reports(block), unreported(block, chose)
    found = []
    if missing and not any(listed.values()):
        found.append(f"no lens reported ({', '.join(missing)} {'has' if len(missing) == 1 else 'have'} no report)")
    elif missing:
        total = len(dict.fromkeys([*listed, *chose]))
        found.append(f"{len(missing)} of {total} lenses gave no report: no report from {', '.join(missing)}")
    if said := unread(block):
        found.append(said)
    return "; ".join(found)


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
    ap.add_argument("--base", default=cfg.default_branch, help="the branch the diff is against (default: the default branch)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    guidance = guidance_for(cfg)
    if args.design:
        if not args.design.is_file():
            out(f"factory lenses: no design file {args.design}")
            return 1
        text = args.design.read_text()
        found = calls_for(cfg, "design", paths=named_paths(text), text=text, guidance=guidance)
    else:
        got = diff(cfg.root, args.base)
        found = (calls_for(cfg, "code", paths=got[0], added=got[1], guidance=guidance) if got
                 else calls_for(cfg, "code", guidance=guidance))
    if args.json:
        out(json.dumps(found, indent=2))
        return 0
    for lens in found["lenses"]:
        out(f"runs     {lens['name']} ({lens['skill']}): {lens['why']}")
    for lens in found["skipped"]:
        out(f"skipped  {lens['name']}: {lens['why']}")
    if not found["complete"]:
        out("incomplete: what the change touches could not be fully known, so the reviewers that need it run")
    return 0
