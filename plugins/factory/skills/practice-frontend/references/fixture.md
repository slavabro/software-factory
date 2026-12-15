# Fixture

Run against `lens-practice` in code mode; the first breaks one rule, the second is fine.

## Breaks `frontend.missing-not-zero`

```tsx
export function StockRow({ id }: { id: string }) {
  const { data, error, isLoading, refetch } = useItem(id);
  if (isLoading) return <RowSkeleton />;
  if (error) return <RowError retry={refetch} />;
  if (!data) return <RowEmpty />;
  const price = data?.price || 0;
  return <td className={TEXT.figure}>{formatMoney(price)}</td>;
}
```

Expected finding: `[major] StockRow.tsx: a missing price renders as zero through `|| 0`. Fix: pass `data.price` (null kept) to the project's money formatter, which prints the missing mark.` (`frontend.missing-not-zero`). No other finding.

## Fine

```tsx
export function StockRow({ id }: { id: string }) {
  const { data, error, isLoading, refetch } = useItem(id);
  if (isLoading) return <RowSkeleton />;
  if (error) return <RowError retry={refetch} />;
  if (!data) return <RowEmpty />;
  return <td className={TEXT.figure}>{formatMoney(data.price)}</td>;
}
```

Expected: `No findings.` (a null price reaches `formatMoney`, which shows the missing mark).
