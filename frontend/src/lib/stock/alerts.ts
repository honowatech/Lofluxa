/**
 * Alertes de stock de l'addendum V2, portées par `GET /dashboard` → `alerts[]` (`source = "stock"`) :
 *   `on_board_unsettled` (RS-12), `stock_variance` (RS-02), `receipt_overdue` (RS-03).
 * Une seule traduction (règle, titre, lien vers l'endroit où la traiter) pour la Journée et la cloche.
 * Charge utile : `on_board_unsettled` porte `truck_id` (ouvre directement l'issue du camion) ; les deux autres
 * portent `movement_id`, `depot_id`, `product_id`.
 */
import { fr } from "@/i18n/fr";
import type { AppAlert } from "@/lib/alerts";
import type { IsoDate, Schema, V2AlertCode } from "@/lib/types";
import { V2_ALERT_CODES } from "@/lib/types";
import { withDay } from "@/lib/useDay";

type DashboardAlert = Schema<"DashboardAlertOut">;

const t = fr.screens.stock.alerts;

export const STOCK_PATH = "/stocks";

export const isV2Alert = (
  alert: Pick<DashboardAlert, "code">,
): alert is DashboardAlert & { code: V2AlertCode } =>
  (V2_ALERT_CODES as readonly string[]).includes(alert.code);

const payloadString = (alert: DashboardAlert, key: string): string | null => {
  const value = alert.payload?.[key];
  return typeof value === "string" && value !== "" ? value : null;
};

/** Écran et onglet où traiter l'alerte (jour J conservé). */
export function v2AlertLink(alert: DashboardAlert & { code: V2AlertCode }, day: IsoDate): string {
  const params = new URLSearchParams();
  switch (alert.code) {
    case "on_board_unsettled": {
      params.set("tab", "on-board");
      params.set("unsettled", "1");
      const truckId = payloadString(alert, "truck_id");
      if (truckId) params.set("settle", truckId);
      break;
    }
    case "stock_variance":
      params.set("tab", "movements");
      params.set("kind", "count");
      break;
    case "receipt_overdue":
      params.set("tab", "receipts");
      break;
  }
  return withDay(`${STOCK_PATH}?${params.toString()}`, day);
}

export const v2AlertRule = (code: V2AlertCode): string => t.rules[code];

/** Alertes V2 du tableau de bord, prêtes pour la cloche de la coquille. */
export function v2ShellAlerts(alerts: readonly DashboardAlert[] | undefined, day: IsoDate): AppAlert[] {
  return (alerts ?? []).filter(isV2Alert).map((alert, index) => ({
    id: `v2-${alert.code}-${alert.event_id ?? alert.trip_id ?? index}`,
    severity: alert.severity,
    title: `${v2AlertRule(alert.code)} — ${t.titles[alert.code]}`,
    description: alert.message,
    to: v2AlertLink(alert, day),
  }));
}
