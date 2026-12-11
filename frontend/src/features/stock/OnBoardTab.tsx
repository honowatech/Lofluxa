/** Produit à bord par camion (RS-10) et choix de son issue (RS-11) ; alerte RS-12 tant qu'il n'est pas soldé. */
import { Scale, TriangleAlert } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { FilterChip, FilterChipGroup } from "@/components/FilterChip";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { OnBoardSettleDialog, type SettleTarget } from "@/components/stock/OnBoardSettleDialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { fr } from "@/i18n/fr";
import { formatDateTime, formatLiters } from "@/lib/format";
import { useOnBoard } from "@/lib/stock/api";
import type { IsoDate, IsoDateTime, OnBoardOut, UUID } from "@/lib/types";
import { cn } from "@/lib/utils";

const t = fr.screens.stock.onBoard;

const th = "border-b bg-muted/60 px-3 py-1 text-left text-xs font-semibold text-foreground/70";
const td = "border-b px-3 py-1.5";

interface TruckGroup {
  truckId: UUID;
  plate: string;
  lines: OnBoardOut[];
  unsettled: boolean;
  total: number;
}

export function OnBoardTab({
  day,
  at,
  canSettle,
  initialUnsettled,
  settleTruckId,
  onSettleHandled,
}: {
  day: IsoDate;
  at: IsoDateTime | null;
  canSettle: boolean;
  initialUnsettled: boolean;
  /** Camion dont l'issue est demandée par un lien (alerte RS-12) : la boîte s'ouvre dès le chargement. */
  settleTruckId: UUID | null;
  onSettleHandled: () => void;
}) {
  const [onlyUnsettled, setOnlyUnsettled] = useState(initialUnsettled);
  const onBoard = useOnBoard({ at, unsettled: onlyUnsettled ? true : undefined });
  const [target, setTarget] = useState<SettleTarget | null>(null);

  const groups = useMemo<TruckGroup[]>(() => {
    const map = new Map<UUID, TruckGroup>();
    for (const line of onBoard.data ?? []) {
      const group = map.get(line.truck_id) ?? {
        truckId: line.truck_id,
        plate: line.truck_plate,
        lines: [],
        unsettled: false,
        total: 0,
      };
      group.lines.push(line);
      group.unsettled ||= line.unsettled;
      group.total += line.volume_l;
      map.set(line.truck_id, group);
    }
    return [...map.values()]
      .map((group) => ({
        ...group,
        lines: group.lines.sort((a, b) => a.compartment_position - b.compartment_position),
      }))
      .sort((a, b) => Number(b.unsettled) - Number(a.unsettled) || a.plate.localeCompare(b.plate, "fr"));
  }, [onBoard.data]);

  // Ouverture demandée par l'alerte « produit à bord non soldé ».
  useEffect(() => {
    if (!settleTruckId || !onBoard.data) return;
    const group = groups.find((candidate) => candidate.truckId === settleTruckId);
    if (group && canSettle) setTarget({ truckId: group.truckId, plate: group.plate, lines: group.lines });
    onSettleHandled();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [settleTruckId, onBoard.data]);

  const unsettledCount = groups.filter((group) => group.unsettled).length;

  return (
    <div className="flex min-h-0 flex-col gap-2" data-testid="on-board-tab">
      <p className="text-xs text-muted-foreground">{t.intro}</p>
      <FilterChipGroup label={t.caption}>
        <FilterChip label={t.all} pressed={!onlyUnsettled} onClick={() => setOnlyUnsettled(false)} />
        <FilterChip
          label={t.onlyUnsettled}
          count={onlyUnsettled ? unsettledCount : undefined}
          pressed={onlyUnsettled}
          onClick={() => setOnlyUnsettled(true)}
        />
      </FilterChipGroup>
      {onBoard.isLoading ? (
        <LoadingState />
      ) : onBoard.error ? (
        <ErrorState error={onBoard.error} onRetry={() => void onBoard.refetch()} />
      ) : groups.length === 0 ? (
        <EmptyState title={onlyUnsettled ? t.emptyUnsettled : t.empty} />
      ) : (
        <ul className="flex min-h-0 flex-col gap-2 overflow-y-auto" aria-label={t.caption}>
          {groups.map((group) => (
            <li
              key={group.truckId}
              className={cn("rounded-md border bg-card", group.unsettled && "border-warning/50")}
              data-testid={`on-board-${group.plate}`}
            >
              <div className="flex flex-wrap items-center gap-2 border-b px-3 py-2">
                <span className="num text-sm font-semibold">{group.plate}</span>
                {group.unsettled ? (
                  <Badge tone="warning" data-rule="RS-12">
                    <TriangleAlert className="size-3" aria-hidden />
                    {t.unsettled}
                  </Badge>
                ) : (
                  <Badge tone="info">{t.inTransit}</Badge>
                )}
                <span className="text-xs text-muted-foreground">
                  {t.truckTotal(formatLiters(group.total), group.lines.length)}
                </span>
                {canSettle && (
                  <Button
                    size="sm"
                    variant={group.unsettled ? "default" : "outline"}
                    className="ml-auto"
                    onClick={() =>
                      setTarget({ truckId: group.truckId, plate: group.plate, lines: group.lines })
                    }
                    aria-label={`${t.settle} — ${group.plate}`}
                  >
                    <Scale />
                    {t.settle}
                  </Button>
                )}
              </div>
              <table
                className="w-full border-separate border-spacing-0 text-sm"
                aria-label={`${t.caption} — ${group.plate}`}
              >
                <thead>
                  <tr>
                    {[t.compartment, t.product, t.origin, t.volume, t.since, t.trip].map((header, index) => (
                      <th key={header} scope="col" className={cn(th, index === 3 && "text-right")}>
                        {header}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {group.lines.map((line) => (
                    <tr key={line.compartment_id}>
                      <td className={cn(td, "num")}>C{line.compartment_position}</td>
                      <td className={td}>{line.product_code}</td>
                      <td className={cn(td, "num")}>{line.origin_depot_code ?? "—"}</td>
                      <td className={cn(td, "num text-right font-medium")}>{formatLiters(line.volume_l)}</td>
                      <td className={cn(td, "num text-xs text-muted-foreground")}>
                        {formatDateTime(line.since)}
                      </td>
                      <td className={cn(td, "text-xs")}>
                        {line.unsettled ? (
                          <span className="font-medium text-warning">{t.unsettled}</span>
                        ) : (
                          <span className="text-muted-foreground">{t.inTransit}</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </li>
          ))}
        </ul>
      )}
      <OnBoardSettleDialog target={target} day={day} onClose={() => setTarget(null)} />
    </div>
  );
}
