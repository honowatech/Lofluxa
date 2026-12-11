/**
 * Instant consulté par la page Stocks : jour J global (`?day=`, avec jour précédent / suivant, RJ-05) + heure
 * locale facultative (`?time=HH:mm`). Aujourd'hui sans heure : maintenant (le serveur prend l'heure courante) ;
 * un autre jour sans heure : fin de journée (23:59), pour lire l'état du jour ou sa projection (RS-07).
 */
import { useSearchParams } from "react-router-dom";

import { formatDateTime } from "@/lib/format";
import { isFuture, isValidHm, localToUtc } from "@/lib/stock/time";
import type { IsoDateTime } from "@/lib/types";
import { useDay } from "@/lib/useDay";

export const END_OF_DAY = "23:59";

export function useInstant() {
  const { day, isToday, setDay, previous, next, goToday, today } = useDay();
  const [params, setParams] = useSearchParams();
  const raw = params.get("time");
  const time = raw && isValidHm(raw) ? raw : null;
  /** Heure retenue : `null` = maintenant (aujourd'hui sans heure saisie). */
  const effectiveTime = time ?? (isToday ? null : END_OF_DAY);
  const at: IsoDateTime | null = effectiveTime ? localToUtc(day, effectiveTime) : null;
  const future = isFuture(at);

  const setTime = (value: string | null) =>
    setParams(
      (current) => {
        const updated = new URLSearchParams(current);
        if (value) updated.set("time", value);
        else updated.delete("time");
        return updated;
      },
      { replace: true },
    );

  const goNow = () => {
    setParams(
      (current) => {
        const updated = new URLSearchParams(current);
        updated.delete("time");
        updated.set("day", today);
        return updated;
      },
      { replace: false },
    );
  };

  return {
    day,
    isToday,
    time,
    effectiveTime,
    at,
    future,
    /** Libellé de l'instant (heure de Douala). */
    label: at ? formatDateTime(at) : formatDateTime(new Date()),
    setDay,
    setTime,
    previous,
    next,
    goToday,
    goNow,
  };
}
