"""The factory's design tokens: the one place a colour, a typeface, a type size or a space is defined. Every page the
factory renders (the Factory Desk, the costs page) and every component (sfactory/ui/html.py) takes them from here as CSS
custom properties; no other module writes a colour or a font (a test greps for it).

Colours are red-green safe (CLAUDE.md rule 6): the two tones that carry meaning, attention and negative, are amber and
crimson, which stay apart for a red-green colour-deficient reader, and each always comes with a shape and a word
(sfactory/status.py). Ink (blue) is for links and what is in use; neutral ink for everything else.

The `tint-*` fills say a flow step's kind (ui.html.NODE_TINTS), always beside its shape and word. They differ in
lightness as well as hue, so they stay apart for that reader too.
"""

from __future__ import annotations

# name → (light, dark)
COLOURS: dict[str, tuple[str, str]] = {
    "bg": ("hsl(0 0% 100%)", "hsl(0 0% 9%)"),  # the page
    "card": ("hsl(0 0% 99%)", "hsl(0 0% 12%)"),  # a raised surface: panels, menus, sticky bars
    "fg": ("hsl(0 0% 11%)", "hsl(0 0% 98%)"),  # text and the heaviest ink: the figure that matters
    "muted": ("hsl(0 0% 36%)", "hsl(0 0% 68%)"),  # labels, notes, structure
    "border": ("hsl(0 0% 90%)", "hsl(0 0% 20%)"),  # hairlines
    "line": ("hsl(0 0% 56%)", "hsl(0 0% 48%)"),  # a step's outline and the connectors between steps
    "track": ("hsl(0 0% 93%)", "hsl(0 0% 18%)"),  # the empty part of a bar or a meter
    "ok": ("hsl(0 0% 11% / .55)", "hsl(0 0% 98% / .55)"),  # fine: deliberately quiet
    "warn": ("hsl(34 58% 37%)", "hsl(38 55% 62%)"),  # attention (amber)
    "danger": ("hsl(350 40% 45%)", "hsl(350 48% 70%)"),  # negative (crimson)
    "ink": ("hsl(213 32% 40%)", "hsl(213 34% 70%)"),  # links, in use, the gate
    "scrim": ("rgb(0 0 0 / .28)", "rgb(0 0 0 / .5)"),  # behind a panel that slides over the page
    "shadow": ("rgb(0 0 0 / .12)", "rgb(0 0 0 / .4)"),  # under what floats: a panel, a menu
    "tint-agent": ("hsl(213 55% 86%)", "hsl(213 34% 19%)"),  # a step an agent runs (blue)
    "tint-script": ("hsl(0 0% 95%)", "hsl(0 0% 19%)"),  # a script (grey)
    "tint-human": ("hsl(45 65% 94%)", "hsl(38 45% 13%)"),  # you decide (amber)
    "tint-production": ("hsl(350 35% 89%)", "hsl(350 35% 13%)"),  # touches production (crimson)
    "tint-flow": ("hsl(280 45% 93%)", "hsl(265 25% 13%)"),  # runs a flow (violet)
}
FONTS = {
    "serif": '"Iowan Old Style","Palatino Linotype",Palatino,Georgia,serif',  # titles, findings, figures
    "sans": 'system-ui,-apple-system,"Segoe UI",Roboto,sans-serif',  # everything read
    "mono": "ui-monospace,SFMono-Regular,Menlo,monospace",  # what is typed: commands, paths, IDs
}
# At most three sizes in one display (the data-presentation rule): body, note, and the serif's two roles.
SIZES = {"title": "26px", "finding": "19px", "figure": "26px", "body": "15px", "note": "13px", "label": "12px",
         "input": "16px"}  # a text box on a phone: iPhone Safari zooms the page on a smaller one
SPACE = {"xs": "4px", "s": "8px", "m": "14px", "l": "22px", "xl": "32px"}
RADIUS = "10px"
RADIUS_SMALL = "4px"  # what sits in a line of text: inline code, a chip
TAP = "44px"  # the smallest target a finger hits
CONTROL = "32px"  # a toolbar control under a mouse; TAP under a finger (ui.CSS)
PAGE_WIDTH = "1100px"  # every page's frame, header and content alike: no page sets its own


def css_vars() -> str:
    """The tokens as CSS custom properties, light by default and dark under the reader's preference."""
    light = ";".join(f"--{k}:{v[0]}" for k, v in COLOURS.items())
    dark = ";".join(f"--{k}:{v[1]}" for k, v in COLOURS.items())
    rest = ";".join([*(f"--{k}:{v}" for k, v in FONTS.items()), *(f"--size-{k}:{v}" for k, v in SIZES.items()),
                     *(f"--space-{k}:{v}" for k, v in SPACE.items()), f"--radius:{RADIUS}", f"--radius-s:{RADIUS_SMALL}",
                     f"--tap:{TAP}", f"--control:{CONTROL}", f"--page-width:{PAGE_WIDTH}"])
    return (f":root{{{light};{rest};color-scheme:light dark}}\n"
            f"@media (prefers-color-scheme:dark){{:root{{{dark}}}}}\n")
