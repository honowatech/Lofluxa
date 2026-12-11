# Questions et écarts — lot V6 (interface V2)

Le lot V6 code contre `docs/CONTRATS.md` §9.2 pendant que V1, V4 et V5 livrent les routes. Types temporaires :
`frontend/src/lib/types/v2.ts` ; doublures : `features/stock/mocks.ts`, `features/events/breakdownMocks.ts`,
`features/day/v2Mocks.ts` (assemblées par `src/mocks/handlers/v2.ts`, rangées dans `undelivered` en mode `partial`).
Valeur par défaut retenue entre parenthèses ; à confirmer à l'intégration.

## Écarts ou trous du contrat

- **V6-1 — Collision de nom `DepotStockOut`.** §9.2 nomme `DepotStockOut` la ligne de `GET /stock/depots`, nom déjà
  pris par `GET /availability/depot-stocks` dans l'OpenAPI. (Type nommé `StockDepotOut` côté écran ; le back-end
  devra choisir un autre nom de schéma, ex. `StockDepotOut`.)
- **V6-2 — `GET /stock/depots?at=` pour un instant futur.** Le contrat ne dit pas si `movable_l` est alors le
  déplaçable **projeté** (RS-07) ou constaté. (L'écran l'affiche comme projeté, colonne « Déplaçable projeté ».
  Un champ `projected: bool` lèverait l'ambiguïté.)
- **V6-3 — Forme de `GET /events/breakdown-options`.** « Les quatre options » sans enveloppe précisée. (Retenu :
  `{trip_id, occurred_at, location {lat, lon, estimated, label}, options[]}` ; un tableau nu est aussi accepté.)
  Sous-structures non détaillées : `replacement_truck_candidates[]` (retenu : `truck_id, plate, eligible,
  reasons[{rule_code, message}], driver_name?, eta_at?, compatible_compartments?`), `affected_stops[]` (`stop_id, seq,
  station_code, station_name, planned_l, planned_arrival_at, new_arrival_at?, outcome?`), `on_board[]`
  (`compartment_id, compartment_position, product_code, volume_l, fate`).
- **V6-4 — Délai de dépannage et options.** Les horaires de RP-03 dépendent du délai saisi, mais la route de
  lecture des options n'a pas de paramètre. (L'écran envoie `repair_delay_min` en paramètre de requête ; un
  serveur qui l'ignore renvoie ses propres horaires.)
- **V6-5 — Réponse de `POST /events/truck-breakdown` avec option.** (Retenu : la forme existante
  `EventResultOut` ; pour RP-03 / RP-04, `new_trip_id` nul.)
- **V6-6 — Réponse de `POST /trucks/{id}/on-board/settle`.** « Mouvements créés + événement » (retenu :
  `{movement_ids, event_id}` ; l'écran n'en dépend pas).
- **V6-7 — Champs de `GET /availability/periods`.** Non détaillés. (Retenu : `id, resource, resource_id,
  resource_label, start_at, end_at|null, reason, event_id`.)
- **V6-8 — Charge utile des alertes V2.** (L'écran lit `payload.truck_id` de `on_board_unsettled` pour ouvrir
  directement l'issue du camion ; sans lui, le lien mène à l'onglet « Produit à bord » filtré.)
- **V6-9 — Réponse de `POST /orders/replan`.** (L'écran n'utilise que le succès et invalide les listes.)
- **V6-10 — Nouveaux `EventType`** (`stock_count`, `stock_receipt`, `on_board_outcome`, `truck_repaired`) : absents
  des types générés ; le Journal les affiche via une table de libellés à part. Après régénération, `EVENT_TYPES`
  (`lib/types/enums.ts`) et `TYPE_STYLE` du Journal devront les intégrer (erreur de compilation attendue).

## Règles métier à confirmer

- **V6-11 — Droits.** Annulation d'un mouvement : dispatcher, Supply, admin (spec §2 de l'addendum). Issue du
  produit à bord, panne à quatre options et remise en service : dispatcher (et admin). Fleet peut-il déclarer une
  remise en service ? (Non par défaut.)
- **V6-12 — Instant par défaut de la page Stocks.** Aujourd'hui : maintenant ; autre jour : 23:59 (fin de
  journée). Projections de la Journée pour une date future : au début de la journée (00:00).
- **V6-13 — Panneau « produit à bord » du Suivi.** Montré si du produit du camion est non soldé, ou si la tournée
  est terminée et qu'il reste du produit (même « gardé à bord »).
- **V6-14 — Reconfirmation des commandes à replanifier** proposée seulement pour aujourd'hui ou une date future.
