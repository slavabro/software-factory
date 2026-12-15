---
name: practice-frontend
description: "Best practice for building web UI code: phone-first, one component tree, design tokens, one formatter per value kind, missing is not zero, one data layer, states. Use when designing or changing components, pages, styles or anything that renders a number."
metadata:
  department: design
---

# Frontend practice

The reviewer reads `references/checks.md` (its test is `references/fixture.md`); the project's addendum is shown by `factory practices show frontend`. What people see and read (colour, figures, Tufte) is `factory:data-presentation`; this is how the code is built.

## Digest

- frontend.one-tree: Build one component tree styled phone-first with breakpoints widening it; never a second component, route or script device check per device.
- frontend.one-component: Reuse the project's existing component for a shape (stat, delta, table, empty state) before writing another; one source per component.
- frontend.tokens: Take every colour, size, space and radius in a component from the project's one token module (named in its CLAUDE.md); add a named token there instead of a literal. What the values should be: `factory:data-presentation`.
- frontend.formatters: Format every figure with a unit (money, percent, date, quantity) only through the project's one formatter for that kind; never `toFixed`, `Intl.NumberFormat` or `toLocale*String` in a component. How it is shown: `factory:data-presentation`.
- frontend.percent-unit: Make a figure's unit explicit at the formatter boundary (fraction or already percent), so no caller multiplies by 100 on its own.
- frontend.missing-not-zero: Show an absent, null or failed value with the project's one missing mark; never coerce it to 0, "$0" or an empty string (`|| 0`, `?? 0`, `Number(x)`). Storage and API side: `data-layer.exact-numbers`.
- frontend.no-client-totals: Show totals and ratios the server or data layer computed; never recompute one in a component from rounded or displayed values. Exact money: `data-layer.exact-numbers`.
- frontend.data-hooks: Network access sits in one data layer (hook, service, loader or server component) over the project's one client; a presentational component does not fetch, poll or open streams.
- frontend.states: Every fetched view renders loading, empty, error and long-content states, and a failed request never shows as empty data.
- frontend.no-optimistic-totals: Apply an optimistic edit only to the edited record, replace it by the server's answer, roll back on error, and never recompute server-made figures locally.
- frontend.accessible: Use native elements (button, a, label, input) with accessible names, visible focus and a sensible keyboard order. Sizes and contrast: `factory:data-presentation`.
- frontend.figure-tests: Put figure math and each formatter's edge cases (zero, negative, missing, rounding) in unit tests, and test that the rendered text shows the missing mark and the sign.

## Why and how

- A figure is a decision input, so its one source matters more than its looks: a second formatter or an ad-hoc `toFixed` is how the same number reads two ways on two screens. When a needed format is absent, add it to the formatter module with a test, then use it.
- Zero and missing mean different things (none versus unknown). A default of `0` makes a failed fetch look like a result; keep `null` through the view and let the formatter print the missing mark.
- A component that fetches is untestable, duplicates caching and polling, and cannot share loading state; the data layer owns the request, its refresh and its invalidation.
- Check a change at phone width first and then desk; the base styles are the phone's.

### React and Next, if used

- Server state belongs in the project's query hook (not `useEffect` + `useState`); derive display values with `useMemo` from the fetched data, not in state.
- Choose the router the project already uses and do not mix the two (`next/router` against `next/navigation`).
- Key lists by a stable id, never the index when rows can reorder; effects clean up their timers and listeners.
- A CSS-in-JS or utility-class setup is the project's fact (its CLAUDE.md); the rule is only that the class strings come from tokens.
