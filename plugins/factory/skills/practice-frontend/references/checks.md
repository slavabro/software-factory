# Frontend checks

## Design checks

- Does each screen the design adds or changes say which existing component serves each shape on it, and which data layer feeds it, rather than inventing both? (`frontend.one-component`, `frontend.data-hooks`)
- Does it name the tokens it needs and add any missing one to the design-system module? (`frontend.tokens`)
- For every number: the field it comes from, the formatter, its unit (fraction or percent) and what shows when it is missing, stale or the request fails. (`frontend.formatters`, `frontend.missing-not-zero`, `frontend.states`)
- Is any total or ratio computed in the browser? It must be a server field. (`frontend.no-client-totals`)
- Is the phone layout the base, with one tree for both? (`frontend.one-tree`)
- Does the test plan cover figure math and the rendered missing and signed cases? (`frontend.figure-tests`)
- Figures, colour, sizes, scrolling and chart choices themselves: leave them to `factory:data-presentation`.

## Signs in a diff

Grep the added lines; report only what the diff adds or touches.

- `#[0-9a-fA-F]{3,8}`, `rgb(`, `hsl(`, `style={{` with colour or size, or utility classes with arbitrary values (`[#`, `w-[`) in a component: `frontend.tokens`.
- `toFixed(`, `Intl.NumberFormat`, `toLocaleString`, `toLocaleDateString`, `.toFixed` inside a template, `* 100` next to a `%`, outside the formatter module: `frontend.formatters`, `frontend.percent-unit`.
- `|| 0`, `?? 0`, `Number(` or `parseFloat(` on a fetched field, `value ? ... : 0`, a `$0` or `0%` literal as a fallback: `frontend.missing-not-zero`.
- `.reduce(` summing prices, balances or amounts in a component, `+` between two money fields: `frontend.no-client-totals`.
- `fetch(`, `axios`, `setInterval`, `EventSource`, `WebSocket`, `addEventListener('visibilitychange'` in a presentational component file: `frontend.data-hooks`.
- A request with `data` read but no `error` or `isLoading` branch; `data || []` that turns a failure into an empty table: `frontend.states`.
- A fixed `width`/`min-width` in px with no breakpoint, `window.innerWidth`, `matchMedia` choosing a tree, a `Mobile*` or `*Mobile` component or file: `frontend.one-tree`.
- A new component whose name or markup duplicates one in the shared components folder: `frontend.one-component`.
- `onClick` on a `div` or `span`, `<img>` without `alt`, an input without a label, `outline: none` without a replacement: `frontend.accessible`.
- Optimistic update that sets a total or a derived field from local arithmetic: `frontend.no-optimistic-totals`.
- A new formatter, figure helper or hook file with no test beside it, or a changed one whose tests were not touched: `frontend.figure-tests`.
