/**
 * Accès aux schémas générés depuis l'OpenAPI réelle (`api.gen.ts`, produit par `scripts/gen_api_types.sh`).
 * Les types de `@/lib/types` sont des alias de ces schémas : après une évolution de l'API, régénérer le
 * fichier suffit — une incompatibilité apparaît à la compilation.
 */
import type { components } from "./api.gen";

export type Schemas = components["schemas"];
export type Schema<K extends keyof Schemas> = Schemas[K];

/** Remplace le type de certains champs (précision que l'OpenAPI ne porte pas : horaires, valeurs de paramètre…). */
export type Refine<T, R> = Omit<T, keyof R> & R;

/** Vérifie qu'une liste contient TOUTES les valeurs de l'énumération (et seulement elles). */
type Exhaustive<T extends string, L extends readonly T[]> = [T] extends [L[number]] ? L : never;

/**
 * Liste des valeurs d'une énumération générée, contrôlée à la compilation : une valeur ajoutée ou retirée côté
 * serveur se voit après régénération des types. `allOf<TruckSize>()(["small", "medium", "large"])`.
 */
export const allOf =
  <T extends string>() =>
  <const L extends readonly T[]>(list: Exhaustive<T, L>) =>
    list;
