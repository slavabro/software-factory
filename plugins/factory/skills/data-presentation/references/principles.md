# Tufte's principles, distilled

Sources: *The Visual Display of Quantitative Information* (VDQI, 1983/2001), *Envisioning Information* (EI, 1990),
*Visual Explanations* (VE, 1997), *Beautiful Evidence* (BE, 2006).

Each principle ends with the question to ask of any display in this project.

---

## Contents

- [1. Graphical excellence (VDQI ch. 1)](#1-graphical-excellence-vdqi-ch-1)
- [2. Graphical integrity (VDQI ch. 2)](#2-graphical-integrity-vdqi-ch-2)
- [3. Data-ink (VDQI ch. 4)](#3-data-ink-vdqi-ch-4)
- [4. Chartjunk (VDQI ch. 5)](#4-chartjunk-vdqi-ch-5)
- [5. Data density and the shrink principle (VDQI ch. 8)](#5-data-density-and-the-shrink-principle-vdqi-ch-8)
- [6. Small multiples (VDQI ch. 8, EI ch. 4)](#6-small-multiples-vdqi-ch-8-ei-ch-4)
- [7. Layering and separation (EI ch. 3)](#7-layering-and-separation-ei-ch-3)
- [8. Colour (EI ch. 5)](#8-colour-ei-ch-5)
- [9. Micro/macro readings (EI ch. 2)](#9-micromacro-readings-ei-ch-2)
- [10. Sparklines (BE ch. 2)](#10-sparklines-be-ch-2)
- [11. Integrating words, numbers, images (BE ch. 4, VE)](#11-integrating-words-numbers-images-be-ch-4-ve)
- [12. Tables (VDQI, BE)](#12-tables-vdqi-be)
- [13. Content-responsive design (BE ch. 5)](#13-content-responsive-design-be-ch-5)

## 1. Graphical excellence (VDQI ch. 1)

Graphical excellence is "that which gives to the viewer the greatest number of ideas in the shortest time with the
least ink in the smallest space." A good display shows the data, induces thought about the *substance* rather than the
design, avoids distortion, makes large data sets coherent, encourages comparison, and reveals the data at several
levels — from overview to fine structure.

**Ask:** *What does the principal understand in the first two seconds, and what more do they find in the next twenty?*

## 2. Graphical integrity (VDQI ch. 2)

- **Lie Factor** = size of effect shown in graphic ÷ size of effect in data. Aim for 1.0.
- The representation of numbers, as physically measured on the surface, should be directly proportional to the
  quantities represented → bars and areas start at zero.
- Clear, detailed, thorough labelling defeats distortion. Label important events in the data.
- Show data variation, not design variation. Don't vary scales, colours, or styles between panels without meaning.
- In time series of money, deflated / standardised units are usually better than nominal ones (inflation-adjusted,
  indexed to 100, or in base currency with FX made explicit).
- The number of information-carrying dimensions should not exceed the number of dimensions in the data (no 3D bars,
  no area-scaled icons for 1-D values).
- Graphics must not quote data out of context — always answer "compared to what?"

**Ask:** *Would the principal draw the same conclusion from the raw numbers?*

## 3. Data-ink (VDQI ch. 4)

**Data-ink ratio** = ink used to show data ÷ total ink. Maximise it, within reason:
1. Above all else show the data.
2. Maximise the data-ink ratio.
3. Erase non-data-ink.
4. Erase redundant data-ink.
5. Revise and edit.

**Ask:** *What can be erased without losing information?*

## 4. Chartjunk (VDQI ch. 5)

Interior decoration of graphics that doesn't tell the viewer anything new: moiré/hatching, heavy grids, "ducks"
(the graphic as a decorative object), gradients, shadows, 3D, gratuitous colour, ornamental icons. Modern equivalents:
glassmorphism in the plot area, glowing lines, animated count-ups, decorative donuts holding one number.

**Ask:** *Is this ink here because of the data, or because of the designer?*

## 5. Data density and the shrink principle (VDQI ch. 8)

Data density = entries in the data matrix ÷ area of the display. High-density displays are fine when well organised;
the eye can resolve far more than most dashboards offer. Graphics can be shrunk dramatically without losing
legibility — the basis of sparklines and small multiples.

**Ask:** *Is this card using a 300px chart to show three numbers?*

## 6. Small multiples (VDQI ch. 8, EI ch. 4)

"At the heart of quantitative reasoning is a single question: Compared to what?" Small multiples — the same chart
design repeated over a series of panels, on the same scales — are the best answer for comparisons across projects,
steps, models, or time windows. Once the reader learns one panel, they've learned them all.

**Ask:** *Is a legend with eight colours doing a job that eight aligned panels would do better?*

## 7. Layering and separation (EI ch. 3)

Use visual hierarchy so the most important layer pops and supporting layers recede. "1 + 1 = 3": two adjacent
heavy elements create a third, unintended one (the gap between them). Use the lightest effective visual difference:
muted greys for structure, one accent colour for the point.

**Ask:** *If I squint, is the important thing the darkest thing?*

## 8. Colour (EI ch. 5)

Colour to label, to measure, to represent reality, to enliven — in that order of usefulness. Use muted colours for
large areas and strong colours sparingly; a palette from nature; avoid rainbow scales for ordered data. Colour must
never be the only channel (accessibility, print, dark mode).

**For this principal:** mild red-green colour-vision deficiency (the factory's CLAUDE.md rule 6). Tufte's "colour
must never be the only channel" is therefore a hard rule, and a green-good/red-bad pairing is replaced by a word,
sign or shape, with blue/orange when a colour pair is needed. Roughly 1 in 12 men share some form of this; designing
for it is also simply better design (Tufte: use the lightest effective *difference*, and lightness reads for everyone).

**Ask:** *Does each colour mean something, and would the display still work in greyscale?*

## 9. Micro/macro readings (EI ch. 2)

Detailed displays can simplify: the macro structure gives the overview, the micro detail rewards close reading —
"to clarify, add detail." Clutter is a failure of design, not an attribute of information.

**Ask:** *Does the overview survive the detail, and does the detail survive the overview?*

## 10. Sparklines (BE ch. 2)

"Data-intense, design-simple, word-sized graphics." Placed inline with text or beside a number in a table, a sparkline
gives the trend without a chart. Typical: no axes, no gridlines, a marked last point (and optionally min/max), a
light band for a normal range.

**Ask:** *Does this number need a whole chart, or a word-sized trend next to it?*

## 11. Integrating words, numbers, images (BE ch. 4, VE)

Words, numbers, and graphics are all evidence; separate them by content, not by mode. Put annotations on the graphic,
next to what they describe. Avoid the PowerPoint cognitive style: fragmenting reasoning into bullets and isolated
cards. Causality and mechanism should be visible — show the cause next to the effect.

**Ask:** *Is the explanation where the eye already is?*

## 12. Tables (VDQI, BE)

Tables are often better than graphics for small data sets (< ~20 numbers): exact, compact, sortable. A good table
has minimal rules, aligned decimals, units in headers, and an ordering that supports the comparison being made.

**Ask:** *Would a five-row table be clearer than this chart?*

## 13. Content-responsive design (BE ch. 5)

Evidence presentation is about the content; "the design should be transparent." Don't let a template, a grid of
identical cards, or a component library's defaults dictate how a particular piece of data is shown.

**Ask:** *Was this form chosen for this data, or reused because the component already existed?*
