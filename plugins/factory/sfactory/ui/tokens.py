"""The factory's design tokens: the one place a colour, a typeface, a type size or a space is defined. Every page the
factory renders (the Solo Desk, the costs page) and every component (sfactory/ui/html.py) takes them from here as CSS
custom properties; no other module writes a colour or a font (a test greps for it).

Colours are Temporal's Web UI's. Red-green safe (CLAUDE.md rule 6): every tone that carries meaning comes with a
shape and a word (sfactory/status.py).

The `tint-*` fills say a flow step's kind (ui.html.NODE_TINTS), always beside its shape and word. They differ in
lightness as well as hue, so they stay apart for that reader too.
"""

from __future__ import annotations

# name → (light, dark)
COLOURS: dict[str, tuple[str, str]] = {
    "bg": ("#ffffff", "#111111"),  # the page
    "card": ("#fbfbfa", "#191919"),  # a raised surface: sidebar, top bar, panels, menus
    "fg": ("#1e1d1b", "#fbfbfa"),  # text
    "muted": ("#544e4c", "#c3c2bb"),  # labels, notes, structure
    "border": ("#1e1d1b1f", "#fbfbfa24"),  # thin translucent borders
    "line": ("#8d8986", "#7b7975"),  # a step's outline and the connectors between steps
    "track": ("#efeeec", "#2a2a28"),  # the empty part of a bar; hover
    "head": ("#f1f0ee", "#222221"),  # a table's header row
    "stripe": ("#f7f7f5", "#161616"),  # every other table row
    "accent": ("#3e63dd", "#3e63dd"),  # the primary button's fill
    "on-accent": ("#ffffff", "#ffffff"),
    "ink": ("#3a5bc7", "#9eb1ff"),  # links, in use, running
    "done": ("#00705f", "#0bd8b6"),  # done (teal)
    "ok": ("#1e1d1b8c", "#fbfbfa8c"),  # fine: deliberately quiet (a meter within budget)
    "warn": ("#8f5300", "#ffca16"),  # attention (amber)
    "danger": ("#c01048", "#ff92ad"),  # failed (crimson)
    "pill-info": ("#e6edfe", "#182449"),
    "pill-done": ("#e0f5ef", "#0d2d2a"),
    "pill-attention": ("#fff1c2", "#302008"),
    "pill-negative": ("#ffe6ec", "#3a141e"),
    "pill-neutral": ("#efeeec", "#2a2a28"),
    "scrim": ("rgb(0 0 0 / .28)", "rgb(0 0 0 / .5)"),
    "shadow": ("rgb(0 0 0 / .12)", "rgb(0 0 0 / .4)"),
    "tint-agent": ("hsl(213 55% 86%)", "hsl(213 34% 19%)"),
    "tint-script": ("hsl(0 0% 95%)", "hsl(0 0% 19%)"),
    "tint-human": ("hsl(45 65% 94%)", "hsl(38 45% 13%)"),
    "tint-production": ("hsl(350 35% 89%)", "hsl(350 35% 13%)"),
    "tint-flow": ("hsl(280 45% 93%)", "hsl(265 25% 13%)"),
}
FONTS = {
    "sans": 'system-ui,-apple-system,"Segoe UI",Roboto,sans-serif',  # everything read
    "mono": "ui-monospace,SFMono-Regular,Menlo,monospace",  # commands, paths, IDs, payloads
}
SIZES = {"title": "24px", "finding": "14px", "figure": "24px", "body": "14px", "note": "12px", "label": "12px",
         "input": "16px"}  # a text box on a phone: iPhone Safari zooms the page on a smaller one
SPACE = {"xs": "4px", "s": "8px", "m": "14px", "l": "22px", "xl": "32px"}
RADIUS = "4px"
TAP = "44px"  # the smallest target a finger hits
CONTROL = "32px"  # a toolbar control under a mouse; TAP under a finger (ui.CSS)
SIDE_WIDTH = "208px"  # the sidebar
TOP_HEIGHT = "48px"  # the top bar
CELL_MEASURE = "32ch"  # the widest a table cell grows before its text is cut: half the 62ch measure of prose (.note, p), so
# two such columns read in the width one line of prose has; chosen, since no state or probe says how wide a cell reads
CELL_MEASURE = "32ch"  # the widest a table cell grows before its text is cut: half the 62ch measure of prose (.note, p), so
# two such columns read in the width one line of prose has; chosen, since no state or probe says how wide a cell reads
PANEL_WIDTH = "720px"  # the panel beside a list, at most
GLANCE_SOURCE = ("Cowan (2001), “The magical number 4 in short-term memory”, Behavioral and Brain Sciences 24(1): "
                 "about four chunks are held at once")
# source: GLANCE_SOURCE — how many items a person takes in at a glance; the default of engine.toml `glance` (display.py)
GLANCE = 4


def css_vars() -> str:
    """The tokens as CSS custom properties, light by default and dark under the reader's preference."""
    light = ";".join(f"--{k}:{v[0]}" for k, v in COLOURS.items())
    dark = ";".join(f"--{k}:{v[1]}" for k, v in COLOURS.items())
    rest = ";".join([*(f"--{k}:{v}" for k, v in FONTS.items()), *(f"--size-{k}:{v}" for k, v in SIZES.items()),
                     *(f"--space-{k}:{v}" for k, v in SPACE.items()), f"--radius:{RADIUS}", f"--tap:{TAP}",
                     f"--control:{CONTROL}", f"--side-width:{SIDE_WIDTH}", f"--top-height:{TOP_HEIGHT}",
                     f"--panel-width:{PANEL_WIDTH}", f"--cell-measure:{CELL_MEASURE}"])
    return (f":root{{{light};{rest};color-scheme:light dark}}\n"
            f"@media (prefers-color-scheme:dark){{:root{{{dark}}}}}\n")
