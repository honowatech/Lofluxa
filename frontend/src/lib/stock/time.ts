/**
 * Instants saisis à l'écran (heure de Douala) ↔ horodatages UTC de l'API (RM-20).
 * Aucune mise en forme ici : l'affichage passe par `@/lib/format`.
 */
import { dayBoundsUtc, formatLocalTime, hmToSeconds, todayLocal } from "@/lib/format";
import type { IsoDate, IsoDateTime } from "@/lib/types";

const HM = /^([01]\d|2[0-3]):[0-5]\d$/;

export const isValidHm = (value: string): boolean => HM.test(value);

/** Jour local + heure locale `HH:mm` → horodatage UTC ; `null` si l'heure est invalide. */
export function localToUtc(day: IsoDate, hm: string): IsoDateTime | null {
  if (!isValidHm(hm)) return null;
  return new Date(Date.parse(dayBoundsUtc(day).from) + hmToSeconds(hm) * 1000).toISOString();
}

/** Horodatage UTC → jour et heure locaux (pour pré-remplir une saisie). */
export function utcToLocal(value: IsoDateTime | Date): { day: IsoDate; hm: string } {
  const date = typeof value === "string" ? new Date(value) : value;
  return { day: todayLocal(date), hm: formatLocalTime(date) };
}

/** Heure locale courante, à la minute. */
export function nowLocal(): { day: IsoDate; hm: string } {
  return utcToLocal(new Date());
}

/** L'instant est-il dans le futur (projection RS-07) ? */
export function isFuture(at: IsoDateTime | null, now: Date = new Date()): boolean {
  return at !== null && Date.parse(at) > now.getTime();
}
