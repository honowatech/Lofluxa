/** Remise en service d'un camion en panne (RP-06) : `POST /trucks/{id}/repaired {occurred_at}`. */
import { useQuery } from "@tanstack/react-query";
import { z } from "zod";

import { DateField, EntityFormDialog, FieldRow, SelectField, TimeField, zTimeHM } from "@/components/forms";
import { notify } from "@/components/notify";
import { EmptyState } from "@/components/states";
import { fr } from "@/i18n/fr";
import { fetchAll, type ApiError } from "@/lib/api";
import { localToUtc, nowLocal } from "@/lib/stock/time";
import type { Schema } from "@/lib/types";

import { useTruckRepaired } from "./breakdownApi";

const t = fr.screens.events.repaired;

type Truck = Schema<"TruckOut">;

const required = z.string({ invalid_type_error: fr.common.required }).min(1, fr.common.required);
const schema = z.object({ truck_id: required, day: required, time: zTimeHM });

export function RepairedDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const broken = useQuery<Truck[], ApiError>({
    queryKey: ["/trucks", "broken"],
    enabled: open,
    staleTime: 0,
    queryFn: ({ signal }) => fetchAll<Truck>("/trucks", { status: "broken" }, signal),
  });
  const repaired = useTruckRepaired();
  const now = nowLocal();
  const trucks = broken.data ?? [];

  return (
    <EntityFormDialog
      open={open}
      onOpenChange={onOpenChange}
      title={t.title}
      description={t.description}
      schema={schema}
      placement="center"
      submitLabel={t.submit}
      defaultValues={{ truck_id: trucks.length === 1 ? trucks[0].id : "", day: now.day, time: now.hm }}
      onSubmit={async (values) => {
        await repaired.mutateAsync({
          truckId: values.truck_id,
          occurred_at: localToUtc(values.day, values.time) as string,
        });
        notify.success(t.done(trucks.find((truck) => truck.id === values.truck_id)?.plate ?? ""));
      }}
    >
      {!broken.isLoading && trucks.length === 0 ? (
        <EmptyState compact description={t.none} />
      ) : (
        <SelectField
          name="truck_id"
          label={t.truck}
          required
          options={trucks.map((truck) => ({
            value: truck.id,
            label: truck.notes ? `${truck.plate} — ${truck.notes}` : truck.plate,
          }))}
        />
      )}
      <FieldRow cols={2}>
        <DateField name="day" label={t.day} required />
        <TimeField name="time" label={t.time} required />
      </FieldRow>
    </EntityFormDialog>
  );
}
