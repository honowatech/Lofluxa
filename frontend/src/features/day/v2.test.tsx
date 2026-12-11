import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { createStockMocks } from "@/features/stock/mocks";
import { addDays, formatDate, todayLocal } from "@/lib/format";
import { db } from "@/mocks/db";
import { server } from "@/mocks/server";
import { loginAs, renderApp } from "@/test/utils";

import { createDayMocks, mockDashboard } from "./mocks";
import { createDayV2Mocks, mockV2Alerts } from "./v2Mocks";

const today = todayLocal();
const future = addDays(today, 3);

function setup(role: Parameters<typeof loginAs>[0], day: string, withAlerts = false) {
  const stock = createStockMocks();
  const dashboard = mockDashboard();
  if (withAlerts) dashboard.alerts = [...dashboard.alerts, ...mockV2Alerts(stock)];
  server.use(...createDayMocks({ dashboard }).handlers, ...stock.handlers);
  const v2 = createDayV2Mocks();
  server.use(...v2.handlers);
  loginAs(role);
  return { v2, ...renderApp(`/journee?day=${day}`) };
}

describe("Journée — date future (RJ-05)", () => {
  it("montre les projections : déplaçable projeté et ressources indisponibles par période", async () => {
    setup("dispatcher", future);
    const panel = await screen.findByTestId("day-projections");
    const stocks = await within(panel).findByRole("table", {
      name: "Déplaçable projeté par dépôt et produit",
    });
    await waitFor(() => expect(within(stocks).getAllByRole("row").length).toBeGreaterThan(3));
    const trucks = within(panel).getByRole("list", { name: "Camions" });
    expect(trucks).toHaveTextContent(/LT 357 NP — Panne : boîte de vitesses/);
    expect(trucks).toHaveTextContent(/jusqu'à remise en service/);
    // Maintenance terminée deux jours après aujourd'hui : plus d'actualité à J+3.
    expect(trucks).not.toHaveTextContent("LT 733 EF");
    expect(within(panel).getByRole("list", { name: "Chauffeurs" })).toHaveTextContent("Congé annuel");
    expect(within(panel).getByRole("link", { name: /Détail dans Stocks/ })).toHaveAttribute(
      "href",
      `/stocks?time=00:00&day=${future}`,
    );
  });

  it("reconfirme en lot des commandes à replanifier sur le jour choisi (RJ-04)", async () => {
    const { user, v2 } = setup("dispatcher", future);
    const panel = await screen.findByTestId("day-replan");
    await waitFor(() => expect(within(panel).getAllByTestId("replan-row")).toHaveLength(3));
    const urgent = within(panel).getAllByTestId("replan-row")[0];
    expect(urgent).toHaveTextContent(/Reliquat non livré/);
    expect(urgent).toHaveTextContent("Urgente");
    expect(urgent).toHaveTextContent(formatDate(addDays(today, -1)));
    const stations = within(panel)
      .getAllByTestId("replan-row")
      .map((row) => within(row).getByRole("checkbox"));
    await user.click(stations[0]);
    await user.click(stations[2]);
    await user.click(
      within(panel).getByRole("button", { name: `Reconfirmer 2 commandes sur le ${formatDate(future)}` }),
    );
    const confirm = await screen.findByRole("alertdialog");
    await user.click(within(confirm).getByRole("button", { name: "Confirmer" }));
    expect(
      await screen.findByText(`2 commandes reconfirmées sur le ${formatDate(future)}.`),
    ).toBeInTheDocument();
    expect(v2.state().replanCalls).toEqual([{ order_ids: ["replan-1", "replan-3"], day: future }]);
    await waitFor(() => expect(within(panel).getAllByTestId("replan-row")).toHaveLength(1));
  });

  it("jour passé : pas de projection ni de reconfirmation ; direction en lecture seule", async () => {
    const { unmount } = setup("dispatcher", addDays(today, -1));
    const panel = await screen.findByTestId("day-replan");
    expect(panel).toHaveTextContent(/Jour passé/);
    expect(within(panel).queryByRole("checkbox")).not.toBeInTheDocument();
    expect(screen.queryByTestId("day-projections")).not.toBeInTheDocument();
    unmount();

    setup("manager", future);
    const readOnly = await screen.findByTestId("day-replan");
    await waitFor(() => expect(within(readOnly).getAllByTestId("replan-row").length).toBeGreaterThan(0));
    expect(within(readOnly).queryByRole("checkbox")).not.toBeInTheDocument();
    expect(within(readOnly).queryByRole("button", { name: /Reconfirmer/ })).not.toBeInTheDocument();
  });
});

describe("Journée — alertes de stock (CONTRATS §9.2)", () => {
  it("liste RS-12, RS-02 et RS-03 parmi les alertes du jour, avec accès à la page Stocks", async () => {
    const { user, router } = setup("dispatcher", today, true);
    const alerts = await screen.findByTestId("day-alerts");
    const onBoard = await within(alerts).findByText(/Produit à bord non soldé — LT 482 AB/);
    expect(within(alerts).getByText(/Écart d'inventaire — Inventaire SCDP-DLA gasoil/)).toBeInTheDocument();
    expect(within(alerts).getByText(/Réception prévue non confirmée — /)).toBeInTheDocument();
    expect(within(alerts).getAllByText("RS-12").length).toBeGreaterThan(0);
    await user.click(onBoard);
    const truckId = db.trucks.find((truck) => truck.plate === "LT 482 AB")?.id;
    await waitFor(() => expect(router.state.location.pathname).toBe("/stocks"));
    expect(router.state.location.search).toContain(`settle=${truckId}`);
    expect(
      await screen.findByRole("dialog", { name: "Issue du produit à bord — LT 482 AB" }),
    ).toBeInTheDocument();
  });
});
