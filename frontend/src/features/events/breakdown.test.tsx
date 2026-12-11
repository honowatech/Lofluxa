import { screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { db } from "@/mocks/db";
import { server } from "@/mocks/server";
import { loginAs, renderApp } from "@/test/utils";

import { createBreakdownMocks } from "./breakdownMocks";
import { createEventsScenario, eventsHandlers, SAMPLE_TRIP_IDS } from "./mocks";

const DAY = "2027-01-12";
const ROUTE = `/journal?day=${DAY}`;

let breakdown: ReturnType<typeof createBreakdownMocks>;
beforeEach(() => {
  server.use(...eventsHandlers(createEventsScenario(DAY)));
  // Après les doublures du Journal : la déclaration avec `option` est servie par celles de la panne V2.
  breakdown = createBreakdownMocks(DAY);
  server.use(...breakdown.handlers);
});

const truck = (plate: string) => db.trucks.find((item) => item.plate === plate) as (typeof db.trucks)[number];

async function openWizard() {
  loginAs("dispatcher");
  const rendered = renderApp(ROUTE);
  await rendered.user.click(await screen.findByRole("button", { name: "Déclarer une panne" }));
  const dialog = await screen.findByRole("dialog", { name: "Panne de camion — quatre options" });
  return { ...rendered, dialog };
}

describe("Journal — panne à quatre options (RP-01 à RP-05)", () => {
  it("lieu saisi, quatre options comparées, transbordement sur place avec correspondance de compartiments", async () => {
    const { user, dialog } = await openWizard();
    await user.click(await within(dialog).findByRole("radio", { name: /Tournée n° 1 — LT 782 KD/ }));
    await user.type(within(dialog).getByRole("textbox", { name: /Heure de la panne/ }), "10:15");
    await user.click(within(dialog).getByRole("button", { name: "Suivant" }));

    await user.click(within(dialog).getByRole("radio", { name: /Coordonnées GPS saisies/ }));
    await user.type(within(dialog).getByRole("textbox", { name: "Latitude" }), "4,05");
    await user.type(within(dialog).getByRole("textbox", { name: "Longitude" }), "9,7");
    await user.click(within(dialog).getByRole("button", { name: "Suivant" }));

    // Quatre cartes, mêmes rubriques : conséquences, arrêts, candidats, violations, produit à bord.
    const options = await within(dialog).findByTestId("breakdown-options");
    for (const code of ["RP-01", "RP-02", "RP-03", "RP-04"])
      expect(within(options).getByRole("radio", { name: new RegExp(code) })).toBeEnabled();
    const reload = within(options).getByTestId("option-reload_at_depot");
    expect(reload).toHaveTextContent("2 arrêts touchés");
    expect(reload).toHaveTextContent(/C1 SUPER 9.000 L \(reste en transit sur le camion en panne/);
    expect(within(options).getByTestId("option-repair_on_site")).toHaveTextContent("RM-10");
    expect(within(dialog).getByTestId("breakdown-location")).toHaveTextContent(
      "Lieu retenu : 4,0500, 9,7000",
    );
    const query = breakdown.state.optionQueries.at(-1);
    expect(query).toMatchObject({
      trip_id: SAMPLE_TRIP_IDS[0],
      lat: "4.05",
      lon: "9.7",
      repair_delay_min: "120",
    });
    expect(query?.occurred_at).toBe("2027-01-12T09:15:00.000Z");

    await user.click(within(options).getByRole("radio", { name: /RP-02/ }));
    await user.click(within(dialog).getByRole("button", { name: "Suivant" }));
    await user.click(within(dialog).getByRole("button", { name: "Déclarer la panne" }));
    expect(within(dialog).getByRole("alert")).toHaveTextContent("Choisissez le camion.");
    // Camion non éligible : grisé, motif RM-04 affiché.
    expect(within(dialog).getByRole("radio", { name: /LT 357 NP/ })).toBeDisabled();
    const target = truck("LT 519 CD");
    await user.click(within(dialog).getByRole("radio", { name: /LT 519 CD/ }));
    const map = await within(dialog).findByTestId("compartment-map");
    await waitFor(() =>
      expect(within(map).getByRole("combobox", { name: /C2 — GASOIL/ })).toHaveValue(
        target.compartments[3].id,
      ),
    );
    await user.click(within(dialog).getByRole("button", { name: "Déclarer la panne" }));

    expect(
      await within(dialog).findByText(/Panne déclarée — RP-02 Transbordement sur place/),
    ).toBeInTheDocument();
    expect(breakdown.state.declarations[0]).toEqual({
      trip_id: SAMPLE_TRIP_IDS[0],
      option: "transfer_on_site",
      occurred_at: "2027-01-12T09:15:00.000Z",
      location: { lat: 4.05, lon: 9.7 },
      transfer_truck_id: target.id,
      compartment_map: {
        [`${SAMPLE_TRIP_IDS[0]}-c1`]: target.compartments[0].id,
        [`${SAMPLE_TRIP_IDS[0]}-c2`]: target.compartments[3].id,
      },
    });
    expect(within(dialog).getByText(/indisponible jusqu'à sa remise en service/)).toBeInTheDocument();
  });

  it("tournée non chargée : transbordement et perte indisponibles ; dépannage avec délai saisi", async () => {
    const { user, dialog } = await openWizard();
    await user.click(await within(dialog).findByRole("radio", { name: /Tournée n° 2 — LT 915 GH/ }));
    await user.click(within(dialog).getByRole("button", { name: "Suivant" }));
    // Lieu estimé par défaut.
    await user.click(within(dialog).getByRole("button", { name: "Suivant" }));
    const options = await within(dialog).findByTestId("breakdown-options");
    expect(within(options).getByRole("radio", { name: /RP-02/ })).toBeDisabled();
    expect(within(options).getByRole("radio", { name: /RP-04/ })).toBeDisabled();
    expect(within(options).getByTestId("option-loss")).toHaveTextContent(
      "la tournée n'est pas encore chargée",
    );
    expect(within(dialog).getByTestId("breakdown-location")).toHaveTextContent(
      /Lieu retenu : position estimée entre le dépôt et OLA Ndokoti/,
    );
    expect(breakdown.state.optionQueries.at(-1)).toMatchObject({ lat: null, lon: null, occurred_at: null });

    const delay = within(dialog).getByRole("textbox", { name: /Délai de dépannage/ });
    await user.clear(delay);
    await user.type(delay, "200");
    await waitFor(() => expect(breakdown.state.optionQueries.at(-1)?.repair_delay_min).toBe("200"));
    await waitFor(() =>
      expect(within(dialog).getByTestId("option-repair_on_site")).toHaveTextContent("1 violation"),
    );
    await user.click(within(dialog).getByRole("radio", { name: /RP-03/ }));
    await user.click(within(dialog).getByRole("button", { name: "Suivant" }));
    await user.click(within(dialog).getByRole("button", { name: "Déclarer la panne" }));
    expect(await within(dialog).findByText(/Panne déclarée — RP-03/)).toBeInTheDocument();
    expect(breakdown.state.declarations[0]).toEqual({
      trip_id: SAMPLE_TRIP_IDS[1],
      option: "repair_on_site",
      repair_delay_min: 200,
    });
  });

  it("perte : motif obligatoire ; rechargement au dépôt : lien vers l'issue du produit resté à bord", async () => {
    const { user, dialog } = await openWizard();
    await user.click(await within(dialog).findByRole("radio", { name: /Tournée n° 1 — LT 782 KD/ }));
    await user.click(within(dialog).getByRole("button", { name: "Suivant" }));
    await user.click(within(dialog).getByRole("button", { name: "Suivant" }));
    await user.click(await within(dialog).findByRole("radio", { name: /RP-04/ }));
    await user.click(within(dialog).getByRole("button", { name: "Suivant" }));
    await user.click(within(dialog).getByRole("button", { name: "Déclarer la panne" }));
    expect(within(dialog).getByRole("alert")).toHaveTextContent("Le motif est obligatoire pour une perte.");
    expect(breakdown.state.declarations).toHaveLength(0);

    // Retour aux options : rechargement au dépôt.
    await user.click(within(dialog).getByRole("button", { name: "Précédent" }));
    await user.click(within(dialog).getByRole("radio", { name: /RP-01/ }));
    await user.click(within(dialog).getByRole("button", { name: "Suivant" }));
    await user.click(within(dialog).getByRole("radio", { name: /LT 266 JK/ }));
    await user.click(within(dialog).getByRole("button", { name: "Déclarer la panne" }));
    expect(await within(dialog).findByText(/reste en transit sur le camion en panne/)).toBeInTheDocument();
    expect(breakdown.state.declarations[0]).toMatchObject({
      option: "reload_at_depot",
      replacement_truck_id: truck("LT 266 JK").id,
    });
    const settle = within(dialog).getByRole("link", { name: "Choisir l'issue du produit à bord" });
    expect(settle.getAttribute("href")).toMatch(/^\/stocks\?tab=on-board&settle=.+&day=2027-01-12$/);
  });

  it("remise en service d'un camion en panne (RP-06)", async () => {
    loginAs("dispatcher");
    const { user } = renderApp(ROUTE);
    await user.click(await screen.findByRole("button", { name: "Remise en service" }));
    const dialog = await screen.findByRole("dialog", { name: "Remise en service d'un camion" });
    const broken = truck("LT 357 NP");
    await waitFor(() =>
      expect(within(dialog).getByRole("combobox", { name: /Camion en panne/ })).toHaveValue(broken.id),
    );
    const time = within(dialog).getByRole("textbox", { name: /Heure/ });
    await user.clear(time);
    await user.type(time, "14:30");
    await user.click(within(dialog).getByRole("button", { name: "Déclarer la remise en service" }));
    expect(await screen.findByText("LT 357 NP remis en service.")).toBeInTheDocument();
    expect(breakdown.state.repairs).toHaveLength(1);
    expect(breakdown.state.repairs[0].truck_id).toBe(broken.id);
    expect(String(breakdown.state.repairs[0].body.occurred_at)).toMatch(/T13:30:00/);
  });

  it("Fleet et Supply ne déclarent ni panne ni remise en service", async () => {
    for (const role of ["fleet", "supply"] as const) {
      loginAs(role);
      const { unmount } = renderApp(ROUTE);
      await screen.findAllByTestId("event-row");
      expect(screen.queryByRole("button", { name: "Déclarer une panne" })).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Remise en service" })).not.toBeInTheDocument();
      unmount();
    }
  });
});
