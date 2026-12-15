# mockup.html spec

Used by `design-task` and `review-design`. Only for a design that changes what a person sees (a page, a component, a
screen). The file sits next to `design.md`.

The mockup is part of the approval: the approver must see what the real screen will look like with real data. It must
look like it belongs in the product, not like a design showcase.

- **Real data shapes.** Read the code that produces the data shown (models, queries, API responses) and use the real
  field names, value types and realistic values. Where sources return different shapes, show both.
- **The product's own look.** Find the project's design tokens (colours, radius, type, spacing) and its UI rules in
  its CLAUDE.md files and the design system files they name. Copy token values from those files; never type them from
  memory.
- **Meaning never rests on red against green alone.** Every good/bad or up/down carries a sign, a word or a shape
  as well; use a colour pair people with red-green colour deficiency can tell apart.
- **Fits phone and desk.** Show it at desk width and at 390 px (two frames side by side, or a width toggle). One
  component tree serves both; a wide table scrolls inside its own container.
- **Standalone.** One HTML file, inline data, no API calls, system fonts, no external dependency other than one
  styling CDN script if the product uses that library.
- A visible banner: "MOCKUP: not production code".
