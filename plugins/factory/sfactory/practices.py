"""Practices: best practice written once, read by builders and reviewers alike (docs/designs/practice-rules.md). Standard library only.

A practice is an Agent Skill (the open SKILL.md format, so any agent tool can load it) with the factory's triggers beside it:

    practice-<name>/SKILL.md              name, description; body: `## Digest` (one rule per line, with its id) and `## Why and how`
    practice-<name>/references/checks.md  `## Design checks` and `## Signs in a diff`, read by the reviewing lens
    practice-<name>/practice.toml         markers (does the repository use it), mode, when / when_text / when_added, version,
                                          reviewed, fixed (rule ids a project may not waive)

The factory ships the general ones (`plugins/factory/skills/`); a project adds to one with an addendum
(`<sdlc dir>/practices/<name>.md`) and writes an area only it has as a folder of the same layout
(`<sdlc dir>/practices/<name>/`). Which apply is read from the repository, which a change calls for is a lens
(`lenses.effective` derives one per applicable practice), and a project disagrees by a waiver of one rule's id.

    factory practices                         every practice: where from, whether it applies here and why
    factory practices show NAME [--digest]    the practice, then the project's addendum and its waivers
    factory practices --applicable [--design FILE | --changed [--base BRANCH]] [--digest]
"""

from __future__ import annotations

import json
import re
import subprocess
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

from . import config as config_mod
from . import manifests
from .config import glob_match

SKILLS_DIR = Path(__file__).resolve().parents[1] / "skills"
RULES_DIR = Path(__file__).resolve().parents[1] / "rules"  # the rules every system the factory builds follows
PREFIX = "practice-"  # a shipped practice's skill folder: practice-<name>
SECTIONS = ("Digest", "Why and how")  # in SKILL.md
CHECKS = ("Design checks", "Signs in a diff")  # in references/checks.md
KEYS = {"markers", "mode", "when", "when_text", "when_added", "version", "reviewed", "fixed", "bar_habit"}
NAME = re.compile(r"[a-z][a-z0-9-]*")
# source: the Agent Skills specification (agentskills.io/specification), `description`: "Max 1024 characters"
MAX_DESCRIPTION = 1024


@dataclass(frozen=True)
class Limits:
    """How much a shipped practice may hold: what a builder and a reviewer read on every step a practice applies to.
    A project's own practice is its own to size."""

    # A practice's length trades what a reader keeps against what it covers (its fixture tests whether the text earns
    # its lines).
    # chosen: no fact gives the length: the factory's authors choose it
    lines: int = 160
    # The digest is what a builder reads before every step; how many rules it holds trades coverage against attention.
    # chosen: no fact gives it: the factory's authors choose it
    digest: int = 15


LIMITS = Limits()
ADDENDUM_HEADING = "In this project"
FENCE = "```"


@dataclass
class Waiver:
    rule: str
    reason: str


@dataclass
class Practice:
    name: str
    description: str
    markers: list[str]
    mode: str
    when: list[str]
    when_text: list[str]
    when_added: list[str]
    version: str
    reviewed: str
    fixed: list[str]
    sections: dict[str, str]  # SKILL.md's and checks.md's sections by heading
    lines: int
    source: str  # "factory" or "project"
    path: str
    addendum: str = ""  # the project's, under "In this project"
    waivers: list[Waiver] = field(default_factory=list)
    bar_habit: bool = False  # its lens judges the person's reasons for sending work back (`bar_habit_owner`)

    @property
    def digest(self) -> list[tuple[str, str]]:
        """(rule id, the rule) for each line of the Digest section: `- <id>: <rule>`."""
        out = []
        for line in self.sections.get("Digest", "").splitlines():
            m = re.match(r"-\s+([a-z][a-z0-9-]*\.[a-z][a-z0-9-]*):\s*(.+)", line.strip())
            if m:
                out.append((m.group(1), m.group(2).strip()))
        return out


def split_sections(body: str) -> dict[str, str]:
    out: dict[str, list[str]] = {}
    current = ""
    for line in body.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            out[current] = []
        elif current:
            out[current].append(line)
    return {k: "\n".join(v).strip("\n") for k, v in out.items()}


def load_dir(read: Callable[[str], str | None], dirname: str, source: str, where: str) -> tuple[Practice | None, list[str]]:
    """A practice from its folder, `read(relative path)` giving a file's text or None: the practice and what is wrong with it."""
    from skillcheck import frontmatter

    problems: list[str] = []
    skill = read("SKILL.md")
    if skill is None:
        return None, [f"{where}: no SKILL.md"]
    fm = frontmatter.parse(skill)
    if not fm.present or fm.error:
        return None, [f"{where}/SKILL.md: {fm.error or 'no frontmatter'}"]
    name = dirname.removeprefix(PREFIX) if source == "factory" else dirname
    if not NAME.fullmatch(name):
        return None, [f"{where}: a practice's name is an id (lower case, digits, dashes)"]
    skill_name = str(fm.data.get("name", ""))
    if skill_name != (f"{PREFIX}{name}" if source == "factory" else name):
        problems.append(f"{where}/SKILL.md: `name` is `{skill_name}`: it is the folder's name")
    description = str(fm.data.get("description", "")).strip()
    if not description or len(description) > MAX_DESCRIPTION:
        problems.append(f"{where}/SKILL.md: `description` is one to {MAX_DESCRIPTION} characters: what the practice covers and when an agent should read it")
    elif source == "factory":
        # a description is listed in every session that loads the skill: third person, and it says when; its length
        # counts toward the whole listing, which skillcheck holds to its budget (SC019)
        if not re.search(r"\bUse (when|before|after)\b", description):
            problems.append(f"{where}/SKILL.md: `description` says when to read it (`Use when ...`)")
        if re.search(r"\b(I|you|your|my|we)\b", description, re.I):
            problems.append(f"{where}/SKILL.md: `description` is third person (no I, you, we)")
    raw = read("practice.toml")
    meta: dict[str, Any] = {}
    if raw is None:
        problems.append(f"{where}: no practice.toml")
    else:
        try:
            meta = tomllib.loads(raw)
        except tomllib.TOMLDecodeError as e:
            problems.append(f"{where}/practice.toml: not valid TOML ({e})")
    problems += [f"{where}/practice.toml: unknown key `{k}` (known: {', '.join(sorted(KEYS))})" for k in sorted(set(meta) - KEYS)]
    for key in ("version", "reviewed"):
        if not isinstance(meta.get(key), str) or not str(meta.get(key)).strip():
            problems.append(f"{where}/practice.toml: `{key}` is text")
    if meta.get("mode", "both") not in config_mod.LENS_MODES:
        problems.append(f"{where}/practice.toml: `mode` is one of {', '.join(config_mod.LENS_MODES)}")
    if not isinstance(meta.get("bar_habit", False), bool):
        problems.append(f"{where}/practice.toml: `bar_habit` is true or false")
    for key in ("markers", "when", "when_text", "when_added", "fixed"):
        value = meta.get(key, [])
        if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
            problems.append(f"{where}/practice.toml: `{key}` is a list of text")
    lens_like = {"name": name, **{k: meta[k] for k in ("mode", "when", "when_text", "when_added") if k in meta}}
    problems += [f"{where}/practice.toml: {p}" for p in config_mod.lens_problems(1, lens_like)]
    for marker in meta.get("markers", []) if isinstance(meta.get("markers"), list) else []:
        if (why := marker_problem(str(marker))):
            problems.append(f"{where}/practice.toml: marker `{marker}`: {why}")
    body = "\n".join(skill.splitlines()[fm.body_start - 1:])
    sections = split_sections(body)
    checks = read("references/checks.md") or ""
    sections.update(split_sections(checks))
    if source == "factory":  # a shipped practice has all of it; a project's own needs what it uses
        problems += [f"{where}/SKILL.md: no `## {s}` section" for s in SECTIONS if s not in sections]
        problems += [f"{where}/references/checks.md: no `## {s}` section" for s in CHECKS if s not in sections]
    lines = len(skill.splitlines()) + len(checks.splitlines())
    if source == "factory" and lines > LIMITS.lines:
        problems.append(f"{where}: {lines} lines, over the {LIMITS.lines} a practice may have (cut what a reader already knows, or split it)")
    probe = Practice(name, description, [], "both", [], [], [], "", "", [], sections, lines, source, where)
    ids = [r for r, _ in probe.digest]
    if source == "factory" and len(ids) > LIMITS.digest:
        problems.append(f"{where}/SKILL.md: the digest has {len(ids)} rules, over the {LIMITS.digest} a builder reads")
    problems += [f"{where}/SKILL.md: rule id `{r}` should start with `{name}.`" for r in ids if r.split(".")[0] != name]
    problems += [f"{where}/SKILL.md: rule id `{r}` is used twice" for r in sorted({i for i in ids if ids.count(i) > 1})]
    problems += [f"{where}/practice.toml: `fixed` names `{r}`, which the digest does not have" for r in meta.get("fixed", []) if r not in ids]
    practice = Practice(name, description, list(meta.get("markers", [])), str(meta.get("mode", "both")), list(meta.get("when", [])),
                        list(meta.get("when_text", [])), list(meta.get("when_added", [])), str(meta.get("version", "")),
                        str(meta.get("reviewed", "")), list(meta.get("fixed", [])), sections, lines, source, where,
                        bar_habit=meta.get("bar_habit") is True)
    return practice, problems


def shipped() -> dict[str, Practice]:
    """The factory's practices by name, checked: the factory is broken when one is not."""
    found: dict[str, Practice] = {}
    for folder in sorted(SKILLS_DIR.glob(f"{PREFIX}*/")):
        def read(rel: str, folder: Path = folder) -> str | None:
            f = folder / rel
            return f.read_text() if f.is_file() else None
        practice, problems = load_dir(read, folder.name, "factory", f"skills/{folder.name}")
        if problems:
            raise ValueError("; ".join(problems))
        if practice:
            found[practice.name] = practice
    return found


# ---- the project's side: addenda and its own practices, as the default branch has them ---------------------------------

def _git(root: Path, *args: str) -> str | None:
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, errors="replace")
    return done.stdout if done.returncode == 0 else None


def default_ref(cfg: config_mod.Config) -> str:
    ref = f"origin/{cfg.default_branch}"
    return ref if _git(cfg.root, "rev-parse", "--verify", "-q", ref) is not None else ""


def project_files(cfg: config_mod.Config) -> dict[str, str]:
    """Every file under `<sdlc dir>/practices/` by path relative to it, as the default branch has them (the work tree when there is
    none): a branch cannot hand its reviewers its own weaker rule."""
    folder = f"{cfg.sdlc.dir}/practices"
    ref = default_ref(cfg)
    if ref:
        listed = (_git(cfg.root, "ls-tree", "-r", "-z", "--name-only", ref, f"{folder}/") or "").split("\0")
        return {p.removeprefix(f"{folder}/"): text for p in listed if p.endswith((".md", ".toml"))
                if (text := _git(cfg.root, "show", f"{ref}:{p}")) is not None}
    root = cfg.root / folder
    return {str(p.relative_to(root)): p.read_text() for p in sorted(root.rglob("*")) if p.is_file() and p.suffix in (".md", ".toml")} if root.is_dir() else {}


WAIVE = re.compile(r"^\s*(?:[-*]\s+)?waive:\s*([a-z][a-z0-9-]*\.[a-z][a-z0-9-]*)\s*(?:[\u2014\u2013-]+\s*(.+))?$")


def waivers_of(text: str) -> list[Waiver]:
    return [Waiver(m.group(1), (m.group(2) or "").strip()) for line in text.splitlines() if (m := WAIVE.match(line))]


def all_practices(cfg: config_mod.Config) -> tuple[dict[str, Practice], list[str]]:
    """Every practice of this project: the factory's (each with the project's addendum of its name) and the project's own, with
    what is wrong in the project's files. Read once per config (a run of the CLI)."""
    cached = getattr(cfg, "_practices", None)
    if cached is None:
        cached = _load(cfg)
        cfg._practices = cached  # type: ignore[attr-defined]
    return cached


def _load(cfg: config_mod.Config) -> tuple[dict[str, Practice], list[str]]:
    found = {name: replace(p) for name, p in shipped().items()}
    problems: list[str] = []
    files = project_files(cfg)
    base = f"{cfg.sdlc.dir}/practices"
    for rel, text in files.items():  # a file `<name>.md` is an addendum
        if "/" in rel or not rel.endswith(".md"):
            continue
        stem = rel.removesuffix(".md")
        if stem in found:
            practice = found[stem]
            practice.addendum = text.strip()
            practice.waivers = waivers_of(text)
            problems += addendum_problems(cfg, practice, text, f"{base}/{rel}")
        else:
            problems.append(f"{base}/{rel}: an addendum to `{stem}`, which is no practice (known: {', '.join(sorted(found)) or 'none'}); "
                            "a practice of this project's own is a folder with a SKILL.md")
    from . import lenses  # lazily: lenses imports this module

    taken = {t["name"] for t in lenses.shipped()}
    for dirname in sorted({rel.split("/")[0] for rel in files if "/" in rel}):  # a folder is the project's own practice
        def read(rel: str, dirname: str = dirname) -> str | None:
            return files.get(f"{dirname}/{rel}")
        own, bad = load_dir(read, dirname, "project", f"{base}/{dirname}")
        problems += bad
        if own and own.name in taken:
            problems.append(f"{base}/{dirname}: `{own.name}` is the name of one of the factory's reviewers; name this practice differently")
        elif own and own.name in found:
            problems.append(f"{base}/{dirname}: `{own.name}` is a factory practice: add to it with `{own.name}.md`, or name this one differently")
        elif own:
            found[own.name] = own
    return found, problems


def addendum_problems(cfg: config_mod.Config, practice: Practice, text: str, path: str) -> list[str]:
    """What is wrong with a project's addendum to a shipped practice: too long, a code fence, a waiver of a rule that is not there
    or may not be waived, a paragraph that is the shipped one word for word."""
    found = []
    limit = cfg.practices.addendum_lines
    lines = len([ln for ln in text.splitlines() if ln.strip()])
    if lines > limit:
        found.append(f"{path}: {lines} lines, over the {limit} an addendum may have: an area only this project has is a practice of "
                     "its own (a folder, another name)")
    if FENCE in text:
        found.append(f"{path}: an addendum holds rules and pointers, not code: no ``` fence")
    ids = {r for r, _ in practice.digest}
    for waiver in practice.waivers:
        if waiver.rule not in ids:
            found.append(f"{path}: waiver for `{waiver.rule}`, which `{practice.name}` no longer has: delete it")
        elif waiver.rule in practice.fixed:
            found.append(f"{path}: `{waiver.rule}` is a rule the factory does not let a project waive")
        elif not waiver.reason:
            found.append(f"{path}: the waiver of `{waiver.rule}` gives no reason")
    for line in text.splitlines():
        if re.match(r"\s*(?:[-*]\s+)?waive\b", line) and not WAIVE.match(line):
            found.append(f"{path}: `{line.strip()[:60]}` is not a waiver (one per line: `waive: <rule id> \u2014 <reason>`), so it relaxes nothing")
    # copying, not paraphrase: a line (or a paragraph) of the addendum that is a line of the practice word for word
    shipped_lines = {_norm(re.sub(r"^\s*[-*]\s+(?:[a-z0-9-]+\.[a-z0-9-]+:\s*)?", "", ln)) for body in practice.sections.values()
                     for ln in body.splitlines()}
    for line in text.splitlines():
        plain = _norm(re.sub(r"^\s*(?:[-*]\s+)?(?:[a-z0-9-]+\.[a-z0-9-]+:\s*)?", "", line))
        if len(plain.split()) >= 6 and plain in shipped_lines:
            found.append(f"{path}: `{line.strip()[:60]}...` is the factory's rule word for word: delete it (it is already read)")
    return found


RULE_HEADING = re.compile(r"^## (\d+)\. (.+)$")


def factory_rules() -> dict[str, Any]:
    """The factory's rules files (`factory rules`), each rule by its number, title and text: what the faces show.
    A project adds to them in its own rules and practices and never relaxes them, so no face of a project changes them."""
    files = []
    for path in sorted(RULES_DIR.glob("*.md")):
        lines = path.read_text().splitlines()
        rules: list[dict[str, str]] = []
        for line in lines:
            if m := RULE_HEADING.match(line):
                rules.append({"number": m.group(1), "title": m.group(2).strip(), "text": ""})
            elif rules:
                rules[-1]["text"] += line + "\n"
        for rule in rules:
            rule["text"] = rule["text"].strip()
        title = next((ln[2:].strip() for ln in lines if ln.startswith("# ")), path.stem)
        files.append({"name": path.stem, "title": title, "rules": rules})
    return {"files": files, "changes": "by a PR to the factory (plugins/factory/rules): every project follows them, "
                                       "so no project changes them"}


class PracticeError(ValueError):
    """An addendum that can't be written: no such practice, or what `addendum_problems` says is wrong with it."""


def addendum_file(cfg: config_mod.Config, name: str) -> str:
    return f"{cfg.sdlc.dir}/practices/{name}.md"


def shown(cfg: config_mod.Config) -> dict[str, Any]:
    """Every practice of the project as the faces show it (CLAUDE.md rule 12): whether it applies and why, each rule
    with whether the factory fixes it and the project's waiver of it, the addendum and its file, and whether the
    addendum is changed from a face (a project's own practice is a folder of the repo, changed there)."""
    found, problems = all_practices(cfg)
    out = []
    for practice, applies, why in applicability(cfg, found):
        waived = {w.rule: w.reason or "(no reason)" for w in practice.waivers}
        out.append({"name": practice.name, "description": practice.description, "source": practice.source,
                    "version": practice.version, "reviewed": practice.reviewed, "mode": practice.mode,
                    "applies": applies, "why": why, "file": addendum_file(cfg, practice.name),
                    "rules": [{"id": r, "rule": text, "fixed": r in practice.fixed, "waived": waived.get(r, "")}
                              for r, text in practice.digest],
                    "addendum": practice.addendum, "changeable": practice.source == "factory"})
    return {"practices": out, "problems": problems, "addendum_lines": cfg.practices.addendum_lines}


def addendum_change(cfg: config_mod.Config, name: str, text: str) -> tuple[str, str]:
    """(the addendum's file, its new text; "" takes it out) for a factory practice, checked as every run's reader
    checks it (`addendum_problems`): PracticeError says what is wrong, before anything is written."""
    found, _ = all_practices(cfg)
    practice = found.get(name)
    if practice is None or practice.source != "factory":
        known = ", ".join(sorted(n for n, p in found.items() if p.source == "factory")) or "none"
        raise PracticeError(f"no practice `{name}` of the factory's to add to (known: {known}); a project's own "
                            "practice is a folder of the repo, changed there")
    rel = addendum_file(cfg, name)
    text = text.strip() and text.rstrip() + "\n"
    if text:
        candidate = replace(practice, addendum=text.strip(), waivers=waivers_of(text))
        if wrong := addendum_problems(cfg, candidate, text, rel):
            raise PracticeError("; ".join(wrong))
    return rel, text


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", text.lower()).split())


def text_of(practice: Practice, digest: bool = False) -> str:
    """What a reader is given: the digest (a builder), or the whole practice then the project's addendum and its standing waivers."""
    head = [f"# {practice.name} (v{practice.version}): {practice.description}"]
    if digest:
        head += [f"- {rule}: {text}" for rule, text in practice.digest]
        return "\n".join(head)
    head += [f"\n## {s}\n{practice.sections[s]}" for s in (*SECTIONS, *CHECKS) if s in practice.sections]
    if practice.addendum:
        prose = "\n".join(ln for ln in practice.addendum.splitlines() if not re.match(r"\s*(?:[-*]\s+)?waive\b", ln)).strip()
        head += [f"\n## {ADDENDUM_HEADING}", "Facts and rules of this project, added to the above. They add; they relax nothing.", prose]
        valid = [w for w in practice.waivers if w.rule in {r for r, _ in practice.digest} and w.rule not in practice.fixed and w.reason]
        if valid:
            head += ["\n### Standing waivers", "Only these relax a rule, and only that rule:"]
            head += [f"- {w.rule}: waived, because {w.reason}" for w in valid]
    return "\n".join(head)


# ---- markers: does the repository use what the practice is about ---------------------------------------------------

def _pip_name(spec: str) -> str:
    m = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", spec.split("@")[0].split(";")[0])
    return re.sub(r"[-_.]+", "-", m.group(1)).lower() if m else ""


def _requirements(text: str) -> set[str]:
    names = set()
    for raw in text.splitlines():
        line = raw.split(" #")[0].strip()
        if not line or line.startswith(("#", "-r", "-c", "-e", "--", "git+", "http://", "https://")):
            if "#egg=" in line:
                names.add(_pip_name(line.split("#egg=")[1]))
            continue
        if name := _pip_name(line):
            names.add(name)
    return names


def _pyproject(text: str) -> set[str]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return set()
    def table(value: Any) -> dict:
        return value if isinstance(value, dict) else {}

    def specs_of(value: Any) -> list[str]:
        return [x for x in value if isinstance(x, str)] if isinstance(value, list) else []

    project = table(data.get("project"))
    specs = specs_of(project.get("dependencies"))
    for group in table(project.get("optional-dependencies")).values():
        specs += specs_of(group)
    for group in table(data.get("dependency-groups")).values():
        specs += specs_of(group)
    specs += specs_of(table(table(data.get("tool")).get("uv")).get("dev-dependencies"))
    names = {_pip_name(x) for x in specs}
    poetry = table(table(data.get("tool")).get("poetry"))
    for deps in (poetry.get("dependencies"), poetry.get("dev-dependencies"),
                 *(table(g).get("dependencies") for g in table(poetry.get("group")).values())):
        names |= {re.sub(r"[-_.]+", "-", k).lower() for k in table(deps)}
    return names - {"", "python"}


def _pipfile(text: str) -> set[str]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return set()
    return {re.sub(r"[-_.]+", "-", k).lower() for t in ("packages", "dev-packages")
            for k in (data.get(t) if isinstance(data.get(t), dict) else {})}


def _package_json(text: str) -> set[str]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return set()
    if not isinstance(data, dict):
        return set()
    return {k.lower() for table in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies")
            for k in (data.get(table) if isinstance(data.get(table), dict) else {})}


def _go_mod(text: str) -> set[str]:
    names = set()
    inside = False
    for line in text.splitlines():
        line = line.split("//")[0].strip()
        if line.startswith("require ("):
            inside = True
        elif inside and line == ")":
            inside = False
        elif inside and line:
            names.add(line.split()[0].lower())
        elif line.startswith("require ") and len(line.split()) > 1:
            names.add(line.split()[1].lower())
    return names


def _cargo(text: str) -> set[str]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return set()
    def table(value: Any) -> dict:
        return value if isinstance(value, dict) else {}

    tables = [table(data.get(t)) for t in ("dependencies", "dev-dependencies", "build-dependencies")]
    tables.append(table(table(data.get("workspace")).get("dependencies")))
    for target in table(data.get("target")).values():
        tables += [table(table(target).get(t)) for t in ("dependencies", "dev-dependencies", "build-dependencies")]
    return {k.lower() for t in tables for k in t}


def _gemfile(text: str) -> set[str]:
    return {m.group(1).lower() for m in re.finditer(r"""^\s*gem\s+['"]([^'"]+)['"]""", text, re.M)}


# ecosystem -> (the manifests it reads, how a name is read from one): one place, data
# (ecosystem, is this path one of its manifests, how its names are read). setup.py and setup.cfg are code, not data: not read.
MANIFESTS: list[tuple[str, Callable[[str], bool], Callable[[str], set[str]]]] = [
    ("pip", manifests.is_requirements_file, _requirements),
    ("pip", lambda p: p.rsplit("/", 1)[-1] == "pyproject.toml", _pyproject),
    ("pip", lambda p: p.rsplit("/", 1)[-1] == "Pipfile", _pipfile),
    ("npm", lambda p: p.rsplit("/", 1)[-1] == "package.json", _package_json),
    ("go", lambda p: p.rsplit("/", 1)[-1] == "go.mod", _go_mod),
    ("cargo", lambda p: p.rsplit("/", 1)[-1] == "Cargo.toml", _cargo),
    ("gem", lambda p: p.rsplit("/", 1)[-1] == "Gemfile", _gemfile),
]
KNOWN_ECOSYSTEMS = {"pip", "npm", "go", "cargo", "gem"}
MARKER_KINDS = ("dep", "file", "content")


def marker_problem(marker: str) -> str:
    """Why a marker is not one, "" when it is: `dep:<ecosystem>:<name>`, `file:<glob>`, `content:<glob>:<regex>`."""
    kind, _, rest = marker.partition(":")
    if kind not in MARKER_KINDS or not rest:
        return f"is `dep:<ecosystem>:<name>`, `file:<glob>` or `content:<glob>:<regex>`"
    if kind == "dep":
        eco, _, name = rest.partition(":")
        if eco not in KNOWN_ECOSYSTEMS or not name:
            return f"names an ecosystem ({', '.join(sorted(KNOWN_ECOSYSTEMS))}) and a dependency"
    if kind == "content":
        glob, _, rx = rest.partition(":")
        try:
            re.compile(rx)
        except re.error as e:
            return f"has a regular expression that does not compile ({e})"
        if not glob or not rx:
            return "is `content:<glob>:<regex>`"
    return ""


class Repo:
    """The files a marker looks at, as the default branch has them and as the work tree does (a branch that adds a dependency gets
    its practice, one that removes it does not escape it). Read lazily, once."""

    def __init__(self, cfg: config_mod.Config):
        self.cfg = cfg
        self.ref = default_ref(cfg)
        self._paths: list[str] | None = None
        self._deps: dict[str, set[str]] | None = None
        self._reads: dict[tuple[str, bool], str] = {}

    @property
    def paths(self) -> list[str]:
        if self._paths is None:
            listed = _git(self.cfg.root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
            found = set((listed or "").split("\0"))
            if listed is None:  # not a git work tree: walk it
                skip = {".git", "node_modules", ".venv", "venv", "__pycache__"}
                found = {str(p.relative_to(self.cfg.root)) for p in self.cfg.root.rglob("*")
                         if p.is_file() and not skip & set(p.relative_to(self.cfg.root).parts)}
            if self.ref:
                found |= set((_git(self.cfg.root, "ls-tree", "-r", "-z", "--name-only", self.ref) or "").split("\0"))
            self._paths = sorted(p for p in found if p)
        return self._paths

    def read(self, path: str, at_default: bool) -> str:
        key = (path, at_default)
        if key not in self._reads:
            if at_default and self.ref:
                text = _git(self.cfg.root, "show", f"{self.ref}:{path}") or ""
            else:
                file = self.cfg.root / path
                try:
                    text = file.read_text(errors="replace") if file.is_file() else ""
                except OSError:
                    text = ""
            self._reads[key] = text
        return self._reads[key]

    def deps(self) -> dict[str, set[str]]:
        """{ecosystem: names} over every manifest, any depth, both sides. A manifest that cannot be read gives nothing: a branch's
        own broken file must not stop its review."""
        if self._deps is None:
            found: dict[str, set[str]] = {e: set() for e in KNOWN_ECOSYSTEMS}
            for path in self.paths:
                for eco, is_manifest, reader in MANIFESTS:
                    if is_manifest(path):
                        for side in (True, False):
                            try:
                                found[eco] |= reader(self.read(path, side))
                            except Exception:  # noqa: BLE001 — a parser meets a stranger's file
                                continue
            self._deps = found
        return self._deps

    def matching(self, glob: str, regex: str) -> bool:
        """Whether a tracked file matching `glob` holds `regex`, on either side: every matching file is read."""
        pattern = re.compile(regex)
        candidates = [p for p in self.paths if glob_match(p, glob)]
        return any(pattern.search(self.read(p, side)) for p in candidates for side in (True, False))


def marker_hit(repo: Repo, marker: str) -> bool:
    kind, _, rest = marker.partition(":")
    if kind == "dep":
        eco, _, name = rest.partition(":")
        name = re.sub(r"[-_.]+", "-", name).lower() if eco == "pip" else name.lower()
        have = repo.deps().get(eco, set())
        return name in have or (eco == "go" and any(h == name or h.startswith(name + "/") for h in have))
    if kind == "file":
        return any(glob_match(p, rest) for p in repo.paths)
    if kind == "content":
        glob, _, rx = rest.partition(":")
        return repo.matching(glob, rx)
    return False


def applicability(cfg: config_mod.Config, practices: dict[str, Practice] | None = None) -> list[tuple[Practice, bool, str]]:
    """Each practice, whether it applies to this repository, and why in words. A practice with no markers always applies; a project
    adopts one its markers cannot see with `[[lens]] name = "<practice>" enabled = true`, and drops one with `enabled = false`."""
    found = practices if practices is not None else all_practices(cfg)[0]
    repo = Repo(cfg)
    entries = {t["name"]: t for t in cfg.lenses}
    out = []
    for practice in found.values():
        own = entries.get(practice.name, {})
        if own.get("skill"):  # the project's own reviewer of that name: a new factory practice never breaks a project that has one
            out.append((practice, False, f"shadowed by this project's own `[[lens]] {practice.name}` (skill `{own['skill']}`); "
                                         "drop its `skill` to use the factory's practice"))
        elif own.get("enabled") is False:
            out.append((practice, False, "disabled here (`enabled = false`): improvements to it do not reach this project"))
        elif own.get("enabled") is True:
            out.append((practice, True, "adopted here (`enabled = true`)"))
        elif not practice.markers:
            out.append((practice, True, "applies to every project"))
        else:
            hit = next((m for m in practice.markers if marker_hit(repo, m)), "")
            out.append((practice, bool(hit), f"the repository has `{hit}`" if hit else
                        "none of its markers is in the repository: " + ", ".join(f"`{m}`" for m in practice.markers)))
    return out


def bar_habit_owner(cfg: config_mod.Config) -> Practice | None:
    """The practice whose lens judges the person's reasons for sending work back (its practice.toml says
    `bar_habit = true`): one, or None when none does or more than one does (`problems` says so)."""
    owners = [p for p in all_practices(cfg)[0].values() if p.bar_habit]
    return owners[0] if len(owners) == 1 else None


def problems(cfg: config_mod.Config) -> list[str]:
    """What `factory sdlc check` says about a project's practices: a file that is not one, an addendum that breaks its limits or
    waives what is not there. The factory's own practices are checked by its tests."""
    found, said = all_practices(cfg)
    if len(owners := sorted(p.name for p in found.values() if p.bar_habit)) > 1:
        said = [*said, f"the bar habit has one owner, and {', '.join(owners)} each say `bar_habit = true`: keep one"]
    return said


def lens_tables(cfg: config_mod.Config) -> tuple[set[str], list[dict[str, Any]]]:
    """(every practice name, a lens table for each practice that applies or that the project switched off): what
    `lenses.effective` adds after the factory's lenses, so a switched-off practice is still shown as skipped. A practice's triggers
    are its lens's; `practice` names what the reviewer reads."""
    cached = getattr(cfg, "_practice_lenses", None)
    if cached is None:
        found, _ = all_practices(cfg)
        off = {t["name"] for t in cfg.lenses if t.get("enabled") is False}
        tables = []
        for practice, applies, _why in applicability(cfg, found):
            if applies or practice.name in off:
                tables.append({"name": practice.name, "skill": "factory:lens-practice", "practice": practice.name, "mode": practice.mode,
                               "when": list(practice.when), "when_text": list(practice.when_text), "when_added": list(practice.when_added)})
        cached = (set(found), tables)
        cfg._practice_lenses = cached  # type: ignore[attr-defined]
    names, tables = cached
    return names, [dict(t, when=list(t["when"]), when_text=list(t["when_text"]), when_added=list(t["when_added"])) for t in tables]


def main(argv: list[str], cfg: config_mod.Config, out: Callable[[str], None] = print) -> int:
    import argparse

    from . import lenses

    ap = argparse.ArgumentParser(prog="factory practices", description=__doc__.split("\n\n")[0].strip().splitlines()[0])
    ap.add_argument("action", nargs="*", help="`show NAME` prints a practice; nothing lists them all")
    ap.add_argument("--applicable", action="store_true", help="the practices the work calls for (with --design or --changed), else those that apply here")
    ap.add_argument("--design", type=Path, help="a design file: the paths and words it holds")
    ap.add_argument("--changed", action="store_true", help="the branch's diff against --base")
    ap.add_argument("--base", default=cfg.default_branch)
    ap.add_argument("--digest", action="store_true", help="the one-line rules only (what a builder reads first)")
    args = ap.parse_intermixed_args(argv)
    found, bad = all_practices(cfg)
    if args.design and args.changed:
        out("factory practices: give --design or --changed, not both")
        return 1
    if args.action and args.action[0] != "show":
        out(f"factory practices: unknown action `{args.action[0]}` (`show NAME`, or no action to list)")
        return 1
    if args.action[:1] == ["show"]:
        name = args.action[1] if len(args.action) > 1 else ""
        if name not in found:
            out(f"factory practices: no practice `{name}` (known: {', '.join(sorted(found))})")
            return 1
        out(text_of(found[name], args.digest))
        return 0
    if args.applicable:
        if args.design:
            if not args.design.is_file():
                out(f"factory practices: no design file {args.design}")
                return 1
            text = args.design.read_text()
            called = lenses.for_design(cfg, text)  # the same lenses the design review runs
        elif args.changed:
            got = lenses.diff(cfg.root, args.base, work_tree=True)  # a builder's edits are not committed yet
            called = lenses.calls_for(cfg, "code", paths=got[0], added=got[1]) if got else lenses.calls_for(cfg, "code")
        else:
            called = {"lenses": [{"practice": p.name, "why": why} for p, ok, why in applicability(cfg, found) if ok]}
        names = [entry["practice"] for entry in called["lenses"] if entry.get("practice")]
        for name in names:
            out(text_of(found[name], args.digest))
        if not names:
            out("no practice applies")
        return 0
    for practice, applies, why in applicability(cfg, found):
        out(f"{'applies ' if applies else 'not here'}  {practice.name} v{practice.version} ({practice.source}"
            f"{', with an addendum' if practice.addendum else ''}): {why}")
    for problem in bad:
        out(f"problem   {problem}")
    return 0
