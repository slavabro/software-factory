# #300: One page frame for every factory page

**Design:** awaiting review

## Description

The Backlog pages are wider than every other Desk page, so the header and the content jump left when you open them.
The cause: `engine/engine/desk/backlog_pages.py` overrides the page frame with
`body:has(.bview) .wrap{max-width:min(1760px,…)}` and `body:has(.pgrid) .wrap{max-width:min(1440px,…)}`, and the header
uses the same `.wrap`. The frame moves into the design system (one width token, one rule), the overrides are deleted, and
a test stops a page from setting its own frame again. The costs page file (`costpage.py`, 1120px) takes the same frame.

## Files to Create/Modify

| # | File | Action | Description |
|---|---|---|---|
| 1 | `plugins/factory/sfactory/ui/tokens.py` | Modify | `PAGE_WIDTH`, emitted as `--page-width` |
| 2 | `plugins/factory/sfactory/ui/html.py` | Modify | `CSS` owns `.wrap` and the reserved scrollbar space |
| 3 | `engine/engine/desk/pages.py` | Modify | delete its `.wrap` rule |
| 4 | `engine/engine/desk/backlog_pages.py` | Modify | delete the two widening rules and `.view-plan` |
| 5 | `plugins/factory/sfactory/costpage.py` | Modify | use `<main class="wrap">`; delete its own width |
| 6 | `tests/test_design_system.py` | Modify | the frame has one owner |
| 7 | `docs/designs/design-system.md` | Modify | say where the frame lives |

## Technical Design

| Decision | Choice | Rationale |
|---|---|---|
| Width | 1100px on every page, the board included | it is what every other Desk page uses; the board already scrolls sideways inside `.kanban` |
| Owner | `ui/tokens.py` (value), `ui/html.py` (rule) | the design system is the central place the task asks for |
| Scrollbar | `html{scrollbar-gutter:stable}` | a long page and a short one must not differ by half a scrollbar where scrollbars take space |

```python
# plugins/factory/sfactory/ui/tokens.py  (add after TAP)
PAGE_WIDTH = "1100px"  # every page's frame, header and content alike: no page sets its own
```

```python
# plugins/factory/sfactory/ui/tokens.py  (in css_vars(): replace the `rest = ...` statement)
    rest = ";".join([*(f"--{k}:{v}" for k, v in FONTS.items()), *(f"--size-{k}:{v}" for k, v in SIZES.items()),
                     *(f"--space-{k}:{v}" for k, v in SPACE.items()), f"--radius:{RADIUS}", f"--radius-s:{RADIUS_SMALL}",
                     f"--tap:{TAP}", f"--page-width:{PAGE_WIDTH}"])
```

```python
# plugins/factory/sfactory/ui/html.py  (in CSS: these lines replace the single `*{box-sizing:border-box}` line)
*{box-sizing:border-box}
html{scrollbar-gutter:stable}
.wrap{max-width:var(--page-width);margin:0 auto;padding:12px 16px}
```

```python
# engine/engine/desk/pages.py  (STYLE: delete this line, keep `header.top .wrap{...}`)
.wrap{max-width:1100px;margin:0 auto;padding:12px 16px}
```

```python
# engine/engine/desk/backlog_pages.py  (STYLE: delete these three lines)
body:has(.bview) .wrap{max-width:min(1760px,calc(100vw - 48px))}
body:has(.pgrid) .wrap{max-width:min(1440px,calc(100vw - 48px))}
.view-plan{max-width:1100px}
```

```python
# plugins/factory/sfactory/costpage.py  (CSS: replace the `main{max-width:1120px;...}` line)
main.wrap{padding-top:24px;padding-bottom:48px}
```

```python
# plugins/factory/sfactory/costpage.py  (in render(): replace `<body><main>`; the closing `</main>` stays)
<body><main class="wrap">
```

```python
# tests/test_design_system.py  (add below the STYLESHEET constant)
FRAME = re.compile(r"(?:\.wrap|\bmain)\b[^{}]*\{[^}]*\b(?:max-width|min-width|width|margin)\s*:")
```

```python
# tests/test_design_system.py  (add to DesignSystemTest)
    def test_every_page_has_the_one_frame(self):
        self.assertIn(".wrap{max-width:var(--page-width);margin:0 auto;", ui.CSS)
        self.assertIn(f"--page-width:{tokens.PAGE_WIDTH}", ui.CSS)
        self.assertIn("html{scrollbar-gutter:stable}", ui.CSS)
        for path in PAGES:
            for css in stylesheets(path):
                self.assertEqual(FRAME.findall(css), [], f"{path.name}: the page frame belongs to sfactory/ui")
        desk = (ROOT / "engine" / "engine" / "desk" / "pages.py").read_text()
        costs = (ROOT / "plugins" / "factory" / "sfactory" / "costpage.py").read_text()
        self.assertIn('<main class="wrap">', desk)
        self.assertIn('<main class="wrap">', costs)
```

In `docs/designs/design-system.md`, "The parts" table: add "the page width (`--page-width`)" to the `ui/tokens.py` row
and "the page frame (`.wrap`: one width, the same place on every page)" to the `ui/html.py` row. Under "Held by tests",
add that a page stylesheet that sets the frame's width or margin fails.

## Constraints & Verification

- No page stylesheet sets `width`, `max-width` or `margin` on `.wrap` or `main`. No per-page wide variant.
- A wide table or board scrolls inside its own box (`.kanban`, `.scroll`), never by widening the page.
- Do not touch the drawer's widths (`.drawer.wide`): it overlays the page and is not the frame.
- The gate is `factory verify`.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|---|---|---|---|
| 1 | `test_every_page_has_the_one_frame` | `tests/test_design_system.py` | unit | fails today on the four local frame rules; passes after |
| 2 | by eye (the person, on the running Desk) | none | manual | on a wide window, open Overview, Backlog, a project's board and Runs: "Factory Desk" and the title do not move |

## Implementation Checklist

1. [x] Add `FRAME` and `test_every_page_has_the_one_frame` to `tests/test_design_system.py`; see it fail.
2. [x] Add `PAGE_WIDTH` and `--page-width` in `plugins/factory/sfactory/ui/tokens.py`.
3. [x] Add the scrollbar and `.wrap` rules to `plugins/factory/sfactory/ui/html.py`.
4. [x] Delete the `.wrap` rule in `engine/engine/desk/pages.py`.
5. [x] Delete the three rules in `engine/engine/desk/backlog_pages.py`.
6. [x] Move `plugins/factory/sfactory/costpage.py` onto `.wrap`.
7. [x] Update `docs/designs/design-system.md`.
8. [x] Run `factory verify` and fix what it reports.

## Acceptance Criteria

- [ ] `tokens.PAGE_WIDTH` is the only place the page width is written.
- [ ] `ui.CSS` is the only stylesheet that sets the frame's width and centring.
- [ ] No rule in `backlog_pages.py` changes `.wrap`.
- [ ] The costs page file uses `<main class="wrap">`.
- [ ] `test_every_page_has_the_one_frame` passes.

## Open Questions

- [ ] Should the board stay wider than other pages? Recommended: no, one width everywhere, because the task asks for one
  standard. The cost: the board shows about four columns at a time instead of up to seven on a large screen, and you
  scroll it sideways. If you want it wider, the better choice is to raise `PAGE_WIDTH` for all pages, not to widen one.
- [ ] Should the generated costs page file change too (1120px to 1100px)? Recommended: yes, because "all pages" includes it.
