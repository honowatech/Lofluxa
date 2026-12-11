/** Historique des mouvements de stock, filtrable, avec annulation motivée (RS-05). */
import { RotateCcw, XCircle } from "lucide-react";
import { useMemo, useState } from "react";

import { DateInput } from "@/components/forms";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { NativeSelect } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { fr } from "@/i18n/fr";
import { addDays, dayBoundsUtc, EMPTY, formatDateTime, formatLiters, formatSigned } from "@/lib/format";
import { useDepotRefs, useProductRefs, useStockMovements, useTruckRefs } from "@/lib/stock/api";
import {
  STOCK_MOVEMENT_KINDS,
  type IsoDate,
  type StockMovementFilters,
  type StockMovementKind,
  type StockMovementOut,
} from "@/lib/types";
import { cn } from "@/lib/utils";

import {
  CancelMovementDialog,
  isCancellable,
  KindBadge,
  movementFlow,
  MovementStatusBadge,
} from "./movementParts";

const t = fr.screens.stock.movements;
const HISTORY_DAYS = 6;
const f = t.filters;

const th = "sticky top-0 border-b bg-muted px-3 py-1.5 text-left text-xs font-semibold text-foreground/70";
const td = "border-b px-3 py-1.5 align-top";

interface FilterState {
  depotId: string;
  productId: string;
  truckId: string;
  kind: StockMovementKind | "";
  from: IsoDate | null;
  to: IsoDate | null;
}

function Select({
  id,
  label,
  value,
  onChange,
  options,
  allLabel = f.all,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: { value: string; label: string }[];
  allLabel?: string;
}) {
  return (
    <div className="flex flex-col gap-1">
      <Label htmlFor={id} className="text-xs">
        {label}
      </Label>
      <NativeSelect
        id={id}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className="h-8 w-40"
      >
        <option value="">{allLabel}</option>
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </NativeSelect>
    </div>
  );
}

export function MovementsTab({
  day,
  initialKind,
  canCancel,
}: {
  day: IsoDate;
  initialKind?: StockMovementKind | null;
  canCancel: boolean;
}) {
  const initial: FilterState = {
    depotId: "",
    productId: "",
    truckId: "",
    kind: initialKind ?? "",
    // Une semaine d'historique jusqu'au jour J.
    from: addDays(day, -HISTORY_DAYS),
    to: day,
  };
  const [filters, setFilters] = useState<FilterState>(initial);
  const [cancelling, setCancelling] = useState<StockMovementOut | null>(null);
  const depots = useDepotRefs();
  const products = useProductRefs();
  const trucks = useTruckRefs();

  const query = useMemo<StockMovementFilters>(() => {
    const out: StockMovementFilters = {};
    if (filters.depotId) out.depot_id = filters.depotId;
    if (filters.productId) out.product_id = filters.productId;
    if (filters.truckId) out.truck_id = filters.truckId;
    if (filters.kind) out.kind = filters.kind;
    if (filters.from) out.from = dayBoundsUtc(filters.from).from;
    if (filters.to) out.to = dayBoundsUtc(filters.to).to;
    return out;
  }, [filters]);
  const movements = useStockMovements(query);
  const rows = useMemo(
    () => [...(movements.data ?? [])].sort((a, b) => Date.parse(b.occurred_at) - Date.parse(a.occurred_at)),
    [movements.data],
  );
  const set = (patch: Partial<FilterState>) => setFilters((current) => ({ ...current, ...patch }));
  const byId = new Map(rows.map((row) => [row.id, row]));

  return (
    <div className="flex min-h-0 flex-col gap-2" data-testid="movements-tab">
      <p className="text-xs text-muted-foreground">{t.intro}</p>
      <div className="flex flex-wrap items-end gap-2" role="group" aria-label={t.caption}>
        <Select
          id="mv-depot"
          label={f.depot}
          value={filters.depotId}
          onChange={(depotId) => set({ depotId })}
          options={(depots.data ?? []).map((depot) => ({ value: depot.id, label: depot.code }))}
        />
        <Select
          id="mv-product"
          label={f.product}
          value={filters.productId}
          onChange={(productId) => set({ productId })}
          options={(products.data ?? []).map((product) => ({ value: product.id, label: product.code }))}
        />
        <Select
          id="mv-truck"
          label={f.truck}
          value={filters.truckId}
          onChange={(truckId) => set({ truckId })}
          options={(trucks.data ?? []).map((truck) => ({ value: truck.id, label: truck.plate }))}
        />
        <Select
          id="mv-kind"
          label={f.kind}
          value={filters.kind}
          allLabel={f.allKinds}
          onChange={(kind) => set({ kind: kind as StockMovementKind | "" })}
          options={STOCK_MOVEMENT_KINDS.map((kind) => ({ value: kind, label: t.kinds[kind] }))}
        />
        <div className="flex flex-col gap-1">
          <Label className="text-xs" htmlFor="mv-from">
            {f.from}
          </Label>
          <DateInput
            id="mv-from"
            aria-label={f.from}
            value={filters.from}
            onChange={(from) => set({ from })}
            className="h-8 w-[7.25rem]"
          />
        </div>
        <div className="flex flex-col gap-1">
          <Label className="text-xs" htmlFor="mv-to">
            {f.to}
          </Label>
          <DateInput
            id="mv-to"
            aria-label={f.to}
            value={filters.to}
            onChange={(to) => set({ to })}
            className="h-8 w-[7.25rem]"
          />
        </div>
        <Button variant="ghost" size="sm" onClick={() => setFilters({ ...initial, kind: "" })}>
          <RotateCcw />
          {f.reset}
        </Button>
      </div>

      {movements.isLoading ? (
        <LoadingState />
      ) : movements.error ? (
        <ErrorState error={movements.error} onRetry={() => void movements.refetch()} />
      ) : rows.length === 0 ? (
        <EmptyState title={t.empty} />
      ) : (
        <div className="min-h-0 overflow-auto rounded-md border bg-card">
          <table aria-label={t.caption} className="w-full border-separate border-spacing-0 text-sm">
            <thead>
              <tr>
                {[t.at, t.kind, t.status, t.product, t.volume, t.flow, t.refs, t.reason, t.author].map(
                  (header, index) => (
                    <th key={header} scope="col" className={cn(th, index === 4 && "text-right")}>
                      {header}
                    </th>
                  ),
                )}
                <th scope="col" className={th}>
                  <span className="sr-only">{fr.common.actions}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((movement) => {
                const cancelled = movement.cancels_id ? byId.get(movement.cancels_id) : undefined;
                return (
                  <tr
                    key={movement.id}
                    data-testid="movement-row"
                    data-kind={movement.kind}
                    className={
                      movement.status === "cancelled"
                        ? "text-muted-foreground line-through decoration-1"
                        : undefined
                    }
                  >
                    <td className={cn(td, "num whitespace-nowrap")}>
                      {formatDateTime(movement.occurred_at)}
                    </td>
                    <td className={td}>
                      <KindBadge kind={movement.kind} />
                    </td>
                    <td className={td}>
                      <MovementStatusBadge status={movement.status} />
                    </td>
                    <td className={td}>{movement.product_code}</td>
                    <td className={cn(td, "num whitespace-nowrap text-right")}>
                      {formatLiters(movement.volume_l)}
                      {movement.variance_l !== null && (
                        <span className="block text-xs text-warning" title={fr.screens.stock.table.variance}>
                          {t.variance} {formatSigned(movement.variance_l, 0, "L")}
                        </span>
                      )}
                    </td>
                    <td className={cn(td, "num text-xs")}>{movementFlow(movement)}</td>
                    <td className={cn(td, "text-xs text-muted-foreground")}>
                      {movement.cancels_id && (
                        <span className="block">
                          {t.cancels}
                          {cancelled
                            ? ` : ${t.kinds[cancelled.kind]} ${formatDateTime(cancelled.occurred_at)}`
                            : ""}
                        </span>
                      )}
                      {movement.trip_id && <span className="block">{t.trip}</span>}
                      {movement.event_id && <span className="block">{t.event}</span>}
                    </td>
                    <td className={cn(td, "max-w-56 text-xs")}>{movement.reason ?? EMPTY}</td>
                    <td className={cn(td, "text-xs text-muted-foreground")}>
                      {movement.actor_name ?? EMPTY}
                    </td>
                    <td className={cn(td, "w-px whitespace-nowrap text-right")}>
                      {canCancel && isCancellable(movement) && (
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => setCancelling(movement)}
                          aria-label={`${t.cancel} — ${t.kinds[movement.kind]} ${movement.product_code} ${formatDateTime(movement.occurred_at)}`}
                        >
                          <XCircle />
                          {t.cancel}
                        </Button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <CancelMovementDialog movement={cancelling} onClose={() => setCancelling(null)} />
    </div>
  );
}
