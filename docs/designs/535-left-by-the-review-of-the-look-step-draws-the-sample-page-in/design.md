# #535: Left by the review of "The look step draws the sample page instead of the page the change touched" (#528)

**Design:** awaiting review

## Description

The review of #528 left eight small faults in what it shipped: a stale comment, a missing value read as the path "None", a hard-to-read landing message, a doc sentence that misleads, a plan check that does not see a redirect, a missing blank line, and two gaps in the Desk-routing test's walk. Two of them are one class: the look's landing rule has three places that judge it (two drivers, and `factory look --plan`) and each words it alone. This change gives the rule one owner (`port.landing_fault`) that all three use, and fixes the rest where they stand.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `.factory.toml` | Modify | Reword the `[look]` comment |
| 2 | `plugins/factory/sfactory/look/port.py` | Modify | Add `landing_fault`, the one owner of the landing rule and its wording |
| 3 | `plugins/factory/sfactory/look/providers/chrome.py` | Modify | A non-string `location.href` is no address; use `landing_fault` |
| 4 | `plugins/factory/sfactory/look/providers/memory.py` | Modify | `Page.lands` can be "no address" (`None`); use `landing_fault` |
| 5 | `plugins/factory/sfactory/look/run.py` | Modify | `request` returns status and final path (`Reply`); `unservable` reports a landing on another path |
| 6 | `docs/factory-toml.md` | Modify | Landing rule in its own paragraph; say `--plan` and `--ready` see a redirect, the look step's browser sees the rest |
| 7 | `docs/designs/528-the-look-step-draws-the-sample-page-instead-of-the-page-the/REVIEW.md` | Modify | Blank line before "Looked at." |
| 8 | `engine/tests/test_desk_samples.py` | Modify | The walk reads a branch's `body` only and skips nested ifs for other paths; mutation test gains `/flows/one` |
| 9 | `tests/test_look_port.py` | Modify | `no_address` scenario for both drivers; quoted wording |
| 10 | `tests/test_look_run.py` | Modify | `fetch` returns `Reply`; a redirected page fails `unservable` |

## Scope

```toml
files = [
  ".factory.toml",
  "plugins/factory/sfactory/look/port.py",
  "plugins/factory/sfactory/look/providers/chrome.py",
  "plugins/factory/sfactory/look/providers/memory.py",
  "plugins/factory/sfactory/look/run.py",
  "docs/factory-toml.md",
  "docs/designs/528-the-look-step-draws-the-sample-page-instead-of-the-page-the/REVIEW.md",
  "engine/tests/test_desk_samples.py",
  "tests/test_look_port.py",
  "tests/test_look_run.py",
]
```

`.factory.toml` is the project's rules file: the build may change it only by the one comment line.

## Technical Design

### Before and after

- Before: `chrome.py` and `memory.py` each build the "ended on" sentence; `unservable` checks status only, so a redirecting page passes `--plan` and `--ready` and fails the look later.
- After: `port.landing_fault(landed, look)` returns "" or the sentence; both drivers and `unservable` call it. `run.py` already imports from the look package; it adds `from . import port`.

| Decision | Choice | Rationale |
|---|---|---|
| Where the landing rule lives | `port.landing_fault`, beside `shot_for` | The port is the contract every driver keeps; `run.py` imports it too: one owner of the wording (`principles.one-owner`), fixing the class, not the three instances |
| Missing `location.href` | Absent when not a `str`; reads as "no address" | Chrome returns no `value` for `undefined`; `str(None)` made the path "None" |
| Memory "no address" | `Page.lands: str | None`, `None` = no address, `""` = the look's own page | Lets the reference adapter express the scenario the conformance suite needs |
| Final URL from `request` | `Reply(status, path)` NamedTuple read from `response.url` | `urlopen` already follows redirects and knows the final URL: a fact held, no new probe |
| `--plan` wording | The drivers' sentence, prefixed by `look:ID page PAGE` and ending in `RULE` | One wording for what a person fixes |
| Walk in the Desk test | Collect from `node.body`, skip nested `if` that test only other paths | `ast.walk(node)` took `orelse` and sibling branches' pages |
| Remaining items | Edited in place | Text or one-line fixes with no class behind them |

### Code Examples

```python
# plugins/factory/sfactory/look/port.py  (add after shot_for; add `from urllib.parse import urlsplit` to the imports)
def landing_fault(landed: str | None, look: Look) -> str:
    """Why the browser's landing is not the page the look names, or '' when it is: the path is compared, never the
    query or fragment. `landed` is the path the browser ended on; None or '' is no address. The one wording for the
    two drivers and for `factory look --plan`."""
    if (landed or "") == urlsplit(look.page).path:
        return ""
    return f"the browser ended on {landed or 'no address'!r}, not on {look.page!r}, the page the look names"
```

```python
# plugins/factory/sfactory/look/providers/chrome.py  (inside ChromeDriver.shoot, replacing the `landed` block)
        href = self._value("location.href")
        landed = urllib.parse.urlsplit(href).path if isinstance(href, str) else None
        if fault := landing_fault(landed, look):
            shot.why = fault
            return shot
```
Add `landing_fault` to the file's existing import from `..port`.

```python
# plugins/factory/sfactory/look/providers/memory.py  (Page field, and inside MemoryDriver.shoot)
    lands: str | None = ""  # the path the browser ends on (a redirect); "" for the look's own, None for no address
...
        landed = urlsplit(look.page).path if page.lands == "" else (None if page.lands is None else urlsplit(page.lands).path)
        if fault := landing_fault(landed, look):
            shot.why = fault
            return shot
```
Add `landing_fault` to the file's import from `..port`.

```python
# plugins/factory/sfactory/look/run.py  (request, Reply, serving's ready test, unservable)
class Reply(NamedTuple):
    status: int
    path: str  # the path the answer came from, after redirects


def request(url: str, timeout: float = 2) -> Reply:
    """What the app answers `url` with (after redirects); OSError when it does not answer in time. The one place a
    page is requested: `serving` asks it for the ready path, `unservable` for each declared page."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return Reply(int(response.status), urllib.parse.urlsplit(response.url).path)
    except urllib.error.HTTPError as e:
        e.close()
        return Reply(e.code, urllib.parse.urlsplit(e.url or url).path)

# in serving:      if request(base + cfg.look.ready).status < 500:

def unservable(cfg: config_mod.Config, looks: list[Look], log: Path, fetch: Callable[[str, float], Reply] = request) -> list[str]:
    """Serve the app as `take` does and request each look's page; a line for each page that does not answer with a
    success status (2xx) in time, or ends on another path. No browser is opened and nothing is photographed.
    NotLooked when the app will not start."""
    found: list[str] = []
    with serving(cfg, log) as base:
        for look in looks:
            try:
                reply = fetch(base + look.page, PAGE_SECONDS)
            except OSError:
                found.append(f"look:{look.id} page {look.page} did not answer in {PAGE_SECONDS} s; {RULE}")
                continue
            if not 200 <= reply.status < 300:
                found.append(f"look:{look.id} page {look.page} answered {reply.status}; {RULE}")
            elif fault := port.landing_fault(reply.path, look):
                found.append(f"look:{look.id} page {look.page}: {fault}; {RULE}")
    return found
```
`NamedTuple` joins the `typing` import and `urllib.parse` the urllib imports; build adds `from . import port` and whatever else is missing.

```toml
# .factory.toml  ([look] comment, line 36)
[look]                     # the Desk's pages at their own paths, with sample data and no engine (engine/desk/preview.py)
```

`docs/factory-toml.md` (the `factory look --plan` paragraph and the line after it), replace:
```
fails with exit 1, naming the look, its page and the status, when one does not answer with a success status in time. It
opens no browser and takes no image; `--check` stays a test of the declaration's shape only.
A look fails when the page ends on another path than the one it names.
```
with:
```
fails with exit 1, naming the look, its page and the status, when one does not answer with a success status in time, or
when its request ends on another path (a redirect; `factory look --ready` reports the same). It opens no browser and
takes no image; `--check` stays a test of the declaration's shape only.

The look step's browser holds the same rule for the page it draws: a look fails when the page ends on another path than
the one it names (a script's navigation, which a request does not see, is caught there only).
```

`engine/tests/test_desk_samples.py`:
```python
def _drawn(node: ast.If, path: str, scope: dict[str, Any]) -> set[Any]:
    """The page functions the branch for `path` draws its 200 answer with: the call that is `Response(200, ...)`'s
    body, in the branch's own `body` (never its `orelse`) and not in a nested `if` that tests only other paths."""
    def calls(stmts: list[ast.stmt]) -> set[Any]:
        found: set[Any] = set()
        for stmt in stmts:
            if isinstance(stmt, ast.If):
                literals, _ = _paths(stmt.test, scope)
                if literals and path not in literals:
                    continue
                found |= calls(stmt.body) | calls(stmt.orelse)
                continue
            for n in ast.walk(stmt):
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "Response" \
                        and len(n.args) > 1 and isinstance(n.args[0], ast.Constant) and n.args[0].value == 200 \
                        and isinstance(n.args[1], ast.Call) and (f := _resolve(n.args[1].func, scope)) is not None:
                    found.add(f)
        return found
    return calls(node.body)
```
In `desk_branches.walk`, compute `calls = _drawn(node, path, scope)` inside the `for path in literals` loop (not before it). The `orelse` of a nested `if` that does name this path is read as part of that path's answer (the else of a test for the path); the top-level `orelse` of the `node` itself is never read.

Mutation test addition, in `test_a_route_to_another_page_fails`:
```python
        self.assertIn("draws none of them", route_mismatch("/flows/one", "flows", branches))
```
If `/flows/one` turns out to be drawn by the same function as `/flows` (a legitimate shared page), the build picks the real pair for the Desk (a path inside a shared branch) and names it in the test; the assertion must fail before the walk fix.

REVIEW.md of 528: put a blank line between the "Kept in step." paragraph and "Looked at."

### Tests

`tests/test_look_port.py`: `SCENARIOS` gains `"no_address"`; `MEMORY_PAGES["no_address"] = memory.Page(selectors=PANEL, lands=None)`; `edit()` gains `elif scenario == "no_address": entry(session, "Runtime.evaluate", 0)["result"] = {"result": {"type": "undefined"}}`; the new conformance test:
```python
    def test_a_page_with_no_address_fails_and_leaves_no_file(self):
        self.assert_failed("no_address", "ended on 'no address'")
```
(`assert_failed` already checks no "None", no file.) `test_a_page_that_lands_on_another_path_fails` expects `"ended on '/login'"` and `"not on '/', the page the look names"`.

`tests/test_look_run.py`: `slow` returns `run.Reply(200, url_path)`; the mock in `test_plan_and_take_share_the_request_function` returns `run.Reply(200, urlsplit(url).path)`; new test: a `fetch` returning `Reply(200, "/login")` for `/` gives one line containing "page /", "ended on '/login'" and `RULE`.

## Principles

- principles.reuse: reuses `Page.lands`/`shot_for` seam and the existing `request`; adds only `landing_fault` and `Reply`, because three places need one wording and none held it.
- principles.a-flow: no behaviour of a process; the look step and `--plan` are the existing flow steps.
- principles.generic: names no project; the landing rule holds for any served app.
- principles.root-cause: the missing-href and wording faults are fixed in one owner for both drivers and the plan check, and a conformance scenario covers it.
- principles.simple: one function, one tuple, edits in place; no new setting.
- principles.prior-art: browsers' own navigation model (final URL after redirects, as HTTP clients such as `curl -L -w %{url_effective}` report it) is the fact used.
- principles.scales: any number of looks and pages; a new driver calls `landing_fault`.
- principles.a-setting: no new value.
- principles.one-owner: `port.landing_fault` owns the rule and the sentence; docs point at it.
- principles.one-pattern: no page drawn.
- principles.decision-first: the failure sentence names where it ended and what the look names, first.
- principles.no-magic-values: none added; the landing is read from the response's final URL.

## Constraints & Verification

- Compare paths only; query and fragment never fail a look (existing `query_kept` scenario stays).
- `request` keeps raising `OSError` on no answer; `HTTPError` still returns a `Reply` with its code.
- `landing_fault` is the only place the sentence is written; no driver or run code repeats it.
- No compatibility alias for the int-returning `request`: every caller moves to `Reply`.
- Do not add a setting or a sleep; tests drive the recorded session and `fetch` stubs.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | `test_a_page_with_no_address_fails_and_leaves_no_file` | `tests/test_look_port.py` | conformance (memory and Chrome replay) | `undefined` href fails with "no address", no file |
| 2 | `test_a_page_that_lands_on_another_path_fails` | `tests/test_look_port.py` | conformance | Quoted wording |
| 3 | `test_plan_fails_when_the_page_redirects` | `tests/test_look_run.py` | unit | `unservable` reports a redirect with the drivers' wording |
| 4 | `test_a_route_to_another_page_fails` | `engine/tests/test_desk_samples.py` | unit | `/flows/one` mutation fails |
| 5 | `test_the_walk_reads_only_a_branchs_own_body` | `engine/tests/test_desk_samples.py` | unit | A parsed source with an `elif` shows the second branch's page is not counted for the first |

Reuse `SESSION`, `MEMORY_PAGES`, `Replay`, `cfg_for`, `SERVE` and `BLOCK`. Run: `python3 -m unittest tests.test_look_port tests.test_look_run`, and `(cd engine && python -m unittest tests.test_desk_samples)`.

## Implementation Checklist

1. Add `landing_fault` to `plugins/factory/sfactory/look/port.py`.
2. Modify `plugins/factory/sfactory/look/providers/memory.py`: `lands` may be `None`; use `landing_fault`.
3. Modify `plugins/factory/sfactory/look/providers/chrome.py`: non-string href is no address; use `landing_fault`.
4. Modify `plugins/factory/sfactory/look/run.py`: add `Reply`, return it from `request`, update `serving`, extend `unservable`.
5. Modify `.factory.toml`: reword the `[look]` comment.
6. Modify `docs/factory-toml.md`: the landing rule in its own paragraph and `--plan` wording.
7. Modify `docs/designs/528-the-look-step-draws-the-sample-page-instead-of-the-page-the/REVIEW.md`: blank line before "Looked at."
8. Modify `engine/tests/test_desk_samples.py`: the body-only, path-aware `_drawn`, and the new tests.
9. Modify `tests/test_look_port.py`: the `no_address` scenario and quoted wording.
10. Modify `tests/test_look_run.py`: `Reply` stubs and the redirect test.
11. Run the tests named in Testing Approach and fix what they report.

## Acceptance Criteria

- [ ] `port.landing_fault` is the only place the "ended on" sentence is written (grep finds one).
- [ ] A missing `location.href` fails the shot with "no address" and leaves no file, for `ChromeDriver` and `MemoryDriver` (`tests/test_look_port.py`).
- [ ] The landing sentence quotes both paths; the two assertions in `tests/test_look_port.py` match it.
- [ ] `run.unservable` reports a page whose request ends on another path; `request` returns `Reply`.
- [ ] `docs/factory-toml.md` states that `--plan` sees a redirect and the browser check sees the rest, in its own paragraph.
- [ ] `.factory.toml`'s `[look]` comment says "the Desk's pages at their own paths, with sample data and no engine (engine/desk/preview.py)".
- [ ] The 528 REVIEW.md has a blank line before "Looked at."
- [ ] `_drawn` reads `node.body` only and skips nested ifs for other paths; the mutation test fails `ROUTES["/flows/one"] = "flows"`.

## Open Questions

- [ ] The walk fix's mutation case `/flows/one` assumes the Desk draws it with another page than `/flows`. Recommended: the build checks `desk_branches()` and picks a real shared-branch path if not, because the finding names the path from memory.
