# #528: The look step draws the sample page instead of the page the change touched

**Design:** approved

## Description

`engine/engine/desk/preview.py` (the project's `[look] serve`) answers `/` with the design-system page ("Sample runs"),
but `/` is the Desk's Overview. A look of `page = "/"` therefore draws the wrong page and passes (#512), and the
preview serves the other Desk pages only under `/sample/<key>`, so a look naming the page's real path gets a 404 or
the sample page. The fix: the preview answers each Desk path that needs no arguments with that page's sample, the
design page only at `/design`, and a look fails when the browser did not end on the path it named. A test keeps the
preview and the Desk in step, so a renamed or new Desk page fails a test instead of drawing the wrong page.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `engine/engine/desk/samples.py` | Modify | `ROUTES`: the Desk's real path of each sample that needs no arguments, one owner of "path → sample"; `UNSAMPLED`: each other Desk path with its reason |
| 2 | `engine/engine/desk/preview.py` | Modify | Answer `ROUTES` paths with their sample; `/` stops being the design page; `/design` unchanged |
| 3 | `plugins/factory/sfactory/look/providers/chrome.py` | Modify | After load, a page whose final path is not the named one is a failed shot |
| 4 | `plugins/factory/sfactory/look/providers/memory.py` | Modify | Same rule in the recording driver |
| 5 | `plugins/factory/sfactory/look/port.py` | Modify | Contract: a landing on another path is "the page does not draw" |
| 6 | `engine/tests/test_desk_samples.py` | Modify | Routes serve their sample; `/` is the Overview; the preview and the Desk's routing stay in step |
| 7 | `tests/test_look_port.py` | Modify | Conformance case: a page that lands elsewhere fails, with no image |
| 8 | `docs/factory-toml.md` | Modify | One sentence under `[look]`: the page must end on the path it names |

## Scope

```toml
files = [
  "engine/engine/desk/samples.py",
  "engine/engine/desk/preview.py",
  "plugins/factory/sfactory/look/providers/chrome.py",
  "plugins/factory/sfactory/look/providers/memory.py",
  "plugins/factory/sfactory/look/port.py",
  "engine/tests/test_desk_samples.py",
  "tests/test_look_port.py",
  "docs/factory-toml.md",
]
```

## Technical Design

Cause (read in code): `preview.answer` sends `/` and `/design` to `design_page`; `server.py` sends `/` to the
Overview. The look declaration, server and driver stay as they are (task item 1: no new mechanism); only what the
preview answers at each real path changes, and the driver stops accepting a landing elsewhere.

| Decision | Choice | Rationale |
|---|---|---|
| Where "path → sample" lives | `samples.ROUTES`, beside `PAGES` | One owner; the preview and its test read it |
| Pages needing arguments (`/run`, `/flow`, `/report`) | Stay under `/sample/<key>` | Their real path needs a query the sample does not have |
| Identity check | Final `location.pathname` equals the look's path, else the shot fails | Generic (any project's app), catches a redirect to another page; the preview's own correctness is proved by the route test |
| Keeping preview and Desk in step | A test reads `Desk.page` in `engine/engine/desk/server.py` (with `ast`) for the paths it answers and the page functions each branch calls | The Desk's routing is the one owner of its paths; `ROUTES` and `UNSAMPLED` must together cover it, so a new or renamed page, or a path drawn with another page, fails a test. A rendered fetch of the real server needs Temporal; the called page function is the same page by construction |
| Phone width | No change: `[look] widths` already defaults to 1280 and 390 | Item 3 is proved by a test that a default look records both |

```python
# engine/engine/desk/samples.py  (after PAGES)
ROUTES: dict[str, str] = {"/": "overview", "/flows": "flows", "/engine": "engine", "/fleet": "fleet",
                          "/costs": "costs", "/production": "production-list"}
"""The Desk's own path of each sample whose real page needs no query: a look names the path the change touched.
`/production` is the list of products (`production-list`), not the one-product console (`production`): the server
draws `pages.production_page` there, and the keep-in-step test is what found it."""

UNSAMPLED: dict[str, str] = {"/deploy": "answers 404 without ?id=: a sample is of one run, under /sample/deploy",
                             "/report": "needs ?project and ?subject: under /sample/report"}
"""Every other path the Desk answers with a page, and why a look cannot name it as a bare path. The build completes
this table from `Desk.page` (every `path ==` branch that is not an asset or `/design`), one reason each: a page that
needs no query belongs in `ROUTES`, not here."""
```

```python
# engine/engine/desk/preview.py  (answer(): replace the sample branch and the tail)
    if url.path.startswith("/sample/") and (page := samples.PAGES.get(url.path.removeprefix("/sample/"))):
        return page(), "text/html"
    if url.path in samples.ROUTES:
        return samples.PAGES[samples.ROUTES[url.path]](), "text/html"
    if url.path == "/kept":  # the page a sample frames (the decide page's report): the sample report, whatever it names
        return samples.report(), "text/html"
    if url.path == "/inbox":
        return _inbox(), "text/html"
    if url.path != "/design":
        return None
    args = dict(parse_qsl(url.query))
    main = design_page.head("Sample runs") + design_page.body(args)
    return pages.document("Sample runs", "", main, pages.sections(SAMPLES), STATUS), "text/html"
```

```python
# plugins/factory/sfactory/look/providers/chrome.py  (shoot(): after the status checks, before `look.wait`)
        landed = urllib.parse.urlsplit(str(self._value("location.href"))).path
        if landed != urllib.parse.urlsplit(look.page).path:
            shot.why = f"the page ended on {landed or 'no address'}, not the {look.page} the look names"
            return shot
```
(add `import urllib.parse` to chrome.py's imports.) `memory.py`: its driver takes the landing path from its
configured page record and fails the same way; the line in `port.py`'s contract list reads "…, a landing on another
path than the look's, a `wait` selector that never appears…".

```python
# engine/tests/test_desk_samples.py  (new class; add `import ast`, `import inspect` and `from engine.desk import server`)
ASSETS = {"/desk.js", "/desk.css", "/design"}  # served by the Desk and the preview alike, not a sample
PREVIEW_OWN = {"/inbox"}  # drawn by preview._inbox, not a PAGES sample


def desk_branches() -> dict[str, set[str]]:
    """Each path `Desk.page` answers, with the names of the `*page` functions its branch calls."""
    tree = ast.parse(inspect.getsource(server.Desk))
    page = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "page")
    found: dict[str, set[str]] = {}
    for node in ast.walk(page):
        if not (isinstance(node, ast.If) and isinstance(node.test, ast.Compare)):
            continue
        test = node.test
        if not (isinstance(test.left, ast.Name) and test.left.id == "path"):
            continue
        literals = {c.value for c in ast.walk(test.comparators[0]) if isinstance(c, ast.Constant)
                    and isinstance(c.value, str) and c.value.startswith("/")}
        calls = {n.func.attr for b in node.body for n in ast.walk(b)
                 if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr.endswith("page")}
        for path in literals:
            found.setdefault(path, set()).update(calls)
    return found


class PreviewKeepsStepWithDeskTest(unittest.TestCase):
    def test_the_walk_finds_the_desks_pages(self):
        self.assertTrue({"/", "/flows", "/fleet", "/costs"} <= set(desk_branches()))  # a walk that finds nothing proves nothing

    def test_every_route_is_a_path_the_desk_answers_with_the_same_page(self):
        branches = desk_branches()
        for path, key in samples.ROUTES.items():
            with self.subTest(path):
                self.assertIn(path, branches, "the Desk answers no such path")
                drawn = {n.func.attr for n in ast.walk(ast.parse(inspect.getsource(samples.PAGES[key])))
                         if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
                self.assertTrue(branches[path] & drawn, f"{path} draws {sorted(branches[path])}, its sample {key} draws none of them")

    def test_every_desk_page_is_a_route_or_named_with_its_reason(self):
        covered = set(samples.ROUTES) | set(samples.UNSAMPLED) | ASSETS | PREVIEW_OWN
        self.assertEqual(sorted(set(desk_branches()) - covered), [], "a Desk page with no ROUTES entry and no UNSAMPLED reason")
        self.assertTrue(all(samples.UNSAMPLED.values()))
        self.assertEqual(sorted((set(samples.UNSAMPLED) | set(samples.ROUTES)) - set(desk_branches())), [], "a path the Desk no longer answers")
        self.assertEqual(sorted(set(samples.ROUTES) & set(samples.UNSAMPLED)), [])
```

Docs line (`docs/factory-toml.md`, under `[look]`): "A look fails when the page ends on another path than the one it names."

## Principles

- Root cause, not instance: the preview aliased a real Desk path to another page; the route table removes the alias, and the driver check closes the class (any app landing elsewhere).
- One owner: `samples.ROUTES` is the only path→sample map and the Desk's routing owns the paths; `PreviewKeepsStepWithDeskTest` ties them, so a second list cannot drift (the way #512 did).
- Reuse over new mechanism: same `[look] serve`, same `## Looks` block, same failure path as "the page doesn't draw".
- No page of the product changes, so no design-system, mockup or copy change.
- Every change is a flow run: this is a check inside a flow step; it changes no state.

## Constraints & Verification

- `ROUTES` and `UNSAMPLED` are the only lists of Desk paths on the preview side; the preview holds no path list of its own besides `/design`, `/inbox`, `/kept`.
- `/design` keeps answering the design page; `/sample/<key>` keeps working (existing tests).
- A path in neither `ROUTES`, `/design`, `/inbox`, `/kept`, `/sample/*` is 404, as now.
- The path comparison ignores query and fragment; it fails only on a different path.
- Do not add a look field or a page marker; do not special-case a project's pages in `sfactory`.

## Testing Approach

| # | Test | File | Tier | Description |
|---|---|---|---|---|
| 1 | Overview is at `/` | `engine/tests/test_desk_samples.py` | unit | `preview.answer("/")` equals `samples.PAGES["overview"]()` and differs from `/design`; every `ROUTES` path serves its sample and every value is a `PAGES` key |
| 2 | Landing elsewhere fails | `tests/test_look_port.py` | conformance (memory and chrome recording) | A page ending on another path is `ok` False, a `why` naming both paths, no file at `dest` |
| 3 | Preview and Desk in step | `engine/tests/test_desk_samples.py` | unit | `PreviewKeepsStepWithDeskTest`: every `ROUTES` path is answered by `Desk.page` and its sample calls a page function that branch calls; every path the Desk answers is in `ROUTES`, `UNSAMPLED` (with a reason) or the asset/preview-owned sets; no stale entries |
| 4 | Phone and desk width | `tests/test_look_port.py` | conformance | A look with default widths yields shots at 1280 and 390 |

Reuse: `MemoryDriver`, the recorded CDP transport of the existing suite.

## Looks

```toml
[[look]]
id = "overview"
page = "/"
```

## Implementation Checklist

1. [x] Add `ROUTES` and `UNSAMPLED` (completed from `Desk.page`'s branches) to `engine/engine/desk/samples.py`.
2. [x] Change `answer` in `engine/engine/desk/preview.py` to serve `ROUTES` and keep the design page only at `/design`.
3. [x] Add the landing-path check to `plugins/factory/sfactory/look/providers/chrome.py`.
4. [x] Mirror it in `plugins/factory/sfactory/look/providers/memory.py`.
5. [x] Update the contract text in `plugins/factory/sfactory/look/port.py`.
6. [x] Add the route test to `engine/tests/test_desk_samples.py`.
7. [x] Add the keep-in-step class to `engine/tests/test_desk_samples.py`.
8. [x] Add the landing and width conformance cases to `tests/test_look_port.py`.
9. [x] Add the sentence to `docs/factory-toml.md`.
10. [x] Run the tests named in Testing Approach and fix what they report.

## Acceptance Criteria

- [ ] `preview.answer("/")` returns the Overview sample, not the design page (test 1).
- [ ] `samples.ROUTES` is the one path→sample map and the preview reads it.
- [ ] A shot whose page ends on another path than the look's is `ok` False with no image (test 2).
- [ ] A new, renamed or re-drawn Desk page fails `PreviewKeepsStepWithDeskTest`: each `ROUTES` path is answered by `Desk.page` with the page function its sample draws, and every Desk page is in `ROUTES` or `UNSAMPLED` with a reason (test 3).
- [ ] A default look records shots at 1280 and 390 px (test 4).
- [ ] The Overview at `/` draws the Overview, not the sample runs page, at desk and phone width and in both themes (look:overview)

## Open Questions

- [ ] Should a page also say which page it is (a marker the driver compares), so a server answering the right path with the wrong page fails? Recommended: no for now, because the route test proves the preview and a marker is a new mechanism the task rules out; revisit if a project's server misroutes.
- [ ] Pages needing a query (`/run`, `/flow`) are looked at only as `/sample/<key>`. Recommended: accept, because a look cannot carry a query-less real path for them.
- [ ] Build: the recorded DevTools session (`tests/fixtures/look/session.json`, not in the file table) gains the
  `location.href` read the driver now sends, so the replayed suite and CI's real-browser check of the recording agree.
  Recommended and done: the recording must hold every command the driver sends.
- [ ] Build: `engine/tests/test_desk_design.py` (not in the file table) asserted the old preview: the design page at `/`
  and `/engine` a 404. Recommended and done: it now asks `/design` for the design page and an unknown path for the 404;
  `/` is proved to be the Overview in `test_desk_samples`.
- [ ] Build: `desk_branches` as written unions a nested branch's calls into its outer `path in (...)` branch, so
  `/production` drawn with the one-product console (`production`) still passed. Recommended and done: each path takes
  the calls of its most specific branch (fewest paths tested), which catches it; checked by mutating `ROUTES`.
- [ ] Build: `/ci` and `/projects`, `/runs` need no query but have no sample of that page (the `ci` sample is one
  project's `/ci/project`), so they sit in `UNSAMPLED` with that reason. Recommended: add their samples in a later task
  if a change touches them.
- [ ] Build: `.factory.toml`'s `[look]` comment still says the preview is "the Desk's design page"; the build leaves the
  project's rules alone. Recommended: reword it to "the Desk's pages, with sample data" with the next change there.
