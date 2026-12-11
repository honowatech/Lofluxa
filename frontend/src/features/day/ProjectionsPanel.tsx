/**
 * Projections d'une date future (RJ-05) : déplaçable projeté par dépôt et produit au début de la journée (RS-07),
 * ressources indisponibles par période (RJ-02).
 */
import { ArrowRight, CalendarClock } from "lucide-react";
import { Link } from "react-router-dom";

import { ErrorState, LoadingState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { fr } from "@/i18n/fr";
import { dayBoundsUtc, EMPTY, formatDateLong, formatDateTime, formatLiters } from "@/lib/format";
import { useStockDepots } from "@/lib/stock/api";
import type { AvailabilityPeriodOut, IsoDate } from "@/lib/types";
import { withDay } from "@/lib/useDay";
import { cn } from "@/lib/utils";

import { usePeriods } from "./v2Api";

const t = fr.screens.day.v2.projections;

const th = "border-b bg-muted px-2 py-1 text-left text-xs font-semibold text-foreground/70";
const td = "border-b px-2 py-1";

function PeriodList({ title, periods }: { title: string; periods: AvailabilityPeriodOut[] }) {
  return (
    <div className="min-w-0">
      <p className="text-xs font-semibold">{title}</p>
      {periods.length === 0 ? (
        <p className="text-xs text-muted-foreground">{t.none}</p>
      ) : (
        <ul className="mt-0.5 flex flex-col gap-0.5" aria-label={title}>
          {periods.map((period) => (
            <li key={period.id} className="text-xs" data-testid="period">
              <span className="num font-medium">{period.resource_label}</span>
              {period.reason && <span> — {period.reason}</span>}
              <span className="block text-muted-foreground">
                {t.period(
                  formatDateTime(period.start_at),
                  period.end_at ? formatDateTime(period.end_at) : null,
                )}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function ProjectionsPanel({ day }: { day: IsoDate }) {
  const at = dayBoundsUtc(day).from;
  const stocks = useStockDepots(at);
  const trucks = usePeriods("truck", day);
  const drivers = usePeriods("driver", day);
  const rows = [...(stocks.data ?? [])].sort(
    (a, b) =>
      a.depot_code.localeCompare(b.depot_code, "fr") || a.product_code.localeCompare(b.product_code, "fr"),
  );

  return (
    <section
      aria-label={t.title(formatDateLong(day))}
      className="flex flex-col gap-2 rounded-md border border-info/30 bg-card p-3"
      data-testid="day-projections"
    >
      <header className="flex flex-wrap items-center gap-2">
        <CalendarClock className="size-4 text-info" aria-hidden />
        <h2 className="text-sm font-semibold first-letter:uppercase">{t.title(formatDateLong(day))}</h2>
        <Button asChild variant="outline" size="sm" className="ml-auto">
          <Link to={withDay("/stocks?time=00:00", day)}>
            {t.openStocks}
            <ArrowRight />
          </Link>
        </Button>
      </header>
      <p className="text-xs text-muted-foreground">{t.hint}</p>
      <div className="grid gap-3 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <div className="min-w-0">
          <p className="mb-1 text-xs font-semibold">{t.stockTitle}</p>
          {stocks.isLoading ? (
            <LoadingState compact />
          ) : stocks.error ? (
            <ErrorState compact error={stocks.error} onRetry={() => void stocks.refetch()} />
          ) : rows.length === 0 ? (
            <p className="text-xs text-muted-foreground">{t.stockEmpty}</p>
          ) : (
            <table aria-label={t.stockCaption} className="w-full border-separate border-spacing-0 text-sm">
              <thead>
                <tr>
                  <th scope="col" className={th}>
                    {t.depot}
                  </th>
                  <th scope="col" className={th}>
                    {t.product}
                  </th>
                  <th scope="col" className={cn(th, "text-right")}>
                    {t.movable}
                  </th>
                  <th scope="col" className={cn(th, "text-right")}>
                    {t.receipts}
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={`${row.depot_id}:${row.product_id}`}>
                    <td className={cn(td, "num")}>{row.depot_code}</td>
                    <td className={td}>{row.product_code}</td>
                    <td className={cn(td, "num text-right font-medium")}>
                      {row.movable_l === null ? (
                        <span className="font-sans text-xs text-warning">{t.notEntered}</span>
                      ) : (
                        formatLiters(row.movable_l)
                      )}
                    </td>
                    <td className={cn(td, "num text-right text-muted-foreground")}>
                      {row.planned_receipts_l > 0 ? formatLiters(row.planned_receipts_l) : EMPTY}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
        <div className="flex min-w-0 flex-col gap-2">
          <p className="text-xs font-semibold">{t.resourcesTitle}</p>
          {trucks.isLoading || drivers.isLoading ? (
            <LoadingState compact />
          ) : trucks.error || drivers.error ? (
            <ErrorState
              compact
              error={trucks.error ?? drivers.error}
              onRetry={() => {
                void trucks.refetch();
                void drivers.refetch();
              }}
            />
          ) : (
            <div className="grid grid-cols-2 gap-3">
              <PeriodList title={t.trucks} periods={trucks.data ?? []} />
              <PeriodList title={t.drivers} periods={drivers.data ?? []} />
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
