/** Éléments communs aux onglets Réceptions et Mouvements : nature, statut, trajet, annulation motivée (RS-05). */
import { z } from "zod";

import { EntityFormDialog, TextField, zText } from "@/components/forms";
import { notify } from "@/components/notify";
import { Badge, type Tone } from "@/components/ui/badge";
import { fr } from "@/i18n/fr";
import { formatDateTime, formatLiters } from "@/lib/format";
import { useCancelMovement } from "@/lib/stock/api";
import type { StockMovementKind, StockMovementOut, StockMovementStatus } from "@/lib/types";

const t = fr.screens.stock.movements;

const KIND_TONE: Record<StockMovementKind, Tone> = {
  count: "primary",
  receipt: "success",
  loading: "info",
  delivery: "neutral",
  return: "success",
  transfer: "info",
  loss: "blocking",
  adjustment: "warning",
};
const STATUS_TONE: Record<StockMovementStatus, Tone> = {
  planned: "info",
  done: "muted",
  cancelled: "warning",
};

export function KindBadge({ kind }: { kind: StockMovementKind }) {
  return <Badge tone={KIND_TONE[kind] ?? "neutral"}>{t.kinds[kind] ?? kind}</Badge>;
}

export function MovementStatusBadge({ status }: { status: StockMovementStatus }) {
  return <Badge tone={STATUS_TONE[status] ?? "neutral"}>{t.statuses[status] ?? status}</Badge>;
}

/** « Origine → destination » lisible (dépôt, compartiment d'un camion, station, extérieur). */
export function movementFlow(movement: StockMovementOut): string {
  const truck = movement.truck_plate
    ? t.compartment(movement.truck_plate, movement.compartment_position)
    : null;
  const depot = movement.depot_code;
  const outside = t.outside;
  switch (movement.kind) {
    case "count":
      return depot ?? outside;
    case "receipt":
      return `${outside} → ${depot ?? "?"}`;
    case "loading":
      return `${depot ?? "?"} → ${truck ?? "?"}`;
    case "delivery":
      return `${truck ?? "?"} → ${movement.station_code ?? "?"}`;
    case "return":
      return `${truck ?? "?"} → ${depot ?? "?"}`;
    case "transfer":
      return `${truck ?? "?"} → ${movement.to_truck_plate ?? "?"}`;
    case "loss":
      return `${truck ?? depot ?? "?"} → ${outside}`;
    default:
      return [depot, truck, movement.station_code].filter(Boolean).join(" · ");
  }
}

export const isCancellable = (movement: StockMovementOut) =>
  movement.status !== "cancelled" && movement.kind !== "adjustment";

const cancelSchema = z.object({ reason: zText(500) });

/** Annulation motivée d'un mouvement : le serveur crée la correction `adjustment` qui le référence. */
export function CancelMovementDialog({
  movement,
  onClose,
}: {
  movement: StockMovementOut | null;
  onClose: () => void;
}) {
  const cancel = useCancelMovement();
  const what = movement
    ? `${t.kinds[movement.kind]} ${movement.product_code} ${formatLiters(movement.volume_l)} — ${formatDateTime(movement.occurred_at)} — ${movementFlow(movement)}`
    : "";
  return (
    <EntityFormDialog
      open={movement !== null}
      onOpenChange={(open) => !open && onClose()}
      title={t.cancelTitle}
      description={t.cancelDescription(what)}
      schema={cancelSchema}
      defaultValues={{ reason: "" }}
      placement="center"
      submitLabel={t.cancelSubmit}
      onSubmit={async (values) => {
        if (!movement) return;
        await cancel.mutateAsync({ id: movement.id, reason: values.reason });
        notify.success(t.cancelled);
      }}
    >
      <TextField
        name="reason"
        label={t.cancelReason}
        required
        placeholder={t.cancelReasonPlaceholder}
        autoFocus
      />
    </EntityFormDialog>
  );
}
