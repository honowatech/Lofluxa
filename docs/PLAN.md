# Plan de réalisation — prototype Tournéo

Référence : [SPEC_MVP_Tourneo.md](SPEC_MVP_Tourneo.md). Ce document décline la stratégie, les vagues de
travail parallèle, les lots et les étapes jusqu'aux critères d'acceptation (spec §13).

## 1. Stratégie

1. **Un socle commun d'abord, le parallèle ensuite.** Tout le schéma de données (spec §5), l'authentification,
   les paramètres, l'audit, les erreurs, le temps (RM-20), le PDF et surtout les **contrats entre modules**
   (domaine du moteur, signatures règles / moteur / service de plans) sont posés une fois, testés, puis figés.
   Chaque lot travaille ensuite dans ses propres fichiers, sur sa propre branche, sans collision.
2. **Le moteur est le chemin critique.** Il est développé et testé sur des jeux fictifs (`demo_douala`,
   `demo_shortage`, `demo_scale`) sans base de données ni interface, comme l'exige la spec §0. Les règles
   RM-xx sont une source de vérité unique, partagée par le moteur et l'édition manuelle.
3. **Découplage par interfaces.** Un lot qui dépend d'un autre passe par une signature de
   [CONTRATS.md](CONTRATS.md) et simule l'autre côté dans ses tests. L'intégration réelle se fait à la fusion.
4. **L'écran suit l'API réelle.** Le socle de l'interface (coquille, composants, référentiels) part en vague 1 ;
   les écrans métier partent en vague 2, sur l'OpenAPI réellement générée par le back-end.
5. **Une intégration par vague.** La session principale fusionne les branches des lots, relance toute la suite
   de tests, corrige les frictions, consolide les questions, puis ouvre la vague suivante.
6. **Périmètre strict.** Rien de la section 4 de la spec. Toute zone d'ombre devient une question
   (`docs/questions/<lot>.md`) avec une valeur par défaut, jamais une règle inventée.

## 2. Vagues

| Vague | Contenu | Jalons de la spec couverts |
|---|---|---|
| 0 — Socle (fait) | Monorepo, schéma complet + migration, auth JWT, rôles, paramètres, audit, erreurs, temps, PDF, domaine du moteur, calcul des horaires, outillage de test, script de mise en route | J1 (partie) |
| 1 — Modules (9 lots en parallèle) | Règles, moteur + jeux fictifs, référentiels + imports, commandes + disponibilité, service de plans, chargement + livraisons, comparaison A/B, administration + infrastructure, socle de l'interface | J1, J2, J3 (back), J4 (back, partie), J5 (back, partie) |
| 2 — Écrans et événements (6 lots en parallèle) | Événements (panne, chauffeur, pénurie), écrans Journée / Commandes / Disponibilité, écran Plan de tournées, écrans Chargement / Suivi / Journal, écran Comparaison + tableau de bord, jeux de démonstration importables + tests de bout en bout | J3, J4, J5 |
| 3 — Recette | Recette interne sur `demo_scale`, durcissement, documentation d'exploitation, vérification des 7 critères d'acceptation, démo `docker compose up` | J5, §13 |

## 3. Lots de la vague 1

Chaque lot ne modifie que les fichiers listés (chemins relatifs à `backend/app/` sauf mention contraire).

| Lot | Branche | Périmètre | Fichiers possédés | Dépend de |
|---|---|---|---|---|
| **L1 Règles** | `claude/tourneo-l1-regles` | RM-01 à RM-11, RM-14 à RM-17 : une fonction par règle + `check_plan` ; tests `test_RM_xx_…` | `planning/violations/` ; `tests/unit/rules/` | domaine, timing |
| **L2 Moteur** | `claude/tourneo-l2-moteur` | OR-Tools multi-compartiment, multi-tournée, multi-dépôt ; matrice OSRM + repli haversine ; compartiments ; affectation chauffeurs ; jeux fictifs + générateur ; tests §7.5 | `planning/engine/`, `planning/fixtures.py` ; `data/fixtures/` ; `scripts/gen_fixtures.py` ; `tests/unit/engine/` | domaine, timing, contrat L1 |
| **L3 Référentiels et imports** | `claude/tourneo-l3-referentiels` | CRUD F1.1–F1.5 ; `ImportSource` / `ExcelImportSource` ; prévisualiser / appliquer (stations, camions, chauffeurs, dépôts, commandes) ; fichiers modèles | `referentials/` (hors `models.py`), `imports/` (hors `models.py`) ; `data/templates/` ; `tests/integration/referentials/`, `tests/integration/imports/` | socle |
| **L4 Commandes et disponibilité** | `claude/tourneo-l4-commandes` | F2.1–F2.4, F3.1, F3.3, F3.4 ; confirmation / annulation / report | `orders/`, `availability/` (hors `models.py`) ; `tests/integration/orders/`, `tests/integration/availability/` | socle |
| **L5 Service de plans** | `claude/tourneo-l5-plans` | Base ↔ domaine, calcul en tâche de fond + `/tasks`, lecture d'un plan, édition manuelle (déplacer, réordonner, affecter, verrouiller), recalcul, publication (409), versions (RM-18), feuilles de route PDF | `planning/service.py`, `planning/router.py`, `planning/schemas.py`, `planning/tasks.py`, `planning/editing.py`, `planning/versions.py`, `planning/route_sheet.py`, `planning/templates/` ; `tests/integration/planning/` | contrats L1, L2 |
| **L6 Chargement et livraisons** | `claude/tourneo-l6-chargement` | F7.1–F7.4 ; RM-12, RM-13 ; fiche de chargement PDF + envoi SMTP ; statuts de tournée et d'arrêt | `loading/` (hors `models.py`) ; `tests/unit/loading/`, `tests/integration/loading/` | socle |
| **L7 Comparaison A/B** | `claude/tourneo-l7-comparaison` | F8.1–F8.6 : métriques, import de la journée de référence, rejeu, comparaison + PDF (cartes en SVG), tableau de bord du jour | `comparison/` ; `imports/reference_day.py` ; `tests/unit/comparison/`, `tests/integration/comparison/` | contrat L5 |
| **L8 Administration et infrastructure** | `claude/tourneo-l8-admin-infra` | F9.1–F9.3 (utilisateurs, paramètres, audit) ; limitation de débit et révocation à la déconnexion ; `docker-compose.yml` complet (caddy, api, worker, db, redis, osrm, frontend, backup), images, Caddyfile, OSRM profil camion, sauvegardes ; `/health/osrm` ; documentation d'exploitation | `users/`, `admin/`, `audit/` (hors `models.py`, `listener.py`) ; racine : `docker-compose.yml`, `infra/`, `backend/Dockerfile` ; `docs/EXPLOITATION.md` ; `tests/integration/admin/` | socle |
| **L9 Socle de l'interface** | `claude/tourneo-l9-frontend` | Vite + React + TS + Tailwind + shadcn/ui ; coquille et navigation des 11 écrans ; connexion + rafraîchissement du jeton ; client API ; `src/i18n/fr.ts` ; composants partagés (tableau clavier, carte MapLibre, formulaires, violations) ; écrans Connexion, Référentiels, Administration | `frontend/` | spec §9, CONTRATS §7 |

## 4. Lots de la vague 2 (après intégration de la vague 1)

| Lot | Périmètre |
|---|---|
| **L10 Événements** | F6.1–F6.4, RM-19 : panne, chauffeur indisponible, pénurie produit ; journal de la journée |
| **L11 Écrans Journée, Commandes, Disponibilité** | Écrans 2, 3, 4 |
| **L12 Écran Plan de tournées** | Écran 5 : liste, carte, détail, glisser-déposer, violations, verrouillage, recalcul, publication, versions |
| **L13 Écrans Chargement, Suivi, Journal** | Écrans 6, 7, 8 (assistant de réaffectation compris) |
| **L14 Écran Comparaison et tableau de bord** | Écran 9, tableau de bord du jour |
| **L15 Démonstration de bout en bout** | Jeux fictifs convertis en fichiers importables, scénario complet d'une journée (commande → livraison) en test automatisé, types TypeScript générés depuis l'OpenAPI |

## 5. Étapes d'intégration (session principale)

1. Recevoir le compte rendu de chaque lot (tests, écarts au contrat, questions, migrations ajoutées).
2. Fusionner les branches dans la branche d'intégration, dans l'ordre : L1 → L2 → L3 → L4 → L6 → L8 → L5 → L7 → L9.
3. Fusionner les éventuelles têtes Alembic multiples, régénérer `uv.lock` si besoin.
4. Lancer toute la suite (`uv run pytest`, lint, build du front) ; brancher le moteur réel et les règles
   réelles dans les tests d'intégration du service de plans ; corriger les frictions.
5. Consolider `docs/questions/*.md` dans `docs/QUESTIONS.md`.
6. Ouvrir la vague suivante sur la branche d'intégration à jour.

## 6. Suivi des critères d'acceptation (spec §13)

| # | Critère | Porté par |
|---|---|---|
| 1 | Rejeu de la journée A sans violation bloquante, au moins autant de commandes servies | L2, L5, L7 |
| 2 | Kilométrage calculé inférieur d'au moins `ab_success_threshold_pct` | L2, L7 |
| 3 | Calcul < 60 s sur `demo_scale` et sur données réelles | L2 |
| 4 | Dispatcher autonome après une heure de formation | L9, L11, L12, L13 |
| 5 | RM-01 à RM-20 testées ; couverture du module `planning` ≥ 80 % | L1, L2, L5, L6, L10, socle (RM-20) |
| 6 | Redémarrage sans perte, sauvegarde restaurable en moins de 30 minutes | L8 |
| 7 | Aucun fichier Excel lu hors de `imports/` | L3, L7 (contrôle automatisé en vague 3) |

## 7. Avancement

| Date | État |
|---|---|
| 21/11/2026 | Vague 0 faite. Vague 1 : lots L1 à L8 livrés et fusionnés (règles, moteur, référentiels et imports, commandes et disponibilité, service de plans, chargement, comparaison, administration et infrastructure). Calcul réel de bout en bout vérifié (`tests/integration/planning/test_real_engine.py`). L9 (socle de l'interface) en cours. Vague 2 : L10 (événements) et L15 (démonstration de bout en bout) lancés ; les écrans (L11 à L14) partent à la livraison de L9. |
| 21/11/2026 | Vague 1 terminée (L1 à L9). Vague 2 livrée et fusionnée : L10 (événements), L11 à L14 (les onze écrans de la spec), L15 (jeux de démonstration, scénario complet, preuve A/B sur une journée fabriquée). Les défauts d'intégration trouvés par L15 et par les écrans sont corrigés. Vague 3 en cours : adoption des composants partagés, parcours de navigateur rejouables sur une même base, questions consolidées dans `docs/QUESTIONS.md`. Reste hors de portée ici : construction et lancement Docker, serveur de routage réel, restauration chronométrée (voir `docs/EXPLOITATION.md` §12 et `docs/DEMO.md`). |

## 8. État à la suspension du 28/11/2026

Le projet a été repris le 28/11/2026 puis remis en pause le même jour, à la demande du responsable. Chaque
sous-session a terminé sa liste ou son étape en cours, poussé sa branche et arrêté ses serveurs ; aucune n'a
laissé de commit « WIP ». Pour reprendre : écrire « reprise » aux sous-sessions concernées, ou repartir des branches.

### Ce qui est fusionné dans `claude/charming-wright-yri5q4`

Les sept branches de la première suspension (21/11), le nettoyage des noms de schémas en double de l'OpenAPI
(test `backend/tests/unit/test_openapi.py`), et le lot L4 du 28/11 (commandes d'une journée de référence exclues
de la Journée, reliquat visible sur une commande). Dernier état vérifié : back-end 776 tests verts hors tests
lents, 1 échec attendu (défaut D8, corrigé par L6 sur sa branche), 1 test ignoré ; interface 315 tests, lint et
build verts.

### Branches à fusionner à la reprise (dans cet ordre)

| Branche | Tête | Contenu non fusionné | État annoncé par le lot |
|---|---|---|---|
| `claude/tourneo-l3-referentiels` | `17389dd` | Ré-import sans doublon quel que soit le statut ; fichiers modèles enrichis en un jeu planifiable (2 dépôts, 6 stations, 4 camions, 5 chauffeurs, 7 commandes sans date) ; `ST-AKWA` passe au gabarit grand | 783 verts (suite complète) |
| `claude/tourneo-l6-chargement` | `045cd0d` | **Défaut D8 corrigé** (livraison d'une commande planifiée en partie) ; faux RM-13 après une panne corrigé ; `orders.service.mark_fully_delivered` | 785 verts, 1 échec attendu (reliquat d'une commande sous-livrée, corrigé par L5) |
| `claude/tourneo-l5-plans` | `beac4b3` | Ressources engagées dans les autres plans publiés du jour (RM-02, RM-11, RM-14) ; reliquat sur le réellement livré ; `display_label`, `is_current` | 781 verts |
| `claude/tourneo-l7-comparaison` | `ddfc576` | Tableau de bord sur tous les plans publiés du jour (`plans[]`, `pending_drafts[]`) ; réserve « ressources inégales » dans la comparaison et le PDF | 779 verts |
| `claude/tourneo-l9-frontend` | `2e2e103` | Bulle de carte dans le cadre ; `SortableList` étendu ; alerte « plan resté en brouillon » dans la cloche ; pages d'attente supprimées ; captures du mode démonstration | lint, 323 tests, build verts |
| `claude/tourneo-l11-ecrans-journee` | `0828121` | Ajouts du socle adoptés ; bandeau `pending_draft` ; jeu d'essai préfixé `L11`, stations choisies par code | lint, 316 tests, build verts |
| `claude/tourneo-l12-ecran-plan` | `059b666` | Sélecteur de plan (nature, plan par défaut) ; bandeau « version créée par un événement » ; deux plans publiés le même jour | lint, 320 tests, build verts |
| `claude/tourneo-l13-ecrans-execution` | `2d3cf87` | Assistant de réaffectation enchaîné sur les autres tournées du camion ; droits par `useCan` ; jeu d'essai avec ses propres dépôts ; retard recalculé | lint, 318 tests, build verts |

Après fusion : `uv run alembic upgrade heads`, `./scripts/gen_api_types.sh`, suite back-end complète,
`pnpm lint && pnpm test && pnpm build`. Les nouveaux champs de l'API casseront la compilation de quelques
données de test de l'interface (comme à chaque fusion) : les compléter.

### À vérifier en premier après fusion

1. **L5 + L6 ensemble** : les deux correctifs du reliquat et de la livraison partielle n'ont pas été essayés l'un
   avec l'autre. Le test `test_reliquat_d_une_commande_sous_livree_repris_par_le_service_de_plans` (marqué
   échec attendu par L6) doit passer : retirer sa marque. Vérifier qu'une commande sous-livrée, repassée
   `confirmed`, est bien reprise par le calcul suivant.
2. **Suite complète des parcours de navigateur**, deux passes sans vider la base : L11 et L12 ont vu deux
   parcours de L13 en échec (`l13-evenements` déclaration de pénurie, `l13-execution` retard 14 / 15 min), mais
   avec la version de L13 antérieure à ses correctifs du 28/11. Écrire « branches fusionnées » à L9.
3. `display_label` / `is_current` (L5) contre l'écran Plan (L12), puis retirer les champs facultatifs ajoutés à
   la main dans `frontend/src/features/plan/types.ts`.
4. Fichiers d'autres lots touchés par L3, L5 et L7 pour garder les tests verts
   (`backend/tests/e2e/test_journee_perturbee.py` par L5 **et** L7 : conflit possible ;
   `tests/integration/comparison/test_reference_day.py` et `data/fixtures/demo_*/import/*.xlsx` par L3).

### Travail restant

| Lot | Reste à faire |
|---|---|
| L2 | **Défaut du moteur un dimanche** (trouvé par L12, question A6 de `docs/questions/l12-ecran-plan.md`) : `demo_douala` avec 30 000 L de gasoil au dépôt pour 43 000 L demandés → 36 000 L planifiés et RM-08 bloquant dès le calcul, uniquement pour un dimanche (3 fois sur 3 ; 0 sur 5 les autres jours). Vérifier aussi que le moteur renvoie telles quelles les tournées figées sans livraison que L5 lui passe (`seq` > 9000). |
| L10 | Exposer l'heure de saisie d'un événement (`created_at`) dans `EventOut` : le Journal mélange heure de l'événement et heure de saisie. Trancher : une pénurie déclarée après une panne ne compte plus le produit déjà chargé sur la tournée d'origine (stock de 1 L accepté). |
| L15 | `docs/DEMO.md` : D8 et E4 corrigés, constat du ré-import à retirer, récit de la journée perturbée (voir décision ci-dessous), écarts E1 à E6 traités ; revérification finale et re-mesure. |
| L9 | Double passe de la suite complète des parcours ; retirer l'import des dépôts du contrôle préalable (L13 crée les siens) et, si possible, l'ordre imposé de `e2e/run.mjs`. |
| L13 | Vérifier le message « livrée en partie » contre le correctif réel de L6 (testé sur doublure). |
| L11 | Vérifier le bandeau `pending_draft` contre la vraie API. |
| Intégration | Mise à jour de `docs/QUESTIONS.md` avec les questions ajoutées le 28/11. |

### Décisions attendues du responsable

| Sujet | Question | Appliqué sur les branches |
|---|---|---|
| Récit de la démonstration | Dans la journée perturbée, la commande de l'arrêt sauté n'est plus resservie par un second calcul : trois camions ont fait leurs deux chargements du jour, le quatrième est en panne. Relever le nombre de chargements du dépôt de démonstration, ou assumer la commande non servie ? | Commande non servie (test adapté par L5) ; `docs/DEMO.md` décrit encore l'ancien déroulé |
| Publication après un incident | Pour la suite d'un même incident, l'assistant demande la publication, sans quoi la version resterait en brouillon une fois toutes les tournées traitées. | Oui (L13) |
| Seuil « entièrement livrée » | Une commande passe « livrée » à partir de 98 % du volume demandé (réutilisation de la tolérance de chargement). Paramètre distinct ? | Tolérance de chargement, 2 % (L6) |
| Journal d'audit | L'écran Administration est ouvert à la direction, réduit à l'onglet d'audit. | Oui (L9) |
| Bandeau « version en brouillon » | Affiché à part, au-dessus des alertes de la Journée, plutôt que dans la liste. | À part (L11) |

### Constat sur le socle

Le défaut « lecture juste après une écriture » signalé le 21/11 n'a été reproduit ni avec le correctif
(validation de la transaction avant l'envoi de la réponse) ni sans lui : 600 puis 400 enchaînements corrects sur
un vrai serveur à deux processus (mesure de L3). Le correctif reste en place mais n'est pas prouvé ; les deux
signalements d'origine venaient des scripts de mise en données de L13 et L14.

### Hors de portée dans cet environnement

Construction et lancement des images Docker, serveur de routage OSRM réel sur la carte du Cameroun, certificat
HTTPS, restauration chronométrée (critère d'acceptation 6), formation d'un dispatcher (critère 4). Voir
`docs/EXPLOITATION.md` §12 et `docs/DEMO.md`.

## 9. Reprise du 05/12/2026 (branche `claude/relaxed-cerf-t5kg9i`)

Les huit branches du §8 sont fusionnées dans l'ordre prévu, sans conflit textuel. Branche d'intégration :
`claude/relaxed-cerf-t5kg9i` (contient `claude/charming-wright-yri5q4`). État vérifié : back-end **813 tests
verts** (suite complète, tests lents compris), 1 ignoré, ruff vert ; interface lint, **332 tests** et build verts ;
parcours de navigateur : seconde passe complète verte sans vider la base (23 réussis, 5 captures ignorées).

### Points du §8 « À vérifier en premier »

1. **L5 + L6** : le test du reliquat d'une commande sous-livrée passe ; sa marque d'échec attendu est retirée.
   `test_journee_perturbee.py` (L5 et L7) : conflit de sens résolu — le tableau de bord suit le récit retenu
   par L5 (second plan resté brouillon, arrêt sauté non repris : `volume_skipped_l` = l'arrêt, `plans_total` = 1).
2. **Parcours de navigateur** : les parcours L13 en échec le 28/11 passent. Première passe : un échec L12,
   dû au point 3 ; seconde passe (base non vidée) entièrement verte.
3. **`display_label` / `is_current`** : champs ajoutés à la main retirés de `frontend/src/features/plan/types.ts`.
   Le libellé de L5 ne dit pas le statut : le sélecteur de l'écran Plan l'ajoute
   (« Plan n° 1 du jour — version 1 · Publié, en vigueur · 05:42 »). Parcours et tests L12 alignés.
4. Données de test de l'interface complétées pour les nouveaux champs (`plans[]`, `pending_drafts[]`,
   `plan_id`, volumes sautés / repris, `warnings`, `equal_resources`, `published_plan_id`).

### Défaut du moteur « un dimanche » (L2, question A6 de L12) : corrigé

Cause : un dépôt fermé le jour J (dans la base partagée des parcours, un dépôt d'un autre lot fermé le
dimanche) n'a aucun véhicule mais restait un nœud du modèle OR-Tools, donc un arrêt ordinaire ; relu avec un
indice de commande négatif, il ajoutait une livraison fantôme de la dernière commande candidate. Correctif dans
`backend/app/planning/engine/routing_model.py`, test `test_depot_ferme_ce_jour_sans_livraison_fantome`
(échoue sans le correctif). Le jeu d'essai L12 n'écarte plus le dimanche ; ses parcours passent sur des dimanches.

`docs/QUESTIONS.md` consolide maintenant les questions du 28/11 et les décisions attendues (nouvelle section
« À trancher par le responsable du projet »).

### Travail restant

| Lot | Reste à faire |
|---|---|
| L2 | Vérifier que le moteur renvoie telles quelles les tournées figées sans livraison que L5 lui passe (`seq` > 9000). |
| L10 | `created_at` dans `EventOut` (heure de saisie dans le Journal) ; trancher la pénurie déclarée après une panne. |
| L15 | `docs/DEMO.md` : D8, E4 et A6 corrigés, constat du ré-import à retirer, récit de la journée perturbée, écarts E1 à E6 ; re-mesure. |
| L9 | Retirer l'import des dépôts du contrôle préalable et, si possible, l'ordre imposé de `e2e/run.mjs`. |
| L13 / L11 | Vérifier « livrée en partie » (L13) et le bandeau `pending_draft` (L11) contre la vraie API, au-delà des parcours existants. |

Les décisions attendues du responsable (§8) restent ouvertes.

## 10. Intégration du 11/12/2026 (branche `claude/tourneo-integration-1211`)

Point de départ : `claude/tourneo-l2-tournees-figees` (`688927a`, deux commits du lot L2 au-dessus de
`claude/charming-wright-yri5q4` : créneaux et service du chauffeur prévu engagés sur un autre camion par une
tournée figée, question M17 ; métriques du second plan du jour). Branches fusionnées, dans cet ordre, sans
conflit textuel (`docs/QUESTIONS.md` fusionné automatiquement, les apports des deux lots y sont) :

| Ordre | Branche | Tête | Contenu |
|---|---|---|---|
| 1 | `claude/tourneo-l15-demo-a-jour` | `2244489` | `docs/DEMO.md` rejoué et re-mesuré le 09/12 (D8, E4, A6 corrigés ; écarts E1 à E8) ; captures L12 régénérées ; `load_demo.py` ne saisit plus que les stocks du jour non renseignés (L15-21) ; questions L15-21 à L15-25 |
| 2 | `claude/tourneo-l10-journal-penurie` | `b9079c7` | `EventOut.created_at` et heure de saisie dans le Journal (L10-27) ; pénurie après une panne : le chargement du camion en panne reste compté, un stock inférieur au chargé est refusé (`stock_below_loaded`, L10-26) |

### État vérifié

| Vérification | Résultat |
|---|---|
| Migrations | `alembic upgrade heads` : **une seule tête** (`l4_depot_stock_effacable`), pas de migration de fusion |
| Types de l'API | `./scripts/gen_api_types.sh` : aucun changement |
| Back-end | Suite complète, tests lents compris : **827 réussis, 1 ignoré** (`rclone` absent), 828 collectés ; `ruff check` et `ruff format --check` verts |
| Interface | `pnpm install --frozen-lockfile`, lint, **333 tests** (22 fichiers), build : verts |
| Démonstration, base neuve | `load_demo.py demo_douala` puis `--compute` (6 tournées, 105,9 km, 20 / 20), `run_day.py --until publish` puis `--shortage --breakdown` : **sorties identiques à `docs/DEMO.md` J1 à J4**, chiffres et messages compris ; sur une seconde base neuve, `run_day.py` sans option : 20 commandes livrées, second plan publié et exécuté |
| Journal à l'écran | « 31 événements », filtres de `DEMO.md` J4 étape 8 ; la panne affiche « 09:30 · saisi le 11/12/2026 à 11:00 » |
| Bout en bout | `test_journee_perturbee.py`, `test_journee_complete.py`, `test_product_shortage.py` : 19 réussis |
| Parcours de navigateur | API avec `TOURNEO_RATE_LIMIT_ENABLED=false`, worker Celery, base préparée par `dev_setup.sh` : **deux passes complètes vertes sans vider la base**, 23 réussis et 5 captures ignorées à chaque passe |

**Écart 826 / 899.** `pytest --collect-only` donne **827** tests sur chacune des deux branches (L15 : 826 réussis
+ 1 ignoré, comme annoncé) et 828 après fusion (+1 dans `test_jeux_importables.py` par L15, +1 dans
`test_product_shortage.py` par L10). Le chiffre de 899 annoncé par L10 ne se retrouve ni sur sa branche, ni sur
l'ancienne `claude/tourneo-l10-evenements` (754), ni en ajoutant les tests de l'interface (827 + 333) : il ne
correspond pas au contenu poussé.

### Cohérence entre lots

- **Démonstration × règle de L10** : `run_day.py --shortage --breakdown` déclare la pénurie **avant** la panne
  (« déjà chargé 0 L » reste exact) ; la règle de L10 ne change donc rien au déroulé scripté. Déclarée **après**
  la panne sur ces mêmes données, une pénurie de gasoil à 1 L ou à 30 000 L est refusée (`stock_below_loaded`,
  « 33 000 L de GASOIL ont déjà été chargés ») sans rien écrire. Le déroulé à l'écran (J4, étapes 5 puis 6) suit
  cet ordre : le stock saisi doit y couvrir ce qui est déjà parti.
- **Contradiction L10 × L1 (RM-08)** : après une panne, l'alerte de pénurie compte le produit resté dans le
  camion en panne, RM-08 (`rules.py`) non. Choix le plus prudent conservé (celui de L10), aucune règle changée ;
  noté dans `docs/questions/l10-evenements.md` (L10-26 et remarques d'intégration).

### Corrections d'intégration

| Cause | Correction | Fichier |
|---|---|---|
| L10 expose l'heure de saisie ; `DEMO.md` (L15) la disait absente (écart E5) | Étape 8 de J4 et E5 mises à jour avec l'affichage constaté | `docs/DEMO.md` |
| Chiffre de la suite du back-end antérieur à L10 | 827 réussis, 1 ignoré après intégration | `docs/DEMO.md` §4 |
| M17 et L15-25 absents de la consolidation | Deux lignes ajoutées | `docs/QUESTIONS.md` |

Aucune correction de code ni de données de test de l'interface n'a été nécessaire (L10 les avait complétées).

**Constat sur l'environnement** : le paquet PostGIS d'Ubuntu était compilé pour PostgreSQL 16.16, le serveur
du conteneur était en 16.15 (`undefined symbol: heap_datum_check`) ; mise à jour du serveur par `apt`, hors dépôt
(déjà signalé dans `docs/DEMO.md` §2.1). **Fragilité des parcours** : `referentiels.e2e.ts` (« importer le fichier
modèle des stations ») échoue quand la base contient plus de 50 stations dont les codes passent avant `ST-…` (vu
avec le jeu `demo_douala` chargé en plus des parcours : la station importée est en page 2 du tableau). Sans
effet sur une base préparée par `dev_setup.sh` seul ; à rendre indépendant de la pagination (lot L9).

### Travail restant

Mis à jour le 11/12 par le lot « écrans » (branche `claude/tourneo-lot-ecrans-1211`, voir plus bas) : E3, E8,
heure de saisie de la Journée, parcours `referentiels.e2e.ts`, contrôle préalable, ordre de `run.mjs` et
vérifications L13 / L11 contre la vraie API sont faits.

| Lot | Reste à faire |
|---|---|
| L1 / L10 | Selon la décision L10-26 : aligner RM-08 sur l'alerte de pénurie (ou l'inverse) pour le produit resté dans un camion en panne. |
| L7 / L14 | Verdict global de la comparaison selon la décision L15-25 (la réserve « ressources inégales » est affichée, le verdict inchangé). |
| L11 / L4 | Facultatif : l'écran Commandes n'affiche pas le reliquat (`remaining_l`, `delivered_l` de `GET /orders`) d'une commande livrée en partie ; seul le statut « Confirmée » le laisse deviner (le Suivi, lui, l'annonce). |

### Décisions attendues du responsable

| Sujet | Question | Appliqué aujourd'hui |
|---|---|---|
| Chauffeur engagé sur un autre camion (M17) | Un chauffeur de réserve du transporteur prend-il le camion, ou le camion attend-il le retour du chauffeur du jour ? | Le camion attend son chauffeur (RM-02, RM-11) ; aucun chauffeur de réserve tenté |
| Comparaison sous pénurie (L15-25) | Le verdict « Objectif atteint » ne porte que sur le kilométrage, même quand B sert moins de commandes que A (B 19 / 20, A 20 / 20 en comparant après la journée perturbée). Verdict global sur les trois critères ? | Kilométrage seul, trois critères affichés à côté ; la démo fait J5 un jour sans incident |
| Produit resté dans un camion en panne (L10-26) | Transbordé ou perdu pour le dépôt ? RM-08 doit-il le compter, comme l'alerte de pénurie ? | Prudent : ce qui a quitté le dépôt n'y est plus (pénurie) ; RM-08 inchangé |
| Récit de la démonstration (§8) | Commande de l'arrêt sauté non resservie dans la journée perturbée : relever les chargements par jour du dépôt de démonstration ou l'assumer ? | Commande non servie, second plan en brouillon (RM-15) |
| Publication après un incident (§8) | L'assistant demande la publication pour la suite d'un même incident. | Oui (L13) |
| Seuil « entièrement livrée » (§8) | 98 % du volume demandé (tolérance de chargement) : paramètre distinct ? | Tolérance de chargement, 2 % (L6) |
| Journal d'audit (§8) | Administration ouverte à la direction, réduite à l'onglet d'audit. | Oui (L9) |
| Bandeau « version en brouillon » (§8) | À part, au-dessus des alertes de la Journée. | À part (L11) |

Fusion dans `claude/charming-wright-yri5q4` : à décider par le responsable (non faite).

### Lot « écrans » du 11/12/2026 (branche `claude/tourneo-lot-ecrans-1211`)

Parti de `claude/tourneo-integration-1211`. Fait :

| Point | Contenu | Fichiers d'autres lots touchés |
|---|---|---|
| E3 (L15-23) | `TripLoadingOut` porte `plan_display_label` et `plan_is_current` (calculés par `views.plan_context` de L5) ; Chargement et Suivi affichent « Plan n° 1 du jour — version 1 · Publié, en vigueur » quand plusieurs plans sont publiés ; « Derniers événements » de la Journée affiche l'heure de saisie quand elle diffère | `backend/app/loading/` (L6), `features/day/RecentEvents.tsx`, `i18n/screens/day.ts` (L11) |
| E8 (L15-24) | Réserve « ressources inégales » (`warnings`) dans le bandeau du verdict de la Comparaison ; verdict inchangé (L15-25) | `features/comparison/` (L14) |
| Parcours (L9) | `referentiels.e2e.ts` indépendant de la pagination (recherche du tableau, nettoyage sur toutes les pages) ; contrôle préalable sans import de dépôts (`l9-seed.ts` retiré) ; jeu L11 avec son propre dépôt `L11-SCDP-DLA` ; **plus d'ordre imposé dans `run.mjs`** (un seul lancement) | `e2e/l11-seed.ts` (L11) |
| Vraie API (L13, L11) | Livraison à 90 % (`l13-execution.e2e.ts`) : commande `confirmed`, `remaining_l` = demandé − livré, mention conservée après rechargement ; bandeau `pending_draft` de la Journée sur la version née d'une panne (`l13-evenements.e2e.ts`) | — |

**Défaut trouvé et corrigé** : au Suivi, après une livraison, ni la confirmation ni l'annonce « Commande livrée
en partie » n'apparaissaient contre la vraie API (rappels de `mutate` perdus quand la carte est remontée
pendant le rechargement) ; `StopCard` passe à `mutateAsync`. Le même motif (`mutate(…, { onSuccess })` suivi
d'une invalidation) peut exister ailleurs : non recherché.

| Vérification | Résultat |
|---|---|
| Back-end | Suite complète : **828 réussis, 1 ignoré** (`rclone` absent) ; `ruff check` et `ruff format --check` verts |
| Interface | lint, **339 tests** (22 fichiers), build : verts |
| Types de l'API | régénérés (`TripLoadingOut`) |
| Parcours, base neuve sans ordre imposé | passe A : 3 contrôles préalables + **19 réussis, 5 captures ignorées** |
| Parcours, même base | passes B et C : 19 réussis, 5 ignorées chacune (une première passe, avant le correctif de `StopCard`, avait 1 échec : celui qui a révélé le défaut) |

Environnement : serveur PostgreSQL mis à jour par `apt` puis redémarré (PostGIS compilé pour une version plus
récente), hors dépôt, comme au §10.

## 11. Version 2 : stock dans le temps, pannes, multi-jours (lancée le 11/12/2026)

Décision du responsable (réponse à L10-26, M17 restant ouverte) : `docs/SPEC_V2_Stock_Temps.md`. Interfaces :
`docs/CONTRATS.md` §9. Branche de base : `claude/tourneo-v2-stock-temps` (= `claude/tourneo-lot-ecrans-1211`
+ addendum, contrats et socle V2 : énumérations, paramètre `transfer_time_min`, champs du domaine, gabarit
`app/stock/service.py`). Les six lots partent de cette base, en parallèle ; chacun ne modifie que ses fichiers
et simule les autres par les contrats.

| Lot | Branche | Périmètre | Fichiers possédés |
|---|---|---|---|
| V1 Stock | `claude/tourneo-v1-stock` | Registre des mouvements, trois stocks, inventaires et écarts, réceptions prévues, annulations, projection RS-07, produit à bord, conservation RS-06 ; reprise des saisies existantes en inventaires ; écran-API Disponibilité compatible ; appels depuis chargement et livraison ; alertes `stock_variance`, `receipt_overdue` | `app/stock/*`, `app/availability/service.py` et `schemas.py` (partie stocks dépôt), `app/loading/service.py` (appels seulement), migration `v1_stock_mouvements`, `tests/**/stock/*` |
| V2 Règles | `claude/tourneo-v2-regles-stock` | RM-08 V2, RM-05/06/07 avec produit à bord, alerte de pénurie RS-08 (plus de refus `stock_below_loaded`) | `app/planning/violations/rules.py`, `app/events/shortage.py`, leurs tests |
| V3 Moteur | `claude/tourneo-v3-moteur-transit` | Horaires et moteur : départ hors dépôt, tournée sans chargement, produit à bord (RJ-03), transbordement (durée) ; `mapping.py` alimenté par le stock (RS-09) | `app/planning/timing.py`, `app/planning/engine/*`, `app/planning/mapping.py`, tests moteur |
| V4 Pannes | `claude/tourneo-v4-pannes` | Quatre options de panne RP-01 à RP-04, lieu RP-05, remise en service RP-06, issue du produit à bord RS-11, alerte RS-12 | `app/events/service.py`, `schemas.py`, `router.py` (hors pénurie), route `/trucks/{id}/…`, alerte dans `app/comparison/dashboard.py` (minimum), tests |
| V5 Multi-jours | `claude/tourneo-v5-multi-jours` | Indisponibilités avec début et fin (RJ-02), commandes à replanifier (RJ-04), enchaîneur de journées `scripts/demo/run_days.py` (RJ-06) et premiers scénarios | `app/availability/periods.py`, `app/orders/*` (report), migration `v5_periodes`, `scripts/demo/run_days.py`, `tests/e2e/test_multi_jours_*.py` |
| V6 Interface | `claude/tourneo-v6-interface` | Écrans : stocks (trois stocks, mouvements, inventaire, réceptions), assistant de panne à quatre options, issue du produit à bord, alertes, navigation dans le temps et projections | `frontend/src/features/availability/*`, `events/*`, `deliveries/*`, `day/*` (alertes), nouvelles pages ; doublures MSW selon `CONTRATS.md` §9.2 |

Migrations : `down_revision = "l4_depot_stock_effacable"` (têtes multiples fusionnées à l'intégration).
Intégration (session principale) : ordre V1 → V3 → V2 → V4 → V5 → V6, puis scénarios multi-jours complets
avec RS-06 à chaque étape, deux passes des parcours de navigateur, mise à jour de `docs/DEMO.md`.

## 12. Intégration V2 du 11/12/2026 (branche `claude/tourneo-v2-integration`)

Les six lots fusionnés dans l’ordre V1 → V3 → V2 → V4 → V5 → V6 sur cette branche. La
branche principale n'a pas bougé (fusion sur décision du responsable).

### État vérifié (12/12/2026)

| Contrôle | Résultat |
|---|---|
| `uv run pytest` | 954 passés, 1 ignoré |
| `uv run ruff check .` / `ruff format --check` (backend et `scripts/`) | propres |
| `pnpm lint`, `pnpm test`, `pnpm build` | propres ; 361 tests (26 fichiers) |
| `pnpm e2e`, deux passes de suite sans remise à zéro de la base | 19 passés + 5 ignorés à chaque passe (3 contrôles préalables) |
| `run_days.py` (trois jours, base vide, API réelle) | RS-06 respecté à chaque étape de chaque jour |
| `tests/e2e/test_multi_jours_pannes.py` (quatre jours : RP-02, RP-04, RP-01 + produit gardé) | RS-06 respecté à chaque étape |
| Migrations | une seule tête, `v2_fusion` |

### Corrections d'intégration

- **Colonnes des tournées hors dépôt** : V3 et V4 en avaient chacun une version. Celles de V3 sont gardées,
  la migration de V4 est retirée et le code des pannes aligné. Le transbordement compte désormais sa durée
  (`transfer_at_start`). Les copies de version reprennent ces champs (oubli de V3).
- **Passerelles provisoires retirées** : projection et produit à bord (`mapping.py`), pénurie (`shortage.py`),
  produit à bord et périodes (`events/onboard.py`). Les doublures de test V4 qui recodaient les horaires et
  les règles sont retirées : elles comptaient deux fois le produit à bord dans RM-05.
- **Importations circulaires** (`stock.service` ↔ `availability.service`, `stock.service` →
  `planning.versions`). Elles n'apparaissaient que dans le worker Celery et les scripts. Le test
  `test_imports_isoles.py` importe désormais chaque module d'entrée seul.
- **Défauts trouvés par les scénarios multi-jours** :
  - une tournée de transbordement acceptait un bon de chargement, ce qui comptait deux fois le produit
    (désormais 409 `no_depot_loading`) ;
  - une tournée figée déjà chargée était déduite deux fois du stock par le moteur (V3-8) ;
  - les plans publiés d'anciens jours jamais chargés pesaient indéfiniment sur le déplaçable projeté
    (V1-9) ;
  - l'alerte de pénurie ignorait une tournée en retard sur son heure de chargement (V2I-2).
- **Tableau de bord** : alertes `stock_variance` et `receipt_overdue` branchées.
- **API** :
  - `loads_at_depot`, `transfer_at_start` et `start_lat`/`start_lon` sur les tournées ;
  - la pénurie passe par la saisie Supply complète.
- **Interface** :
  - les types V2 sont des alias des types générés, et les doublures ont les formes réelles ;
  - la Journée interrogeait les périodes avec des horodatages au lieu de dates locales (refus de l'API).
- **Scripts et parcours** :
  - saisies datées au jour simulé ;
  - les quatre options de panne s'exécutent réellement ;
  - le produit à bord laissé par une passe précédente est remis en cuve avant le calcul ;
  - attentes alignées sur la V2 (Stocks dans la navigation, pénurie jamais refusée).

### Décisions attendues du responsable

Nouvelles questions : `docs/questions/v2-integration.md`, de V2I-1 à V2I-7.

**V2I-1 tranché le 12/12/2026 :** le produit à bord est écoulé en priorité, sans obligation. C'est une
pénalité du moteur par m³ laissé à bord (`objective_on_board_left_penalty_km_per_m3`, 30 km/m³ ; 0 = sans
priorité). Le responsable peut lever la priorité à chaque calcul ou recalcul, ou modifier le plan à la main.
Vérifié : le jour 4 du scénario des pannes, le camion livre son produit par une tournée sans chargement.

Toujours ouverts : les questions des lots V1 à V6 (`docs/questions/v*.md`) non tranchées ici, M17, L15-25
et les décisions du 28/11.
