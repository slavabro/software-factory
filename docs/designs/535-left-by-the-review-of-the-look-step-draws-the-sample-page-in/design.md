# #535: Left by the review of "The look step draws the sample page instead of the page the change touched" (#528)

**Design:** approved

## Description

The review of #528 left eight small faults in what it shipped: a stale comment, a missing value read as the path "None", a hard-to-read landing message, a doc sentence that misleads, a plan check that does not see a redirect, a missing blank line, and two gaps in the Desk-routing test's walk. Two of them are one class: the look's landing rule has three places that judge it (two drivers, and `factory look --plan`) and each words it alone. The class is wider than the landing: each driver words every failed shot alone, and the memory driver types the load timeout by hand. This change gives the port every failed shot's wording (`port.landing_fault` for the landing rule, which `--plan` uses too) and the load timeout, and fixes the rest where they stand.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `.factory.toml` | Modify | Reword the `[look]` comment |
| 2 | `plugins/factory/sfactory/look/port.py` | Modify | Add `landing_fault`, the one owner of the landing rule; own every failed shot's wording and `LOAD_SECONDS` |
| 3 | `plugins/factory/sfactory/look/providers/chrome.py` | Modify | A non-string `location.href` is no address; use the port's wording and `LOAD_SECONDS` |
| 4 | `plugins/factory/sfactory/look/providers/memory.py` | Modify | `Page.lands`: `None` is the look's own page, `""` no address; use the port's wording and `LOAD_SECONDS` |
| 5 | `plugins/factory/sfactory/look/run.py` | Modify | `request` returns status and final URL (`Reply`); `unservable` reports a landing on another path |
| 6 | `plugins/factory/sfactory/look/cli.py` | Modify | Module docstring: `--plan` also fails a page that ends on another path |
| 7 | `docs/factory-toml.md` | Modify | Landing rule in its own paragraph; say `--plan` sees a redirect, the look step's browser sees the rest |
| 8 | `docs/designs/528-the-look-step-draws-the-sample-page-instead-of-the-page-the/REVIEW.md` | Modify | Blank line before "Looked at." |
| 9 | `engine/tests/test_desk_samples.py` | Modify | The walk reads a branch's `body` only and skips nested ifs for other paths; mutation test gains `/flows/one` |
| 10 | `tests/test_look_port.py` | Modify | `no_address` scenario for both drivers; each failed shot's whole `why` equals the port's sentence; quoted wording |
| 11 | `tests/test_look_run.py` | Modify | `fetch` stubs return `Reply`; `--plan` on a page the server redirects fails |

## Scope

```toml
files = [
  ".factory.toml",
  "plugins/factory/sfactory/look/port.py",
  "plugins/factory/sfactory/look/providers/chrome.py",
  "plugins/factory/sfactory/look/providers/memory.py",
  "plugins/factory/sfactory/look/run.py",
  "plugins/factory/sfactory/look/cli.py",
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

- Before: `chrome.py` and `memory.py` each build the "ended on" sentence, and every other failed shot's sentence (memory with "30 s" typed by hand); `unservable` checks status only, so a redirecting page passes `--plan` and fails the look later.
- After: `port.landing_fault(landed, look)` returns "" or the sentence; both drivers and `unservable` call it with the address they ended on, as they hold it (a full URL, a path or none), and it compares the paths of both sides itself. `run.py` adds `landing_fault` to its existing `from .port import Driver`. The drivers take every other failed shot's sentence from the port too, and the load timeout from `port.LOAD_SECONDS`.

| Decision | Choice | Rationale |
|---|---|---|
| Where the landing rule lives | `port.landing_fault`, beside `shot_for` | The port is the contract every driver keeps; `run.py` imports it too: one owner of the rule (path against path, never query or fragment) and of its wording (`principles.one-owner`), fixing the class, not the three instances |
| Missing `location.href` | Absent when not a `str`; reads as "no address" | Chrome returns no `value` for `undefined`; `str(None)` made the path "None" |
| Memory "no address" | `Page.lands: str | None = None`; `None` = the look's own page, `""` = no address | Lets the reference adapter express the scenario the conformance suite needs; `""` means no address on both sides of the port, as `landing_fault` reads it |
| The other failed-shot sentences | Constants and one-line functions in `port.py`, beside `landing_fault`; `LOAD_SECONDS` moves there from `chrome.py`, value unchanged | Same class as the landing: two drivers, two copies of each sentence the conformance suite asserts; the memory driver's "30 s" was a second copy of Chrome's value |
| Final URL from `request` | `Reply(status, url)` NamedTuple read from `response.url` | `urlopen` already follows redirects and knows the final URL: a fact held, no new probe |
| `--plan` wording | The drivers' sentence, prefixed by `look:ID page PAGE` and ending in `RULE` | One wording for what a person fixes |
| Walk in the Desk test | Collect from `node.body`, skip nested `if` that test only other paths | `ast.walk(node)` took `orelse` and sibling branches' pages |
| Remaining items | Edited in place | Text or one-line fixes with no class behind them |

### Code Examples

```python
# plugins/factory/sfactory/look/port.py  (add after shot_for; add `from urllib.parse import urlsplit` to the imports)
LOAD_SECONDS = 30  # how long a page may take to fire its load event (moved from providers/chrome.py, value unchanged)

# Why a shot failed, one wording for every driver (the cases the contract above lists)
NOT_LOADED = f"the page did not finish loading in {LOAD_SECONDS} s"
NO_RESPONSE = "the page sent no response"
UNMEASURED = "the page could not be measured (its width, height and colour-scheme setting)"


def answered(status: int) -> str:
    return f"the page answered {status}"


def never_appeared(selector: str) -> str:
    return f"`{selector}` never appeared"


def landing_fault(landed: str | None, look: Look) -> str:
    """Why the page did not end on the page the look names, or '' when it did: the paths are compared, never the
    query or fragment. `landed` is the address it ended on (a full URL or a path); None or '' is no address. The one
    rule and wording for the two drivers and for `factory look --plan`."""
    path = urlsplit(landed).path if landed else ""
    if path == urlsplit(look.page).path:
        return ""
    where = repr(path) if path else "no address"  # a path is quoted; the plain words are not one
    return f"the page ended on {where}, not on {look.page!r}, the page the look names"
```

```python
# plugins/factory/sfactory/look/providers/chrome.py  (inside ChromeDriver.shoot, replacing the `landed` block)
        href = self._value("location.href")
        if fault := landing_fault(href if isinstance(href, str) else None, look):
            shot.why = fault
            return shot
```
Add `landing_fault` to the file's existing import from `..port`; drop `import urllib.parse`, which nothing else in the file uses.
The other failed shots take the port's wording: `shot.why = NOT_LOADED` (and `cdp.event("Page.loadEventFired",
LOAD_SECONDS)`), `NO_RESPONSE`, `answered(shot.status)`, `never_appeared(look.wait)`, `UNMEASURED`; the file's own
`LOAD_SECONDS` goes (import the names from `..port` as the file already does).

```python
# plugins/factory/sfactory/look/providers/memory.py  (Page field, and inside MemoryDriver.shoot)
    lands: str | None = None  # where the browser ends (a redirect); None for the look's own page, "" for no address
...
        if fault := landing_fault(look.page if page.lands is None else page.lands, look):
            shot.why = fault
            return shot
```
Add `landing_fault` to the file's import from `..port`; drop `from urllib.parse import urlsplit`, which nothing else uses.
The other failed shots take the port's wording as in `chrome.py` (`NOT_LOADED` replaces the hand-typed "30 s").

```python
# plugins/factory/sfactory/look/run.py  (request, Reply, serving's ready test, unservable)
class Reply(NamedTuple):
    status: int
    url: str  # the address the answer came from, after redirects


def request(url: str, timeout: float = 2) -> Reply:
    """What the app answers `url` with (after redirects); OSError when it does not answer in time. The one place a
    page is requested: `serving` asks it for the ready path, `unservable` for each declared page."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return Reply(int(response.status), response.url)
    except urllib.error.HTTPError as e:
        e.close()
        return Reply(e.code, e.url or url)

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
            elif fault := landing_fault(reply.url, look):
                found.append(f"look:{look.id} page {look.page}: {fault}; {RULE}")
    return found
```
`NamedTuple` joins the `typing` import; `from .port import Driver` becomes `from .port import Driver, landing_fault`.

`plugins/factory/sfactory/look/cli.py` module docstring: "`--plan` serves the app, requests each page and fails (1) when
one does not answer with a success status" becomes "... when one does not answer with a success status or ends on another
path".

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
fails with exit 1, naming the look and its page, and the status it answered or the path it ended on, when one does not
answer with a success status in time or its request ends on another path (a redirect). It opens no browser and takes no
image; `--check` stays a test of the declaration's shape only.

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
`/flows` and `/flows/one` share one branch of `Desk.page` (`engine/engine/desk/server.py`, `if path in ("/flows", "/flows/one")`): a nested `if path == "/flows"` draws `flows_pages.flows_page`, the rest draws `flows_pages.flow_entry_page`, and the `flows` sample draws `flows_page` only. Today's walk counts `flows_page` for `/flows/one`, so the assertion passes wrongly before the walk fix and fails after it.

REVIEW.md of 528: put a blank line between the "Kept in step." paragraph and "Looked at."

### Tests

`tests/test_look_port.py`: `SCENARIOS` gains `"no_address"`; `MEMORY_PAGES["no_address"] = memory.Page(selectors=PANEL, lands="")`; `edit()` gains `elif scenario == "no_address": entry(session, "Runtime.evaluate", 0)["result"] = {"result": {"type": "undefined"}}`; the new conformance test:
```python
    def test_a_page_with_no_address_fails_and_leaves_no_file(self):
        shot = self.assert_failed("no_address", port.landing_fault(None, LOOK))
        self.assertIn("ended on no address, not on '/'", shot.why)
```
(`LOOK` stands for the look the suite shoots, page `/`; use the suite's own.)
(`assert_failed` already checks no "None", no file.) `assert_failed(scenario, why)` now compares the shot's whole `why` with the port's sentence (`assertEqual`), so a driver that keeps its own copy fails the suite: `status_404` → `port.answered(404)`, `no_response` → `port.NO_RESPONSE`, `no_load` → `port.NOT_LOADED`, `selector_missing` → `port.never_appeared(".panel")`, `unmeasurable` → `port.UNMEASURED`, `elsewhere` → `port.landing_fault("/login", look)` and `no_address` → `port.landing_fault(None, look)` (the suite's look, page `/`). The words themselves are pinned once, by literals: `test_a_page_that_lands_on_another_path_fails` also asserts `"ended on '/login'"` and `"not on '/', the page the look names"` are in the `why`, and the `no_address` test asserts `"ended on no address, not on '/'"`.

`tests/test_look_run.py`: `slow` returns `run.Reply(200, url)`; the mock in `test_plan_and_take_share_the_request_function` returns `run.Reply(200, url)` (the address asked is where it ended). The new test uses the real `request`, so it proves `request` reads the final address: `CliTest`'s `SERVE` is `python -m http.server`, which answers a folder's path without its trailing slash with a 301 to the slashed path. The test makes a folder `sub` under the test root, declares `page = "/sub"`, runs `--plan`, and asserts exit 1 and that stderr holds the line's whole prefix, the look's id `home` after `look:` then " page /sub" (written as one literal in the test, as the sibling 404 test at `tests/test_look_run.py:235` writes its own; spelled out here only because a design's text must not cite a look it does not declare), "ended on '/sub/'" and `RULE`'s `docs/factory-toml.md#look`.

## Principles

- principles.reuse: reuses `Page.lands`/`shot_for` seam and the existing `request`; adds only `landing_fault`, the port's failed-shot sentences and `Reply`, because three places need one wording and none held it.
- principles.a-flow: no behaviour of a process; the look step and `--plan` are the existing flow steps.
- principles.generic: names no project; the landing rule holds for any served app.
- principles.root-cause: the root is that each driver words a failed shot alone; the port now owns every failed shot's sentence and the load timeout, so the missing-href and wording faults are fixed once for both drivers and the plan check, and a conformance scenario covers it.
- principles.simple: one rule function, a few sentence constants moved to their owner, one tuple, edits in place; no new setting.
- principles.prior-art: browsers' own navigation model (final URL after redirects, as HTTP clients such as `curl -L -w %{url_effective}` report it) is the fact used.
- principles.scales: any number of looks and pages; a new driver calls `landing_fault`.
- principles.a-setting: no new value.
- principles.one-owner: `port.landing_fault` owns the rule and its sentence, the port every other failed-shot sentence and `LOAD_SECONDS`; docs point at it.
- principles.one-pattern: no page drawn.
- principles.decision-first: the failure sentence names where it ended and what the look names, first.
- principles.no-magic-values: none added; the landing is read from the response's final URL; the memory driver's hand-typed "30 s" becomes `LOAD_SECONDS`.

## Constraints & Verification

- Compare paths only; query and fragment never fail a look (existing `query_kept` scenario stays).
- `request` keeps raising `OSError` on no answer; `HTTPError` still returns a `Reply` with its code.
- `landing_fault` is the only place the landing sentence is written, and `port.py` the only place every other failed-shot sentence is; no driver or run code repeats one. The existing sentences keep their words (the conformance suite's assertions stay).
- No compatibility alias for the int-returning `request`: every caller moves to `Reply`.
- Do not add a setting or a sleep; tests drive the recorded session, `fetch` stubs and the test's own `http.server`.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | `test_a_page_with_no_address_fails_and_leaves_no_file` | `tests/test_look_port.py` | conformance (memory and Chrome replay) | `undefined` href fails with "ended on no address" (unquoted), no file |
| 2 | `test_a_page_that_lands_on_another_path_fails` | `tests/test_look_port.py` | conformance | Quoted wording, pinned by literals |
| 2b | every failed-shot test (`assert_failed`) | `tests/test_look_port.py` | conformance (memory and Chrome replay) | The whole `why` equals the port's sentence: proves no driver keeps its own copy (acceptance criterion 1) |
| 3 | `test_plan_fails_when_the_page_redirects` | `tests/test_look_run.py` | integration (real `http.server`, real `request`) | `--plan` on a folder path the server redirects (301 to `/sub/`) exits 1 with the drivers' wording |
| 4 | `test_a_route_to_another_page_fails` | `engine/tests/test_desk_samples.py` | unit | `/flows/one` mutation fails |
| 5 | `test_the_walk_reads_only_a_branchs_own_body` | `engine/tests/test_desk_samples.py` | unit | Parses `if path == "/a": return Response(200, a_page())` / `elif path == "/b": return Response(200, b_page())` (with `a_page`, `b_page` in scope) and asserts `_drawn(node, "/a", scope) == {a_page}` |

Red first: write test 5 against the new `_drawn(node, path, scope)` signature with today's body (the `ast.walk(node)` collection) and see it fail because `b_page` is counted for `/a`, not on a `TypeError`; then fix the walk. Test 4's new assertion likewise fails before the walk fix.

Reuse `SESSION`, `MEMORY_PAGES`, `Replay`, `cfg_for`, `SERVE` and `BLOCK`. Run: `python3 -m unittest tests.test_look_port tests.test_look_run`, and `(cd engine && python -m unittest tests.test_desk_samples)`.

## Implementation Checklist

1. Add `LOAD_SECONDS`, the failed-shot sentences and `landing_fault` to `plugins/factory/sfactory/look/port.py`.
2. Modify `plugins/factory/sfactory/look/providers/memory.py`: `lands` defaults to `None`, `""` is no address; use `landing_fault` and the port's sentences.
3. Modify `plugins/factory/sfactory/look/providers/chrome.py`: non-string href is no address; use `landing_fault`, the port's sentences and `LOAD_SECONDS`.
4. Modify `plugins/factory/sfactory/look/run.py`: add `Reply`, return it from `request`, update `serving`, extend `unservable`.
5. Modify `plugins/factory/sfactory/look/cli.py`: the `--plan` sentence of the docstring names the redirect.
6. Modify `.factory.toml`: reword the `[look]` comment.
7. Modify `docs/factory-toml.md`: the landing rule in its own paragraph and `--plan` wording.
8. Modify `docs/designs/528-the-look-step-draws-the-sample-page-instead-of-the-page-the/REVIEW.md`: blank line before "Looked at."
9. Modify `engine/tests/test_desk_samples.py`: write test 5 and the `/flows/one` assertion and see them fail for the walk (Red first, under Testing Approach), then the body-only, path-aware `_drawn`.
10. Modify `tests/test_look_port.py`: the `no_address` scenario, `assert_failed` comparing the whole `why` with the port's sentence, and the quoted wording.
11. Modify `tests/test_look_run.py`: `Reply` stubs and the redirect test.
12. Run the tests named in Testing Approach and fix what they report.

## Acceptance Criteria

- [x] `port.landing_fault` is the only place the "ended on" sentence is written, and `port.py` the only file with "did not finish loading", "sent no response", "the page answered", "never appeared" and "could not be measured" among the drivers (grep of `look/providers/` finds none); `LOAD_SECONDS` is defined once, in `providers/chrome.py` (approval note: the values guard takes no new allowlist entry). The conformance suite compares each failed shot's whole `why` with the port's sentence.
- [x] A missing `location.href` fails the shot with "ended on no address" (the words unquoted, never "None") and leaves no file, for `ChromeDriver` and `MemoryDriver` (`tests/test_look_port.py`).
- [x] The landing sentence quotes both paths when there are two; the two assertions in `tests/test_look_port.py` match it.
- [x] `run.unservable` reports a page whose request ends on another path, proved with the real `request` against a server's redirect; `request` returns `Reply`.
- [x] `docs/factory-toml.md` states that `--plan` sees a redirect and the browser check sees the rest, in its own paragraph.
- [x] `.factory.toml`'s `[look]` comment says "the Desk's pages at their own paths, with sample data and no engine (engine/desk/preview.py)".
- [x] The 528 REVIEW.md has a blank line before "Looked at."
- [x] `_drawn` reads `node.body` only and skips nested ifs for other paths; the mutation test fails `ROUTES["/flows/one"] = "flows"`.

## Open Questions

- [x] Is `/flows/one` drawn by another page than `/flows`? Yes: `server.py` draws it with `flow_entry_page` inside the shared branch (see the Desk-test paragraph), so the mutation case is real.
- [x] Where does `LOAD_SECONDS` live, given that the values guard's allowlist takes no new entries (approval note)? It stays in `providers/chrome.py`, the allowlisted place. The port gives `not_loaded(seconds)` in place of `NOT_LOADED`. Acceptance criterion 1's "defined once, in `port.py`" reads "defined once, in `providers/chrome.py`". After the review's bar (the memory driver must not import the Chrome adapter): the bound is each driver's own, `Driver.load_seconds` on the port's protocol; `ChromeDriver.load_seconds` is its `LOAD_SECONDS`, `MemoryDriver` takes `load_seconds` from the test that makes it, and the conformance suite asserts `port.not_loaded(driver.load_seconds)`.
