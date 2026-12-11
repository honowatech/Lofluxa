# Questions du lot V3 — Moteur (horaires hors dépôt, produit à bord, stock projeté)

Zones d'ombre rencontrées en livrant l'addendum V2 côté moteur, horaires et `mapping.py`. Aucune ne bloque :
une valeur par défaut est adoptée et notée. À consolider dans `docs/QUESTIONS.md` à l'intégration.

## À trancher avec OLA

| # | Question | Valeur adoptée en attendant |
|---|---|---|
| V3-1 | **Instant du déplaçable projeté** transmis au moteur (RS-09). Le contrat dit « à l'heure de départ du premier chargement possible du jour » ; mais un autre plan publié peut charger plus tard dans la journée (son volume n'est pas encore déduit à cette heure), et une réception prévue l'après-midi ne doit pas servir un chargement du matin. | **Écart au contrat, par prudence** : on retient le plus petit des deux déplaçables projetés, au départ du premier chargement possible et à minuit (fin du jour J). Les règles (RM-08 V2) restent juges, chargement par chargement. |
| V3-2 | **Position d'un camion** en début de journée (RJ-03) : le référentiel n'a pas de « dépôt de rattachement ». | Dépôt de la dernière tournée qui a porté le produit (le camion y est rentré), à défaut le dépôt d'origine du produit. Un point confondu avec le dépôt de la tournée n'est pas un départ hors dépôt. |
| V3-3 | Un compartiment qui porte du produit à bord peut-il être **complété au dépôt avec le même produit** ? | Non : il est considéré plein (« compartiments déjà pleins », RJ-03) ; le complément ne va que dans les compartiments vides. |
| V3-4 | **Départ hors dépôt puis chargement** (camion loin du dépôt, chargement complémentaire) : où commence la tournée, et le trajet d'approche compte-t-il dans RM-11 ? | `start_s` = départ de la position ; trajet d'approche jusqu'au dépôt compté dans la distance et dans l'occupation du camion (RM-02), pas dans la durée de service (RM-11 = `return_s − depart_s`, inchangé). L'horaire du dépôt s'applique à l'arrivée au dépôt. |

## Décisions de conception à valider à l'intégration

| # | Sujet | Décision |
|---|---|---|
| V3-5 | **Modèle OR-Tools du produit à bord** | Un camion qui a du produit à bord reçoit en tête de journée un véhicule « à bord seul » (ni attente ni chargement, horaires du dépôt ignorés, hors RM-14, capacité = produit à bord). Le premier véhicule de chargement peut aussi livrer ce qui reste à bord (chargement complémentaire) ; les deux partagent le produit à bord (contrainte de capacité et de stock commune). Les véhicules de chargement suivants n'utilisent que les compartiments vides en début de journée (prudent) ; le post-traitement (`scheduling.prepare_day`) recalcule exactement, tournée par tournée, le produit encore à bord, le chargement complémentaire et le passage ou non au dépôt. |
| V3-6 | Produit livré par le bord | Le produit à bord est livré en premier ; par produit, les compartiments les moins remplis se vident d'abord (`compartments.remaining_on_board`). Une tournée entièrement servie par le bord ne charge pas (`loads_at_depot = False`) ; le reste éventuel reste en transit (RS-12). |
| V3-7 | Camion avec produit à bord **et** tournées figées (recalcul) | Le moteur ne livre pas depuis le bord (on ne sait pas ce que les tournées figées en ont fait) ; les compartiments à bord restent réservés, le camion ne charge que dans les autres. |
| V3-8 | **Double compte résiduel** : tournées figées de la lignée du plan déjà chargées | Le déplaçable projeté exclut la lignée du plan ; pour une tournée de la lignée déjà chargée, le chargement est pourtant déjà sorti du déplaçable constaté, et le moteur (`context.build_context`) le déduit encore. Il manque au domaine l'information « tournée déjà chargée » (ou au service de plans un filtre). À régler à l'intégration V1/V2/L5 ; sans effet tant qu'aucune tournée figée n'est chargée. |
| V3-9 | Rejeu et journée de référence (`net_of_published=False`) | Stock MVP conservé (saisie du jour), pas de produit à bord : un rejeu reproduit une journée, il ne la projette pas. |
| V3-10 | Module de stock non livré (gabarits V1) | `mapping.py` retombe sur le calcul MVP (stock saisi − plans publiés du jour) ; le produit à bord est vide. Dès que V1 livre, le chemin V2 s'applique sans autre changement. |
| V3-11 | Tournées figées hors dépôt (V4) et matrice | `service.run_recompute` construit la matrice avant d'attacher `problem.locked_trips` : le point de départ d'une tournée de panne n'y figure pas et ses tronçons passent par le repli haversine de `timing.leg` (mêmes heures dans le moteur et à l'édition). Construire la matrice après avoir posé les tournées figées (`distance_matrix.position_nodes` les inclut) donnerait les tronçons OSRM. |

## Hors de mon lot, signalé

- **Règles (lot V2)** : tant que `rules.py` ne compte pas `on_board` (RM-05/06/07), le stock chargé seulement
  (RM-08 V2) et RM-14 hors tournées sans chargement, ses violations sur un plan avec produit à bord sont
  ignorées par `tests/unit/engine/test_on_board.py` (`ON_BOARD_RULES`) — à retirer à l'intégration.
- **Jeux de données** (`app/planning/fixtures.py`) : `on_board`, `truck_positions` et les nouveaux champs de
  `TripD` ne sont pas sérialisés ; à ajouter pour des jeux multi-jours.
- **API / écrans** : les colonnes `trips.start_location`, `loads_at_depot`, `transfer_at_start`, `on_board`
  ne sont pas exposées par `views.plan_out` (lot V6 / service de plans).
