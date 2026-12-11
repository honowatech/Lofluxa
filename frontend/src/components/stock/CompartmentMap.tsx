/**
 * Correspondance des compartiments pour un transbordement (RS-11, RP-02) : chaque compartiment de départ reçoit
 * un compartiment d'arrivée compatible du camion choisi. L'écran n'écarte que l'évident (produit non admis,
 * capacité insuffisante, compartiment déjà chargé ou déjà choisi) ; le serveur contrôle RM-05, RM-06, RM-07.
 */
import { useEffect, useId } from "react";

import { NativeSelect } from "@/components/ui/input";
import { fr } from "@/i18n/fr";
import { formatLiters } from "@/lib/format";
import type { Schema, UUID } from "@/lib/types";

const t = fr.screens.stock.compartmentMap;

type Compartment = Schema<"CompartmentOut">;

export interface MapSource {
  compartment_id: UUID;
  compartment_position: number;
  product_code: string;
  volume_l: number;
}

type Reason = keyof typeof t.incompatible;

/** Motif d'incompatibilité d'un compartiment d'arrivée pour une source, ou `null` s'il convient. */
export function incompatibility(
  source: MapSource,
  target: Compartment,
  occupied: ReadonlySet<UUID>,
  takenBy: UUID | undefined,
): Reason | null {
  if (occupied.has(target.id)) return "occupied";
  if (takenBy && takenBy !== source.compartment_id) return "taken";
  if (target.allowed_product_codes && !target.allowed_product_codes.includes(source.product_code))
    return "product";
  if (target.capacity_l < source.volume_l) return "capacity";
  return null;
}

/** Proposition automatique : plus gros volumes d'abord, plus petit compartiment compatible. */
export function proposeMap(
  sources: readonly MapSource[],
  targets: readonly Compartment[],
  occupied: ReadonlySet<UUID> = new Set(),
): Record<UUID, UUID> {
  const map: Record<UUID, UUID> = {};
  const taken = new Set<UUID>();
  const bySize = [...targets].sort((a, b) => a.capacity_l - b.capacity_l);
  for (const source of [...sources].sort((a, b) => b.volume_l - a.volume_l)) {
    const target = bySize.find(
      (candidate) =>
        !taken.has(candidate.id) && incompatibility(source, candidate, occupied, undefined) === null,
    );
    if (target) {
      map[source.compartment_id] = target.id;
      taken.add(target.id);
    }
  }
  return map;
}

/** Correspondance complète : chaque source a une arrivée, et deux sources n'ont pas la même. */
export function isMapComplete(sources: readonly MapSource[], map: Record<UUID, UUID>): boolean {
  const targets = sources.map((source) => map[source.compartment_id]);
  return targets.every(Boolean) && new Set(targets).size === targets.length;
}

export function CompartmentMap({
  sources,
  targets,
  occupied = new Set(),
  value,
  onChange,
}: {
  sources: readonly MapSource[];
  targets: readonly Compartment[];
  /** Compartiments d'arrivée déjà chargés (produit à bord du camion d'arrivée). */
  occupied?: ReadonlySet<UUID>;
  value: Record<UUID, UUID>;
  onChange: (next: Record<UUID, UUID>) => void;
}) {
  const id = useId();
  const sorted = [...targets].sort((a, b) => a.position - b.position);
  const signature = `${sources.map((s) => s.compartment_id).join()}|${sorted.map((c) => c.id).join()}`;
  // Nouveau camion ou nouvelle sélection : proposition automatique.
  useEffect(() => {
    onChange(proposeMap(sources, sorted, occupied));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signature]);

  const takenBy = new Map<UUID, UUID>();
  for (const [from, to] of Object.entries(value)) takenBy.set(to, from);

  return (
    <fieldset className="flex flex-col gap-1.5" data-testid="compartment-map">
      <legend className="mb-1 text-xs font-semibold text-foreground/80">{t.title}</legend>
      {sources.map((source) => {
        const selectId = `${id}-${source.compartment_id}`;
        const options = sorted.map((target) => ({
          target,
          reason: incompatibility(source, target, occupied, takenBy.get(target.id)),
        }));
        const label = `C${source.compartment_position} — ${source.product_code} — ${formatLiters(source.volume_l)}`;
        return (
          <div key={source.compartment_id} className="grid grid-cols-[minmax(0,1fr)_minmax(0,1.3fr)] gap-2">
            <label htmlFor={selectId} className="self-center text-sm">
              {label}
            </label>
            <NativeSelect
              id={selectId}
              aria-label={`${t.to} — ${label}`}
              value={value[source.compartment_id] ?? ""}
              onChange={(event) => {
                const next = { ...value };
                if (event.target.value) next[source.compartment_id] = event.target.value;
                else delete next[source.compartment_id];
                onChange(next);
              }}
            >
              <option value="">{options.some((o) => !o.reason) ? t.choose : t.none}</option>
              {options.map(({ target, reason }) => (
                <option key={target.id} value={target.id} disabled={reason !== null}>
                  {t.option(
                    target.position,
                    formatLiters(target.capacity_l),
                    target.allowed_product_codes?.join(", ") ?? null,
                  )}
                  {reason ? ` (${t.incompatible[reason]})` : ""}
                </option>
              ))}
            </NativeSelect>
          </div>
        );
      })}
    </fieldset>
  );
}
