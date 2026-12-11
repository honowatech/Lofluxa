/**
 * Commandes à replanifier (RJ-04) : non servies, reportées ou au reliquat non livré, avec date d'origine et
 * ancienneté ; reconfirmation en lot sur le jour J (`POST /orders/replan`).
 */
import { CalendarCheck } from "lucide-react";
import { useState } from "react";

import { useConfirm } from "@/components/ConfirmDialog";
import { notify } from "@/components/notify";
import { ErrorState, LoadingState, Spinner } from "@/components/states";
import { StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { fr } from "@/i18n/fr";
import { formatDate, formatLiters } from "@/lib/format";
import type { IsoDate } from "@/lib/types";
import { cn } from "@/lib/utils";

import { useReplanOrders, useToReplan } from "./v2Api";

const t = fr.screens.day.v2.replan;

const th = "border-b bg-muted px-2 py-1 text-left text-xs font-semibold text-foreground/70";
const td = "border-b px-2 py-1";

export function ReplanPanel({
  day,
  canWrite,
  pastDay,
}: {
  day: IsoDate;
  canWrite: boolean;
  pastDay: boolean;
}) {
  const orders = useToReplan(day);
  const replan = useReplanOrders();
  const confirm = useConfirm();
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const rows = orders.data ?? [];
  const visibleSelected = rows.filter((order) => selected.has(order.id)).map((order) => order.id);
  const writable = canWrite && !pastDay;

  if (!orders.isLoading && !orders.error && rows.length === 0) return null;

  const all = rows.length > 0 && visibleSelected.length === rows.length;
  const toggle = (id: string) =>
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const submit = async () => {
    const n = visibleSelected.length;
    if (n === 0) return;
    if (!(await confirm({ title: t.confirmTitle, description: t.confirmBody(n, formatDate(day)) }))) return;
    try {
      const result = await replan.mutateAsync({ order_ids: visibleSelected, day });
      setSelected(new Set());
      // Résultat par commande : une refusée n'empêche pas les autres (réponse 200).
      if (result.failed > 0)
        notify.warning(
          t.partial(result.replanned, result.failed, formatDate(day)),
          result.results
            .map((item) => item.error?.message)
            .filter(Boolean)
            .join(" "),
        );
      else notify.success(t.done(result.replanned, formatDate(day)));
    } catch (error) {
      notify.apiError(error, t.failed);
    }
  };

  return (
    <section
      aria-label={t.title}
      className="flex flex-col gap-2 rounded-md border bg-card p-3"
      data-testid="day-replan"
    >
      <header className="flex flex-wrap items-center gap-2">
        <h2 className="text-sm font-semibold">{t.title}</h2>
        <span className="num rounded-full bg-warning-soft px-1.5 text-2xs font-medium text-warning">
          {rows.length}
        </span>
        {writable && (
          <Button
            size="sm"
            className="ml-auto"
            onClick={() => void submit()}
            disabled={visibleSelected.length === 0 || replan.isPending}
          >
            {replan.isPending ? <Spinner className="text-current" /> : <CalendarCheck />}
            {t.submit(visibleSelected.length, formatDate(day))}
          </Button>
        )}
      </header>
      <p className="text-xs text-muted-foreground">{pastDay && canWrite ? t.pastDay : t.hint}</p>
      {orders.isLoading ? (
        <LoadingState compact />
      ) : orders.error ? (
        <ErrorState compact error={orders.error} onRetry={() => void orders.refetch()} />
      ) : (
        <div className="overflow-x-auto">
          <table aria-label={t.caption} className="w-full border-separate border-spacing-0 text-sm">
            <thead>
              <tr>
                {writable && (
                  <th scope="col" className={cn(th, "w-8")}>
                    <Checkbox
                      aria-label={t.selectAll}
                      checked={all ? true : visibleSelected.length > 0 ? "indeterminate" : false}
                      onCheckedChange={() =>
                        setSelected(all ? new Set() : new Set(rows.map((order) => order.id)))
                      }
                    />
                  </th>
                )}
                {[t.station, t.product, t.remaining, t.origin, t.age, t.reason, t.priority].map(
                  (header, index) => (
                    <th key={header} scope="col" className={cn(th, index === 2 && "text-right")}>
                      {header}
                    </th>
                  ),
                )}
              </tr>
            </thead>
            <tbody>
              {rows.map((order) => (
                <tr key={order.id} data-testid="replan-row">
                  {writable && (
                    <td className={td}>
                      <Checkbox
                        aria-label={t.select(order.station_name)}
                        checked={selected.has(order.id)}
                        onCheckedChange={() => toggle(order.id)}
                      />
                    </td>
                  )}
                  <td className={td}>
                    <span className="num text-xs text-muted-foreground">{order.station_code}</span>{" "}
                    {order.station_name}
                  </td>
                  <td className={td}>{order.product_label}</td>
                  <td className={cn(td, "num text-right font-medium")}>
                    {formatLiters(order.remaining_l ?? order.requested_l)}
                  </td>
                  <td className={cn(td, "num")}>{formatDate(order.origin_day)}</td>
                  <td className={cn(td, "num", order.age_days >= 2 && "font-medium text-warning")}>
                    {t.ageDays(order.age_days)}
                  </td>
                  <td className={cn(td, "text-xs")}>{order.reason_label}</td>
                  <td className={td}>
                    <StatusBadge kind="priority" value={order.priority} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
