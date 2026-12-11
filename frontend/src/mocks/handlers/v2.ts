/**
 * Doublures des routes de l'addendum V2 (CONTRATS §9.2) écrites par le lot V6 d'après le contrat, pendant que
 * les lots V1 (stock), V4 (pannes) et V5 (multi-jours) les livrent. Chaque écran fournit les siennes dans son
 * dossier ; ce fichier les assemble pour `screens.ts` (mode `full`) et `index.ts` (`undelivered`, mode `partial`).
 */
import type { HttpHandler } from "msw";

import { createDayV2Mocks, mockV2Alerts } from "@/features/day/v2Mocks";
import { createBreakdownMocks } from "@/features/events/breakdownMocks";
import { createStockMocks, type StockMocks } from "@/features/stock/mocks";
import type { Schema } from "@/lib/types";

type Dashboard = Schema<"DashboardOut">;

export function createV2Mocks(): { handlers: HttpHandler[]; stock: StockMocks } {
  const stock = createStockMocks();
  return {
    stock,
    handlers: [...stock.handlers, ...createBreakdownMocks().handlers, ...createDayV2Mocks().handlers],
  };
}

export const createV2Handlers = (): HttpHandler[] => createV2Mocks().handlers;

/**
 * Tableau de bord de démonstration : ajoute les alertes nouvelles (RS-02, RS-03, RS-12), recalculées à chaque
 * lecture (une issue choisie pour le produit à bord retire son alerte).
 */
export function withV2Alerts(dashboard: Dashboard, stock: StockMocks): Dashboard {
  // Tests Vitest : tableau de bord inchangé (chaque test qui veut ces alertes les installe lui-même).
  if (import.meta.env.MODE === "test") return dashboard;
  const base = dashboard.alerts;
  Object.defineProperty(dashboard, "alerts", {
    enumerable: true,
    configurable: true,
    get: () => [...base, ...mockV2Alerts(stock)],
  });
  return dashboard;
}
