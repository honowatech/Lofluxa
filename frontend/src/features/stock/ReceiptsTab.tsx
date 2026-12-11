/** Réceptions au dépôt (RS-03) : prévues, en retard, réalisées ; création et confirmation par Supply. */
import { CheckCheck, PackagePlus, TriangleAlert, XCircle } from "lucide-react";
import { useMemo, useState } from "react";
import { z } from "zod";

import {
  DateField,
  EntityFormDialog,
  FieldRow,
  LitersField,
  SelectField,
  TimeField,
  zLiters,
  zTimeHM,
} from "@/components/forms";
import { notify } from "@/components/notify";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { fr } from "@/i18n/fr";
import { addDays, dayBoundsUtc, EMPTY, formatDateTime, formatLiters } from "@/lib/format";
import {
  useConfirmReceipt,
  useCreateReceipt,
  useDepotRefs,
  useProductRefs,
  useStockMovements,
} from "@/lib/stock/api";
import { localToUtc, nowLocal, utcToLocal } from "@/lib/stock/time";
import type { IsoDate, StockMovementOut } from "@/lib/types";
import { cn } from "@/lib/utils";

import { CancelMovementDialog, isCancellable } from "./movementParts";

const t = fr.screens.stock.receipts;

/** Fenêtre affichée autour du jour J : une semaine avant, deux après (réceptions prévues à l'avance). */
const BEFORE_DAYS = 7;
const AFTER_DAYS = 14;

const required = z.string({ invalid_type_error: fr.common.required }).min(1, fr.common.required);
const createSchema = z.object({
  depot_id: required,
  product_id: required,
  volume_l: zLiters(),
  day: required,
  time: zTimeHM,
});
const confirmSchema = z.object({ volume_l: zLiters(), day: required, time: zTimeHM });

type ReceiptState = "planned" | "overdue" | "done" | "cancelled";
const STATE_TONE = { planned: "info", overdue: "warning", done: "success", cancelled: "muted" } as const;

export function receiptState(receipt: StockMovementOut, now = Date.now()): ReceiptState {
  if (receipt.status === "cancelled") return "cancelled";
  if (receipt.status === "done") return "done";
  return Date.parse(receipt.occurred_at) < now ? "overdue" : "planned";
}

function CreateReceiptDialog({ open, day, onClose }: { open: boolean; day: IsoDate; onClose: () => void }) {
  const depots = useDepotRefs(open);
  const products = useProductRefs(open);
  const create = useCreateReceipt();
  return (
    <EntityFormDialog
      open={open}
      onOpenChange={(next) => !next && onClose()}
      title={t.createTitle}
      description={t.intro}
      schema={createSchema}
      placement="center"
      submitLabel={t.createSubmit}
      defaultValues={{ depot_id: "", product_id: "", volume_l: null, day, time: "08:00" }}
      onSubmit={async (values) => {
        await create.mutateAsync({
          depot_id: values.depot_id,
          product_id: values.product_id,
          volume_l: values.volume_l,
          expected_at: localToUtc(values.day, values.time) as string,
        });
        notify.success(t.created);
      }}
    >
      <FieldRow cols={2}>
        <SelectField
          name="depot_id"
          label={t.depot}
          required
          options={(depots.data ?? [])
            .filter((depot) => depot.active)
            .map((depot) => ({ value: depot.id, label: `${depot.code} — ${depot.name}` }))}
        />
        <SelectField
          name="product_id"
          label={t.product}
          required
          options={(products.data ?? []).map((product) => ({ value: product.id, label: product.label }))}
        />
      </FieldRow>
      <LitersField name="volume_l" label={t.volume} required />
      <FieldRow cols={2}>
        <DateField name="day" label={t.createDay} required />
        <TimeField name="time" label={t.createTime} required />
      </FieldRow>
    </EntityFormDialog>
  );
}

function ConfirmReceiptDialog({
  receipt,
  onClose,
}: {
  receipt: StockMovementOut | null;
  onClose: () => void;
}) {
  const confirm = useConfirmReceipt();
  const now = nowLocal();
  const what = receipt
    ? `${receipt.depot_code ?? EMPTY} — ${receipt.product_code} — ${formatLiters(receipt.volume_l)} (${formatDateTime(receipt.occurred_at)})`
    : "";
  return (
    <EntityFormDialog
      open={receipt !== null}
      onOpenChange={(next) => !next && onClose()}
      title={t.confirmTitle}
      description={t.confirmDescription(what)}
      schema={confirmSchema}
      placement="center"
      submitLabel={t.confirmSubmit}
      defaultValues={{ volume_l: receipt?.volume_l ?? null, day: now.day, time: now.hm }}
      onSubmit={async (values) => {
        if (!receipt) return;
        await confirm.mutateAsync({
          id: receipt.id,
          volume_l: values.volume_l,
          occurred_at: localToUtc(values.day, values.time) as string,
        });
        notify.success(t.confirmed);
      }}
    >
      <LitersField name="volume_l" label={t.confirmVolume} required />
      <FieldRow cols={2}>
        <DateField name="day" label={t.confirmDay} required />
        <TimeField name="time" label={t.confirmTime} required />
      </FieldRow>
    </EntityFormDialog>
  );
}

const th = "sticky top-0 border-b bg-muted px-3 py-1.5 text-left text-xs font-semibold text-foreground/70";
const td = "border-b px-3 py-1.5";

export function ReceiptsTab({
  day,
  canWrite,
  canCancel,
}: {
  day: IsoDate;
  canWrite: boolean;
  canCancel: boolean;
}) {
  const filters = useMemo(
    () => ({
      kind: "receipt" as const,
      from: dayBoundsUtc(addDays(day, -BEFORE_DAYS)).from,
      to: dayBoundsUtc(addDays(day, AFTER_DAYS)).to,
    }),
    [day],
  );
  const receipts = useStockMovements(filters);
  const [creating, setCreating] = useState(false);
  const [confirming, setConfirming] = useState<StockMovementOut | null>(null);
  const [cancelling, setCancelling] = useState<StockMovementOut | null>(null);

  const rows = useMemo(() => {
    const order: Record<ReceiptState, number> = { overdue: 0, planned: 1, done: 2, cancelled: 3 };
    return [...(receipts.data ?? [])]
      .map((receipt) => ({ receipt, state: receiptState(receipt) }))
      .sort(
        (a, b) =>
          order[a.state] - order[b.state] ||
          (a.state === "done" || a.state === "cancelled" ? -1 : 1) *
            (Date.parse(a.receipt.occurred_at) - Date.parse(b.receipt.occurred_at)),
      );
  }, [receipts.data]);
  const overdue = rows.filter((row) => row.state === "overdue").length;

  return (
    <div className="flex min-h-0 flex-col gap-2" data-testid="receipts-tab">
      <div className="flex flex-wrap items-center gap-2">
        <p className="text-xs text-muted-foreground">{t.intro}</p>
        {overdue > 0 && (
          <Badge tone="warning" data-rule="RS-03">
            <TriangleAlert className="size-3" aria-hidden />
            {t.overdueCount(overdue)}
          </Badge>
        )}
        {canWrite && (
          <Button size="sm" className="ml-auto" onClick={() => setCreating(true)}>
            <PackagePlus />
            {t.new}
          </Button>
        )}
      </div>
      {receipts.isLoading ? (
        <LoadingState />
      ) : receipts.error ? (
        <ErrorState error={receipts.error} onRetry={() => void receipts.refetch()} />
      ) : rows.length === 0 ? (
        <EmptyState title={t.empty} />
      ) : (
        <div className="overflow-auto rounded-md border bg-card">
          <table aria-label={t.caption} className="w-full border-separate border-spacing-0 text-sm">
            <thead>
              <tr>
                <th scope="col" className={th}>
                  {t.status}
                </th>
                <th scope="col" className={th}>
                  {t.expectedAt}
                </th>
                <th scope="col" className={th}>
                  {t.depot}
                </th>
                <th scope="col" className={th}>
                  {t.product}
                </th>
                <th scope="col" className={cn(th, "text-right")}>
                  {t.volume}
                </th>
                <th scope="col" className={th}>
                  {t.author}
                </th>
                <th scope="col" className={th}>
                  <span className="sr-only">{fr.common.actions}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map(({ receipt, state }) => {
                const local = utcToLocal(receipt.occurred_at);
                return (
                  <tr key={receipt.id} data-testid="receipt-row" data-state={state}>
                    <td className={td}>
                      <Badge tone={STATE_TONE[state]}>{t.statuses[state]}</Badge>
                    </td>
                    <td className={cn(td, "num whitespace-nowrap")}>
                      {formatDateTime(receipt.occurred_at)}
                      {local.day === day && <span className="sr-only"> ({fr.common.today})</span>}
                    </td>
                    <td className={cn(td, "num")}>{receipt.depot_code ?? EMPTY}</td>
                    <td className={td}>{receipt.product_code}</td>
                    <td className={cn(td, "num text-right")}>{formatLiters(receipt.volume_l)}</td>
                    <td className={cn(td, "text-xs text-muted-foreground")}>{receipt.actor_name ?? EMPTY}</td>
                    <td className={cn(td, "w-px whitespace-nowrap text-right")}>
                      <span className="flex justify-end gap-1">
                        {canWrite && receipt.status === "planned" && (
                          <Button size="sm" variant="outline" onClick={() => setConfirming(receipt)}>
                            <CheckCheck />
                            {t.confirm}
                          </Button>
                        )}
                        {canCancel && isCancellable(receipt) && (
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={() => setCancelling(receipt)}
                            aria-label={`${fr.screens.stock.movements.cancel} — ${receipt.product_code} ${formatDateTime(receipt.occurred_at)}`}
                          >
                            <XCircle />
                            {fr.screens.stock.movements.cancel}
                          </Button>
                        )}
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <CreateReceiptDialog open={creating} day={day} onClose={() => setCreating(false)} />
      <ConfirmReceiptDialog receipt={confirming} onClose={() => setConfirming(null)} />
      <CancelMovementDialog movement={cancelling} onClose={() => setCancelling(null)} />
    </div>
  );
}
