/**
 * Alertes de stock de l'addendum V2 dans la cloche (CONTRATS §9.2) : produit à bord non soldé (RS-12), écart
 * d'inventaire (RS-02), réception prévue non confirmée (RS-03). Lues dans `GET /dashboard` (même clé de cache
 * que la Journée et l'alerte « brouillon ») ; publiées quel que soit l'écran affiché.
 */
import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";

import type { AppAlert } from "@/lib/alerts";
import { api } from "@/lib/api/client";
import type { ApiError } from "@/lib/api/errors";
import { v2ShellAlerts } from "@/lib/stock/alerts";
import type { Schema } from "@/lib/types";
import { useDay } from "@/lib/useDay";

type Dashboard = Schema<"DashboardOut">;

const REFRESH_MS = 60_000;

export function useStockAlerts(enabled: boolean): AppAlert[] {
  const { day } = useDay();
  const dashboard = useQuery<Dashboard, ApiError>({
    queryKey: ["/dashboard", day],
    queryFn: ({ signal }) => api<Dashboard>("/dashboard", { query: { day }, signal }),
    enabled,
    refetchInterval: REFRESH_MS,
    retry: false,
  });
  return useMemo(
    () => (enabled ? v2ShellAlerts(dashboard.data?.alerts, day) : []),
    [enabled, dashboard.data, day],
  );
}
