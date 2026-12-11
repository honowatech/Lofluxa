# Questions du lot V4 — Pannes (addendum V2 §5, RS-11, RS-12)

Zones d'ombre rencontrées en réalisant RP-01 à RP-06, RS-11 et RS-12. Aucune ne bloque : la valeur par
défaut indiquée est codée et testée (`tests/integration/events/test_pannes_v2.py`).

## Ajouts et écarts aux contrats (`docs/CONTRATS.md` §9.2)

| # | Ajout / écart | Raison |
|---|---|---|
| V4-A1 | `TruckBreakdownIn.replacement_truck_id` devient facultatif (obligatoire pour RP-01 : 422 sinon). Pour RP-02, `transfer_truck_id` ou, à défaut, `replacement_truck_id`. | RP-03 et RP-04 n'ont pas de camion de remplacement. |
| V4-A2 | `GET /events/breakdown-options` accepte aussi `repair_delay_min` (défaut 0, signalé « délai à saisir » dans le résumé). | Sans délai, la simulation de RP-03 n'a pas de sens ; la spec dit le délai « saisi à la déclaration ». |
| V4-A3 | Réponse de la panne (`EventResultOut`) : + `option`, `location` (`lat, lon, source: gps|estimated|depot, label`), `on_board[]` (avec `fate`), `movement_ids[]`, `released_order_ids[]` (RP-04). | Montrer ce que devient le produit et ce qui a été écrit. |
| V4-A4 | Réponse de `breakdown-options` : `{trip, occurred_at, location, on_board[], options[]}` ; chaque option porte en plus `rule_code` (RP-0x) et `label`. Candidats : champs de `TruckOptionOut` + `arrival_at`, `busy_until`, `compartment_map`, `transferable_l` (RP-02). | Écran de l'assistant (lot V6). |
| V4-A5 | `POST /trucks/{id}/repaired` : `{occurred_at?, comment?}` → `{event, truck_id, truck_plate, repaired_at, broken_since, period_closed}`. 409 `truck_not_broken` si aucune panne en attente ; 422 si l'heure précède la panne. | |
| V4-A6 | `POST /trucks/{id}/on-board/settle` → `{event, truck_id, outcome, movement_ids, settled[]}`. 409 `nothing_on_board` s'il n'y a rien à bord ; 409 (`rule_violation`, RM-05/06/07) si un transbordement est incompatible. Rôle : dispatcher (et admin). | |
| V4-A7 | Alerte `on_board_unsettled` : `source = "stock"` dans `DashboardAlertOut` (nouvelle valeur), une alerte par camion, `payload = {truck_id, truck_plate, volume_l, lines[]}`. | |
| V4-A8 | Migration `v4_tournee_hors_depot` : `trips.start_lat`, `trips.start_lon`, `trips.loads_at_depot` (défaut vrai). | `TripD.start_location` / `loads_at_depot` doivent survivre au recontrôle et aux nouvelles versions. |

## Questions

| # | Question | Valeur adoptée |
|---|---|---|
| V4-1 | RP-06 : une panne réparée sur place (RP-03) rend-elle le camion indisponible ? | **Non** : la même tournée reprend avec ce camion (sinon RM-04 bloquerait la reprise). Ni période ouverte, ni marque du jour ; `POST /trucks/{id}/repaired` répond alors 409 `truck_not_broken`. Si le dépannage échoue, le dispatcher déclare une nouvelle panne avec une autre option. |
| V4-2 | Remise en service le jour même de la panne. | La marque du jour posée par la panne (`daily_resource_status`, motif « Panne déclarée… ») est levée (`available = true`, motif « Remis en service à HH:MM ») ; la période (lot V5) est refermée à l'heure saisie. Les jours suivants découlent des périodes (RJ-02, lot V5). |
| V4-3 | RP-02 : comment le moteur d'horaires (lot V3) distingue-t-il un transbordement (départ = arrivée + `transfer_time_min`) d'une reprise après dépannage (départ = arrivée) ? Le domaine n'a pas d'indicateur. | Non tranché dans le contrat. Le lot V4 pose `start_s` = arrivée au lieu (RP-02) et `start_s` = panne + délai (RP-03). La doublure V3 des tests ajoute la durée de transbordement à toute tournée hors dépôt avec produit à bord. **Proposition** : un champ `TripD.transfer_at_start: bool` (ou tout autre indicateur) posé par V4 pour RP-02. |
| V4-4 | RP-02 : trajet du camion de remplacement jusqu'au lieu de la panne. | Départ de son dépôt (celui de sa tournée en cours, sinon de sa dernière tournée du jour, sinon le dépôt de la tournée en panne), après le retour prévu de sa tournée en cours s'il est en tournée à l'heure de la panne. Durée : haversine × `haversine_factor` à `default_avg_speed_kmh` (comme le repli de la matrice). Ce trajet n'entre ni dans la distance ni dans la durée de service (RM-11 compte `return_s − depart_s`, CONTRATS §9.1). |
| V4-5 | RP-02 : correspondance automatique des compartiments. | Chaque compartiment du camion en panne va, en entier, dans le plus petit compartiment compatible du camion de remplacement (RM-05 capacité utile, RM-06 mono-produit en tenant compte de son propre produit à bord, RM-07 produits autorisés), les plus gros volumes d'abord ; deux compartiments d'un même produit peuvent aller dans un même compartiment si la capacité le permet. Prédicats de `rules.py`, rien de recodé. |
| V4-6 | RP-02 : que faire si une partie seulement est compatible ? | Le produit transbordé doit **couvrir les arrêts restants** (par produit), sinon refus explicite (409, `RP-02` + le motif RM-05/06/07) qui invite au rechargement (RP-01). S'il couvre, les compartiments non transbordables (ou en surplus incompatible) restent sur le camion en panne, en transit, avec l'alerte RS-12. Avec `compartment_map` fourni, tout couple incompatible est refusé. |
| V4-7 | RP-02 / RP-03 : où vit le produit à bord d'une tournée sans chargement au dépôt ? | Dans ses lignes de chargement (`trip_compartment_loads`) : pour `loads_at_depot = false`, elles décrivent le produit à bord au départ (`TripD.on_board`) et non un chargement (`mapping.trip_to_domain`, `apply_trip_schedule`, `new_trip_row`). Le plan de chargement (`checking.assign_loads`) n'est pas calculé pour ces tournées. RP-03 : les lignes sont remplacées par ce qui reste à bord (lot V1) ; sans le lot V1, le chargement prévu est gardé. À rapprocher, à l'intégration, de `on_board` alimenté par le stock (lot V3, RJ-03). |
| V4-8 | RP-03 : que deviennent les arrêts déjà faits de la tournée qui reprend ? | Ils restent sur la tournée avec leurs réalisés ; seuls les arrêts `pending` sont replanifiés depuis le lieu de la panne (le domaine d'une tournée hors dépôt ne porte que ses arrêts restants, numérotés à la suite). La tournée garde son statut (`in_progress`). |
| V4-9 | RP-04 : les commandes des arrêts non livrés. | Retirées de la tournée, ajoutées aux non servies du plan (motif `other`, « Produit perdu après la panne… ») et repassées `confirmed` dès la déclaration (`orders.release_to_confirmed`), comme le report d'une pénurie (L10-19). Une commande urgente ainsi libérée bloque la publication (RM-15) : la version reste en brouillon jusqu'à sa replanification ou son report. |
| V4-10 | RP-04 et RP-01 sans le lot V1 (produit à bord inconnu). | RP-01 : comportement MVP inchangé. RP-04 : la perte est journalisée sans mouvement (« aucun volume connu »). RP-02 : indisponible (`nothing_on_board`). |
| V4-11 | RP-05 : estimation du lieu. | Interpolation linéaire entre le dernier arrêt fait (ou le dépôt) et l'arrêt suivant (ou le retour au dépôt), au prorata du temps : départ réel (sinon prévu) du dernier arrêt, arrivée prévue au suivant. Tournée pas encore partie (`planned`, `at_depot`, `loaded` sans arrêt fait) : le dépôt. Sans heures connues : le milieu. |
| V4-12 | RS-12 : à quelle heure évaluer le produit non soldé pour le tableau de bord d'un jour donné ? | Jour passé : à la fin de ce jour (heure locale) ; aujourd'hui ou jour futur : maintenant (l'alerte suit le camion tant que l'issue n'est pas choisie). Le caractère « non soldé » (panne, livraison partielle sous le seuil, arrêt sauté, tournée terminée) vient du lot V1 (`OnBoardLine.unsettled`). |
| V4-13 | Indisponibilité ouverte (lot V5) : identifiant de ressource. | `open_period(session, "truck", truck_id, start, reason, event_id)` et `close_period(session, "truck", truck_id, end)`, appelées comme des coroutines avec la session en premier argument (le contrat §9.3 ne montre pas la session). Sans le module `app.availability.periods`, seule la marque du jour est posée et `period_opened` / `period_closed` valent `false`. |

## Fichiers d'autres lots touchés (minimum)

- `app/planning/models.py` (socle) : colonnes `start_lat`, `start_lon`, `loads_at_depot` de `Trip` (+ migration).
- `app/planning/versions.py` (L5) : copie de ces colonnes dans une nouvelle version.
- `app/planning/mapping.py` (V3) : `trip_to_domain`, `apply_trip_schedule`, `new_trip_row` lisent / écrivent ces
  colonnes et le produit à bord des tournées hors dépôt.
- `app/planning/checking.py` (L5) : `assign_loads` ne calcule pas de plan de chargement pour une tournée sans
  chargement au dépôt.
- `app/comparison/dashboard.py` et `schemas.py` (L7) : alerte `on_board_unsettled`.
- Frontend : nouveaux types d'événement du socle (`stock_count`, `stock_receipt`, `on_board_outcome`,
  `truck_repaired`) dans `lib/types/enums.ts`, libellés (`i18n`), styles (`StatusBadge`, `features/events/index.tsx`)
  et données de test (`features/events/mocks.ts`) — rendus nécessaires par la régénération des types.
