/** Les trois stocks par dépôt et produit à un instant (RS-01 à RS-03, RS-07), avec totaux par produit. */
import { ClipboardCheck, TriangleAlert } from "lucide-react";
import { useMemo } from "react";

import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { fr } from "@/i18n/fr";
import { EMPTY, formatDateTime, formatLiters, formatSigned } from "@/lib/format";
import { useStockDepots } from "@/lib/stock/api";
import type { IsoDateTime, StockDepotOut } from "@/lib/types";
import { cn } from "@/lib/utils";

import type { CountTarget } from "./CountDialog";

const t = fr.screens.stock.table;

const th = "sticky top-0 border-b bg-muted px-3 py-1.5 text-left text-xs font-semibold text-foreground/70";
const td = "border-b px-3 py-1.5";

function Variance({ value }: { value: number | null }) {
  if (value === null) return null;
  if (value === 0)
    return <span className="num text-xs text-muted-foreground">{formatSigned(0, 0, "L")}</span>;
  return (
    <Badge tone="warning" title={value > 0 ? t.variancePositive : t.varianceNegative} data-rule="RS-02">
      <span className="num">{formatSigned(value, 0, "L")}</span>
    </Badge>
  );
}

interface Totals {
  product: string;
  movable: number | null;
  transit: number;
  real: number | null;
}

export function StocksTable({
  at,
  future,
  canCount,
  onCount,
}: {
  at: IsoDateTime | null;
  future: boolean;
  canCount: boolean;
  onCount: (target: CountTarget) => void;
}) {
  const stocks = useStockDepots(at);

  const { rows, totals } = useMemo(() => {
    const list = [...(stocks.data ?? [])].sort(
      (a, b) =>
        a.depot_code.localeCompare(b.depot_code, "fr") || a.product_code.localeCompare(b.product_code, "fr"),
    );
    const byProduct = new Map<string, Totals>();
    for (const row of list) {
      const total = byProduct.get(row.product_code) ?? {
        product: row.product_code,
        movable: 0,
        transit: 0,
        real: 0,
      };
      total.movable = row.movable_l === null || total.movable === null ? null : total.movable + row.movable_l;
      total.transit += row.in_transit_l;
      total.real = row.real_l === null || total.real === null ? null : total.real + row.real_l;
      byProduct.set(row.product_code, total);
    }
    return {
      rows: list,
      totals: [...byProduct.values()].sort((a, b) => a.product.localeCompare(b.product, "fr")),
    };
  }, [stocks.data]);

  if (stocks.isLoading) return <LoadingState />;
  if (stocks.error && !stocks.data)
    return <ErrorState error={stocks.error} onRetry={() => void stocks.refetch()} />;
  if (rows.length === 0)
    return (
      <EmptyState
        title={t.empty}
        description={t.emptyHint}
        action={
          canCount && (
            <Button size="sm" onClick={() => onCount({})}>
              <ClipboardCheck />
              {t.newCount}
            </Button>
          )
        }
      />
    );

  const liters = (value: number | null) =>
    value === null ? (
      <span className="flex items-center justify-end gap-1 font-sans text-xs text-warning">
        <TriangleAlert className="size-3" aria-hidden />
        {t.notEntered}
      </span>
    ) : (
      formatLiters(value)
    );

  const depotSpan = new Map<string, number>();
  for (const row of rows) depotSpan.set(row.depot_id, (depotSpan.get(row.depot_id) ?? 0) + 1);
  const firstOfDepot = (row: StockDepotOut, index: number) =>
    index === 0 || rows[index - 1].depot_id !== row.depot_id;

  return (
    <div className="flex min-h-0 flex-col gap-3">
      <div className="overflow-auto rounded-md border bg-card">
        <table
          aria-label={t.caption}
          className="w-full border-separate border-spacing-0 text-sm"
          data-testid="stock-table"
        >
          <thead>
            <tr>
              <th scope="col" className={th}>
                {t.depot}
              </th>
              <th scope="col" className={th}>
                {t.product}
              </th>
              <th scope="col" className={cn(th, "text-right")}>
                {future ? t.movableProjected : t.movable}
              </th>
              <th scope="col" className={cn(th, "text-right")}>
                {t.inTransit}
              </th>
              <th scope="col" className={cn(th, "text-right")}>
                {t.real}
              </th>
              <th scope="col" className={th}>
                {t.lastCount}
              </th>
              <th scope="col" className={cn(th, "text-right")}>
                {t.plannedReceipts}
              </th>
              {canCount && (
                <th scope="col" className={th}>
                  <span className="sr-only">{t.actions}</span>
                </th>
              )}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, index) => (
              <tr
                key={`${row.depot_id}:${row.product_id}`}
                data-testid={`stock-row-${row.depot_code}-${row.product_code}`}
              >
                {firstOfDepot(row, index) && (
                  <th
                    scope="rowgroup"
                    rowSpan={depotSpan.get(row.depot_id)}
                    className={cn(td, "align-top text-left font-medium")}
                  >
                    <span className="num">{row.depot_code}</span>
                  </th>
                )}
                <td className={td}>{row.product_code}</td>
                <td className={cn(td, "num text-right font-medium")} data-col="movable">
                  {liters(row.movable_l)}
                </td>
                <td className={cn(td, "num text-right")} data-col="transit">
                  {formatLiters(row.in_transit_l)}
                </td>
                <td className={cn(td, "num text-right text-foreground/80")} data-col="real">
                  {row.real_l === null ? EMPTY : formatLiters(row.real_l)}
                </td>
                <td className={td}>
                  {row.last_count_at ? (
                    <span className="flex items-center gap-2">
                      <span className="num text-xs text-muted-foreground">
                        {formatDateTime(row.last_count_at)}
                      </span>
                      <Variance value={row.last_count_variance_l} />
                    </span>
                  ) : (
                    <span className="text-xs text-muted-foreground">{t.noCount}</span>
                  )}
                </td>
                <td className={cn(td, "num text-right")}>
                  {row.planned_receipts_l > 0 ? formatLiters(row.planned_receipts_l) : EMPTY}
                </td>
                {canCount && (
                  <td className={cn(td, "w-px whitespace-nowrap text-right")}>
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => onCount({ depotId: row.depot_id, productId: row.product_id })}
                      aria-label={t.countFor(row.depot_code, row.product_code)}
                    >
                      <ClipboardCheck />
                      {t.count}
                    </Button>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <section aria-label={t.totals} className="flex flex-col gap-1.5">
        <h2 className="text-xs font-semibold uppercase tracking-wide text-foreground/70">{t.totals}</h2>
        <div className="grid grid-cols-[repeat(auto-fill,minmax(15rem,1fr))] gap-2">
          {totals.map((total) => (
            <dl
              key={total.product}
              className="grid grid-cols-[auto_1fr] gap-x-3 rounded-md border bg-card px-3 py-2 text-sm"
              data-testid={`stock-total-${total.product}`}
            >
              <dt className="col-span-2 mb-1 text-xs font-semibold">{t.totalFor(total.product)}</dt>
              <dt className="text-xs text-muted-foreground">{future ? t.movableProjected : t.movable}</dt>
              <dd className="num text-right">
                {total.movable === null ? EMPTY : formatLiters(total.movable)}
              </dd>
              <dt className="text-xs text-muted-foreground">{t.inTransit}</dt>
              <dd className="num text-right">{formatLiters(total.transit)}</dd>
              <dt className="text-xs text-muted-foreground">{t.real}</dt>
              <dd className="num text-right font-semibold">
                {total.real === null ? EMPTY : formatLiters(total.real)}
              </dd>
            </dl>
          ))}
        </div>
      </section>
      {stocks.error && <p className="text-xs text-warning">{stocks.error.message}</p>}
    </div>
  );
}
