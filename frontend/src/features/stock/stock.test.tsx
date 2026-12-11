import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { createDayMocks, mockDashboard } from "@/features/day/mocks";
import { mockV2Alerts } from "@/features/day/v2Mocks";
import { addDays, todayLocal } from "@/lib/format";
import { db } from "@/mocks/db";
import { server } from "@/mocks/server";
import { loginAs, renderApp } from "@/test/utils";

import { createStockMocks } from "./mocks";

const today = todayLocal();
const route = (query = "") => `/stocks?day=${today}${query}`;
/** Espaces fines et insécables des nombres français normalisés. */
const text = (element: HTMLElement) => (element.textContent ?? "").replace(/[\s\u00a0\u202f]/g, " ");

function setup() {
  const mocks = createStockMocks();
  server.use(...mocks.handlers);
  return mocks;
}
const depotId = (code: string) => db.depots.find((depot) => depot.code === code)?.id;
const productId = (code: string) => db.products.find((product) => product.code === code)?.id;
const truck = (plate: string) => db.trucks.find((item) => item.plate === plate) as (typeof db.trucks)[number];

describe("Stocks — trois stocks", () => {
  it("affiche déplaçable, en transit et réel par dépôt et produit, avec l'explication en une phrase", async () => {
    setup();
    loginAs("manager");
    renderApp(route());
    const row = await screen.findByTestId("stock-row-SCDP-DLA-GASOIL");
    expect(
      screen.getByText(/Déplaçable : ce qu'on peut encore charger au dépôt ; en transit/),
    ).toBeInTheDocument();
    // 225 650 (inventaire) − 18 000 (chargement) = 207 650 ; en transit 4 200 ; réel 211 850.
    expect(text(within(row).getByText(/207/))).toBe("207 650 L");
    expect(text(row)).toContain("4 200 L");
    expect(text(row)).toContain("211 850 L");
    // Écart du dernier inventaire (RS-02).
    expect(within(row).getByText(/−350/)).toBeInTheDocument();
    // Totaux par produit.
    expect(text(screen.getByTestId("stock-total-GASOIL"))).toContain("Total GASOIL");
    // Lecture seule : aucun inventaire possible.
    expect(screen.queryByRole("button", { name: /Saisir l'inventaire/ })).not.toBeInTheDocument();
    expect(screen.getByText(/Lecture seule : votre rôle ne permet pas/)).toBeInTheDocument();
  });

  it("projette le déplaçable pour une date future (RS-07) et navigue de jour en jour", async () => {
    setup();
    loginAs("supply");
    const { user, router } = renderApp(route());
    await screen.findByTestId("stock-row-SCDP-DLA-GASOIL");
    await user.click(screen.getByRole("button", { name: "Instant : jour suivant" }));
    await waitFor(() => expect(router.state.location.search).toContain(`day=${addDays(today, 1)}`));
    expect(await screen.findByRole("columnheader", { name: "Déplaçable projeté" })).toBeInTheDocument();
    expect(screen.getByTestId("instant-label")).toHaveTextContent(/Projection au .* 23:59/);
    // 207 650 + réception prévue 60 000 − chargement planifié 36 000.
    await waitFor(() => expect(text(screen.getByTestId("stock-row-SCDP-DLA-GASOIL"))).toContain("231 650 L"));
    await user.click(screen.getByRole("button", { name: "Maintenant" }));
    await waitFor(() => expect(router.state.location.search).toContain(`day=${today}`));
    expect(await screen.findByRole("columnheader", { name: "Déplaçable" })).toBeInTheDocument();
  });

  it("Supply saisit un inventaire : écart attendu affiché, puis écart renvoyé par le serveur (RS-01, RS-02)", async () => {
    const mocks = setup();
    loginAs("supply");
    const { user } = renderApp(route());
    await user.click(await screen.findByRole("button", { name: "Saisir l'inventaire — SCDP-DLA, GASOIL" }));
    const dialog = await screen.findByRole("dialog", { name: "Inventaire du stock déplaçable" });
    expect(within(dialog).getByText(/Ne comptez pas le produit déjà chargé/)).toBeInTheDocument();
    await user.type(within(dialog).getByRole("textbox", { name: /Déplaçable constaté/ }), "200000");
    await waitFor(() => expect(text(within(dialog).getByTestId("count-preview"))).toContain("−7 650 L"));
    await user.click(within(dialog).getByRole("button", { name: "Enregistrer l'inventaire" }));
    expect(
      await screen.findByText(/Inventaire enregistré — écart d'inventaire : −7.650 L/),
    ).toBeInTheDocument();
    const call = mocks.state().received.find((entry) => entry.path === "/stock/counts");
    expect(call?.body).toMatchObject({
      depot_id: depotId("SCDP-DLA"),
      product_id: productId("GASOIL"),
      movable_l: 200000,
    });
    expect(typeof call?.body.occurred_at).toBe("string");
    await waitFor(() => expect(text(screen.getByTestId("stock-row-SCDP-DLA-GASOIL"))).toContain("200 000 L"));
  });
});

describe("Stocks — réceptions et mouvements", () => {
  it("signale la réception en retard, la confirme et en prévoit une nouvelle (RS-03)", async () => {
    const mocks = setup();
    loginAs("supply");
    const { user } = renderApp(route("&tab=receipts"));
    await screen.findByTestId("receipts-tab");
    expect(await screen.findByText("1 réception en retard")).toBeInTheDocument();
    const overdue = screen
      .getAllByTestId("receipt-row")
      .find((row) => row.dataset.state === "overdue") as HTMLElement;
    await user.click(within(overdue).getByRole("button", { name: "Confirmer" }));
    const dialog = await screen.findByRole("dialog", { name: "Confirmer la réception" });
    const volume = within(dialog).getByRole("textbox", { name: /Volume reçu/ });
    await user.clear(volume);
    await user.type(volume, "44500");
    await user.click(within(dialog).getByRole("button", { name: "Confirmer la réception" }));
    expect(await screen.findByText(/Réception confirmée/)).toBeInTheDocument();
    const confirm = mocks.state().received.find((entry) => entry.path.endsWith("/confirm"));
    expect(confirm?.body).toMatchObject({ volume_l: 44500 });
    await waitFor(() => expect(screen.queryByText("1 réception en retard")).not.toBeInTheDocument());

    await user.click(screen.getByRole("button", { name: "Nouvelle réception prévue" }));
    const create = await screen.findByRole("dialog", { name: "Nouvelle réception prévue" });
    await user.selectOptions(
      within(create).getByRole("combobox", { name: /Dépôt/ }),
      depotId("DEP-BON") as string,
    );
    await user.selectOptions(
      within(create).getByRole("combobox", { name: /Produit/ }),
      productId("SUPER") as string,
    );
    await user.type(within(create).getByRole("textbox", { name: /Volume/ }), "30000");
    await user.click(within(create).getByRole("button", { name: "Enregistrer la réception prévue" }));
    expect(await screen.findByText(/Réception prévue enregistrée/)).toBeInTheDocument();
    const created = mocks.state().received.find((entry) => entry.path === "/stock/receipts");
    expect(created?.body).toMatchObject({ depot_id: depotId("DEP-BON"), volume_l: 30000 });
    expect(String(created?.body.expected_at)).toMatch(/^\d{4}-\d{2}-\d{2}T07:00:00/);
  });

  it("filtre l'historique et annule un mouvement avec motif (RS-05) ; Fleet ne peut pas annuler", async () => {
    const mocks = setup();
    loginAs("dispatcher");
    const { user } = renderApp(route(`&tab=movements&kind=count`));
    await screen.findByTestId("movements-tab");
    // Lien de l'alerte « écart d'inventaire » : nature pré-filtrée, une semaine d'historique.
    expect(screen.getByRole("combobox", { name: "Nature" })).toHaveValue("count");
    await user.selectOptions(screen.getByRole("combobox", { name: "Nature" }), "");
    await waitFor(() => expect(screen.getAllByTestId("movement-row").length).toBeGreaterThan(8));
    // La correction référence le mouvement annulé.
    const adjustment = screen
      .getAllByTestId("movement-row")
      .find((row) => row.dataset.kind === "adjustment") as HTMLElement;
    expect(within(adjustment).getByText(/Annule un mouvement : Perte/)).toBeInTheDocument();

    await user.selectOptions(screen.getByRole("combobox", { name: "Nature" }), "loading");
    await waitFor(() =>
      expect(screen.getAllByTestId("movement-row").every((row) => row.dataset.kind === "loading")).toBe(true),
    );
    const first = screen.getAllByTestId("movement-row")[0];
    await user.click(within(first).getByRole("button", { name: /^Annuler — Chargement/ }));
    const dialog = await screen.findByRole("dialog", { name: "Annuler le mouvement" });
    await user.click(within(dialog).getByRole("button", { name: "Annuler le mouvement" }));
    expect(await within(dialog).findByText("Champ obligatoire")).toBeInTheDocument();
    await user.type(within(dialog).getByRole("textbox", { name: /Motif/ }), "Bon saisi deux fois");
    await user.click(within(dialog).getByRole("button", { name: "Annuler le mouvement" }));
    expect(await screen.findByText(/Mouvement annulé/)).toBeInTheDocument();
    expect(mocks.state().received.find((entry) => entry.path.endsWith("/cancel"))?.body).toEqual({
      reason: "Bon saisi deux fois",
    });
  });

  it("Fleet consulte les mouvements sans pouvoir les annuler", async () => {
    setup();
    loginAs("fleet");
    renderApp(route("&tab=movements"));
    await waitFor(() => expect(screen.getAllByTestId("movement-row").length).toBeGreaterThan(0));
    expect(screen.queryByRole("button", { name: /^Annuler — / })).not.toBeInTheDocument();
  });
});

describe("Stocks — produit à bord (RS-10 à RS-12)", () => {
  it("le dispatcher renvoie en cuve tout le produit non soldé d'un camion", async () => {
    const mocks = setup();
    loginAs("dispatcher");
    const { user } = renderApp(route("&tab=on-board"));
    const card = await screen.findByTestId("on-board-LT 482 AB");
    expect(within(card).getAllByText("Non soldé").length).toBeGreaterThan(0);
    expect(screen.getByTestId("on-board-LT 120 GH")).toHaveTextContent("En transit");
    await user.click(within(card).getByRole("button", { name: "Choisir l'issue — LT 482 AB" }));
    const dialog = await screen.findByRole("dialog", { name: "Issue du produit à bord — LT 482 AB" });
    // Dépôt d'origine proposé.
    await waitFor(() =>
      expect(within(dialog).getByRole("combobox", { name: "Dépôt de retour" })).toHaveValue(
        depotId("SCDP-DLA"),
      ),
    );
    await user.click(within(dialog).getByRole("button", { name: "Confirmer l'issue" }));
    expect(await screen.findByText("Issue enregistrée : Retour en cuve.")).toBeInTheDocument();
    const call = mocks.state().received.find((entry) => entry.path.endsWith("/on-board/settle"));
    expect(call?.path).toBe(`/trucks/${truck("LT 482 AB").id}/on-board/settle`);
    // En bloc : pas de liste de compartiments.
    expect(call?.body).toEqual({ outcome: "return", depot_id: depotId("SCDP-DLA") });
    await waitFor(() => expect(screen.queryByTestId("on-board-LT 482 AB")).not.toBeInTheDocument());
  });

  it("transbordement d'un compartiment : correspondance proposée vers un compartiment compatible", async () => {
    const mocks = setup();
    loginAs("dispatcher");
    const { user } = renderApp(route("&tab=on-board"));
    const card = await screen.findByTestId("on-board-LT 482 AB");
    await user.click(within(card).getByRole("button", { name: "Choisir l'issue — LT 482 AB" }));
    const dialog = await screen.findByRole("dialog", { name: "Issue du produit à bord — LT 482 AB" });
    await user.click(within(dialog).getByRole("checkbox", { name: /^C2 — SUPER/ }));
    await user.click(within(dialog).getByRole("radio", { name: /Transbordement/ }));
    const target = truck("LT 519 CD");
    await user.selectOptions(within(dialog).getByRole("combobox", { name: "Camion d'arrivée" }), target.id);
    const map = await within(dialog).findByTestId("compartment-map");
    // Plus petit compartiment compatible pour 4 200 L de gasoil : C4 (5 000 L).
    await waitFor(() =>
      expect(within(map).getByRole("combobox", { name: /C1 — GASOIL/ })).toHaveValue(
        target.compartments[3].id,
      ),
    );
    await user.click(within(dialog).getByRole("button", { name: "Confirmer l'issue" }));
    expect(await screen.findByText("Issue enregistrée : Transbordement.")).toBeInTheDocument();
    const call = mocks.state().received.find((entry) => entry.path.endsWith("/on-board/settle"));
    expect(call?.body).toEqual({
      outcome: "transfer",
      compartment_ids: [truck("LT 482 AB").compartments[0].id],
      to_truck_id: target.id,
      to_compartments: { [truck("LT 482 AB").compartments[0].id]: target.compartments[3].id },
    });
  });

  it("une perte exige un motif ; le lien de l'alerte ouvre directement l'issue du camion", async () => {
    const mocks = setup();
    loginAs("dispatcher");
    const { user } = renderApp(route(`&tab=on-board&unsettled=1&settle=${truck("LT 482 AB").id}`));
    const dialog = await screen.findByRole("dialog", { name: "Issue du produit à bord — LT 482 AB" });
    await user.click(within(dialog).getByRole("radio", { name: /Perte/ }));
    await user.click(within(dialog).getByRole("button", { name: "Confirmer l'issue" }));
    expect(within(dialog).getByRole("alert")).toHaveTextContent("Le motif est obligatoire pour une perte.");
    expect(mocks.state().received).toHaveLength(0);
    await user.type(within(dialog).getByRole("textbox", { name: "Motif de la perte" }), "Fuite au retour");
    await user.click(within(dialog).getByRole("button", { name: "Confirmer l'issue" }));
    expect(await screen.findByText("Issue enregistrée : Perte.")).toBeInTheDocument();
    expect(mocks.state().received[0].body).toEqual({ outcome: "loss", reason: "Fuite au retour" });
    // Filtre « non soldé » repris du lien.
    expect(screen.getByRole("button", { name: /Non soldé seulement/ })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("Supply voit le produit à bord sans pouvoir choisir son issue", async () => {
    setup();
    loginAs("supply");
    renderApp(route("&tab=on-board"));
    await screen.findByTestId("on-board-LT 482 AB");
    expect(screen.queryByRole("button", { name: /Choisir l'issue/ })).not.toBeInTheDocument();
  });
});

describe("Alertes de stock (cloche et Journée)", () => {
  it("publie RS-12, RS-02 et RS-03 dans la cloche, avec un lien vers la page Stocks", async () => {
    const stock = setup();
    const dashboard = mockDashboard();
    dashboard.alerts = mockV2Alerts(stock);
    server.use(...createDayMocks({ dashboard }).handlers);
    loginAs("dispatcher");
    const { user } = renderApp(`/chargement?day=${today}`);
    await waitFor(() => expect(screen.getByTestId("alerts-count")).toHaveTextContent(/[3-9]/));
    await user.click(screen.getByRole("button", { name: /^Alertes/ }));
    const link = await screen.findByRole("link", { name: /RS-12 — Produit à bord non soldé/ });
    expect(link).toHaveAttribute(
      "href",
      `/stocks?tab=on-board&unsettled=1&settle=${truck("LT 482 AB").id}&day=${today}`,
    );
    expect(screen.getByRole("link", { name: /RS-02 — Écart d'inventaire/ })).toHaveAttribute(
      "href",
      `/stocks?tab=movements&kind=count&day=${today}`,
    );
    expect(screen.getByRole("link", { name: /RS-03 — Réception prévue non confirmée/ })).toBeInTheDocument();
  });
});
