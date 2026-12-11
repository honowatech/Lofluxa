# Contrats entre modules

Ces interfaces permettent aux lots de travailler en parallèle. Les signatures existent déjà dans le code
(gabarits levant `NotImplementedError` tant que le lot propriétaire n'a pas livré). Un lot qui consomme une
interface non encore livrée la simule dans ses tests (monkeypatch). Toute évolution d'une signature se fait
ici d'abord.

## 1. Domaine du moteur — `backend/app/planning/domain.py` (socle, figé)

Structures pures : `Params`, `ProductD`, `CompartmentD`, `TruckD`, `DriverD`, `DepotD`, `StationD`, `OrderD`,
`Matrix`, `PlanningProblem` (entrées) ; `DeliveryD`, `StopD`, `CompartmentLoadD`, `TripD`, `UnservedD`,
`ViolationD`, `PlanningResult` (sorties).

- Identifiants : `str`. Temps : secondes entières depuis minuit local du jour J. Volumes : litres (`float`).
  Distances : mètres. Durées : secondes.
- Chronologie d'une tournée : `start_s` (arrivée au dépôt) → attente + chargement → `depart_s` → arrêts →
  `return_s`. Durée de service (RM-11) = `return_s − depart_s`.
- `arrival_s` d'un arrêt = début de service (après attente éventuelle de l'ouverture) ; `departure_s` =
  `arrival_s` + temps de dépotage.

## 2. Horaires — `backend/app/planning/timing.py` (socle, livré)

`schedule_trip(trip, problem, matrix, *, start_s=None, transfer=None) -> TripD` recalcule en place distances et
heures d'une tournée à partir de sa séquence d'arrêts. **Le moteur, l'édition manuelle et les pannes (V4) passent
tous par cette fonction** : mêmes heures pour une même séquence. Aides : `stop_windows`, `lateness_s` ; addendum
V2 (§9.1) : `leg`, `location_node_id`, `departure_point`.

## 3. Règles — `backend/app/planning/violations/` (lot L1)

Déjà livré par le socle dans `eligibility.py` (à réutiliser tel quel, y compris par le lot L4 pour F2.2/F2.3) :
`driver_block_reason(driver, day)` (RM-03), `driver_unavailable_reason(driver, day)`, `truck_block_reason(truck)` (RM-04)
— renvoient le motif en français ou `None`.

À livrer par le lot L1 dans `rules.py` :

```python
def check_plan(problem, trips, unserved=None, matrix=None) -> list[ViolationD]
def has_blocking(violations) -> bool
```

Une fonction publique par règle (`rm_01_…` à `rm_17_…`), pure, sur les structures du domaine. `check_plan` les
agrège. Messages en français, destinés au dispatcher. RM-12/RM-13 (chargement) sont dans `app/loading`,
RM-18 dans le service de plans, RM-19 dans `app/events`, RM-20 dans `app/core/time.py`.

## 4. Moteur — `backend/app/planning/engine/` (lot L2)

```python
ENGINE_VERSION: str
def solve(problem: PlanningProblem, matrix: Matrix, progress=None) -> PlanningResult
def assign_compartments(truck, volumes_by_product, safety_margin_pct) -> list[CompartmentLoadD] | None   # compartments.py
def build_matrix(nodes, params, *, osrm_url=None, cache=None, client=None) -> Matrix                    # distance_matrix.py
def problem_nodes(problem) -> list[tuple[str, float, float]]                                            # distance_matrix.py
def coord_hash(lat, lon) -> str
```

Jeux de données : `data/fixtures/<nom>/problem.json` (sérialisation de `PlanningProblem`) chargés par
`app/planning/fixtures.py` → `load_problem(name) -> PlanningProblem`, `dump_problem(problem, path)`.

## 5. Service de plans — `backend/app/planning/service.py` (lot L5)

`build_problem`, `persist_result`, `load_plan_trips`, `launch_compute`, `new_version`, `recheck_plan`
(signatures et docstrings dans le fichier). Les lots événements et comparaison passent par ces fonctions et
n'appellent jamais le moteur directement.

Ajouts du lot L5 (mêmes conventions) : `run_compute` / `run_recompute` (logique des tâches, avec session),
`launch_recompute`, `publish_plan`, `new_version_with_ids` (nouvelle version + correspondance ancien → nouvel
identifiant de tournée et d'arrêt, pour F6.1/F6.2), `order_remainders` (reliquat RM-16) ; `checking.load_plan`
et `checking.log_event` ; `views.plan_out` (plan complet de l'API). Modèle de versions : `planning/versions.py`.

Plusieurs plans publiés le même jour (sans changement du domaine) : le service de plans ajoute à
`problem.locked_trips` les tournées des autres plans publiés calculés du jour, sans livraisons ni plan de
chargement, avec `locked = True`, leur `ref` et un numéro `seq` > 9000. Le moteur doit les traiter comme toute
tournée figée (camion et chauffeur occupés, chargement compté) et les renvoyer telles quelles ; le service les
retire du résultat. Les règles les reçoivent dans `trips` avec celles du plan (`checking.check_with_foreign`).

## 6. Imports — `backend/app/imports/` (lot L3)

`ImportSource` (protocole de la spec §8.3) et `ExcelImportSource`, seule implémentation du MVP. Tout lot qui a
besoin de lire un fichier (ex. journée de référence, lot L7) ajoute son lecteur **dans `app/imports/`**.
Cycle d'un import : `POST /imports/{kind}/preview` → `import_batches` (rapport ligne par ligne + données
normalisées dans `report`) → `POST /imports/{batch_id}/apply`.

## 7. Conventions de l'API (tous les lots)

- Préfixe `/api/v1`, chemins et verbes de la spec §9, à la lettre.
- Noms de champs JSON en `snake_case`, identiques aux colonnes de la base.
- Identifiants : UUID. Volumes : nombres (`float` dans les schémas Pydantic, jamais de `Decimal` sérialisé en
  chaîne). Distances en mètres, durées en secondes (le front met en forme).
- Horodatages : ISO 8601 en UTC (`2027-01-12T06:30:00Z`). Heures seules (fenêtres de commande) : `"HH:MM"`,
  heure locale. Dates : `YYYY-MM-DD`.
- Position géographique : deux champs `lat` et `lon` (jamais de WKT/WKB dans l'API).
- Horaires d'ouverture : `{"mon": [["06:00","18:00"]], …, "sun": []}` (voir `app/core/time.py`).
- Listes : `Page[T]` = `{items, total, limit, offset}`, paramètres `limit` / `offset`, filtre `day=YYYY-MM-DD`
  quand pertinent. Référentiels : `deleted_at IS NULL` par défaut.
- Erreurs : `{code, message, details[]}` ; violations de règle : `details[].rule_code = "RM-xx"`.
- Rôles : lecture ouverte à tous les rôles authentifiés ; écriture selon le tableau de la spec §2
  (`admin` passe partout, `manager` en lecture seule).
- Chaque ressource en lecture renvoie les libellés utiles à l'affichage (ex. une tournée renvoie
  `truck_plate`, `driver_name`, `depot_code` en plus des identifiants) pour éviter les requêtes en cascade.

## 9. Addendum V2 — stock dans le temps, pannes, multi-jours (`docs/SPEC_V2_Stock_Temps.md`)

Posé par la session principale le 11/12/2026 ; aucun lot V ne modifie cette section sans le signaler.

### 9.1 Socle déjà en place
- Énumérations (`app/core/enums.py`) : `StockMovementKind`, `StockMovementStatus`, `BreakdownOption`,
  `OnBoardOutcome` ; nouveaux `EventType` : `stock_count`, `stock_receipt`, `on_board_outcome`, `truck_repaired`.
- Paramètre `transfer_time_min` (45 min, RP-02) dans `DEFAULTS` et `Params`.
- Domaine du moteur (`app/planning/domain.py`), valeurs par défaut = comportement MVP :
  - `TripD.start_location: (lat, lon) | None` — départ hors dépôt (RP-02, RP-03, RJ-03) ; `None` = dépôt ;
  - `TripD.loads_at_depot: bool = True` — `False` : ni attente ni chargement au dépôt (RP-02, reprise RP-03) ;
  - `TripD.on_board: list[CompartmentLoadD]` — produit déjà à bord au départ, en plus de `loads` ;
  - `TripD.loaded: bool = False` — chargement fait (statuts `loaded`, `in_progress`, `completed`,
    `rules.LOADED_TRIP_STATUSES`), rempli par `mapping.trip_to_domain` : ne compte plus dans RM-08 V2 (ajout du lot V2) ;
  - `PlanningProblem.depot_stocks` = **déplaçable projeté** disponible pour le plan (RS-09) ;
  - `PlanningProblem.on_board: {truck_id: [CompartmentLoadD]}` et `truck_positions: {truck_id: (lat, lon)}`.
  Chronologie d'une tournée hors dépôt : `start_s` = arrivée au point de départ ; `depart_s` = `start_s`
  (+ `transfer_time_min` si transbordement) ; RM-11 compte toujours `return_s − depart_s`.
- Horaires hors dépôt (lot V3, `app/planning/timing.py`) :
  - transbordement : champ `TripD.transfer_at_start: bool = False` (**ajout au domaine**, lot V3) ; le paramètre
    `transfer` de `schedule_trip` le pose (`True` / `False`), `None` le garde — un recalcul (édition, contrôle)
    conserve ainsi le transbordement sans le redemander ;
  - `loads_at_depot = False` : `start_s` = présence au point de départ (`start_location`, ou le dépôt), jamais
    avant le début de journée ; ni attente, ni chargement, ni horaires du dépôt ;
  - `loads_at_depot = True` avec `start_location` (RJ-03, camion loin du dépôt) : `start_s` = départ du point,
    trajet d'approche jusqu'au dépôt (compté dans `distance_m`), attente de l'ouverture, attente + chargement,
    `depart_s` ; l'horaire du dépôt s'applique à l'arrivée au dépôt (question V3-4) ;
  - retour toujours au dépôt de la tournée (`depot_id`) ;
  - tronçon depuis un point : `leg(problem, matrix, origin, dest_id) -> (m, s)` cherche le nœud
    `location_node_id(lat, lon)` (`"pos:lat,lon"`, 5 décimales) dans la matrice, sinon repli haversine
    (`haversine_factor`, `default_avg_speed_kmh`), comme `build_matrix` sans OSRM. `distance_matrix.problem_nodes`
    et `mapping.build_plan_matrix` ajoutent ces nœuds (`position_nodes` : `truck_positions` et départs des
    tournées figées).
- Produit à bord (lot V3, `app/planning/engine/compartments.py`, fonctions pures) : `complementary_loads(truck,
  volumes, on_board, margin)` (plan de chargement du complément, compartiments vides seulement ; sans produit à
  bord = `assign_compartments`), `remaining_on_board(on_board, volumes)`, `free_truck`, `loaded_volumes`,
  `on_board_volumes`. `checking.assign_loads` (recalcul d'un plan) passe par `complementary_loads`.
- Persistance (migration `v3_tournees_hors_depot`, `down_revision = "l4_depot_stock_effacable"`) : colonnes
  `trips.start_location` (geography Point, NULL = dépôt), `loads_at_depot` (défaut vrai), `transfer_at_start`
  (défaut faux), `on_board` (JSONB `[{compartment_id, product_id, planned_l}]`). Lues par
  `mapping.trip_to_domain` / `foreign_trips`, écrites par `new_trip_row` / `apply_trip_schedule`
  (`mapping.apply_departure`). Le plan de chargement `trip_compartment_loads` ne contient que le chargement au
  dépôt (jamais le produit déjà à bord).
- Module `app/stock/service.py` : gabarits (lot V1) — `record_movement`, `record_count`, `depot_stock`,
  `depot_stocks`, `projected_movable` (**fonction unique** de RM-08 V2, de l'alerte de pénurie et du moteur),
  `on_board`, `settle_on_board`, `conservation_gap` ; structures `DepotStockView`, `OnBoardLine`, `MovementIn`.

### 9.2 API (préfixe `/api/v1`, listes paginées `Page[T]`)

| Lot | Méthode et chemin | Corps → réponse |
|---|---|---|
| V1 | `GET /stock/depots?at=` | → `Page[DepotStockOut]` : `depot_id, depot_code, product_id, product_code, at, movable_l, in_transit_l, real_l, last_count_at, last_count_variance_l, planned_receipts_l` |
| V1 | `GET /stock/movements?depot_id=&product_id=&truck_id=&kind=&from=&to=` | → `Page[StockMovementOut]` (`id, kind, status, occurred_at, created_at, product_code, volume_l, depot_code, truck_plate, compartment_position, to_truck_plate, station_code, trip_id, event_id, cancels_id, reason, variance_l, actor_name`) |
| V1 | `POST /stock/counts` (supply, admin) | `{depot_id, product_id, movable_l, occurred_at?}` → `{movement_id, variance_l}` |
| V1 | `POST /stock/receipts` (supply, admin) | `{depot_id, product_id, volume_l, expected_at}` → `StockMovementOut` (`planned`) |
| V1 | `POST /stock/receipts/{id}/confirm` | `{volume_l, occurred_at}` → `StockMovementOut` (`done`) |
| V1 | `POST /stock/movements/{id}/cancel` | `{reason}` → `StockMovementOut` (le mouvement `adjustment`) |
| V1 | `GET /stock/on-board?at=&truck_id=&unsettled=` | → `Page[OnBoardOut]` : `truck_id, truck_plate, compartment_id, compartment_position, product_code, origin_depot_code, volume_l, since, trip_id, unsettled` |
| V1 | `GET/PUT /availability/depot-stocks?day=` (existant) | Compatible. `PUT` = inventaires (`occurred_at` = maintenant, ou `occurred_at` fourni). `GET` ajoute `movable_l, in_transit_l, real_l, last_count_variance_l, planned_receipts_l`. Ne refuse plus jamais une saisie inférieure au chargé (RS-08). |
| V4 | `GET /events/breakdown-options?trip_id=&occurred_at=&lat=&lon=` | → les quatre options (`BreakdownOption`), chacune : `available, reason_unavailable, replacement_truck_candidates[], affected_stops[], on_board[], violations[], summary` |
| V4 | `POST /events/truck-breakdown` (existant) | + `option` (défaut `reload_at_depot`), `location {lat, lon}?`, `repair_delay_min?` (RP-03), `transfer_truck_id?` et `compartment_map?` (RP-02), `loss_reason?` (RP-04) |
| V4 | `POST /trucks/{id}/repaired` | `{occurred_at}` → remise en service (RP-06), événement `truck_repaired` |
| V4 | `POST /trucks/{id}/on-board/settle` | `{outcome, compartment_ids?, depot_id?, to_truck_id?, to_compartments?, reason?, occurred_at?}` → mouvements créés + événement `on_board_outcome` |
| V5 | `GET /availability/periods?resource=truck|driver&id=&from=&to=` / `POST` / `PATCH /{id}` (fin) | indisponibilités avec début et fin ouverte (RJ-02) |
| V5 | `GET /orders/to-replan?day=` | → `Page[OrderOut]` + `origin_day`, `age_days`, `reason` (RJ-04) |
| V5 | `POST /orders/replan` | `{order_ids, day}` → commandes reconfirmées sur `day` |

Alertes nouvelles (Journée, tableau de bord, cloche) : `on_board_unsettled` (RS-12, lot V4),
`stock_variance` (écart d'inventaire RS-02, lot V1), `receipt_overdue` (réception prévue non confirmée, lot V1).

### 9.3 Appels entre lots
- Chargement (lot L6, `app/loading/service.py`) → `stock.record_movement(kind=loading)` à l'enregistrement d'un
  bon (un mouvement par ligne, volume observé) ; livraison d'un arrêt → `kind=delivery`. **Appels posés par V1.**
- `app/planning/mapping.py` (lot V3) remplit `depot_stocks` avec `projected_movable(..., exclude_plan_ids=lignée)`
  à l'heure de départ du premier chargement possible du jour, et `on_board` / `truck_positions` avec `on_board`.
  Livré : `projected_depot_stocks` retient, par prudence, le plus petit des déplaçables projetés au départ du
  premier chargement possible et à minuit (question V3-1) ; `on_board_inputs` lit le produit à bord au début de
  journée et place le camion au dépôt de la dernière tournée qui l'a porté (V3-2). Le déplaçable projeté tenant
  compte des autres plans publiés, plus rien n'en est déduit (ni `committed_depot_volumes`, ni le moteur pour les
  tournées `seq` > 9000, transmises sans livraisons). Repli MVP tant que les gabarits V1 lèvent
  `NotImplementedError`, et pour un rejeu (`net_of_published=False`).
- RM-08 V2 (`rules.py`, lot V2) ne compte que les livraisons des tournées dont le chargement n'est pas fait ;
  RM-05/06/07 comptent `loads` + `on_board`. Calcul partagé avec l'alerte de pénurie :
  `rules.depot_pending_volumes(trip)` et `rules.depot_stock_coverage(demands)` (`docs/questions/v2-regles.md`).
- Alerte de pénurie (`app/events/shortage.py`, lot V2) : même calcul via `projected_movable`.
- Pannes (lot V4) → `stock.settle_on_board` / `record_movement(transfer|loss)` ; indisponibilité RP-06 via
  `app/availability/periods.py` (lot V5) : `open_period(resource, id, start, reason, event_id)` /
  `close_period(resource, id, end)`.

### 9.4 Livré par le lot V1 (stock) — précisions et ajouts au contrat

Signatures du gabarit inchangées. Comportements précisés (questions `docs/questions/v1-stock.md`) :
- Registre `stock_movements` (`app/stock/models.py`, migration `v1_stock_mouvements`), audité, ordre
  (`occurred_at`, `seq`). Trois stocks par **rejeu** (`app/stock/ledger.py`, pur) : un mouvement annulé ne compte
  jamais ; le transit est tenu par lots (produit, dépôt d'origine), prélevés premier entré, premier sorti ; un
  transbordement garde le dépôt d'origine. Chaque prélèvement porte `origin_depot_id` (premier lot consommé).
- `record_movement` : `RuleViolationError` `RS-06` (transit insuffisant, ou prélèvement existant rendu impossible),
  `RM-06` (compartiment receveur non vide d'un autre produit — chargement et transbordement), `RM-07` (produit non
  autorisé), `RM-05` (capacité utile — transbordement seulement) ; `ValidationAppError` si un champ requis par la
  nature manque (§2 de l'addendum ; `reason` pour `loss`). Transfert : `refs["to_trip_id"]` (facultatif) rattache
  le produit reçu à la tournée du camion receveur.
- `projected_movable` : constaté à `at` + réceptions prévues d'heure ≤ `at` − volumes planifiés des tournées
  `planned` / `at_depot` **sans chargement enregistré** des plans calculés publiés, d'heure de chargement ≤ `at`
  (`planned_start_at`, à défaut `planned_depart_at`). `exclude_plan_ids` exclut un plan par son id **ou** sa racine
  de lignée. Le détail des chargements déduits : `planned_unloaded_l(...)` (mêmes paramètres).
- `on_board(...).unsettled` (RS-12) : tournée porteuse `completed` (version en vigueur), camion engagé sur aucune
  autre tournée publiée, pas de « garder à bord » depuis la prise en charge. `settle_on_board(keep)` consigne la
  décision dans un événement `on_board_outcome` (payload `outcome`, `truck_id`, `compartment_ids`) : celui de
  `event_id` (complété) ou un nouveau. Les autres issues lèvent `ConflictError` `nothing_on_board` si rien n'est à
  bord ; `transfer` exige `to_compartments` pour chaque compartiment soldé.

Fonctions ajoutées (`app/stock/service.py`) :
- `cancel_movement(session, movement_id, reason, *, occurred_at=None, event_id=None) -> StockMovement` (RS-05 :
  le mouvement `adjustment`) ; `replace_movements(session, *, cancel_ids, new, reason, ...)` (annule et remplace,
  contrôlés ensemble) ;
- `plan_receipt(session, depot_id, product_id, volume_l, expected_at)` / `confirm_receipt(session, id, volume_l,
  occurred_at)` (RS-03) ;
- `sync_loading(session, trip, loading)` / `sync_delivery(session, trip, stop)` : appelés par `app/loading/service.py`
  (bon de chargement, livraison d'un arrêt) ; une ressaisie annule et remplace, y compris d'une version du plan à
  l'autre (tournées et arrêts de même origine dans la lignée) ;
- **`stock_alerts(session, day) -> list[dict]`** : alertes `stock_variance` (inventaire du jour dont l'écart dépasse
  `stock_variance_alert_pct` % du déplaçable calculé, paramètre ajouté à `settings`, défaut 1 %) et
  `receipt_overdue` (réception prévue non confirmée dont l'heure est passée, prévue au plus tard le jour `day`).
  Format des alertes du tableau de bord (`app/comparison/dashboard.py`) : `source = "stock"`,
  `severity = warning`, `code`, `message`, `plan_id`/`trip_id`/`trip_seq`/`event_id`/`event_type` nuls,
  `occurred_at`, `payload` (`movement_id`, `depot_id`, `product_id`, volumes). À brancher à l'intégration :
  `alerts += await stock.stock_alerts(session, day)`.
- `ledger_at(session, at, *, product_id=None)` (rejeu brut), `lineage_twins(session, trip)`.

API (§9.2) : schémas nommés `StockDepotOut` (au lieu de `DepotStockOut`, déjà pris par la Disponibilité),
`StockMovementOut`, `OnBoardOut`, `StockCountIn`/`StockCountOut`, `StockReceiptIn`, `StockReceiptConfirmIn`,
`StockCancelIn`. Champs ajoutés au contrat : `StockDepotOut` = tel quel ; `StockMovementOut` + `product_id`,
`depot_id`, `origin_depot_code`, `truck_id`, `to_compartment_position` ; `OnBoardOut` + `product_id`,
`origin_depot_id`. `POST /stock/receipts` répond `201`. `GET /stock/depots` accepte aussi `depot_id`, `product_id`.
`GET /stock/movements` : `depot_id` filtre le dépôt concerné **ou** d'origine, `truck_id` l'émetteur **ou** le
receveur. `/availability/depot-stocks` : `PUT` accepte `occurred_at` par ligne ; `GET` donne les trois stocks à la
fin du jour J.

### 9.5 Arrêté à l'intégration V2 (11/12/2026)

- **Tournées hors dépôt** : colonnes de V3 (`trips.start_location`, `loads_at_depot`, `transfer_at_start`,
  `on_board` JSON). Lecture : `mapping.departure_to_domain` ; écriture : `mapping.apply_departure`,
  `mapping.on_board_json`. Pour une tournée sans chargement au dépôt, le produit à bord au départ est
  `on_board` ; à défaut, ses lignes de chargement (`trip_compartment_loads`, convention V4). Les copies de
  version (`versions.py`) reprennent les quatre champs.
- **API des tournées** (`TripOut` du plan) : `loads_at_depot`, `transfer_at_start`, `start_lat`, `start_lon`.
  Vue chargement (`TripLoadingOut`) : `loads_at_depot`.
- **Chargement** : `POST /trips/{id}/loading` sur une tournée sans chargement au dépôt → 409
  `no_depot_loading` ; `PUT /trips/{id}/status` `loaded` accepté sans bon pour une telle tournée.
- **Pénurie** (`POST /events/product-shortage`) : passe par `availability.service.record_depot_stock`
  (saisie historisée + inventaire au registre), datée `occurred_at`.
- **Tableau de bord** : alertes `stock_variance` et `receipt_overdue` (`stock.stock_alerts`) en plus de
  `on_board_unsettled` (RS-12).
- **Migrations** : une seule tête, `v2_fusion` (fusion de `v1_stock_mouvements`, `v3_tournees_hors_depot`,
  `v5_periodes`).
