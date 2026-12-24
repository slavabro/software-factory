# #528: The look step draws the sample page instead of the page the change touched

**Design:** awaiting review

## Description

`engine/engine/desk/preview.py` (the project's `[look] serve`) answers `/` with the design-system page ("Sample runs"),
but `/` is the Desk's Overview. A look of `page = "/"` therefore draws the wrong page and passes (#512), and the
preview serves the other Desk pages only under `/sample/<key>`, so a look naming the page's real path gets a 404 or
the sample page. The fix: the preview answers each Desk path that needs no arguments with that page's sample, the
design page only at `/design`, and a look fails when the browser did not end on the path it named.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `engine/engine/desk/samples.py` | Modify | `ROUTES`: the Desk's real path of each sample that needs no arguments, one owner of "path → sample" |
| 2 | `engine/engine/desk/preview.py` | Modify | Answer `ROUTES` paths with their sample; `/` stops being the design page; `/design` unchanged |
| 3 | `plugins/factory/sfactory/look/providers/chrome.py` | Modify | After load, a page whose final path is not the named one is a failed shot |
| 4 | `plugins/factory/sfactory/look/providers/memory.py` | Modify | Same rule in the recording driver |
| 5 | `plugins/factory/sfactory/look/port.py` | Modify | Contract: a landing on another path is "the page does not draw" |
| 6 | `engine/tests/test_desk_samples.py` | Modify | Routes serve their sample; `/` is the Overview |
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
| Phone width | No change: `[look] widths` already defaults to 1280 and 390 | Item 3 is proved by a test that a default look records both |

```python
# engine/engine/desk/samples.py  (after PAGES)
ROUTES: dict[str, str] = {"/": "overview", "/flows": "flows", "/engine": "engine", "/deploy": "deploy",
                          "/fleet": "fleet", "/costs": "costs", "/production": "production"}
"""The Desk's own path of each sample whose real page needs no query: a look names the path the change touched."""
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

Docs line (`docs/factory-toml.md`, under `[look]`): "A look fails when the page ends on another path than the one it names."

## Principles

- Root cause, not instance: the preview aliased a real Desk path to another page; the route table removes the alias, and the driver check closes the class (any app landing elsewhere).
- One owner: `samples.ROUTES` is the only path→sample map; no second list in the preview.
- Reuse over new mechanism: same `[look] serve`, same `## Looks` block, same failure path as "the page doesn't draw".
- No page of the product changes, so no design-system, mockup or copy change.
- Every change is a flow run: this is a check inside a flow step; it changes no state.

## Constraints & Verification

- `/design` keeps answering the design page; `/sample/<key>` keeps working (existing tests).
- A path in neither `ROUTES`, `/design`, `/inbox`, `/kept`, `/sample/*` is 404, as now.
- The path comparison ignores query and fragment; it fails only on a different path.
- Do not add a look field or a page marker; do not special-case a project's pages in `sfactory`.

## Testing Approach

| # | Test | File | Tier | Description |
|---|---|---|---|---|
| 1 | Overview is at `/` | `engine/tests/test_desk_samples.py` | unit | `preview.answer("/")` equals `samples.PAGES["overview"]()` and differs from `/design`; every `ROUTES` path serves its sample and every value is a `PAGES` key |
| 2 | Landing elsewhere fails | `tests/test_look_port.py` | conformance (memory and chrome recording) | A page ending on another path is `ok` False, a `why` naming both paths, no file at `dest` |
| 3 | Phone and desk width | `tests/test_look_port.py` | conformance | A look with default widths yields shots at 1280 and 390 |

Reuse: `MemoryDriver`, the recorded CDP transport of the existing suite.

## Looks

```toml
[[look]]
id = "overview"
page = "/"
```

## Implementation Checklist

1. Add `ROUTES` to `engine/engine/desk/samples.py`.
2. Change `answer` in `engine/engine/desk/preview.py` to serve `ROUTES` and keep the design page only at `/design`.
3. Add the landing-path check to `plugins/factory/sfactory/look/providers/chrome.py`.
4. Mirror it in `plugins/factory/sfactory/look/providers/memory.py`.
5. Update the contract text in `plugins/factory/sfactory/look/port.py`.
6. Add the route test to `engine/tests/test_desk_samples.py`.
7. Add the landing and width conformance cases to `tests/test_look_port.py`.
8. Add the sentence to `docs/factory-toml.md`.
9. Run the tests named in Testing Approach and fix what they report.

## Acceptance Criteria

- [ ] `preview.answer("/")` returns the Overview sample, not the design page (test 1).
- [ ] `samples.ROUTES` is the one path→sample map and the preview reads it.
- [ ] A shot whose page ends on another path than the look's is `ok` False with no image (test 2).
- [ ] A default look records shots at 1280 and 390 px (test 3).
- [ ] The Overview at `/` draws the Overview, not the sample runs page, at desk and phone width and in both themes (look:overview)

## Open Questions

- [ ] Should a page also say which page it is (a marker the driver compares), so a server answering the right path with the wrong page fails? Recommended: no for now, because the route test proves the preview and a marker is a new mechanism the task rules out; revisit if a project's server misroutes.
- [ ] Pages needing a query (`/run`, `/flow`) are looked at only as `/sample/<key>`. Recommended: accept, because a look cannot carry a query-less real path for them.
