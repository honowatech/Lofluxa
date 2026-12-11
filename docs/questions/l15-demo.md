# Questions du lot L15 — Jeux de démonstration et scénario de bout en bout

Aucune ne bloque : une valeur par défaut est adoptée, notée ici, et isolée dans `scripts/demo/`.
Les défauts d'intégration trouvés par les scénarios sont décrits dans
[`docs/DEMO.md`](../DEMO.md#5-défauts-dintégration) (huit, tous corrigés et gardés en tests de non-régression).
Mis à jour le 21/11/2026 après l'intégration des vagues 1 et 2, puis le 09/12/2026 en rejouant la
démonstration sur l'intégration du 05/12 (section « Défauts trouvés en rejouant la démonstration »).

## Données que les jeux du moteur ne contiennent pas

Un `problem.json` ne porte que ce dont le moteur a besoin. Pour remplir les modèles d'import, l'export
(`scripts/demo/export_fixture.py`) complète de façon déterministe. Rien de tout cela n'est une règle
métier : ce sont des données de démonstration, à remplacer par les référentiels réels d'OLA.

| # | Donnée manquante | Valeur adoptée |
|---|---|---|
| L15-1 | Cuves des stations (capacité, stock de sécurité), nécessaires au contrôle F3.4 à la confirmation. | Chaque station reçoit une cuve de super et une de gasoil de 30 000 L, plus une cuve de 15 000 L par autre produit qu'elle commande ; stock de sécurité = 10 % de la capacité ; capacité relevée par pas de 5 000 L si la plus grosse commande du jeu ne passait pas. |
| L15-2 | Région et ville des stations. | Ville déduite du nom (« OLA Yaoundé 12 » → Yaoundé ; stations de quartier de `demo_douala` → Douala) ; région par table ville → région dans le script. |
| L15-3 | Horaires hebdomadaires : le jeu ne connaît que les fenêtres du jour J. | Fenêtres du jour J reportées sur les sept jours (« lun-dim 06:00-18:00 »), ce qui permet de rejouer la démo à une autre date (`--day`). |
| L15-4 | Numéro de permis des chauffeurs (clé d'import, question L3-14). | `PERMIS-<identifiant du jeu>` (ex. `PERMIS-CH01`). Téléphone non renseigné. |
| L15-5 | Nom et type des transporteurs (le jeu n'a qu'un identifiant). | `TR-OLA` → « OLA Flotte » (propre) ; `TR-XXX` → « Xxx » (tiers). |
| L15-6 | Exploitant des dépôts, contacts des stations. | Exploitant `SCDP` si le code commence par `SCDP`, sinon `tiers`. Contacts non renseignés (les feuilles de route affichent une case vide). |
| L15-7 | Référence d'une commande : pas de champ dans le modèle. | Identifiant du jeu (`CMD001`…) recopié dans la colonne « Commentaire ». |

## Zones d'ombre

| # | Question | Valeur adoptée en attendant |
|---|---|---|
| L15-8 | La spec ne prévoit pas d'import pour les stocks dépôt (F2.1 : saisie Supply). Faut-il un modèle `depot_stocks.xlsx` ? | Non : fichier `depot_stocks.json` (codes dépôt et produit, litres), saisi par le chargeur avec le compte Supply par `PUT /availability/depot-stocks`. |
| L15-9 | Paramètres de calcul propres à un jeu (`solver_time_limit_s` = 6 pour `demo_douala`, 30 pour `demo_scale`) et affectations camion → chauffeur du jour : où les ranger ? | Fichier `compute.json` à côté des fichiers d'import : les écarts aux valeurs par défaut sont passés à `POST /plans/compute {params}`, sans toucher à la table `settings` ; les affectations passent par `PUT /availability/drivers`. |
| L15-10 | Le rejeu (`POST /plans/{id}/replay`) n'accepte pas de surcharge de paramètres : il lit `settings` (limite du solveur : 45 s). | Les tests règlent `solver_time_limit_s` par `PUT /settings` avant le rejeu. Sur `demo_douala` le solveur s'arrête de lui-même en 4 s environ (critère « sans amélioration »), la limite n'est donc pas atteinte. Toujours ouvert : faut-il un corps `{params}` sur le rejeu, comme pour le calcul ? |
| L15-11 | Journée A réelle d'OLA non fournie (Q6). Comment prouver les critères 1 et 2 d'ici là ? | Journée fabriquée par `scripts/demo/make_reference_day.py` : stations prises dans l'ordre de leur code, camions dans l'ordre des immatriculations, premier qui rentre. Plan réalisable (0 violation), 20 commandes sur 20, 125,7 km. Le gain mesuré (15,8 %) illustre la chaîne de bout en bout ; il **ne préjuge pas** du gain sur une vraie journée d'OLA. |
| L15-12 | « Km réels » de la journée fabriquée. | Km estimés (repli haversine) majorés de 5 % et arrondis au kilomètre, par tournée : un compteur plausible, pas une mesure. Heures réelles non renseignées. |
| L15-13 | Critère 3 : les 60 s portent-elles sur le moteur seul ou sur tout le calcul (lecture de la base, matrice, moteur, enregistrement) ? | Les deux sont vérifiés : `computed_in_ms` (moteur, 17,0 à 17,3 s sur `demo_scale` le 09/12 ; 17,3 s le 21/11) et la durée totale de `run_compute` (17,3 à 17,6 s ; 17,7 s le 21/11). Sans OSRM la matrice coûte 0,15 s ; avec OSRM et un cache froid, elle s'ajoutera — à mesurer sur le serveur de démonstration. |
| L15-14 | `demo_scale` avait deux stations de même code (`MBA01`). | **Résolu** : le générateur du lot L2 a été corrigé, le jeu compte 70 stations aux identifiants distincts et l'export n'écarte plus rien. |
| L15-15 | Comptes créés par le chargeur de démonstration. | `dispatcher@`, `supply@`, `fleet@`, `manager@demo.tourneo.cm`, mot de passe commun de démonstration affiché en fin de chargement. À ne pas utiliser en production : désactiver ces comptes ou changer leur mot de passe après la démo. |
| L15-16 | Le rejeu utilise les ressources disponibles au moment où il est lancé (question L7-4). Après une panne déclarée le même jour, il n'a plus que 3 camions sur 4. | Constaté, non corrigé : même kilométrage et même verdict sur `demo_douala`, mais la comparaison « à ressources égales » n'est plus garantie. La preuve A/B des tests se fait sur une base sans événement. |
| L15-17 | Quelle pénurie simuler dans `run_day.py --shortage`, et quelle décision ? | Gasoil, 5 000 L de moins que ce que le plan publié prévoit (une seule tournée impactée sur `demo_douala`) ; décision « reporter ». Le défaut D8 qui empêchait « réduire » jusqu'à la livraison est corrigé (L6) ; le script garde « reporter », couvert par `test_journee_perturbee.py` (« réduire » l'est par `test_non_regression.py`). |
| L15-18 | Quelle tournée mettre en panne dans `run_day.py --breakdown` ? | La première, dans l'ordre des départs, qui a au moins deux arrêts et qui est la dernière de son camion ce jour-là : la panne a lieu après son premier arrêt, et aucune autre tournée du camion ne laisse la nouvelle version en brouillon (question L10-6). Le remplaçant est le premier camion que l'assistant (`GET /events/replacement-options`) déclare éligible. |
| L15-19 | Deux plans publiés le même jour (plan principal + plan des commandes d'un arrêt sauté) : le second ignorait les tournées du premier (RM-02, RM-14 ; question L5-8) et n'apparaissait pas au tableau de bord (question L7-17). | **Résolu** par L5 et L7 : ressources des autres plans publiés prises en compte, tableau de bord multi-plans. Conséquence pour le récit : dans la journée perturbée, le second calcul ne trouve plus de camion (décision attendue du responsable, `docs/PLAN.md` §8 ; valeur appliquée : commande non servie). |
| L15-20 | Critère 4 (dispatcher autonome après une heure de formation) : que peut-on automatiser ? | La faisabilité seulement : un test enchaîne les cinq gestes avec le compte dispatcher par l'API, et deux gestes (calcul, publication) ont été rejoués à la souris. L'autonomie après formation se constate chez OLA. |
| L15-25 | Le verdict de la comparaison (`verdict.success`, « Objectif atteint ») ne porte que sur le gain kilométrique : il reste « atteint » quand B sert moins de commandes que A (`orders_served_ok` faux). Vu le 11/12 en enchaînant J5 après J4 le même jour (B : 19 / 20 pour A : 20 / 20). Faut-il un verdict global qui exige les trois critères ? | Non tranché ici (lot L7) : les trois critères sont affichés à côté du verdict, à l'écran et dans le PDF. La démo fait J5 sur un jour sans incident. |
| L15-22 | Dans la journée perturbée, le second plan (sans tournée, une commande urgente non servie, RM-15 bloquante) reste brouillon. Sans version publiée, il n'entre ni dans `plans[]` ni dans `pending_drafts` du tableau de bord : faut-il le signaler à la Journée autrement que par « 1 commande urgente en attente » ? | Non : comportement de L7 conservé (le compteur de la Journée signale la commande). Le dispatcher la reporte explicitement s'il le décide. |

## Défauts trouvés en rejouant la démonstration (09/12/2026)

L15-21, L15-23 et L15-24 sont corrigés (11/12).

### L15-21 — `load_demo.py` ressaisissait les stocks dépôt à chaque passage (scripts de démonstration, L15) — corrigé le 11/12

- **Étapes** : `load_demo.py demo_douala --compute`, `run_day.py demo_douala --until publish`, puis
  `run_day.py demo_douala --shortage --breakdown` (stock de gasoil ramené à 38 000 L par Supply), puis
  `load_demo.py demo_douala --ab`.
- **Attendu** (docstring du script et ancienne version de `DEMO.md` J1) : « ne ressaisit pas un stock
  identique » ; un second passage ne change rien à la journée.
- **Obtenu** : « Stocks dépôt du 12/01/2027 : 3 couple(s) (dépôt, produit) saisis » à chaque passage ;
  `GET /availability/depot-stocks` rend GASOIL 64 000 L, saisi par « Supply Démo » à l'heure du second
  passage. La pénurie déclarée est effacée sans message. `put_depot_stocks` envoie toujours le `PUT`.
- **Correction** : `DemoApi.put_depot_stocks` lit d'abord les stocks du jour et ne saisit que les couples
  (dépôt, produit) encore non renseignés ; un stock déjà saisi est conservé, et signalé s'il diffère du jeu
  (« stock du jour différent du jeu, conservé : SCDP-DLA GASOIL : 38 000 L conservés (jeu : 64 000 L) » ;
  `LoadSummary.stocks_kept`). Test : `test_chargeur_rejoue_apres_une_penurie_conserve_le_stock_declare`
  (`tests/e2e/test_jeux_importables.py`). Les docstrings de `load_demo.py` (ré-import des commandes
  reportées) et de `run_day.py` (étape 7, second plan) sont remises à jour.
- **Conséquence pour la démo** : J5 enchaîné après J4 le même jour compare désormais sous pénurie et sans
  le camion en panne (A : 1 violation RM-08 ; B : 19 / 20). J5 se fait sur un jour sans incident
  (`DEMO.md` J5). Avant le correctif, la remise silencieuse du stock masquait cet effet.

### L15-23 — Chargement et Suivi : deux plans publiés en version 1 affichent la même mention « Plan v1 » (L13) — corrigé le 11/12

- **Étapes** : `load_demo.py demo_douala --day 2027-01-13 --compute` ; publier le plan ; créer et confirmer
  une commande (DLA04, super, 3 000 L) ; calculer et publier le second plan ; ouvrir **Chargement** et
  **Suivi des livraisons** au 13/01.
- **Attendu** : deux tournées « Tournée 1 » distinguées par leur plan (« Plan n° 1 du jour », « Plan n° 2 du
  jour », libellé `display_label` du serveur, comme l'écran Plan).
- **Obtenu** : « Tournée 1 · CE-404-AD · Serge Owona · SCDP-DLA · Plan v1 » et « Tournée 1 · LT-403-AC · Paul
  Tchoupo · SCDP-DLA · Plan v1 » (`t.list.plan(plan_version, plan_label)`, `plan_label` vide pour un plan
  calculé). Écart E3 de `DEMO.md`, atténué mais ouvert.
- **Correction** : `GET /loadings` (et `PUT /trips/{id}/status`) renvoie `plan_display_label` et `plan_is_current`
  pour chaque tournée, calculés comme pour l'écran Plan (L5) ; quand plusieurs plans sont publiés le même
  jour, les écrans Chargement et Suivi affichent « Plan n° 1 du jour — version 1 · Publié, en vigueur » sur
  chaque tournée et dans l'en-tête de la tournée ouverte. Tests : `test_E3_deux_plans_publies_en_version_1_distingues`
  (back-end), « E3 : deux plans publiés en version 1… » (`loading.test.tsx`, `deliveries.test.tsx`).

### L15-24 — L'écran Comparaison n'affiche pas la réserve « ressources inégales » (L14 × L7) — corrigé le 11/12

- **Étapes** : journée perturbée (`run_day.py --shortage --breakdown`), puis `load_demo.py demo_douala --ab` ;
  ouvrir **Comparaison A / B** (direction).
- **Attendu** : la réserve que porte l'API (`equal_resources` faux, `warnings[0].code` =
  `resources_differ`, « Comparaison à ressources inégales : le plan B a été calculé sans des ressources
  utilisées par le plan A (camion LT-403-AC)… ») affichée avec le verdict, comme dans le PDF.
- **Obtenu** : verdict « OBJECTIF ATTEINT −15,8 % » sans réserve ; seule la ligne « Camions mobilisés 4 / 3 »
  le laisse deviner. Le PDF porte bien « Réserve — … » avec le motif de la panne. Aucun usage de `warnings`
  ni de `equal_resources` dans `frontend/src/features/comparison/`. Écart E8 de `DEMO.md`.
- **Correction** : `VerdictBanner` affiche les `warnings` dans le bandeau du verdict (« Réserve — … », puis
  chaque ressource avec son motif et son heure), en avertissement. Le verdict n'est pas modifié (L15-25 en
  attente). Test : « E8 : affiche la réserve « ressources inégales »… » (`comparison.test.tsx`).
