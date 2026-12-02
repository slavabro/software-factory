"""Document templates (D-31, docs/designs/outputs.md section 4): what a document must contain, never where it lives.

A template is a Markdown file:
- the paragraph before the first section says what it is for;
- each heading below the title (`##` or deeper) is a section to answer, with guidance under it;
- `(optional)` in a heading marks a section that may be "Not applicable: why";
- `- [ ]` lines are boxes for the person who decides.

The factory ships defaults in `plugins/factory/templates/<name>.md`. A project overrides one by name, or adds its own, in
`<sdlc dir>/templates/<name>.md` (`.factory/templates/`). A name resolves to the project's file first, then the
factory's. An override starts with a marker naming the factory file's hash it was copied from, so a page can say when
the factory's version has changed since.

    available(project_dir) -> {name: Template}     every template, each with whose file is used
    resolve(project_dir, name) -> Template | None
    override_text(name) -> str                      the factory's file with the marker, for a project to commit
    check(template, text) -> list[str]              each section a document leaves unanswered
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

FACTORY_TEMPLATES = Path(__file__).resolve().parents[1] / "templates"
NAME = re.compile(r"[a-z][a-z0-9-]*")
MARKER = re.compile(r"\A<!-- factory template: ([a-z][a-z0-9-]*) sha256:([0-9a-f]{12}) -->\n?")
HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
OPTIONAL = re.compile(r"\s*\(optional\)\s*", re.I)
BOX = re.compile(r"^\s*[-*]\s+\[ \]\s+(.+?)\s*$")
NOT_APPLICABLE = re.compile(r"\Anot applicable\b\s*[:—–-]?\s*(.*)", re.I | re.S)
COMMENT = re.compile(r"<!--.*?-->", re.S)


@dataclass(frozen=True)
class Section:
    title: str
    guidance: str
    optional: bool


@dataclass(frozen=True)
class Template:
    name: str
    path: Path
    source: str  # factory · overridden (a project's file with the factory's name) · project (the project's own)
    purpose: str
    sections: tuple[Section, ...]
    boxes: tuple[str, ...]
    text: str  # the file, without the override marker
    copied: str = ""  # an override: the factory file's hash it was copied from
    factory_changed: bool = False  # an override whose factory file has changed since it was copied
    problems: tuple[str, ...] = field(default=())


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def parse(name: str, path: Path, text: str, source: str) -> Template:
    copied = ""
    if found := MARKER.match(text):
        copied, text = found.group(2), text[found.end():]
    purpose_lines: list[str] = []
    sections: list[Section] = []
    boxes: list[str] = []
    current: tuple[str, bool] | None = None
    body: list[str] = []
    started = False

    def close() -> None:
        if current is not None:
            sections.append(Section(current[0], "\n".join(body).strip(), current[1]))

    for line in text.splitlines():
        if box := BOX.match(line):
            boxes.append(box.group(1))
        heading = HEADING.match(line)
        if heading and len(heading.group(1)) >= 2:
            close()
            title = heading.group(2)
            current, body, started = (OPTIONAL.sub(" ", title).strip(), bool(OPTIONAL.search(title))), [], True
            continue
        if heading:  # the title
            continue
        if started:
            body.append(line)
        else:
            purpose_lines.append(line)
    close()
    purpose = " ".join(" ".join(purpose_lines).split())
    problems = []
    if not sections:
        problems.append("it has no sections (## headings)")
    if not purpose:
        problems.append("it doesn't say what it is for (a paragraph before the first section)")
    return Template(name, path, source, purpose, tuple(sections), tuple(boxes), text, copied,
                    problems=tuple(problems))


def _read(name: str, path: Path, source: str) -> Template:
    return parse(name, path, path.read_text(), source)


def factory_templates() -> dict[str, Path]:
    return {p.stem: p for p in sorted(FACTORY_TEMPLATES.glob("*.md")) if NAME.fullmatch(p.stem)}


def project_folder(project_dir: Path) -> Path:
    return project_dir / "templates"


def available(project_dir: Path | None) -> dict[str, Template]:
    """Every template a project can use, by name: its own files win over the factory's."""
    shipped = factory_templates()
    out = {name: _read(name, path, "factory") for name, path in shipped.items()}
    folder = project_folder(project_dir) if project_dir else None
    for path in sorted(folder.glob("*.md")) if folder and folder.is_dir() else []:
        if not NAME.fullmatch(path.stem):
            continue
        source = "overridden" if path.stem in shipped else "project"
        t = _read(path.stem, path, source)
        if source == "overridden" and t.copied:
            t = Template(**{**t.__dict__, "factory_changed": t.copied != digest(shipped[path.stem].read_text())})
        out[path.stem] = t
    return dict(sorted(out.items()))


def resolve(project_dir: Path | None, name: str) -> Template | None:
    return available(project_dir).get(name)


def override_text(name: str) -> str:
    """The factory's template with the marker an override keeps: which file and which version it was copied from."""
    path = factory_templates().get(name)
    if path is None:
        raise KeyError(name)
    text = path.read_text()
    return f"<!-- factory template: {name} sha256:{digest(text)} -->\n{text}"


# ---- a document against its template ------------------------------------------------------------------------------

def _answers(text: str) -> dict[str, str]:
    """A document's sections by their title (lowercased, without "(optional)"), each with its text."""
    out: dict[str, str] = {}
    current, body = None, []
    for line in COMMENT.sub("", text).splitlines():
        heading = HEADING.match(line)
        if heading and len(heading.group(1)) >= 2:
            if current is not None:
                out[current] = "\n".join(body).strip()
            current, body = OPTIONAL.sub(" ", heading.group(2)).strip().lower(), []
        elif current is not None:
            body.append(line)
    if current is not None:
        out[current] = "\n".join(body).strip()
    return out


def check(template: Template, text: str) -> list[str]:
    """Each section the document leaves unanswered, in the template's order. A section must be there and say
    something; an optional one may be left out, or say "Not applicable: why"."""
    answers = _answers(text)
    problems = []
    for s in template.sections:
        said = answers.get(s.title.lower())
        if said is None:
            if not s.optional:
                problems.append(f"“{s.title}” is missing")
            continue
        if not said:
            problems.append(f"“{s.title}” is empty")
            continue
        if na := NOT_APPLICABLE.match(said):
            if not s.optional:
                problems.append(f"“{s.title}” must be answered: only an optional section may be not applicable")
            elif not na.group(1).strip():
                problems.append(f"“{s.title}”: say why it is not applicable")
    return problems
