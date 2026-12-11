/**
 * Issue du produit à bord non soldé (RS-11) : retour en cuve, transbordement, perte (motif) ou garder à bord,
 * par compartiment ou en bloc. Ouverte depuis la page Stocks, le Suivi des livraisons et l'alerte RS-12.
 * Écrit `POST /trucks/{id}/on-board/settle` (lot V4) ; le serveur contrôle RM-05/06/07 et le transit disponible.
 */
import { useEffect, useId, useMemo, useState, type ReactNode } from "react";

import { normalizeTime, TimeInput } from "@/components/forms";
import { notify } from "@/components/notify";
import { Notice } from "@/components/PageHeader";
import { Spinner } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input, NativeSelect } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ViolationsPanel } from "@/components/ViolationsPanel";
import { fr } from "@/i18n/fr";
import { errorMessage, isApiError } from "@/lib/api";
import { formatLiters, todayLocal } from "@/lib/format";
import { useDepotRefs, useOnBoard, useSettleOnBoard, useTruckRefs } from "@/lib/stock/api";
import { isValidHm, localToUtc } from "@/lib/stock/time";
import {
  ON_BOARD_OUTCOMES,
  type IsoDate,
  type OnBoardOut,
  type OnBoardOutcome,
  type UUID,
} from "@/lib/types";
import { cn } from "@/lib/utils";

import { CompartmentMap, isMapComplete, type MapSource } from "./CompartmentMap";

const t = fr.screens.stock.settle;

function OutcomeCard({
  name,
  value,
  checked,
  onChange,
  children,
}: {
  name: string;
  value: string;
  checked: boolean;
  onChange: () => void;
  children: ReactNode;
}) {
  return (
    <label
      className={cn(
        "flex cursor-pointer items-start gap-2 rounded-md border px-3 py-2 transition-colors",
        checked ? "border-primary bg-accent/60" : "hover:bg-muted/60",
      )}
    >
      <input
        type="radio"
        name={name}
        value={value}
        checked={checked}
        onChange={onChange}
        className="mt-1 size-3.5 accent-[hsl(var(--primary))]"
      />
      <span className="min-w-0 flex-1">{children}</span>
    </label>
  );
}

export interface SettleTarget {
  truckId: UUID;
  plate: string;
  /** Produit à bord du camion (au moins un compartiment). */
  lines: OnBoardOut[];
}

export function OnBoardSettleDialog({
  target,
  day = todayLocal(),
  onClose,
  onDone,
}: {
  /** `null` : boîte fermée. */
  target: SettleTarget | null;
  /** Jour de l'heure saisie (heure de Douala) ; vide : maintenant. */
  day?: IsoDate;
  onClose: () => void;
  onDone?: (outcome: OnBoardOutcome) => void;
}) {
  const ids = useId();
  const open = target !== null;
  const lines = useMemo(() => target?.lines ?? [], [target]);
  const [selected, setSelected] = useState<Set<UUID>>(new Set());
  const [outcome, setOutcome] = useState<OnBoardOutcome>("return");
  const [depotId, setDepotId] = useState("");
  const [toTruckId, setToTruckId] = useState("");
  const [map, setMap] = useState<Record<UUID, UUID>>({});
  const [reason, setReason] = useState("");
  const [time, setTime] = useState("");
  const [tried, setTried] = useState(false);
  const settle = useSettleOnBoard();

  const depots = useDepotRefs(open && outcome === "return");
  const trucks = useTruckRefs(open && outcome === "transfer");
  const targetOnBoard = useOnBoard(
    { truckId: toTruckId || null },
    open && outcome === "transfer" && !!toTruckId,
  );

  const signature = target ? `${target.truckId}:${lines.map((line) => line.compartment_id).join()}` : "";
  useEffect(() => {
    if (!target) return;
    setSelected(new Set(lines.map((line) => line.compartment_id)));
    setOutcome("return");
    setDepotId("");
    setToTruckId("");
    setMap({});
    setReason("");
    setTime("");
    setTried(false);
    settle.reset();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signature]);

  // Dépôt de retour proposé : celui d'origine du premier compartiment (modifiable).
  useEffect(() => {
    if (outcome !== "return" || depotId || !depots.data) return;
    const origin = depots.data.find((depot) => depot.code === lines[0]?.origin_depot_code);
    if (origin) setDepotId(origin.id);
  }, [outcome, depotId, depots.data, lines]);

  const chosen = lines.filter((line) => selected.has(line.compartment_id));
  const sources: MapSource[] = chosen.map((line) => ({
    compartment_id: line.compartment_id,
    compartment_position: line.compartment_position,
    product_code: line.product_code,
    volume_l: line.volume_l,
  }));
  const toTruck = trucks.data?.find((truck) => truck.id === toTruckId) ?? null;
  const occupied = useMemo(
    () => new Set((targetOnBoard.data ?? []).map((line) => line.compartment_id)),
    [targetOnBoard.data],
  );
  const hm = normalizeTime(time);
  const timeValid = hm === "" || isValidHm(hm);

  const problem =
    chosen.length === 0
      ? t.noneSelected
      : outcome === "return" && !depotId
        ? t.depotRequired
        : outcome === "transfer" && !toTruckId
          ? t.truckRequired
          : outcome === "transfer" && !isMapComplete(sources, map)
            ? t.mapIncomplete
            : outcome === "loss" && !reason.trim()
              ? t.reasonRequired
              : !timeValid
                ? fr.screens.stock.instant.invalid
                : null;

  const allSelected = chosen.length === lines.length;
  const toggle = (id: UUID) =>
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const submit = async () => {
    setTried(true);
    if (!target || problem) return;
    const occurredAt = hm ? localToUtc(day, hm) : null;
    try {
      await settle.mutateAsync({
        truckId: target.truckId,
        outcome,
        // En bloc : pas de liste (tout le camion, CONTRATS §9.2).
        ...(allSelected ? {} : { compartment_ids: chosen.map((line) => line.compartment_id) }),
        ...(outcome === "return" ? { depot_id: depotId } : {}),
        ...(outcome === "transfer"
          ? {
              to_truck_id: toTruckId,
              to_compartments: Object.fromEntries(
                sources.map((s) => [s.compartment_id, map[s.compartment_id]]),
              ),
            }
          : {}),
        ...(outcome === "loss" ? { reason: reason.trim() } : {}),
        ...(occurredAt ? { occurred_at: occurredAt } : {}),
      });
      notify.success(t.done(t.outcomes[outcome]));
      onDone?.(outcome);
      onClose();
    } catch {
      // Erreur affichée dans la boîte.
    }
  };

  const error = settle.error;

  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent
        className="max-w-2xl"
        aria-describedby={`${ids}-description`}
        data-testid="settle-dialog"
      >
        <DialogHeader>
          <DialogTitle>{target ? t.title(target.plate) : ""}</DialogTitle>
          <DialogDescription id={`${ids}-description`}>{t.description}</DialogDescription>
        </DialogHeader>
        <DialogBody className="flex flex-col gap-4">
          <fieldset className="flex flex-col gap-1.5">
            <legend className="mb-1 text-sm font-medium">{t.compartments}</legend>
            <label className="flex items-center gap-2 text-sm">
              <Checkbox
                checked={allSelected ? true : chosen.length === 0 ? false : "indeterminate"}
                onCheckedChange={() =>
                  setSelected(allSelected ? new Set() : new Set(lines.map((line) => line.compartment_id)))
                }
                aria-label={t.allCompartments}
              />
              <span className="font-medium">{t.allCompartments}</span>
            </label>
            {lines.map((line) => {
              const text = t.compartmentLine(
                line.compartment_position,
                line.product_code,
                formatLiters(line.volume_l),
                line.origin_depot_code,
              );
              return (
                <label key={line.compartment_id} className="ml-5 flex items-center gap-2 text-sm">
                  <Checkbox
                    checked={selected.has(line.compartment_id)}
                    onCheckedChange={() => toggle(line.compartment_id)}
                    aria-label={text}
                  />
                  <span className="num">{text}</span>
                </label>
              );
            })}
          </fieldset>

          <fieldset className="grid grid-cols-2 gap-2">
            <legend className="mb-1.5 text-sm font-medium">{t.outcome}</legend>
            {ON_BOARD_OUTCOMES.map((value) => (
              <OutcomeCard
                key={value}
                name={`${ids}-outcome`}
                value={value}
                checked={outcome === value}
                onChange={() => setOutcome(value)}
              >
                <span className="block text-sm font-medium">{t.outcomes[value]}</span>
                <span className="block text-xs text-muted-foreground">{t.outcomeHints[value]}</span>
              </OutcomeCard>
            ))}
          </fieldset>

          {outcome === "return" && (
            <div className="flex flex-col gap-1">
              <Label htmlFor={`${ids}-depot`}>{t.depot}</Label>
              <NativeSelect id={`${ids}-depot`} value={depotId} onChange={(e) => setDepotId(e.target.value)}>
                <option value="">{fr.fields.choose}</option>
                {(depots.data ?? [])
                  .filter((depot) => depot.active)
                  .map((depot) => (
                    <option key={depot.id} value={depot.id}>
                      {depot.code} — {depot.name}
                    </option>
                  ))}
              </NativeSelect>
            </div>
          )}

          {outcome === "transfer" && (
            <div className="flex flex-col gap-3">
              <div className="flex flex-col gap-1">
                <Label htmlFor={`${ids}-truck`}>{t.toTruck}</Label>
                <NativeSelect
                  id={`${ids}-truck`}
                  value={toTruckId}
                  onChange={(e) => {
                    setToTruckId(e.target.value);
                    setMap({});
                  }}
                >
                  <option value="">{fr.fields.choose}</option>
                  {(trucks.data ?? [])
                    .filter((truck) => truck.id !== target?.truckId)
                    .map((truck) => (
                      <option key={truck.id} value={truck.id}>
                        {truck.plate} — {formatLiters(truck.total_capacity_l)}
                      </option>
                    ))}
                </NativeSelect>
              </div>
              {toTruck &&
                (targetOnBoard.isLoading ? (
                  <p className="text-xs text-muted-foreground">{fr.screens.stock.compartmentMap.loading}</p>
                ) : (
                  <CompartmentMap
                    sources={sources}
                    targets={toTruck.compartments}
                    occupied={occupied}
                    value={map}
                    onChange={setMap}
                  />
                ))}
            </div>
          )}

          {outcome === "loss" && (
            <div className="flex flex-col gap-1">
              <Label htmlFor={`${ids}-reason`}>{t.reason}</Label>
              <Input
                id={`${ids}-reason`}
                value={reason}
                maxLength={500}
                aria-required
                placeholder={t.reasonPlaceholder}
                onChange={(e) => setReason(e.target.value)}
              />
            </div>
          )}

          {outcome === "keep" && <Notice tone="info">{t.outcomeHints.keep}</Notice>}

          <div className="flex flex-col gap-1">
            <Label htmlFor={`${ids}-time`}>
              {t.time}
              <span className="ml-1 font-normal text-muted-foreground">({fr.common.optional})</span>
            </Label>
            <TimeInput id={`${ids}-time`} value={time} onChange={setTime} aria-invalid={!timeValid} />
          </div>

          {tried && problem && (
            <p role="alert" className="text-xs font-medium text-destructive">
              {problem}
            </p>
          )}
          {error && (
            <>
              <Notice tone="blocking">
                <strong className="font-semibold">{t.failed}.</strong> {errorMessage(error)}
              </Notice>
              {isApiError(error) && <ViolationsPanel violations={error.violations} hideWhenEmpty />}
            </>
          )}
        </DialogBody>
        <DialogFooter>
          <Button variant="ghost" className="mr-auto" onClick={onClose}>
            {fr.common.cancel}
          </Button>
          <Button onClick={() => void submit()} disabled={settle.isPending}>
            {settle.isPending && <Spinner className="text-current" />}
            {settle.isPending ? t.submitting : t.submit}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
