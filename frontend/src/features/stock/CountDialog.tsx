/** Inventaire du stock déplaçable (RS-01) avec écart attendu (RS-02) ; `POST /stock/counts`. */
import { useWatch } from "react-hook-form";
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
import { Notice } from "@/components/PageHeader";
import { fr } from "@/i18n/fr";
import { formatLiters, formatSigned } from "@/lib/format";
import { useDepotRefs, useProductRefs, useRecordCount, useStockDepots } from "@/lib/stock/api";
import { localToUtc, nowLocal } from "@/lib/stock/time";
import type { UUID } from "@/lib/types";

const t = fr.screens.stock.count;

const schema = z.object({
  depot_id: z.string({ invalid_type_error: fr.common.required }).min(1, fr.common.required),
  product_id: z.string({ invalid_type_error: fr.common.required }).min(1, fr.common.required),
  movable_l: zLiters({ min: 0 }),
  day: z.string({ invalid_type_error: fr.common.required }).min(1, fr.common.required),
  time: zTimeHM,
});
type Values = z.input<typeof schema>;

export interface CountTarget {
  depotId?: UUID;
  productId?: UUID;
}

function VariancePreview({ computed }: { computed: (depotId: string, productId: string) => number | null }) {
  const [depotId, productId, movable] = useWatch<Values>({
    name: ["depot_id", "product_id", "movable_l"],
  }) as [string | null, string | null, number | null];
  if (!depotId || !productId) return null;
  const before = computed(depotId, productId);
  if (before === null) return <p className="text-xs text-muted-foreground">{t.computedUnknown}</p>;
  return (
    <div className="flex flex-col gap-0.5 text-xs" data-testid="count-preview">
      <span className="text-muted-foreground">{t.computed(formatLiters(before))}</span>
      {typeof movable === "number" && !Number.isNaN(movable) && (
        <span className="font-medium">{t.expectedVariance(formatSigned(movable - before, 0, "L"))}</span>
      )}
    </div>
  );
}

export function CountDialog({ target, onClose }: { target: CountTarget | null; onClose: () => void }) {
  const open = target !== null;
  const depots = useDepotRefs(open);
  const products = useProductRefs(open);
  // Déplaçable calculé maintenant : base de l'écart d'inventaire attendu (le serveur fait foi).
  const current = useStockDepots(null, open);
  const record = useRecordCount();
  const now = nowLocal();

  const computed = (depotId: string, productId: string) =>
    current.data?.find((row) => row.depot_id === depotId && row.product_id === productId)?.movable_l ?? null;

  return (
    <EntityFormDialog
      open={open}
      onOpenChange={(next) => !next && onClose()}
      title={t.title}
      description={t.description}
      schema={schema}
      placement="center"
      submitLabel={t.submit}
      defaultValues={{
        depot_id: target?.depotId ?? "",
        product_id: target?.productId ?? "",
        movable_l: null,
        day: now.day,
        time: now.hm,
      }}
      onSubmit={async (values) => {
        const occurredAt = localToUtc(values.day, values.time);
        const result = await record.mutateAsync({
          depot_id: values.depot_id,
          product_id: values.product_id,
          movable_l: values.movable_l,
          ...(occurredAt ? { occurred_at: occurredAt } : {}),
        });
        notify.success(t.saved(result.variance_l === null ? null : formatSigned(result.variance_l, 0, "L")));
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
      <LitersField name="movable_l" label={t.movable} required />
      <FieldRow cols={2}>
        <DateField name="day" label={t.day} required />
        <TimeField name="time" label={t.time} required hint={t.timeHint} />
      </FieldRow>
      <VariancePreview computed={computed} />
      <Notice tone="neutral">{t.neverRefused}</Notice>
    </EntityFormDialog>
  );
}
