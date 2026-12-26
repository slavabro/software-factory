"""No number decides behaviour unless the outside world fixes it, or nothing the system can know could decide it.

Behaviour follows the system's state, status and events; where none says it, a probe that asks the system directly;
where none answers, a value derived from facts the system already holds. A number in the code, a flow, a block or the
catalog that decides how long to wait, how often to look, how many times to try or where a threshold sits is allowed
only when it is

  (a) a cited fact of the outside world (an API's limit, a protocol's code, an exit status): its source in a comment on
      the statement or the line above it, `# source: <where it is defined>`; or
  (b) a person's chosen value, declared as a setting (a field of a declaration in SETTINGS below, a keyword's value
      in a declaration made of calls there, alone on its line, or a default in the catalog or a block), with the written reason why no state, event, probe or derivation can decide it, next to
      the declaration: `# chosen: <why>`. A reason anywhere else does not count, and neither does a reason for what
      the value means: it says why nothing the system knows can stand in for it.

Anything else fails. What the factory has today is in tests/values_allowlist/, one file per area, each naming the
mechanism that replaces its numbers. The list only shrinks: a number not listed fails, an entry no longer in the code
fails, and an entry added shows in the diff as one.

What counts as a number that decides behaviour:
  - in engine/, plugins/factory/sfactory/ and runtime/:
      - a module or class constant in UPPER_CASE whose value is a number, a tuple of numbers, or a duration;
      - a `timedelta(...)` or a `sleep(...)` made from a literal;
      - a literal given to a name that says it is a time, a wait, a try count, an interval, a cap or a threshold
        (WORDS): a keyword argument, a parameter's default, a field's default, an assignment, an option's `default=`;
      - a literal other than 0, 1 and -1 compared with something that is not a length;
      - a setting's default written again in code next to the setting's name (`.get("window", 20)`, `or 30`): a
        second owner of the same choice;
  - in the catalog and each block's TOML: every number;
  - in a shipped flow or process: every number a step or the flow's limits give, every number in a command, and
    every schedule it starts on.
Sample data a page is opened with (ILLUSTRATION, each with why) is not scanned: its numbers decide nothing."""

from __future__ import annotations

import ast
import collections
import io
import json
import re
import textwrap
import tokenize
import tomllib
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

ROOT = Path(__file__).resolve().parents[1]
FACTORY = ROOT / "plugins" / "factory"
SDLC = FACTORY / "sdlc"
CODE = [FACTORY / "sfactory", ROOT / "engine" / "engine", ROOT / "runtime" / "factory_runtime"]
ALLOWLIST = Path(__file__).with_name("values_allowlist")  # one file per area
# Areas whose numbers are all gone, by file and name: neither comes back (the allowlist only shrinks)
CLOSED = {"caps-and-views": "Caps, sizes and what a view shows", "test-support": "Test support and sample data",
          "slow-and-usual": "Slow and usual", "schedules": "Flow schedules",
          "engine-waits": "Engine waits that stand for a signal, a build or a write",
          "crash-and-stop": "Crash and stop bounds", "outside-calls": "Calls to outside systems",
          "delivery-policies": "Delivery policies and retention"}
# Code whose numbers decide nothing the system does, each with why: not scanned
ILLUSTRATION = {
    "engine/engine/desk/samples.py": "the sample data a page is opened with to look at it (desk/preview.py) or test it: "
                                     "its ages show a page's states, and no run, wait or limit reads them",
}

# Where a person's settings are declared: a field there may be a chosen value, with its reason.
SETTINGS = [FACTORY / "sfactory" / p for p in (
    "config.py", "costconfig.py", "supportsettings.py", "branches/settings.py", "ci/settings.py",
    "ci/suites.py",  # a test suite's `[ci.suites.<name>]` (Suite): its shard budget and the most at once
    "deploy/settings.py", "look/settings.py", "machine/settings.py", "merge/settings.py", "tasks/settings.py",
    "engine.py",  # engine.py: engine.toml's keys its own processes read (Shared)
    "practices.py")] + [  # practices.py: how much a shipped practice may hold (Limits)
    ROOT / "engine" / "engine" / "settings.py",
    ROOT / "engine" / "engine" / "readings.py",  # each reader's fresh: engine.toml's [readings."<kind>"] default
    ROOT / "runtime" / "factory_runtime" / "temporal" / "settings.py",  # a product's Temporal settings (TemporalSettings)
    ROOT / "runtime" / "factory_runtime" / "process" / "settings.py",  # its process settings (ProcessSettings)
    ROOT / "runtime" / "factory_runtime" / "support" / "core" / "policy.py"]  # support's numbers (Policy)

# The words of a name that say its value is a time, a wait, a try count, an interval, a cap or a threshold.
WORDS = frozenset("""timeout timeouts wait waits interval delay grace retry retries attempt attempts tries every fresh
stale ttl patience deadline minutes seconds secs hours days ms backoff coefficient multiplier pause poll recheck linger
cooldown window within after limit max maximum min minimum cap keep kept depth budget age period lease threshold
reconcile pull settle soak percent""".split())
CITED = re.compile(r"#.*\bsource:\s*\S")
CHOSEN = re.compile(r"#.*\bchosen:\s*\S")
NUMBER_IN_COMMAND = re.compile(r"(?<![\w.$])\d+(?![\w.])")
TOML_NUMBER = re.compile(r"^\s*([\w\"'.-]+)\s*=\s*(-?\d[\d_.]*|\[\s*-?\d[^\]]*\])\s*(#.*)?$")


def _number(node: ast.AST | None) -> bool:
    return isinstance(node, ast.Constant) and type(node.value) in (int, float)


def _call_name(node: ast.Call) -> str:
    return getattr(node.func, "attr", getattr(node.func, "id", ""))


def literal(node: ast.AST | None) -> bool:
    """A number, or a value made only of numbers: arithmetic, a tuple, a duration."""
    if node is None:
        return False
    if _number(node):
        return True
    if isinstance(node, ast.UnaryOp):
        return literal(node.operand)
    if isinstance(node, ast.BinOp):
        return literal(node.left) and literal(node.right)
    if isinstance(node, (ast.Tuple, ast.List)):
        return bool(node.elts) and all(literal(e) for e in node.elts)
    if isinstance(node, ast.Call) and _call_name(node) == "timedelta":
        return bool(node.args or node.keywords) and all(literal(a) for a in node.args) and all(
            literal(k.value) for k in node.keywords)
    return False


def worded(name: str) -> bool:
    return any(w in WORDS for w in re.split(r"[_\W]+", name.lower()))


def nothing(node: ast.AST) -> bool:
    """0 says none (no wait, no cap) and 1 says once: neither is a number that is chosen. A setting's field is the
    exception: a person may choose 1, so it needs its reason too."""
    if isinstance(node, ast.Call) and _call_name(node) == "timedelta":
        return all(_number(a) and a.value == 0 for a in [*node.args, *(k.value for k in node.keywords)])  # type: ignore
    return _number(node) and node.value in (0, 1)  # type: ignore[union-attr]


def _comments(source: str) -> dict[int, str]:
    found: dict[int, str] = {}
    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        if tok.type == tokenize.COMMENT:
            found[tok.start[0]] = tok.string
    return found


class _Scan(ast.NodeVisitor):
    """The numbers in one module that decide behaviour and are neither a cited fact nor a reasoned setting."""

    def __init__(self, rel: str, source: str, settings: bool):
        self.rel, self.settings = rel, settings
        self.comments = _comments(source)
        self.kinds: list[str] = []
        self.statement: ast.stmt | None = None
        self.seen: set[int] = set()
        self.found: list[str] = []

    def _marked(self, mark: re.Pattern) -> bool:
        s = self.statement
        if s is None:
            return False
        return any(mark.search(self.comments.get(n, "")) for n in range(s.lineno - 1, (s.end_lineno or s.lineno) + 1))

    def _chosen_alone(self, k: ast.keyword) -> bool:
        """A keyword's value in a settings file, with its `# chosen:` reason on its own line and no other number given
        by keyword there: one reason never clears the keyword beside it."""
        line, s = k.value.lineno, self.statement
        if not self.settings or s is None or not CHOSEN.search(self.comments.get(line, "")):
            return False
        on_line = [n for n in ast.walk(s) if isinstance(n, ast.keyword) and literal(n.value)
                   and n.value.lineno == line]
        return len(on_line) == 1

    def say(self, what: str, node: ast.AST) -> None:
        self.seen.update(id(n) for n in ast.walk(node))
        if not self._marked(CITED):
            self.found.append(f"{self.rel} | {what}")

    def visit(self, node: ast.AST) -> None:
        if isinstance(node, ast.stmt):
            outer, self.statement = self.statement, node
            super().visit(node)
            self.statement = outer
        else:
            super().visit(node)

    def _scoped(self, node: ast.AST, kind: str) -> None:
        self.kinds.append(kind)
        self.generic_visit(node)
        self.kinds.pop()

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._scoped(node, "class")

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        a = node.args
        positional = a.posonlyargs + a.args
        pairs = list(zip(positional[len(positional) - len(a.defaults):], a.defaults)) + [
            (arg, d) for arg, d in zip(a.kwonlyargs, a.kw_defaults) if d is not None]
        for arg, default in pairs:
            if literal(default) and not nothing(default) and worded(arg.arg):
                self.say(f"param {arg.arg}={ast.unparse(default)}", default)
        self._scoped(node, "function")

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self._scoped(node, "function")

    @classmethod
    def _unpacked(cls, target: ast.expr, value: ast.expr) -> list[tuple[ast.expr, ast.expr]]:
        """Each name an assignment gives and the value it gets: `READ, WRITE = 60, 120` gives each its own."""
        if (isinstance(target, (ast.Tuple, ast.List)) and isinstance(value, (ast.Tuple, ast.List))
                and len(target.elts) == len(value.elts) and not any(isinstance(e, ast.Starred) for e in target.elts)):
            return [p for t, v in zip(target.elts, value.elts) for p in cls._unpacked(t, v)]
        return [(target, value)]

    def _assigned(self, node: ast.Assign | ast.AnnAssign, targets: list[ast.expr]) -> None:
        if node.value is not None:
            for t, value in (p for target in targets for p in self._unpacked(target, node.value)):  # type: ignore[arg-type]
                if not literal(value) or id(value) in self.seen:  # a chain (`a = b = 60`) is said once
                    continue
                field = bool(self.kinds) and self.kinds[-1] == "class" and isinstance(node, ast.AnnAssign)
                name = t.id if isinstance(t, ast.Name) else t.attr if isinstance(t, ast.Attribute) else ""
                if name.isupper() and "function" not in self.kinds:
                    if not nothing(value) or value is node.value:  # a lone constant of 0 or 1 is one still
                        self.say(f"const {name}", value)
                elif field and self.settings and not (_number(value) and value.value == 0) and not (  # type: ignore
                        isinstance(value, ast.Call) and nothing(value)):  # no time: none, as 0 is
                    self.seen.update(id(n) for n in ast.walk(value))
                    if not self._marked(CHOSEN) and not self._marked(CITED):
                        self.found.append(f"{self.rel} | setting {name}="
                                          f"{ast.unparse(value)} has no `# chosen:` reason")
                elif name and worded(name) and not nothing(value):
                    self.say(f"{name} = {ast.unparse(value)}", value)
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        self._assigned(node, node.targets)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self._assigned(node, [node.target])

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        """`timeout += 15`: a number added to (or taken from) a wait is one chosen as much as the wait itself."""
        t = node.target
        name = t.id if isinstance(t, ast.Name) else t.attr if isinstance(t, ast.Attribute) else ""
        if literal(node.value) and not nothing(node.value) and name and (worded(name) or name.isupper()):
            self.say(ast.unparse(node), node.value)
        self.generic_visit(node)

    def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
        if literal(node.value) and not nothing(node.value) and worded(node.target.id):
            self.say(f"{node.target.id} := {ast.unparse(node.value)}", node.value)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        name = _call_name(node)
        if id(node) not in self.seen:
            if name == "timedelta" and literal(node) and not nothing(node):
                self.say(ast.unparse(node), node)
            elif name == "sleep" and node.args and literal(node.args[0]) and not nothing(node.args[0]):
                self.say(f"sleep({ast.unparse(node.args[0])})", node)
            first = node.args[0] if node.args else None
            option = first.value if (name == "add_argument" and isinstance(first, ast.Constant)
                                     and isinstance(first.value, str)) else ""
            for k in node.keywords:
                if id(k.value) in self.seen or not k.arg or not literal(k.value) or nothing(k.value):
                    continue
                if k.arg == "default" and worded(option):
                    self.say(f"{option} default={ast.unparse(k.value)}", k.value)
                elif worded(k.arg) and self._chosen_alone(k):
                    self.seen.update(id(n) for n in ast.walk(k.value))
                elif worded(k.arg):
                    self.say(f"{k.arg}={ast.unparse(k.value)}", k.value)
        self.generic_visit(node)

    def visit_Compare(self, node: ast.Compare) -> None:
        sides = [node.left, *node.comparators]
        if not any(isinstance(s, ast.Call) and _call_name(s) == "len" for s in sides):
            for s in sides:
                if _number(s) and s.value not in (0, 1, -1) and id(s) not in self.seen:  # type: ignore[union-attr]
                    self.say(f"compare {ast.unparse(s)}", s)
        self.generic_visit(node)


def scan_source(rel: str, source: str, settings: bool = False) -> list[str]:
    scan = _Scan(rel, source, settings)
    scan.visit(ast.parse(source))
    return scan.found


def _defaults() -> dict[str, set[float]]:
    """Every setting's name and its default: the settings declarations' fields, the catalog's [defaults.*] and each
    block's [defaults]."""
    found: dict[str, set[float]] = collections.defaultdict(set)
    for path in SETTINGS:
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ClassDef):
                for s in node.body:
                    if (isinstance(s, ast.AnnAssign) and isinstance(s.target, ast.Name) and _number(s.value)
                            and s.value.value and not s.target.id.isupper()):  # type: ignore[union-attr]
                        found[s.target.id].add(s.value.value)  # type: ignore[union-attr]
    catalog = tomllib.loads((SDLC / "catalog.toml").read_text())
    tables = list(catalog.get("defaults", {}).values()) + [
        tomllib.loads(p.read_text()).get("defaults", {}) for p in sorted((SDLC / "blocks").glob("*.toml"))]
    for table in tables:
        for key, value in table.items():
            if type(value) in (int, float) and value:
                found[key].add(value)
    return found


_COMPOUND = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.If, ast.For, ast.AsyncFor, ast.While, ast.With,
             ast.AsyncWith, ast.Try, ast.Match)


def repeated_defaults(rel: str, source: str, defaults: dict[str, set[float]], own: bool) -> list[str]:
    """A setting's default written again in code, in one statement with the setting's name: a second owner."""
    out = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.stmt) or isinstance(node, _COMPOUND) or (own and isinstance(node, ast.AnnAssign)):
            continue
        inner = list(ast.walk(node))
        names = {n.value for n in inner if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        names |= {n.attr for n in inner if isinstance(n, ast.Attribute)}
        names |= {k.arg for n in inner if isinstance(n, ast.Call) for k in n.keywords if k.arg}
        numbers = {n.value for n in inner if _number(n)}  # type: ignore[union-attr]
        for name in sorted(names & defaults.keys()):
            for value in sorted(defaults[name] & numbers):
                out.append(f"{rel} | default {name}={value!r} written again")
    return out


def scan_code() -> list[str]:
    defaults = _defaults()
    found: list[str] = []
    for top in CODE:
        for path in sorted(top.rglob("*.py")):
            rel, source = str(path.relative_to(ROOT)), path.read_text()
            if rel in ILLUSTRATION:
                continue
            found += scan_source(rel, source, settings=path in SETTINGS)
            found += repeated_defaults(rel, source, defaults, own=path in SETTINGS)
    return found


def scan_toml(rel: str, text: str) -> list[str]:
    """Every number in a TOML file without `# chosen:` or `# source:` on its line or the line above; and every number
    in a command it runs."""
    found = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = TOML_NUMBER.match(line)
        if m and not any(p.search(x) for p in (CHOSEN, CITED) for x in (line, lines[i - 1] if i else "")):
            found.append(f"{rel} | {m.group(1)}={m.group(2)}")
    runs = tomllib.loads(text).get("run", [])
    for command in runs if isinstance(runs, list) else [runs]:
        for n in NUMBER_IN_COMMAND.finditer(command):
            found.append(f"{rel} | {n.group(0)} in {command[max(0, n.start() - 40):n.end() + 2]!r}")
    return found


def _numbers(value: object, path: str) -> list[str]:
    if isinstance(value, dict):
        return [f for k, v in value.items() for f in _numbers(v, f"{path}.{k}" if path else str(k))]
    if isinstance(value, list):
        return [f for v in value for f in _numbers(v, path)]
    if type(value) in (int, float) or (isinstance(value, str) and value.strip().isdigit()):
        return [f"{path}={value}"]
    return []


def scan_flow(rel: str, flow: dict) -> list[str]:
    """Every number a shipped flow gives a step or its limits, every number in a command it runs, and every schedule
    it starts on (a time chosen for it, like a wait), unless the trigger says why only a person can choose it (its
    `chosen`, sdlc.CHOSEN: a project changes it as the flow's setting `schedule.<n>`). JSON holds no comment, so any
    other chosen value there is the block's or a setting's, with its reason."""
    found = [f"{rel} | - | {f}" for f in _numbers({k: v for k, v in flow.items()
                                                   if k not in ("steps", "patch", "triggers")}, "")
             if not f.startswith(("schema", "version"))]
    found += [f"{rel} | trigger | schedule={t['schedule']}" for t in flow.get("triggers", [])
              if isinstance(t, dict) and "schedule" in t and not str(t.get("chosen") or "").strip()]
    for step in flow.get("steps", []) + [{"id": f"patch {k}", **v} for k, v in
                                         flow.get("patch", {}).get("set", {}).items()]:
        sid = step.get("id", "-")
        rest = {k: v for k, v in step.items() if k not in ("run", "id")}
        found += [f"{rel} | {sid} | {f}" for f in _numbers(rest, "")]
        runs = step.get("run", [])
        for command in runs if isinstance(runs, list) else [runs]:
            found += [f"{rel} | {sid} | {n.group(0)} in {command!r}" for n in NUMBER_IN_COMMAND.finditer(command)]
    return found


def scan_data() -> list[str]:
    found = []
    for path in [SDLC / "catalog.toml", *sorted((SDLC / "blocks").glob("*.toml"))]:
        found += scan_toml(str(path.relative_to(ROOT)), path.read_text())
    for path in sorted(list((SDLC / "flows").glob("*.json")) + list((SDLC / "processes").rglob("*.json"))):
        found += scan_flow(str(path.relative_to(ROOT)), json.loads(path.read_text()))
    return found


def allowlist() -> list[dict]:
    return [tomllib.loads(p.read_text()) for p in sorted(ALLOWLIST.glob("*.toml"))]


def _entries() -> collections.Counter:
    return collections.Counter(e for area in allowlist() for e in area["entries"])


class Guard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.found = collections.Counter(scan_code() + scan_data())

    def test_every_number_that_decides_behaviour_is_a_cited_fact_or_a_reasoned_setting(self):
        new = sorted((self.found - _entries()).elements())
        self.assertEqual(new, [], "a number that decides behaviour: let the state, status or event decide, or a "
                                  "probe, or derive it from what the system holds; if it is an outside fact, cite it "
                                  "(`# source: ...`); if only a person can choose it, declare it as a setting with "
                                  "`# chosen: <why nothing else can>`. The allowlist takes no new entries.")

    def test_the_allowlist_names_only_what_is_still_there(self):
        gone = sorted((_entries() - self.found).elements())
        self.assertEqual(gone, [], "no longer in the code: delete these from their area's file in "
                                   "tests/values_allowlist/ (and the file, once its area is empty)")

    def test_every_area_names_the_mechanism_that_replaces_its_numbers(self):
        names = [a.get("name") for a in allowlist()]
        self.assertEqual(len(names), len(set(names)), "one area per name")
        for area in allowlist():
            self.assertTrue(area.get("name") and area.get("mechanism") and area.get("entries"), area)

    def test_a_closed_area_takes_no_entry_again(self):
        names = {a.get("name") for a in allowlist()}
        for stem, name in CLOSED.items():
            self.assertFalse((ALLOWLIST / f"{stem}.toml").exists(), f"{stem}: its area is closed")
            self.assertNotIn(name, names, f"{name}: its area is closed")

    def test_each_settings_declaration_named_is_there(self):
        for path in SETTINGS:
            self.assertTrue(path.is_file(), path)

    def test_each_illustration_is_there_and_says_why(self):
        for rel, why in ILLUSTRATION.items():
            self.assertTrue((ROOT / rel).is_file(), rel)
            self.assertTrue(why.strip(), rel)


class Recognises(unittest.TestCase):
    """The guard's own rules, on code made for the purpose."""

    def scan(self, source: str, settings: bool = False) -> list[str]:
        return [f.split(" | ", 1)[1] for f in scan_source("m.py", textwrap.dedent(source), settings)]

    def test_a_wait_a_sleep_a_duration_a_count_and_a_constant_are_found(self):
        self.assertEqual(self.scan("""
            from datetime import timedelta
            import subprocess, time
            POLL = 30
            def go(pause=timedelta(minutes=1), retries=3):
                subprocess.run(["git"], timeout=120)
                time.sleep(2)
                deadline = 900
                if waited > 60:
                    return timedelta(seconds=5)
            """), ["const POLL", "param pause=timedelta(minutes=1)", "param retries=3", "timeout=120", "sleep(2)",
                   "deadline = 900", "compare 60", "timedelta(seconds=5)"])

    def test_a_number_given_by_unpacking_an_annotation_an_augmented_or_a_named_expression_is_found(self):
        self.assertEqual(self.scan("""
            READ, WRITE = 60, 120
            (FIRST, (SECOND, THIRD)) = 1, (5, 6)
            LIMIT: int = 50
            def go(extra):
                wait, other = 30, extra
                timeout: float = 90
                timeout += 15
                count = 0
                count += 1
                if (delay := 45):
                    pass
            """), ["const READ", "const WRITE", "const SECOND", "const THIRD", "const LIMIT", "wait = 30",
                   "timeout = 90", "timeout += 15", "delay := 45"])

    def test_a_cited_fact_passes_on_its_line_or_the_line_above(self):
        self.assertEqual(self.scan("""
            TEMPFAIL = 75  # source: sysexits.h, EX_TEMPFAIL
            # source: GitHub REST API, the most items one page holds
            PAGE = 100
            """), [])

    def test_a_reason_is_not_a_citation_and_chosen_counts_only_on_a_setting(self):
        self.assertEqual(self.scan("WAIT = 300  # long enough for the slowest runner\n"), ["const WAIT"])
        self.assertEqual(self.scan("WAIT = 300  # chosen: a person decides\n"), ["const WAIT"])

    def test_a_setting_passes_only_with_the_reason_nothing_else_can_decide_it(self):
        source = """
            from dataclasses import dataclass
            RANGE = (0, 10000)
            @dataclass
            class Limits:
                window: int = 20  # the tasks measured
                # chosen: how far back a person wants to look is theirs; no state says it
                lookback: int = 30
            """
        self.assertEqual(self.scan(source, settings=True),
                         ["const RANGE", "setting window=20 has no `# chosen:` reason"])
        self.assertEqual(self.scan(source), ["const RANGE", "window = 20"])

    def test_a_settings_keyword_passes_with_its_reason_on_its_own_line_and_clears_no_neighbour(self):
        """In a settings declaration made of calls (engine/readings.py READERS), each keyword is a setting's default:
        its `# chosen:` reason counts on that keyword's own line only, never for the keyword beside it."""
        source = """
            READERS = (
                Reader("a", "GitHub",
                       fresh=600),  # chosen: GitHub's rate is the project's to spend
                Reader("b", "GitHub",
                       fresh=30),
                Reader("c", "x", fresh=60, stale=120),  # chosen: one reason for two
            )
            """
        self.assertEqual(self.scan(source, settings=True), ["fresh=30", "fresh=60", "stale=120"])
        self.assertEqual(self.scan(source), ["fresh=600", "fresh=30", "fresh=60", "stale=120"])  # not a settings file

    def test_a_settings_field_of_no_time_says_none_and_needs_no_reason(self):
        self.assertEqual(self.scan("""
            from dataclasses import dataclass
            from datetime import timedelta
            @dataclass
            class Spread:
                jitter: timedelta = timedelta(0)
                spread: timedelta = timedelta(minutes=2)
            """, settings=True), ["setting spread=timedelta(minutes=2) has no `# chosen:` reason"])

    def test_none_one_a_length_and_an_unworded_name_are_not_chosen_numbers(self):
        self.assertEqual(self.scan("""
            def f(xs, timeout=0, retries=1, width=80):
                if len(xs) == 2 and xs[0] > 1:
                    return xs[2:]
            """), [])

    def test_an_options_default_counts_by_the_options_name(self):
        self.assertEqual(self.scan('p.add_argument("--wait-minutes", type=int, default=180)\n'),
                         ["--wait-minutes default=180"])

    def test_a_settings_default_written_again_next_to_its_name_is_found(self):
        source = textwrap.dedent("""
            def f(cfg, entry):
                n = cfg.get("window", 20)
                m = entry.get("budget_minutes") or 30
                k = cfg.get("window", 5)
            """)
        self.assertEqual(repeated_defaults("m.py", source, {"window": {20}, "budget_minutes": {30}}, own=False),
                         ["m.py | default window=20 written again", "m.py | default budget_minutes=30 written again"])

    def test_a_number_in_toml_needs_a_reason_or_a_source_and_one_in_a_command_is_found(self):
        text = textwrap.dedent("""
            trust_after = 10
            # chosen: only a person knows how much trust they give
            asks_after = 3
            code = 75  # source: sysexits.h
            run = ["factory pr checks \\"$(gh pr view --json number -q .number)\\" --wait-minutes \\"${W:-40}\\""]
            """)
        found = [f.split(" | ", 1)[1] for f in scan_toml("b.toml", text)]
        self.assertEqual(found[0], "trust_after=10")
        self.assertEqual(len(found), 2)
        self.assertTrue(found[1].startswith("40 in"))

    def test_a_flows_numbers_are_found_and_its_names_are_not(self):
        flow = {"name": "x", "limits": {"budget_minutes": 60}, "steps": [
            {"id": "build", "budget_minutes": 45, "inputs": {"wait_minutes": "40"}, "on_fail": {"retries": 2},
             "run": ["make test --jobs 4"]}]}
        self.assertEqual([f.split(" | ", 1)[1] for f in scan_flow("f.json", flow)],
                         ["- | limits.budget_minutes=60", "build | budget_minutes=45",
                          "build | inputs.wait_minutes=40", "build | on_fail.retries=2", "build | 4 in 'make test --jobs 4'"])

    def test_a_flows_schedule_is_found_as_the_time_it_starts_on(self):
        flow = {"name": "x", "triggers": [{"manual": True}, {"event": "task.approved"}, {"schedule": "*/30 * * * *"}],
                "steps": []}
        self.assertEqual([f.split(" | ", 1)[1] for f in scan_flow("f.json", flow)],
                         ["trigger | schedule=*/30 * * * *"])
        flow["triggers"][2]["chosen"] = "no event reports what it looks for"
        self.assertEqual(scan_flow("f.json", flow), [])  # its reason beside it: a person's choice, said


if __name__ == "__main__":
    unittest.main()
