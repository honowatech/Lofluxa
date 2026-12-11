import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { createStockMocks } from "@/features/stock/mocks";
import { server } from "@/mocks/server";
import { loginAs, renderApp } from "@/test/utils";

import { createDeliveryMocks } from "./mocks";

const DAY = "2027-01-12";

function setup(role: Parameters<typeof loginAs>[0]) {
  server.use(...createDeliveryMocks(DAY).handlers);
  const stock = createStockMocks();
  server.use(...stock.handlers);
  loginAs(role);
  return { stock, ...renderApp(`/suivi?day=${DAY}`) };
}

describe("Suivi des livraisons — produit à bord (RS-10 à RS-12)", () => {
  it("signale le produit à bord non soldé du camion et en fait choisir l'issue (garder à bord)", async () => {
    const { user, stock } = setup("dispatcher");
    const panel = await screen.findByTestId("on-board-panel");
    expect(panel).toHaveTextContent(/Produit à bord non soldé : 6.700 L dans 2 compartiments/);
    expect(panel).toHaveTextContent(/C1 GASOIL 4.200 L \(origine SCDP-DLA\)/);
    expect(within(panel).getByRole("link", { name: "Voir dans Stocks" })).toHaveAttribute(
      "href",
      `/stocks?tab=on-board&day=${DAY}`,
    );
    await user.click(within(panel).getByRole("button", { name: "Choisir l'issue" }));
    const dialog = await screen.findByRole("dialog", { name: "Issue du produit à bord — LT 482 AB" });
    await user.click(within(dialog).getByRole("radio", { name: /Garder à bord/ }));
    expect(within(dialog).getAllByText(/pourra être livré par une tournée suivante/).length).toBeGreaterThan(
      0,
    );
    await user.type(within(dialog).getByRole("textbox", { name: /Heure de l'issue/ }), "18:40");
    await user.click(within(dialog).getByRole("button", { name: "Confirmer l'issue" }));
    expect(await screen.findByText("Issue enregistrée : Garder à bord.")).toBeInTheDocument();
    expect(stock.state().received[0].body).toEqual({
      outcome: "keep",
      occurred_at: "2027-01-12T17:40:00.000Z",
    });
    // Tournée en cours, plus rien de non soldé : le panneau disparaît.
    await waitFor(() => expect(screen.queryByTestId("on-board-panel")).not.toBeInTheDocument());
  });

  it("Fleet voit l'alerte sans pouvoir choisir l'issue", async () => {
    setup("fleet");
    const panel = await screen.findByTestId("on-board-panel");
    expect(within(panel).queryByRole("button", { name: "Choisir l'issue" })).not.toBeInTheDocument();
  });
});
