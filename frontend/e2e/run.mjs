/**
 * `pnpm e2e` : parcours Playwright contre la vraie API.
 *
 *   pnpm e2e                    contrôle préalable, puis tous les parcours en un seul lancement
 *   pnpm e2e e2e/login.e2e.ts   arguments transmis tels quels à Playwright (un fichier, `-g`, `--headed`…)
 *
 * Aucun ordre n'est imposé entre les fichiers (Playwright les prend par ordre alphabétique) : chaque lot crée
 * ses propres données par l'API, préfixées par son nom (`L11-…`, `L12-…`, `L13-…`, `L14-…`), dépôts compris,
 * travaille sur ses propres jours et neutralise pour ces jours-là les ressources des autres lots quand son
 * calcul l'exige. Les parcours passent sur une base neuve comme sur une base déjà remplie par une passe
 * précédente. Un nouveau parcours doit garder ces propriétés (voir `frontend/README.md`).
 */
import { spawnSync } from "node:child_process";

const playwright = (args) =>
  spawnSync("pnpm", ["exec", "playwright", "test", "--trace", "off", ...args], { stdio: "inherit" }).status ??
  1;
const run = (args) => playwright(["--project=e2e", ...args]);

// Arguments transmis tels quels : le contrôle préalable s'exécute alors comme dépendance du projet `e2e`.
const passthrough = process.argv.slice(2);
if (passthrough.length > 0) process.exit(run(passthrough));

// Suite complète : contrôle préalable (API, limitation de débit désactivée, worker Celery), puis tous les
// parcours sans le rejouer. S'il échoue, aucun parcours n'est lancé.
if (playwright(["--project=prerequis"]) !== 0) {
  console.error(
    "\nContrôle préalable en échec : aucun parcours lancé (voir le message ci-dessus et le README).",
  );
  process.exit(1);
}
process.exit(run(["--no-deps"]));
