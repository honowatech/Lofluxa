/**
 * Captures des écrans du lot V6 (addendum V2) → `docs/captures/v6-*.png`, sur doublures complètes
 * (`VITE_MOCKS=full`) : aucun back-end requis.
 *
 *   pnpm exec playwright test --project=captures e2e/v6-captures.ts
 *
 * Les doublures de stock, de produit à bord et du Journal portent sur le jour courant (Douala).
 */
import { expect, test, type Page } from "@playwright/test";

const OUT = "docs/captures";
const shot = (page: Page, name: string) =>
  page.screenshot({ path: `${OUT}/${name}.png`, animations: "disabled" });

/** Jour local de Douala décalé de `offset` jours (le navigateur des captures est réglé sur Africa/Douala). */
function localDay(offset = 0): string {
  const date = new Date(Date.now() + offset * 86_400_000);
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Africa/Douala" }).format(date);
}

async function login(page: Page, email = "admin@honowa.tech", password = "admin-dev-only") {
  await page.goto("/connexion");
  await page.getByLabel("Adresse e-mail").fill(email);
  await page.getByLabel("Mot de passe", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Se connecter" }).click();
  await expect(page.getByTestId("user-menu")).toBeVisible();
}

test("captures des écrans V6", async ({ page }) => {
  const today = localDay();
  const future = localDay(3);
  await login(page);

  // Page Stocks : les trois stocks maintenant, explication en une phrase.
  await page.goto(`/stocks?day=${today}`);
  await expect(page.getByTestId("stock-row-SCDP-DLA-GASOIL")).toBeVisible();
  await page.waitForTimeout(300);
  await shot(page, "v6-01-stocks-trois-stocks");

  // Projection d'une date future (RS-07).
  await page.getByRole("button", { name: "Instant : jour suivant" }).click();
  await expect(page.getByRole("columnheader", { name: "Déplaçable projeté" })).toBeVisible();
  await page.waitForTimeout(300);
  await shot(page, "v6-02-stocks-projection-date-future");

  // Inventaire avec écart attendu (RS-01, RS-02).
  await page.goto(`/stocks?day=${today}`);
  await page.getByRole("button", { name: "Saisir l'inventaire — SCDP-DLA, GASOIL" }).click();
  const count = page.getByRole("dialog", { name: "Inventaire du stock déplaçable" });
  await count.getByRole("textbox", { name: /Déplaçable constaté/ }).fill("205000");
  await expect(count.getByTestId("count-preview")).toContainText("Écart");
  await shot(page, "v6-03-stocks-inventaire-ecart");
  await count.getByRole("button", { name: "Annuler" }).click();
  const discard = page.getByRole("alertdialog");
  if (await discard.isVisible().catch(() => false)) await discard.getByRole("button").last().click();

  // Réceptions : en retard, prévue, réalisée (RS-03).
  await page.goto(`/stocks?day=${today}&tab=receipts`);
  await expect(page.getByText("1 réception en retard")).toBeVisible();
  await shot(page, "v6-04-stocks-receptions");
  await page
    .getByTestId("receipt-row")
    .filter({ hasText: "En retard" })
    .getByRole("button", { name: "Confirmer" })
    .click();
  await expect(page.getByRole("dialog", { name: "Confirmer la réception" })).toBeVisible();
  await shot(page, "v6-05-stocks-confirmer-reception");
  await page.keyboard.press("Escape");

  // Mouvements filtrables, correction d'une saisie (RS-05).
  await page.goto(`/stocks?day=${today}&tab=movements`);
  await expect(page.getByTestId("movement-row").first()).toBeVisible();
  await shot(page, "v6-06-stocks-mouvements");
  await page
    .getByTestId("movement-row")
    .filter({ hasText: "Chargement" })
    .first()
    .getByRole("button")
    .click();
  const cancel = page.getByRole("dialog", { name: "Annuler le mouvement" });
  await cancel.getByRole("textbox").fill("Bon de chargement saisi deux fois");
  await shot(page, "v6-07-stocks-annulation-motivee");
  await cancel.getByRole("button", { name: "Annuler", exact: true }).click();
  const leave = page.getByRole("alertdialog");
  if (await leave.isVisible().catch(() => false)) await leave.getByRole("button").last().click();

  // Produit à bord par camion et issue (RS-10 à RS-12).
  await page.goto(`/stocks?day=${today}&tab=on-board`);
  await expect(page.getByTestId("on-board-LT 482 AB")).toBeVisible();
  await shot(page, "v6-08-stocks-produit-a-bord");
  await page.getByRole("button", { name: "Choisir l'issue — LT 482 AB" }).click();
  const settle = page.getByRole("dialog", { name: "Issue du produit à bord — LT 482 AB" });
  await settle.getByRole("radio", { name: /Transbordement/ }).check();
  const toTruck = settle.getByRole("combobox", { name: "Camion d'arrivée" });
  const value = await toTruck.locator("option", { hasText: "LT 519 CD" }).getAttribute("value");
  await toTruck.selectOption(value ?? "");
  await expect(settle.getByTestId("compartment-map")).toBeVisible();
  await page.waitForTimeout(300);
  await shot(page, "v6-09-issue-transbordement-compartiments");
  await page.keyboard.press("Escape");

  // Suivi : produit à bord non soldé du camion de la tournée.
  await page.goto("/suivi");
  await expect(page.getByTestId("on-board-panel")).toBeVisible();
  await page.waitForTimeout(400);
  await shot(page, "v6-10-suivi-produit-a-bord");

  // Journal : panne à quatre options (RP-01 à RP-05).
  await page.goto(`/journal?day=${today}`);
  await page.getByRole("button", { name: "Déclarer une panne" }).click();
  const wizard = page.getByRole("dialog", { name: "Panne de camion — quatre options" });
  await wizard
    .getByRole("radio", { name: /LT 782 KD/ })
    .first()
    .check();
  await wizard.getByRole("textbox", { name: /Heure de la panne/ }).fill("09:10");
  await wizard.getByRole("button", { name: "Suivant" }).click();
  await shot(page, "v6-11-panne-lieu");
  await wizard.getByRole("button", { name: "Suivant" }).click();
  await expect(wizard.getByTestId("option-transfer_on_site")).toBeVisible();
  await page.waitForTimeout(300);
  await shot(page, "v6-12-panne-quatre-options");
  await wizard.getByRole("radio", { name: /RP-02/ }).check();
  await wizard.getByRole("button", { name: "Suivant" }).click();
  await wizard.getByRole("radio", { name: /LT 519 CD/ }).check();
  await expect(wizard.getByTestId("compartment-map")).toBeVisible();
  await shot(page, "v6-13-panne-transbordement-confirmation");
  await wizard.getByRole("button", { name: "Déclarer la panne" }).click();
  await expect(wizard.getByText(/Panne déclarée/)).toBeVisible();
  await shot(page, "v6-14-panne-resultat");
  await wizard.getByRole("button", { name: "Fermer" }).first().click();

  await page.getByRole("button", { name: "Remise en service" }).click();
  await expect(page.getByRole("dialog", { name: "Remise en service d'un camion" })).toBeVisible();
  await page.waitForTimeout(300);
  await shot(page, "v6-15-remise-en-service");
  await page.keyboard.press("Escape");

  // Journée : alertes de stock et cloche.
  await page.goto(`/journee?day=${today}`);
  await expect(page.getByTestId("day-alerts").getByText(/Produit à bord non soldé/)).toBeVisible();
  await page.waitForTimeout(400);
  await shot(page, "v6-16-journee-alertes-stock-a-replanifier");
  await page.getByRole("button", { name: /^Alertes/ }).click();
  await expect(page.getByRole("link", { name: /RS-12 — Produit à bord non soldé/ })).toBeVisible();
  await shot(page, "v6-17-cloche-alertes-stock");
  await page.keyboard.press("Escape");

  // Journée d'une date future : projections et commandes à replanifier.
  await page.goto(`/journee?day=${future}`);
  await expect(page.getByTestId("day-projections")).toBeVisible();
  await page.getByTestId("day-replan").getByRole("checkbox").nth(1).check();
  await page.getByTestId("day-replan").getByRole("checkbox").nth(3).check();
  await page.waitForTimeout(400);
  await shot(page, "v6-18-journee-date-future-projections");
});
