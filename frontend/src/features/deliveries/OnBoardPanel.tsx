/**
 * Produit à bord du camion de la tournée (addendum V2) : signale le produit non soldé (RS-12) et ouvre le choix de
 * son issue (RS-11) ; rappelle le produit gardé à bord pour une tournée suivante (RJ-03).
 */
import { Scale, TriangleAlert } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";

import { Notice } from "@/components/PageHeader";
import { OnBoardSettleDialog, type SettleTarget } from "@/components/stock/OnBoardSettleDialog";
import { Button } from "@/components/ui/button";
import { fr } from "@/i18n/fr";
import { useCan } from "@/lib/auth";
import { formatLiters } from "@/lib/format";
import { useOnBoard } from "@/lib/stock/api";
import type { IsoDate, UUID } from "@/lib/types";
import { withDay } from "@/lib/useDay";

const t = fr.screens.deliveries.onBoard;

export function OnBoardPanel({
  truckId,
  plate,
  completed,
  day,
}: {
  truckId: UUID;
  plate: string;
  /** Tournée terminée : tout produit restant à bord est montré, même déjà « gardé ». */
  completed: boolean;
  day: IsoDate;
}) {
  const canSettle = useCan("stock.onboard.write");
  const onBoard = useOnBoard({ truckId });
  const [target, setTarget] = useState<SettleTarget | null>(null);
  const lines = onBoard.data ?? [];
  const unsettled = lines.filter((line) => line.unsettled);
  if (lines.length === 0 || (unsettled.length === 0 && !completed)) return null;
  const total = (unsettled.length > 0 ? unsettled : lines).reduce((sum, line) => sum + line.volume_l, 0);

  return (
    <section aria-label={t.title} data-testid="on-board-panel" className="flex flex-col gap-1">
      <Notice
        tone={unsettled.length > 0 ? "warning" : "info"}
        icon={<TriangleAlert className="size-4 shrink-0" aria-hidden />}
        action={
          <span className="flex gap-1.5">
            <Button variant="ghost" size="sm" asChild className="text-foreground">
              <Link to={withDay("/stocks?tab=on-board", day)}>{t.stockPage}</Link>
            </Button>
            {canSettle && (
              <Button
                size="sm"
                variant={unsettled.length > 0 ? "default" : "outline"}
                onClick={() => setTarget({ truckId, plate, lines })}
              >
                <Scale />
                {t.settle}
              </Button>
            )}
          </span>
        }
      >
        <span className="block font-medium">
          {unsettled.length > 0
            ? t.unsettled(formatLiters(total), unsettled.length)
            : t.kept(formatLiters(total))}
        </span>
        <span className="num block">
          {lines
            .map((line) =>
              t.line(
                line.compartment_position,
                line.product_code,
                formatLiters(line.volume_l),
                line.origin_depot_code,
              ),
            )
            .join(" · ")}
        </span>
      </Notice>
      <OnBoardSettleDialog target={target} day={day} onClose={() => setTarget(null)} />
    </section>
  );
}
