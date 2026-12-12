# Démonstrations de Tournéo — pas-à-pas, critères d'acceptation, limites connues

Ce document sert à **dérouler les démos de chaque jalon** (spec §12) sur des données réalistes, par les
mêmes portes qu'un utilisateur : **les écrans**, l'API et les fichiers d'import. Il tient aussi l'**état des
sept critères d'acceptation** (spec §13) et la liste des **défauts d'intégration** trouvés par les scénarios
de bout en bout.

Tout ce qui suit a été **rejoué tel quel le 09/12/2026** sur le code de la reprise du 05/12 (intégration des
branches du 28/11, correctifs L2 des tournées figées et du dimanche), dans un conteneur de développement
cloud : **4 processeurs virtuels Intel Xeon à 2,10 GHz, 15 Go de mémoire**, PostgreSQL 16 + PostGIS, Redis,
API, worker Celery (2 processus) et interface en local, **sans serveur de routage OSRM** (repli haversine :
distances à vol d'oiseau × 1,3, plans marqués « approximatifs ») et **sans Docker**. Tous les chiffres ont été
mesurés ce jour-là ; la première passe datait du 21/11/2026. Ce qui n'a pas pu être vérifié est signalé
comme tel.

## Sommaire

1. [Ce qui est livré](#1-ce-qui-est-livré)
2. [Préparation](#2-préparation)
3. [Démos par jalon](#3-démos-par-jalon)
4. [Critères d'acceptation](#4-critères-dacceptation-spec-13)
5. [Défauts d'intégration](#5-défauts-dintégration)
6. [Écarts constatés entre l'interface et le pas-à-pas](#6-écarts-constatés-entre-linterface-et-le-pas-à-pas)
7. [Limites connues](#7-limites-connues)

---

## 1. Ce qui est livré

| Élément | Où | Rôle |
|---|---|---|
| Jeux importables | `data/fixtures/<jeu>/import/` | `depots.xlsx`, `stations.xlsx`, `trucks.xlsx`, `drivers.xlsx`, `orders.xlsx` au format exact des modèles ; `depot_stocks.json` ; `compute.json` (paramètres de calcul du jeu, affectations du jour) |
| Journée A fabriquée | `data/fixtures/demo_douala/import/reference_day.xlsx` | Plan manuel plausible et médiocre, au format `reference_day.xlsx` |
| `scripts/demo/export_fixture.py` | | `problem.json` → fichiers importables (reproductibles à l'octet près) |
| `scripts/demo/make_reference_day.py` | | Fabrique la journée A (heuristique du « dispatcher pressé ») |
| `scripts/demo/load_demo.py` | | Charge un jeu **par l'API seule** ; options `--compute`, `--ab`, `--day` |
| `scripts/demo/run_day.py` | | Déroule une journée par l'API ; options `--until publish`, `--shortage`, `--breakdown` |
| Tests de bout en bout | `backend/tests/e2e/` | Journée complète, journée perturbée (pénurie, panne, arrêt sauté, second calcul), plans du jour, preuve A/B, passage à l'échelle, critères d'acceptation, non-régression (`test_defauts_integration.py` accueille les défauts ouverts en `xfail` ; vide aujourd'hui) |
| Captures du rapport A/B | `docs/demo/` | Contrôle visuel du PDF produit |
| Captures des écrans | `frontend/docs/captures/` | Produites par les lots d'interface ; citées dans les pas-à-pas |

Les trois jeux (`problem.json`, lot L2) :

| Jeu | Contenu | Attendu |
|---|---|---|
| `demo_douala` | 1 dépôt, 12 stations, 4 camions, 5 chauffeurs, 20 commandes (2 urgentes, 1 fenêtre 10:00–11:00, 1 station réservée aux petits camions) | tout servi, 0 violation |
| `demo_shortage` | `demo_douala` avec 30 000 L de gasoil pour 43 000 L demandés | 2 commandes non servies `depot_stock` |
| `demo_scale` | 2 dépôts, 70 stations, 25 camions, 28 chauffeurs (1 en congé, 1 au permis expiré), 120 commandes | calcul < 60 s, 0 violation bloquante |

Régénérer les fichiers après une modification des jeux ou des modèles d'import :

```bash
cd backend && uv run python ../scripts/demo/export_fixture.py --all
```

```bash
cd backend && uv run python ../scripts/demo/make_reference_day.py
```

Un test (`tests/e2e/test_jeux_importables.py`) échoue si les fichiers versionnés ne sont plus à jour.

---

## 2. Préparation

### 2.1 En développement (sans Docker) — vérifié

Quatre terminaux.

```bash
./scripts/dev_setup.sh
```

```bash
cd backend && uv run uvicorn app.main:app_instance --port 8000
```

```bash
cd backend && uv run celery -A app.worker.celery_app worker -l info -c 2
```

```bash
cd frontend && pnpm install && VITE_MOCKS=off pnpm dev
```

`dev_setup.sh` installe PostgreSQL + PostGIS et Redis, crée les bases, applique les migrations et insère
les paramètres, les trois produits et le compte administrateur. Constaté le 09/12/2026 : si le paquet PostGIS
installé est plus récent que le serveur PostgreSQL du conteneur, le script s'arrête sur
`could not load library … postgis-3.so: undefined symbol: heap_datum_check` ; mettre le serveur à jour
(`apt-get install -y postgresql-16`, puis `service postgresql restart`) et relancer le script. Le worker Celery exécute les calculs
(calcul, recalcul, rejeu). L'interface s'ouvre sur <http://localhost:5173> et parle à la vraie API
(`VITE_MOCKS=off` : aucune donnée simulée). Contrôle de l'API :

```bash
curl -s http://localhost:8000/api/v1/health
```

Réponse attendue : `{"status":"ok","checks":{"database":"ok","redis":"ok"}}`.
Documentation interactive de l'API : <http://localhost:8000/api/v1/docs>.

Pour repartir d'une base vide entre deux démonstrations (API et worker arrêtés) :

```bash
su postgres -c "psql -c 'DROP DATABASE tourneo'" && redis-cli flushall && ./scripts/dev_setup.sh
```

### 2.2 Avec `docker compose up` — non vérifié ici

Pas de démon Docker dans l'environnement de développement cloud : cette variante **n'a pas été exécutée**.
Installation et premier démarrage : [`EXPLOITATION.md`](EXPLOITATION.md) §2 à §4 ; ce qui a été vérifié de
l'infrastructure et ce qui reste à vérifier sur une machine avec Docker : [`EXPLOITATION.md`](EXPLOITATION.md) §12.
L'image de l'API contient `backend/app` et `data/` mais pas `scripts/` ; deux façons de lancer les scripts de
démonstration :

- depuis un poste qui a le dépôt et `uv`, en visant l'API publiée :

  ```bash
  cd backend && uv run python ../scripts/demo/load_demo.py demo_douala --base-url https://tourneo.exemple.cm --admin-email "$TOURNEO_ADMIN_EMAIL" --admin-password "$TOURNEO_ADMIN_PASSWORD"
  ```

- ou dans un conteneur de l'image, en montant le dossier des scripts (à valider au premier essai) :

  ```bash
  docker compose run --rm -v "$PWD/scripts:/srv/tourneo/scripts:ro" api python /srv/tourneo/scripts/demo/load_demo.py demo_douala --base-url http://api:8000
  ```

### 2.3 Comptes

| Compte | Mot de passe | Rôle | Créé par |
|---|---|---|---|
| `admin@honowa.tech` | `admin-dev-only` (développement ; en production : `TOURNEO_ADMIN_EMAIL` / `TOURNEO_ADMIN_PASSWORD`) | `admin` | `python -m app.cli seed` |
| `dispatcher@demo.tourneo.cm` | `demo-tourneo-2027` | `dispatcher` | `load_demo.py` |
| `supply@demo.tourneo.cm` | `demo-tourneo-2027` | `supply` | `load_demo.py` |
| `fleet@demo.tourneo.cm` | `demo-tourneo-2027` | `fleet` | `load_demo.py` |
| `manager@demo.tourneo.cm` | `demo-tourneo-2027` | `manager` | `load_demo.py` |

Les comptes de démonstration sont créés par l'administrateur **par l'API** (`POST /users`) au premier
chargement. Ils ne conviennent pas à la production : les désactiver après la démo.

La connexion est limitée à 10 tentatives par minute et par adresse : enchaîner plusieurs scripts en
moins d'une minute fait attendre le chargeur (message « trop de connexions récentes »), sans échec.

### 2.4 Le jour des jeux

Le jour des jeux est le **mardi 12/01/2027**. À l'écran, le jour J est dans l'adresse
(`?day=2027-01-12`) et dans le sélecteur de date de l'en-tête ; sans lui, l'interface montre le jour
courant, qui est vide. Ouvrir par exemple <http://localhost:5173/journee?day=2027-01-12> : la date suit
ensuite la navigation. Pour une démo datée d'aujourd'hui, ajouter `--day $(date +%F)` aux scripts.

---

## 3. Démos par jalon

Chaque jalon a deux pas-à-pas : **par script** (commandes exactes, depuis `backend/`) et **à l'écran**.
Les captures citées sont dans `frontend/docs/captures/` ; elles ont été produites par les lots d'interface
sur des données simulées : la mise en page est la même, les chiffres non.

Les écrans ont été ouverts un par un avec Playwright sur l'API réelle, après chaque étape ci-dessous
(jeu `demo_douala`, rôles dispatcher, fleet, supply, manager, admin) : tous s'affichent avec les données du
jeu, sans erreur d'API ni de console. Les écarts relevés sont en [§6](#6-écarts-constatés-entre-linterface-et-le-pas-à-pas).

### J1 — Connexion, import des fichiers modèles, stations et dépôts sur la carte

**Par script**

```bash
uv run python ../scripts/demo/load_demo.py demo_douala
```

```
→ Connexion (admin@honowa.tech) et comptes de démonstration
→ Import depots.xlsx : 1 créé(s), 0 mis à jour, 0 inchangé(s), 0 avertissement(s)
→ Import stations.xlsx : 12 créé(s), 0 mis à jour, 0 inchangé(s), 0 avertissement(s)
→ Import trucks.xlsx : 4 créé(s), 0 mis à jour, 0 inchangé(s), 2 avertissement(s)
→ Import drivers.xlsx : 5 créé(s), 0 mis à jour, 0 inchangé(s), 0 avertissement(s)
→ Import orders.xlsx : 20 créé(s), 0 mis à jour, 0 inchangé(s), 0 avertissement(s)
→ Stocks dépôt du 12/01/2027 : 3 couple(s) (dépôt, produit) saisis, 0 déjà renseigné(s) laissé(s) tel(s) quel(s)
→ Affectations du jour camion → chauffeur : 0 posée(s)
→ Commandes du jour : 20 confirmée(s) à l'instant (0 avertissement(s)) ; 20 au total {'confirmed': 20}
```

- Chaque import passe par **prévisualiser** puis **appliquer**. Les 2 avertissements des camions annoncent
  la création automatique des transporteurs « OLA Flotte » et « Sotracam ».
- Les référentiels sont importés par l'administrateur, les commandes par le dispatcher, les stocks saisis
  par le compte Supply. L'affectation du jour LT-401-AA → Roger Abega (`compute.json`) est déjà celle du
  référentiel : rien à poser.
- **Relancer la même commande** : toutes les lignes sont « inchangées » (commandes comprises, quel que soit
  leur statut : le ré-import ne crée jamais de doublon, lot L3) et aucune commande n'est reconfirmée.
  Les stocks dépôt déjà renseignés pour le jour sont **laissés tels quels** (« 0 couple(s) saisis,
  3 déjà renseigné(s) ») ; un stock qui diffère du jeu, par exemple après une pénurie, est signalé :
  « stock du jour différent du jeu, conservé : SCDP-DLA GASOIL : 38 000 L conservés (jeu : 64 000 L) »
  (défaut L15-21 corrigé le 11/12 ; avant, le chargeur remettait le stock du jeu sans le dire).

**À l'écran** (compte `admin@honowa.tech`)

| Étape | Écran, geste | Ce qu'on doit voir | Capture |
|---|---|---|---|
| 1 | Page de connexion : e-mail, mot de passe, Entrée | L'écran **Journée** | `01-connexion.png` |
| 2 | Menu **Référentiels**, onglet **Dépôts**, bouton **Importer** : choisir `data/fixtures/demo_douala/import/depots.xlsx`, **Prévisualiser**, puis **Appliquer l'import** | « 1 création » annoncée, puis le dépôt SCDP-DLA dans le tableau et sur la carte | `06-referentiels-depots.png` |
| 3 | Onglet **Stations**, **Importer** `stations.xlsx` ; puis **Camions** (`trucks.xlsx`) ; puis **Chauffeurs** (`drivers.xlsx`) — dans cet ordre | 12 stations (DLA01 à DLA12, cuves GASOIL / SUPER 30 000 L, DLA12 en gabarit « Petit »), **12 points sur la carte** à droite ; 4 camions avec leurs compartiments ; 5 chauffeurs | `04-referentiels-stations-carte.png`, `07-referentiels-camions.png`, `08-referentiels-camion-compartiments.png`, `10-referentiels-chauffeurs-alertes.png` |
| 4 | Pour montrer le rapport d'erreurs : modifier une cellule d'un fichier (gabarit « énorme »), **Prévisualiser** | Erreurs ligne par ligne, application impossible, rien n'est écrit | `12-import-previsualisation-erreurs.png` |
| 5 | Menu **Administration**, onglet **Utilisateurs** | Les cinq comptes (après un passage de `load_demo.py`) ; création d'un compte par **Nouvel utilisateur** | `13-administration-utilisateurs.png`, `14-administration-nouvel-utilisateur.png` |

Le fond de carte n'est pas configuré en développement (`VITE_TILES_URL` vide) : les points sont placés à
l'échelle sur un fond uni, avec la mention « Fond de carte non configuré — positions à l'échelle ».

### J2 — Commandes, disponibilité, calcul : un plan sans violation

**Par script**

```bash
uv run python ../scripts/demo/load_demo.py demo_douala --compute
```

Après la progression du calcul (4 s environ : tâche du worker 3,7 à 4,2 s, mesuré trois fois le 09/12) :

```
plan … : 6 tournée(s), 4 camion(s), 105.9 km, 20 commande(s) servie(s), 0 non servie(s),
0 violation(s) bloquante(s), 0 avertissement(s) — distances approximatives (OSRM indisponible)
```

Variante pénurie, sur une base vide : `uv run python ../scripts/demo/load_demo.py demo_shortage --compute`
→ 5 tournées, 3 camions, 89,6 km, 18 commandes servies, **2 non servies** (`depot_stock`, gasoil),
0 violation bloquante (rejoué le 09/12).

**À l'écran** (compte `dispatcher@demo.tourneo.cm`, après `load_demo.py demo_douala` **sans** `--compute`)

| Étape | Écran, geste | Ce qu'on doit voir | Capture |
|---|---|---|---|
| 1 | **Commandes du jour** (`/commandes?day=2027-01-12`) ; pour importer soi-même : **Importer** `orders.xlsx`, puis cocher les lignes et **Confirmer** | 20 commandes « Confirmée », dont 2 « Urgente » (CMD004, CMD014) ; fenêtre 10:00–11:00 sur CMD012 | `l11-04-commandes.png`, `l11-06-commandes-confirmation-en-masse.png` |
| 2 | **Disponibilité du jour**, onglets **Stocks dépôt**, **Camions**, **Chauffeurs** | Stocks 64 000 L / 9 000 L / 76 000 L saisis par « Supply Démo » ; « 4 / 4 affectables » ; « 5 / 5 affectables » | `l11-07-disponibilite-stocks.png`, `l11-09-disponibilite-camions.png`, `l11-10-disponibilite-chauffeurs.png` |
| 3 | **Journée** : bouton **Calculer le plan** | Résumé « 20 commandes », « 4 / 4 », « 5 / 5 », « 3 / 3 renseignés » ; barre de progression ; puis « Plan calculé », durée 4 s environ, « Distances approchées » | `l11-01-journee-preparation.png`, `l11-02-journee-calcul-en-cours.png`, `l11-03-journee-plan-calcule.png` |
| 4 | **Ouvrir le plan** (ou menu **Plan de tournées**) | « Plan du jour — version 1 » et « Brouillon » (libellé du serveur, `display_label`), **6 tournées, 106 km, 20 / 20 commandes servies**, remplissage moyen 80 %, « Aucune violation », six tracés colorés sur la carte | `l12-01-plan-vue-ensemble.png` |

Vérifié à la souris avec Playwright sur une journée neuve : **Calculer le plan** lance bien le calcul par
le worker et le plan apparaît « Brouillon … 6 tournées … 20 / 20 … 106 km … Aucune — publiable ».

### J3 — Le dispatcher corrige un plan et publie

**Par script**

```bash
uv run python ../scripts/demo/run_day.py demo_douala --until publish --pdf-dir /tmp/tourneo-pdf
```

```
   essai : DLA12 → tournée 5 : violation bloquante RM-09 — annulé
→ Arrêt DLA09 déplacé de la tournée 6 vers la tournée 5 (1 essai(s) refusé(s) par les règles auparavant)
→ Tournée modifiée verrouillée ; recalcul en conservant les tournées verrouillées
   tournée 5 — LT-402-AB (Alain Nkoulou), départ 12:11, 22.0 km 🔒 : DLA09 → DLA06 → DLA04
   6 tournée(s), 115.2 km, 0 non servie(s), 0 violation(s) bloquante(s), 0 avertissement(s)
→ Plan publié (version 1) : 20 commande(s) « planned »
```

Le premier essai (DLA12, station réservée aux petits camions, vers un camion moyen) est refusé par RM-09 :
c'est le recontrôle immédiat de F5.2. La correction manuelle coûte ici 9,3 km (115,2 km contre 105,9 km).
Sortie identique le 09/12/2026. L'arrêt déplacé et les kilomètres peuvent différer d'une machine à l'autre.

**À l'écran** (compte dispatcher, écran **Plan de tournées**)

| Étape | Geste | Ce qu'on doit voir | Capture |
|---|---|---|---|
| 1 | Cliquer une tournée dans la liste de gauche | Panneau de droite : arrêts dans l'ordre, volumes par produit, compartiments | `l12-02-tournee-selectionnee-detail.png` |
| 2 | Glisser un arrêt vers une autre tournée (ou, au clavier, le menu « Déplacer vers… ») | Distances, heures et remplissage recalculés aussitôt | `l12-03-glisser-deposer-arret.png`, `l12-06-deplacer-au-clavier-menu.png` |
| 3 | Glisser **DLA12** sur une tournée d'un camion moyen (LT-401-AA ou LT-402-AB) | Violation **RM-09** en rouge, bouton **Publier** inactif ; remettre l'arrêt à sa place | `l12-04-violation-bloquante-publication-desactivee.png` |
| 4 | Cadenas d'une tournée (**Verrouiller**), puis **Recalculer en conservant** et confirmer | La tournée verrouillée ressort inchangée, les autres sont réoptimisées | `l12-07-recalculer-confirmation.png`, `l12-08-recalcul-en-cours.png` |
| 5 | **Publier**, puis **Publier** dans la boîte « Publier ce plan ? » | « Version 1 · Publié », bandeau « Plan publié. Toute modification crée une nouvelle version brouillon… », bouton **Feuilles de route** | `l12-09-publier-confirmation.png`, `l12-10-plan-publie-feuilles-de-route.png` |
| 6 | **Feuilles de route** | Un PDF, une page par tournée : arrêts, plan de chargement, signatures | — |
| 7 | **Historique** | Qui a changé quoi : déplacement, verrouillage, recalcul, publication | `l12-12-historique-versions.png` |
| 8 | **Commandes du jour** | Les 20 commandes sont « Planifiée » | — |

Vérifié à la souris avec Playwright : **Publier** ouvre « Publier ce plan ? La version 1 (6 tournées) sera
figée, les commandes servies passeront à « planifiée » et les feuilles de route seront disponibles. », et
le plan passe à « Publié ». Une violation bloquante empêche la publication (409 avec `rule_code`) : vérifié
par `tests/e2e/test_journee_complete.py`.

### J4 — Journée complète, de la commande à la livraison, avec ses événements

**Par script**, à la suite de J3 (le script reprend le plan publié) :

```bash
uv run python ../scripts/demo/run_day.py demo_douala --shortage --breakdown --pdf-dir /tmp/tourneo-pdf
```

Sans option, la journée se déroule sans incident (six tournées, dernier arrêt sauté, second calcul).
Avec les deux options, rejoué le 09/12/2026 (à la suite de J3) :

```
→ Pénurie déclarée par Supply : Stock de GASOIL au dépôt SCDP-DLA : 64 000 L → 38 000 L (déjà chargé 0 L,
  reste 38 000 L pour 43 000 L encore à charger). 1 tournée(s) impactée(s) (n° 6), il manque 5 000 L : le
  dispatcher doit réduire, reporter ou changer de dépôt.
   tournée 6 impactée : 10 000 L prévus, 5 000 L couverts, options ['reduce', 'postpone'] — DLA10 6 000 L, DLA08 4 000 L
→ Pénurie traitée par le dispatcher (postpone) : alerte « resolved », version 2 publiée
→ Tournée 1 (CE-404-AD) chargée à 27 °C : 11 000 L observés, 10 863 L à 15 °C (écart -1.25 %)
→ Tournée 2 (LT-402-AB) chargée à 36 °C : 20 000 L observés, 19 570 L à 15 °C (écart -2.15 %) ⚠ Écart entre
  volume chargé à 15 °C et volume planifié au-delà de la tolérance (2 %) — compartiment 1 : −172,87 L (−2,52 %) …
→ Tournée 3 (LT-403-AC) chargée à 27 °C : 11 000 L observés, 10 842 L à 15 °C (écart -1.44 %)
   remplaçant possible ? CE-404-AD : oui
   remplaçant possible ? LT-401-AA : non — RM-09, RM-14
   remplaçant possible ? LT-402-AB : non — RM-09, RM-14
→ Panne du camion LT-403-AC (tournée 3) à 09:30 : 1 arrêt(s) non livré(s) transféré(s) sur le camion CE-404-AD
  (tournée 7, chauffeur Serge Owona), à recharger au dépôt ; 1 arrêt(s) déjà réalisé(s) conservé(s) sur la
  tournée d'origine. Version 3 publiée.
→ Tournée 4 (LT-401-AA) chargée à 27 °C : 21 000 L observés, 20 748 L à 15 °C (écart -1.20 %)
→ Tournée 7 (CE-404-AD) chargée à 27 °C : 4 000 L observés, 3 942 L à 15 °C (écart -1.44 %)
→ Tournée 5 (LT-402-AB) chargée à 27 °C : 21 000 L observés, 20 741 L à 15 °C (écart -1.23 %)
→ Tournée 6 (LT-401-AA) chargée à 27 °C : 6 000 L observés, 5 914 L à 15 °C (écart -1.44 %)
   arrêt DLA08 sauté (station fermée à l'arrivée) : commandes à replanifier
→ Second calcul du jour : 1 commande(s) à replanifier
   0 tournée(s), 0.0 km, 1 non servie(s), 1 violation(s) bloquante(s), 0 avertissement(s)
   non servie : DLA08 SUPER (no_truck) — Capacité de la flotte épuisée : aucun camion compatible n'a de
   chargement, de place ou de temps de service restant pour cette commande.

Tableau de bord du 2027-01-12 (plan publié version 3) :
  tournées : {"planned": 0, "at_depot": 0, "loaded": 0, "in_progress": 0, "completed": 7}
  arrêts : 10 livré(s), 1 sauté(s), 0 en attente
  volumes : 84 000 L livrés sur 90 000 L planifiés
  retards : 7 tournée(s), au plus 25 min
  alertes : 2 (dont 0 bloquante(s))
  journal : {"Panne de camion": 1, "Livraison enregistrée": 11, "Chargement enregistré": 7,
             "Publication du plan": 3, "Modification du plan": 7, "Produit indisponible au dépôt": 1,
             "Recalcul du plan": 1}
  commandes : {'delivered': 17, 'confirmed': 1, 'postponed': 2}
```

(Les lignes « tournée n terminée » sont omises.) Ce que cela montre :

- **Pénurie (F6.3)** : Supply ramène le stock de gasoil 5 000 L sous ce que le plan prévoit ; la tournée
  qui part la dernière avec du gasoil est signalée, avec ses options. Le dispatcher **reporte** ses deux
  commandes de gasoil (`postponed`) : nouvelle version publiée d'office, alerte résolue. Les commandes
  reportées restent listées dans les non servies du plan. « Réduire » fonctionne aussi jusqu'à la
  livraison depuis la correction du défaut D8 (§5.2) ; le script garde « reporter ».
- **Chargement (F7, RM-12, RM-13)** : conversion à 15 °C ; à 36 °C le super dépasse la tolérance de 2 %
  (avertissement sur la tournée, la fiche et le tableau de bord).
- **Panne (F6.1, RM-19)** : le camion tombe en panne après son premier arrêt. L'assistant dit quels camions
  peuvent le remplacer et pourquoi les autres ne le peuvent pas (RM-09 gabarit, RM-14 chargements du jour).
  Seul l'arrêt en attente est transféré ; l'arrêt livré reste sur la tournée d'origine avec son chargement
  réel ; la tournée de remplacement est **rechargée au dépôt** puis livrée.
- **Arrêt sauté, second calcul** : la commande de l'arrêt sauté (CMD014, DLA08, 6 000 L de super,
  **urgente**) revient à `confirmed`. Le second calcul du jour tient compte des tournées du plan publié
  (RM-02, RM-11, RM-14, lot L5) : les trois camions valides ont déjà fait leurs **deux chargements du jour**
  et le quatrième est en panne. Le second plan (« Plan n° 2 du jour — version 1 ») n'a **aucune tournée** :
  la commande y est listée **non servie** (`no_truck`, F4.4) et, parce qu'elle est urgente, une violation
  bloquante **RM-15** (« Commande urgente non servie… La servir ou la reporter explicitement avant de
  publier ») empêche de le publier. Il reste en brouillon et la commande reste `confirmed`. C'est la valeur
  appliquée tant que le responsable du projet n'a pas tranché (`docs/PLAN.md` §8, « Décisions attendues ») ;
  l'autre voie serait de relever le nombre de chargements par jour du dépôt de démonstration, ce qui n'est
  pas fait.
- **Fin de journée** : 17 commandes livrées, 2 reportées, 1 confirmée non servie (signalée sur la Journée :
  « 1 commande urgente en attente »), aucune oubliée. Le dispatcher peut la reporter explicitement depuis
  **Commandes du jour** ; le script ne le fait pas.
- **Tableau de bord (L7)** : il agrège tous les plans **publiés** du jour (`plans[]`) ; ici un seul,
  le plan n° 1 en version 3 (`plans_total` = 1). Le second plan, brouillon sans version publiée, n'y figure
  pas, ni dans `pending_drafts` ; l'arrêt sauté compte en « volume sauté » (6 000 L), non repris.

Référence de ce déroulé, avec toutes ses vérifications : `backend/tests/e2e/test_journee_perturbee.py`.

**À l'écran**

| Étape | Compte, écran, geste | Ce qu'on doit voir | Capture |
|---|---|---|---|
| 1 | Fleet, **Chargement** : choisir une tournée, **Au dépôt**, saisir heures, bon de chargement, volume et température par compartiment | Volume à 15 °C calculé en direct ; au-delà de 2 % d'écart, bandeau RM-13 | `l13-01-chargement-saisie-rm13.png` |
| 2 | **Enregistrer le chargement**, **Fiche de chargement**, puis **Chargée** et **En cours** | Fiche PDF ; pastilles d'état Planifiée → Au dépôt → Chargée → En cours | `l13-03-chargement-enregistre-pret-au-depart.png`, `l13-02-chargement-envoi-fiche.png` |
| 3 | Fleet, **Suivi des livraisons** : pour chaque arrêt, heure d'arrivée et volumes livrés, **Enregistrer la livraison** ; pour un arrêt non livré, **Arrêt sauté…** et son motif | « 1 / 2 arrêts », volumes livrés ; l'arrêt sauté avec son motif | `l13-04-suivi-saisie-livraison.png`, `l13-05-suivi-arret-saute.png` |
| 4 | **Clôturer la tournée** (heure de retour, kilomètres réels) | « Terminée », retard affiché | `l13-06-suivi-cloture.png`, `l13-07-suivi-tournee-terminee.png` |
| 5 | Dispatcher, **Journal des événements** : **Assistant de réaffectation**, choisir la tournée en panne, le camion de remplacement proposé, valider | Camions éligibles et motif (`RM-xx`) des autres ; résultat : arrêts transférés, « Version n publiée » | `l13-09-journal-assistant-tournee-rm19.png`, `l13-10-journal-assistant-remplacant.png`, `l13-12-journal-reaffectation-resultat.png` |
| 6 | Supply, **Journal des événements** : **Déclarer une pénurie** (dépôt, produit, nouveau stock) | Tournées impactées et options | `l13-11-journal-penurie-tournees-impactees.png` |
| 7 | Dispatcher, **Journal** : **Traiter la pénurie** sur la ligne de l'alerte, choisir **Reporter** | « Pénurie traitée », alerte résolue | `l13-13-journal-penurie-traitee.png` |
| 8 | Tous, **Journal des événements** | Après la journée scriptée : « 31 événements », filtres Panne de camion 1, Pénurie produit 1, Modification du plan 7, Publication 3, Recalcul 1, Chargement 7, Livraison 11. Un événement daté d'un autre jour que le jour J porte sa date (écart E5). Depuis le 11/12 (L10), chaque ligne porte aussi son **heure de saisie** quand elle diffère de l'heure de l'événement : la panne, déclarée par le script pour 09:30 le jour J, s'affiche « 09:30 · saisi le 11/12/2026 à 11:00 » (date et heure du passage du script ; vu le 11/12 sur la vraie API) ; les autres événements, datés de leur saisie, ne portent que leur date et leur heure | `l13-08-journal-evenements.png` |
| 9 | Direction, **Comparaison A / B**, onglet **Suivi de la journée B** | Les chiffres du tableau de bord ci-dessus (plan n° 1, version 3 ; 7 tournées terminées sur 7 ; 10 arrêts livrés sur 11, 1 sauté ; 84 000 L sur 90 000 L ; 2 alertes) — onglet non rouvert le 09/12, chiffres relevés par l'API (`GET /dashboard`) | — |
| 10 | Direction, **Journée** | « 20 commandes » : Confirmée 1, Livrée 17, Reportée 2 et « 1 commande urgente en attente » ; camions « 3 / 4 affectables, 1 bloqué (RM-04) » ; « Alertes du jour » : RM-13 de la tournée 2 et la panne du camion LT-403-AC | `03-coquille-alertes.png` |
| 11 | Dispatcher, **Plan de tournées**, sélecteur « Plan et version affichés » | Par défaut « Plan n° 1 du jour — version 3 · Publié, en vigueur » ; en dessous les versions 2 et 1 « Archivé » et « Plan n° 2 du jour — version 1 · Brouillon » : le second calcul, sans tournée, avec la commande non servie et la violation RM-15 | — |
| 12 | Administrateur, **Administration**, onglet **Journal d'audit** | Chaque écriture sur les plans, tournées, chargements, stocks, avec son auteur | `16-administration-audit-diff.png` |

Les mêmes scénarios, avec toutes leurs vérifications :

```bash
uv run pytest tests/e2e/test_journee_complete.py tests/e2e/test_journee_perturbee.py
```

### J5 — Journée de référence, rejeu, rapport A/B

La journée A réelle d'OLA n'est pas encore fournie. La démo utilise une **journée A fabriquée** :
`reference_day.xlsx`, produite par `make_reference_day.py` à partir des 20 commandes de `demo_douala`
(stations prises dans l'ordre de leur code, camions dans l'ordre des immatriculations, premier qui rentre ;
plan réalisable, sans optimisation).

**Par script** (sur une base vide, ou à la suite des démos précédentes) :

```bash
uv run python ../scripts/demo/load_demo.py demo_douala --ab --pdf /tmp/tourneo-pdf/comparaison_AB.pdf
```

```
Comparaison A / B (journée manuelle fabriquée → rejeu du moteur)
  A (manuel)  : 125.7 km, 4 camion(s), 7 tournée(s), 20/20 commande(s), 0 violation(s) bloquante(s)
  B (calculé) : 105.9 km, 4 camion(s), 6 tournée(s), 20/20 commande(s), 0 violation(s) bloquante(s)
  gain kilométrique : 19.8 km (15.8 %) pour un seuil de 10 %
  verdict : Objectif atteint : le plan B parcourt 15,8 % de kilomètres en moins que le plan A (seuil : 10,0 %).
```

**Faire J5 sur un jour sans incident** : sur une base vide, avant J4, ou sur un autre jour
(`--day 2027-01-19` par exemple). Le rejeu utilise les ressources et les stocks **du jour** au moment où il
est lancé. Rejoué le 11/12 à la suite de J4, sur le même jour :

```
→ Stocks dépôt du 12/01/2027 : 0 couple(s) (dépôt, produit) saisis, 3 déjà renseigné(s) laissé(s) tel(s) quel(s)
   stock du jour différent du jeu, conservé : SCDP-DLA GASOIL : 38 000 L conservés (jeu : 64 000 L)
…
  A (manuel)  : 125.7 km, 4 camion(s), 7 tournée(s), 20/20 commande(s), 1 violation(s) bloquante(s)
  B (calculé) : 95.3 km, 3 camion(s), 5 tournée(s), 19/20 commande(s), 0 violation(s) bloquante(s)
  gain kilométrique : 30.4 km (24.2 %) pour un seuil de 10 %
  verdict : Objectif atteint : le plan B parcourt 24,2 % de kilomètres en moins que le plan A (seuil : 10,0 %).
```

Avec le stock de la pénurie (38 000 L de gasoil), le plan A porte une violation RM-08 (43 000 L planifiés)
et le rejeu laisse DLA10 non servie (`depot_stock`). Sans le camion en panne (LT-403-AC), le rejeu n'a
que 3 camions ; l'API et le PDF portent la réserve du lot L7 (`equal_resources` faux, « Comparaison à
ressources inégales : le plan B a été calculé sans des ressources utilisées par le plan A (camion
LT-403-AC). Le verdict est à lire avec cette réserve. »), que l'écran Comparaison affiche aussi depuis le
11/12, dans le bandeau du verdict (« Réserve — … », écart E8 corrigé, §6). Enfin le verdict reste « Objectif atteint » alors que le critère « au moins autant de
commandes servies » n'est pas respecté (`orders_served_ok` faux) : le verdict ne porte que sur le gain
kilométrique, les trois critères sont détaillés à côté (question L15-25). Ce n'est pas la preuve A/B
qu'on veut montrer. Avant le correctif de L15-21, le chargeur remettait en silence le stock du jeu, et le
même enchaînement donnait 105,9 km, 20 / 20 et le seul avertissement « ressources inégales ».

- Les commandes du jour ne sont plus réimportées par `--ab` seul, et ne seraient de toute façon pas
  dupliquées (ré-import sans doublon, L3) ; la journée de référence a ses propres commandes, qui n'entrent
  ni dans le résumé de la Journée (« 20 commandes ») ni dans le calcul du jour.

**À l'écran**

| Étape | Compte, geste | Ce qu'on doit voir | Capture |
|---|---|---|---|
| 1 | Dispatcher, **Comparaison A / B** : **Importer une journée de référence**, choisir `data/fixtures/demo_douala/import/reference_day.xlsx` | Plan « Journée de référence · v1 · Brouillon — Journée A — plan manuel fabriqué (démonstration) » dans les listes A et B | — |
| 2 | **Rejouer avec le moteur** | « Rejeu terminé : comparaison ouverte sur la journée A et son rejeu. » | — |
| 3 | Direction (ou dispatcher), **Comparaison A / B** | Verdict **« OBJECTIF ATTEINT −15,8 % »**, barres « A 126 km / B 106 km », « Objectif : 113 km au plus », les trois critères cochés, tableau d'indicateurs, deux cartes côte à côte | `l14-01-verdict-favorable.png`, `l14-02-page-entiere.png` |
| 4 | **Exporter le PDF** | Rapport de 6 pages : synthèse et verdict, cartes, annexes par tournée | captures ci-dessous |

Le rapport PDF a été contrôlé visuellement (captures du 21/11, comparées le 09/12 au PDF produit par
`test_preuve_ab.py` : mêmes six pages, mêmes chiffres, non régénérées) :

- synthèse : [`demo/comparaison_AB_demo_douala-1.png`](demo/comparaison_AB_demo_douala-1.png)
- cartes : [`demo/comparaison_AB_demo_douala-2.png`](demo/comparaison_AB_demo_douala-2.png)
- annexe : [`demo/comparaison_AB_demo_douala-3.png`](demo/comparaison_AB_demo_douala-3.png)

![Synthèse du rapport A/B](demo/comparaison_AB_demo_douala-1.png)

Mesuré le 09/12/2026 (`tests/e2e/test_preuve_ab.py`, base vide, sans OSRM, trois passages identiques
hormis le temps de calcul) :

| Indicateur | A — manuel fabriqué | B — rejeu du moteur | Écart |
|---|---|---|---|
| Kilomètres estimés (même matrice) | 125,7 km | 105,9 km | −19,8 km (−15,8 %) |
| Kilomètres « réels » de A (fabriqués : estimés + 5 %) | 131,0 km | — | gain de B : 19,2 % |
| Camions mobilisés | 4 | 4 | 0 |
| Chauffeurs mobilisés | 4 | 4 | 0 |
| Tournées | 7 | 6 | −1 |
| Commandes servies / demandées | 20 / 20 | 20 / 20 | 0 |
| Durée totale de service | 12 h 43 | 10 h 39 | −2 h 04 |
| Taux de remplissage moyen | 74,5 % | 80,2 % | +5,7 points |
| Violations bloquantes | 0 | 0 | 0 |
| Temps de préparation | 2 h 00 (déclaré) | 4 s (moteur : 3,6 à 3,8 s ; 4,1 s le 21/11) | |

**Ce résultat prouve la chaîne, pas le gain chez OLA** : la journée A est fabriquée par une heuristique
naïve ; le gain réel se mesurera sur la journée fournie par OLA (question Q6).

### Recette sur `demo_scale` (J5)

```bash
uv run python ../scripts/demo/load_demo.py demo_scale --compute
```

ou, avec les temps détaillés :

```bash
uv run pytest tests/e2e/test_echelle.py -m slow -s
```

Temps mesurés le 09/12/2026 (import par les fichiers puis calcul par le service réel, sans OSRM ; machine
décrite en tête du document). Trois passages de `test_echelle.py` : détail du premier, plage des trois ;
dernière colonne : mesure du 21/11 pour comparaison.

| Étape | 09/12/2026 | 21/11/2026 |
|---|---|---|
| Import `depots.xlsx` (2 dépôts) | 0,04 s | 0,05 s |
| Import `stations.xlsx` (70 stations, 158 cuves) | 0,09 s | 0,12 s |
| Import `trucks.xlsx` (25 camions, 123 compartiments) | 0,07 s | 0,11 s |
| Import `drivers.xlsx` (28 chauffeurs) | 0,04 s | 0,20 s |
| Import `orders.xlsx` (120 commandes) | 0,19 s | 0,13 s |
| Confirmation en masse des 120 commandes | 0,85 s | 0,68 s |
| **Chargement complet** (connexions, comptes, imports, stocks, confirmation) | **2,04 s** (2,04 à 2,17 s) | 2,41 s |
| Construction du problème (lecture de la base) | 0,03 s | 0,04 s |
| Matrice de distances (repli haversine) | 0,14 s (0,14 à 0,15 s) | 0,20 s |
| Calcul des tournées (moteur OR-Tools, limite 30 s) | 17,03 s (17,03 à 17,25 s) | 17,28 s |
| Enregistrement du plan | 0,11 s | 0,17 s |
| **Calcul complet** (`run_compute`) | **17,32 s** (17,32 à 17,55 s ; seuil : 60 s) | 17,68 s |
| Lecture du plan complet (`GET /plans/{id}`) | 0,05 s | 0,25 s |

Par l'API réelle et le worker Celery, sur une base vide (`load_demo.py demo_scale --compute`) : tâche de
calcul **17,7 s**, script complet (connexions, comptes, imports, stocks, confirmation, calcul) 21,7 s.

Résultat, identique dans les quatre passages : 32 tournées, 24 camions sur 25, 4 092,8 km, **120 commandes
servies sur 120, 0 violation bloquante, 0 avertissement**, les deux dépôts utilisés. Chaque import comprend
prévisualisation et application.

À l'écran, le plan de `demo_scale` se lit comme les captures `l12-14-plan-30-tournees-carte.png` et
`l12-15-plan-30-tournees-tableau.png` (régénérées le 09/12 sur la vraie API ; plan de `demo_scale` non
rouvert à l'écran ici).

---

## 4. Critères d'acceptation (spec §13)

Tests : `backend/tests/e2e/test_acceptance.py` (un test par critère vérifiable automatiquement).
Suite complète du back-end le 11/12/2026 (`uv run pytest`, tests lents compris) : **826 réussis, 1 ignoré**,
aucun `xfail` (le défaut D8 est corrigé), en 6 min 04 s (branche L15) ; après intégration de L10 le même jour :
**827 réussis, 1 ignoré** (`rclone` absent) ; `uv run ruff check .` sans remarque. (21/11 : 773 tests,
1 `xfail`.)

| # | Critère | Vérifié ici | Reste à vérifier ailleurs | Preuve |
|---|---|---|---|---|
| 1 | Rejeu de la journée A sans violation bloquante, au moins autant de commandes servies | Oui, **sur la journée fabriquée** : 0 violation bloquante, 20 / 20 comme le manuel | Chez OLA : sur la journée A réelle | `test_critere_1_…`, `tests/e2e/test_preuve_ab.py` |
| 2 | Kilométrage calculé inférieur d'au moins `ab_success_threshold_pct` (10 %) | Oui, **sur la journée fabriquée** : 105,9 km contre 125,7 km, gain 15,8 % ; le verdict suit le paramètre | Chez OLA : sur la journée A réelle, avec OSRM | `test_critere_2_…` |
| 3 | Calcul < 60 s sur `demo_scale` et sur les données réelles | Oui sur `demo_scale` (09/12) : 17,3 à 17,6 s pour tout le calcul (`run_compute`), dont 17,0 à 17,3 s de moteur et 0,15 s de matrice ; 17,7 s par l'API et le worker ; sans OSRM | Avec Docker : temps de la matrice OSRM (cache froid) ; chez OLA : données réelles | `test_critere_3_…` (`-m slow`), `tests/e2e/test_echelle.py` |
| 4 | Un dispatcher formé une heure réalise seul import, calcul, déplacement d'un arrêt, publication, panne | La séquence des cinq gestes s'enchaîne de bout en bout avec le seul compte dispatcher (par l'API) ; calcul et publication vérifiés à la souris ; écrans ouverts sur les données du jeu | Chez OLA : l'heure de formation et l'autonomie réelle d'un dispatcher | `test_critere_4_…`, §3 et §6 |
| 5 | RM-01 à RM-20 ont un test automatisé qui passe ; couverture de `planning` ≥ 80 % | Oui : **20 règles sur 20** ont un test `test_RM_xx…` (RM-19 depuis le lot L10) ; couverture de `app/planning` : **93 %** (3 551 instructions, `uv run pytest --cov=app/planning` ; mesure du 21/11, non refaite le 09/12) | — | `test_critere_5_…` |
| 6 | Redémarrage sans perte (`docker compose down && up`), sauvegarde restaurable en moins de 30 min | Non (pas de démon Docker). Scripts de sauvegarde et de restauration exécutés hors Docker : [`EXPLOITATION.md`](EXPLOITATION.md) §12 | Sur une machine avec Docker : redémarrage, restauration chronométrée sur un VPS vierge ([`EXPLOITATION.md`](EXPLOITATION.md) §9 et §12) | — |
| 7 | Aucun fichier Excel lu ailleurs que dans `imports/` | Oui : `backend/app` (contrôle du lot L3) et `scripts/` (les scripts de démonstration écrivent des classeurs, ne lisent que du JSON) | — | `test_critere_7_…` |

---

## 5. Défauts d'intégration

### 5.1 Défauts ouverts

Aucun défaut d'intégration ouvert au 09/12/2026. `backend/tests/e2e/test_defauts_integration.py` reste en place
pour accueillir, en `xfail(strict=True)`, le prochain défaut trouvé : le test décrit le comportement attendu,
échoue tant que le défaut est là, et signale sa correction. Les défauts de l'interface et des scripts trouvés
en rejouant la démonstration sont en §6 et dans [`questions/l15-demo.md`](questions/l15-demo.md).

### 5.2 Défauts corrigés

Les huit défauts trouvés par les scénarios ont été corrigés par leurs lots ; leurs tests, d'abord en `xfail`,
passent et restent comme tests de non-régression (`backend/tests/e2e/test_non_regression.py`). Les scénarios
`test_journee_perturbee.py` repassent en outre par D2, D4 et D6 dans une même journée.

| # | Défaut (lots) | Correction constatée | Test de non-régression |
|---|---|---|---|
| D1 | `demo_scale` avait deux stations d'identifiant `MBA01` : 69 stations au lieu de 70 (L2) | 70 stations aux identifiants distincts ; l'export n'écarte plus rien | `test_demo_scale_a_70_stations_aux_identifiants_distincts` |
| D2 | Une nouvelle version d'un plan publié perdait les chargements enregistrés (L5 × L6) | Le chargement suit la tournée dans la version en vigueur (fiche PDF comprise) | `test_nouvelle_version_d_un_plan_publie_conserve_le_chargement_enregistre` |
| D3 | La publication d'une version écrasait l'avancement saisi entre-temps par Fleet (L5 × L6) | L'état d'exécution est repris de la version précédente à la publication | `test_publication_d_une_version_conserve_l_avancement_saisi_entre_temps` |
| D4 | Les commandes d'un arrêt sauté n'étaient pas replanifiables (L5 × L6) | Un arrêt `skipped` ne compte plus dans le reliquat : le second calcul les reprend (dans la limite des camions encore disponibles, voir J4) | `test_second_calcul_du_jour_reprend_les_commandes_d_un_arret_saute` |
| D5 | « Recalculer en conservant » faisait disparaître ces commandes (L5 × L6) | Elles sont replanifiées ou listées non servies | `test_recalcul_du_plan_publie_reprend_les_commandes_d_un_arret_saute` |
| D6 | RM-08 n'était pas cumulée entre les plans publiés du jour (L5 × L1) | Le stock transmis est le stock saisi moins les volumes des autres plans publiés | `test_RM_08_second_plan_publie_du_jour_respecte_le_stock_restant` |
| D7 | Motif d'indisponibilité d'un chauffeur en anglais (« statut : leave ») (socle) | Libellé français | `test_motif_d_indisponibilite_du_chauffeur_en_francais` |
| D8 | La livraison d'une commande planifiée en partie était refusée (409 `invalid_order_transition`), par exemple après une pénurie traitée par « réduire » (L4 × L5 × L6) | Corrigé par L6 (28/11, fusionné le 05/12) : la livraison partielle est enregistrée, le reliquat sur le volume réellement livré est repris par le calcul suivant (L5) | `test_livraison_d_une_commande_planifiee_en_partie_puis_reprise_du_reliquat` |

Défaut du moteur « un dimanche » (L2, question A6 de L12, corrigé le 05/12) : un dépôt fermé le jour J ajoutait
une livraison fantôme de la dernière commande candidate (36 000 L de gasoil planifiés pour 30 000 L en stock,
RM-08 bloquante dès le calcul). Il ne touchait la démonstration que sur une base partagée avec un dépôt fermé
ce jour-là ; test `test_depot_ferme_ce_jour_sans_livraison_fantome` (voir `docs/PLAN.md` §9).

### 5.3 Constats sans test

- **Plusieurs plans publiés le même jour** (questions L5-8, L5-34, L7-17, L12-18) : corrigé côté back-end.
  Le moteur et les règles tiennent compte des tournées des autres plans publiés du jour (RM-02, RM-11,
  RM-14, RM-08) ; le tableau de bord les agrège (`plans[]`, `plans_total`) ; l'écran Plan les distingue dans
  son sélecteur. C'est ce qui fait que, dans J4, le second calcul ne trouve plus de camion. Vérifié le 09/12
  sur un autre jour (`--day 2027-01-13`) : une commande ajoutée après la publication du premier plan part
  sur LT-403-AC (un des deux camions à qui il restait un chargement), départ 12:05 ; les deux plans sont publiés et
  listés « Plan n° 1 du jour » et « Plan n° 2 du jour », de même dans Chargement et Suivi depuis le 11/12 (E3).
- **Le second plan resté brouillon n'est pas signalé comme tel** : sans version publiée, il n'entre ni dans
  `plans[]` ni dans `pending_drafts` du tableau de bord ; seule la Journée signale la commande (« 1 commande
  urgente en attente »). Comportement voulu par L7 (test `test_journee_perturbee.py`) ; noté pour mémoire
  (question L15-22).
- Deux sessions `pytest` lancées en même temps se marchent dessus (la base `tourneo_test` est recréée au
  début de chaque session) : une seule suite à la fois.

(Retirés le 09/12 : le constat sur le ré-import des commandes reportées, corrigé par L3 — le ré-import est
sans doublon quel que soit le statut ; et `dump.rdb` à la racine du dépôt — `dev_setup.sh` lance désormais
Redis avec `--dir /tmp`.)

---

## 6. Écarts constatés entre l'interface et le pas-à-pas

Relevés le 21/11/2026 en ouvrant chaque écran avec Playwright sur l'API réelle (`VITE_MOCKS=off`), jeu
`demo_douala`, avant le calcul, après la publication, après la journée perturbée et après la comparaison ;
**revérifiés le 09/12/2026** de la même façon (rôles supply, dispatcher et manager ; Journal, Plan,
Chargement, Suivi, Journée, Comparaison), après J4 puis après J5, et pour E3 sur un jour à deux plans publiés.
Aucun écran n'a échoué à s'ouvrir ; aucune requête d'API en erreur ; aucune erreur de console.

| # | Écran | Écart relevé le 21/11 | État au 09/12/2026 | Conséquence pour la démo |
|---|---|---|---|---|
| E1 | Journal des événements | Le rôle `supply` recevait « Accès refusé » sur l'écran Journal, où se trouve **Déclarer une pénurie** (question L13-13). | **Corrigé** : Journal ouvert à tous les rôles en lecture ; avec le compte Supply, le bouton **Déclarer une pénurie** est là (droit `events.shortage.write` réservé à `supply`). | Aucune : la pénurie se déclare à l'écran avec le compte Supply (J4, étape 6). |
| E2 | Plan de tournées | Le sélecteur listait la journée de référence et son rejeu sous « Version 1 · Brouillon », sans leur nature ; avec deux plans publiés le même jour, le second s'ouvrait par défaut. | **Corrigé** (L5 `display_label`, L12) : chaque ligne dit la nature, le rang et le statut (« Plan n° 1 du jour — version 3 · Publié, en vigueur », « Plan n° 2 du jour — version 1 · Brouillon », « Journée de référence — … · Brouillon », « Rejeu du 12/01 — … · Brouillon ») ; le plan publié en vigueur s'ouvre par défaut. | Aucune. |
| E3 | Chargement, Suivi des livraisons | Avec deux plans publiés le même jour, deux lignes « Tournée 1 » se suivaient sans rien qui les distingue, sinon le camion. | **Corrigé (11/12, L15-23)** : quand plusieurs plans sont publiés le même jour, chaque tournée et l'en-tête de la tournée ouverte portent le libellé de son plan, le même que le sélecteur de l'écran Plan (« Plan n° 1 du jour — version 1 · Publié, en vigueur », « Plan n° 2 du jour — version 1 · Publié, en vigueur » ; champ `plan_display_label` de `GET /loadings`). Vu le 09/12 avant correction : « Plan v1 » pour les deux. **Ne se présente pas dans le déroulé** : le second plan de J4 reste brouillon. | Aucune. |
| E4 | Chargement | La tournée d'origine d'une panne (tournée 3) portait la pastille « Écart RM-13 » : son chargement réel était comparé au volume restant après le transfert d'un arrêt. | **Corrigé** : la tournée 3 porte « Chargement saisi, 10 842 L à 15 °C » ; seule la tournée 2 (36 °C) porte « Écart RM-13 », comme le plan et le tableau de bord. | Aucune. |
| E5 | Journal des événements | Les lignes n'affichaient que l'heure : une panne « à 09:30 » le jour J apparaissait au-dessus d'événements saisis à « 13:16 » un autre jour. | **Corrigé dans le Journal (L10, 11/12, question L10-27)** : un événement daté d'un autre jour que le jour J affiche sa date (« 09/12/2026 23:36 ») ; l'API expose l'heure de saisie (`EventOut.created_at`) et le Journal l'affiche à côté de l'heure de l'événement quand elles diffèrent (« 09:30 · saisi le 11/12/2026 à 11:00 », vu le 11/12) ; le fil reste trié sur l'heure de l'événement (la panne du jour J en tête). Le bloc « Derniers événements » de la Journée affiche aussi l'heure de saisie quand elle diffère (« · saisi à 10:05 », depuis le 11/12). | Sans effet quand la démo est datée d'aujourd'hui (`--day $(date +%F)`) ; sinon, montrer la date dans le Journal. |
| E6 | Journée | Après `--ab`, le résumé comptait aussi les 20 commandes de la journée de référence (« 40 commandes … »). | **Corrigé** (L4, 28/11) : après `--ab`, la Journée affiche « 20 commandes » (Confirmée 1, Livrée 17, Reportée 2). | Aucune. |
| E7 | Toutes les cartes | Pas de fond de carte en développement (« Fond de carte non configuré — positions à l'échelle »). | Inchangé (réglage, pas un défaut). | Renseigner `VITE_TILES_URL` pour une démo avec fond de carte. |
| E8 | Comparaison A / B | — (nouveau, 09/12) | **Corrigé (11/12, L15-24)** : la réserve « Comparaison à ressources inégales » (L7, `warnings` / `equal_resources` de `GET /comparison`) s'affiche dans le bandeau du verdict (« Réserve — … », puis chaque ressource manquante avec son motif et son heure), comme dans le PDF. Le verdict lui-même est inchangé : « OBJECTIF ATTEINT » reste fondé sur le seul kilométrage (question L15-25). | J5 sur un jour sans panne reste conseillé (L15-25) ; après J4, la réserve est à l'écran. |

Non revérifié à la souris le 09/12 (écrans ouverts et lus, gestes non rejoués) : glisser-déposer d'un arrêt,
verrouillage, saisie d'un chargement et d'une livraison, assistant de réaffectation, import d'un fichier,
import de la journée de référence et rejeu. Ces gestes sont couverts par les parcours Playwright des lots
d'interface (`frontend/e2e/`), dont seuls les parcours de captures L12 (`l12-shots`) ont été relancés le 09/12
(verts, voir §7). Vérifiés à la souris le 21/11 : connexion des cinq rôles, **Calculer le plan**, **Publier**
et sa confirmation, onglet **Suivi de la journée B**.

---

## 7. Limites connues

- **Pas d'OSRM** dans cet environnement : toutes les distances sont à vol d'oiseau × 1,3, tous les plans
  sont « approximatifs ». Les kilomètres et le gain A/B changeront avec OSRM ; le temps de calcul de la
  matrice aussi (critère 3).
- **Pas de Docker** : `docker compose up`, le redémarrage sans perte et la restauration (critère 6) ne sont
  pas vérifiés ici ([`EXPLOITATION.md`](EXPLOITATION.md) §12). La tâche Celery réelle l'a été en local
  (API + worker + Redis), pas dans les tests automatisés, qui exécutent `service.run_compute` avec la
  session du test.
- **Journée A fabriquée** : heuristique naïve sur `demo_douala`. Les critères 1 et 2 restent à prouver sur
  la journée réelle d'OLA.
- **Second plan du jour** : il tient compte des tournées déjà publiées (camions, chauffeurs, chargements
  du jour, stock restant) et, une fois publié, apparaît au tableau de bord. Dans la journée perturbée de
  `demo_douala`, la flotte n'a plus de chargement disponible : la commande de l'arrêt sauté reste non
  servie (récit de J4, en attente de la décision du responsable).
- **J5 après J4 le même jour** compare sous pénurie et sans le camion en panne : faire J5 sur un jour sans incident (voir J5).
- **Chauffeur indisponible** (F6.2) : couvert par les tests du lot L10, pas rejoué dans les scénarios de
  bout en bout ni dans `run_day.py`.
- **Données complétées** : cuves, régions, numéros de permis, transporteurs des jeux sont fabriqués par
  l'export (voir [`questions/l15-demo.md`](questions/l15-demo.md)) ; les contacts des stations sont vides.
- `run_day.py` reprend un plan publié dont il reste des tournées à faire, mais une journée entièrement
  déroulée ne se rejoue pas (base vide ou `--day` différent) ; l'arrêt qu'il déplace et la tournée qu'il
  met en panne dépendent du plan calculé.
- Les captures de `frontend/docs/captures/` viennent soit de données simulées (`pnpm captures`), soit
  de jeux d'essai créés par les parcours sur la vraie API (stations et camions préfixés `ZL12`, `L11`…) :
  mêmes écrans, autres chiffres. Les captures `l12-*` ont été **régénérées le 09/12/2026**
  (`L12_CAPTURES=1 pnpm exec playwright test --project=e2e --trace off l12-shots`) : celles du 28/11
  montraient l'ancien libellé du plan (« Plan du jour · Version 1 ») d'avant `display_label`. Les autres
  captures citées n'ont pas été régénérées ; leurs libellés cités dans ce document n'ont pas changé, mais
  elles n'ont pas toutes été rouvertes une à une.

## 8. Scénarios multi-jours

Addendum V2, §6 (RJ-06). Section posée par le lot V5, complétée à l'intégration V2 du 11/12/2026 (lots V1
à V6 branchés, branche `claude/tourneo-v2-integration`).

### 8.1 L'enchaîneur de journées

`scripts/demo/run_days.py` rejoue **N jours consécutifs** sur un jeu (`demo_douala` par défaut) par l'API
réelle, comme `run_day.py`, avec les comptes de démonstration. Il faut une base vide, l'API et un worker
Celery (ou `TOURNEO_CELERY_ALWAYS_EAGER=true` côté API).

```bash
cd backend
uv run python ../scripts/demo/run_days.py                                    # scénario intégré, trois jours
uv run python ../scripts/demo/run_days.py ../scripts/demo/scenarios/trois_jours.yaml
uv run python ../scripts/demo/run_days.py --days 5 --start 2027-01-12 --json /tmp/rapport.json
```

Chaque journée : commandes du jeu importées pour la date et confirmées, stocks du jour, affectations
(celle d'un camion indisponible est sautée) → **reprise des commandes à replanifier** des jours précédents
(`GET /orders/to-replan`, `POST /orders/replan`, RJ-04) → incidents du matin → calcul et publication →
pénurie éventuelle → exécution des tournées (panne, arrêt sauté) → incidents du soir → **rapport du jour**
(commandes reprises, plan, camions utilisés, non servies, volumes livrés, statuts des commandes,
ressources indisponibles avec leur motif, incidents faits ou sautés, RS-06).

Le scénario est un fichier YAML ou JSON (exemple versionné : `scripts/demo/scenarios/trois_jours.yaml`,
identique au scénario intégré) : jeu, premier jour, nombre de jours, mode de reprise (`all`, `urgent`,
`none`) et, jour par jour, les incidents. Liste des incidents et de leurs paramètres : en-tête de
`run_days.py`.

| Incident | Effet |
|---|---|
| `truck_unavailable`, `driver_unavailable` | période d'indisponibilité RJ-02 (`POST /availability/periods`) |
| `postpone_orders` | report RM-15 de commandes du jour, reprises le lendemain |
| `shortage` | pénurie F6.3 déclarée par Supply (inventaire du déplaçable), traitée par un report |
| `breakdown` `reload_at_depot` | panne RP-01 (remplaçant éligible) ; indisponibilité jusqu'à la remise en service RP-06 ; produit resté à bord en transit jusqu'à son issue (RS-12) |
| `breakdown` `transfer_on_site` | RP-02 : camion de transbordement choisi par l'assistant (`GET /events/breakdown-options`), tournée sans passage au dépôt (pas de bon de chargement) |
| `breakdown` `repair_on_site` | RP-03 : dépannage sur place (délai par défaut 90 min, `params.repair_delay_min`), la tournée reprend ; ni période ni remise en service |
| `breakdown` `loss` | RP-04 : perte du produit à bord (motif par défaut, `params.loss_reason`), arrêts restants à replanifier |
| `skip_last_stop` | arrêt sauté, commandes reprises le lendemain |
| `count_variance` | inventaire avec écart RS-02 (`POST /stock/counts`), constaté à 05:05 |
| `receipt` | réception prévue (RS-03) puis confirmée le soir avec retard |
| `keep_on_board` | produit à bord non soldé gardé pour la nuit (RS-11), lu au soir du jour simulé |

Une option de panne impossible (aucun camion de transbordement éligible…) est traitée par le
rechargement au dépôt, et le rapport le dit. L'invariant RS-06 (`stock.conservation_gap`, écart nul pour
chaque produit) est vérifié après chaque étape de chaque journée. En ligne de commande, le contrôle ouvre
une session sur la base de l'API (même machine) ; `--no-conservation` le désactive.

**Dates simulées.** Les jeux sont datés (12/01/2027 pour `demo_douala`). Les saisies du script sont donc
datées au jour simulé, pas à l'heure réelle : stock du matin constaté à 05:00, pénurie 15 min avant la
première arrivée au dépôt, produit à bord lu à 20:00. Une saisie datée de l'heure réelle précéderait les
chargements des jours simulés, qui seraient déduits deux fois du déplaçable.

### 8.2 Ce que montre le scénario intégré (`trois_jours.yaml`)

Relevé du 11/12/2026, base vide, API réelle (`TOURNEO_CELERY_ALWAYS_EAGER=true`) :

```bash
cd backend && uv run python ../scripts/demo/run_days.py --base-url http://localhost:8000
```

- **Jour 1** (12/01) : deux commandes reportées le matin ; CE-404-AD tombe en panne après son premier
  arrêt (rechargement au dépôt sur un remplaçant, version 2 publiée) ; dernier arrêt sauté. 6 tournées,
  84 000 L livrés. RS-06 respecté à chaque étape.
- **Jour 2** (13/01) : CE-404-AD **encore indisponible** (« Panne … (sans fin connue) ») — la panne ne se
  limite plus au jour où elle survient (RP-06, RJ-02). Les reports et l'arrêt sauté sont proposés « à
  replanifier » avec leur date d'origine et repris. Un chauffeur en congé. Inventaire SUPER avec un écart
  de −300 L (RS-02), alerte au tableau de bord si l'écart dépasse le seuil. Réception de gasoil prévue à
  14:00, confirmée 90 min plus tard. Pénurie de gasoil après publication : le déplaçable tombe de 64 000 L
  à 32 000 L pour 37 000 L encore à charger — une seule tournée est touchée (5 000 L manquants), traitée
  par un report. 6 tournées, 93 740 L livrés. RS-06 respecté.
- **Jour 3** (14/01) : CE-404-AD remis en service le matin et de nouveau utilisé ; le chauffeur aussi.
  7 tournées, 122 260 L livrés, aucune non servie. RS-06 respecté.

### 8.3 Scénario des pannes (quatre jours, `tests/e2e/test_multi_jours_pannes.py`)

- **Jour 1** : panne de LT-403-AC, **transbordement sur place** (RP-02) vers CE-404-AD : mouvements
  `transfer` compartiment par compartiment, tournée de remplacement partie du lieu de la panne, sans bon
  de chargement, avec la durée de transbordement.
- **Jour 2** : nouvelle panne, **perte** du produit à bord (RP-04) : mouvement `loss`, arrêts restants
  à replanifier.
- **Jour 3** : panne avec **rechargement au dépôt** (RP-01) ; le soir, le produit resté dans le camion en
  panne est **gardé à bord** pour la nuit (RS-11).
- **Jour 4** : le produit gardé est une donnée du moteur (RJ-03), qui l'écoule **en priorité** (décision
  V2I-1) : le camion le livre par une tournée sans chargement au dépôt. La priorité n'est pas une
  obligation : décocher « Écouler en priorité le produit resté à bord » au calcul (écran Journée ou
  « Recalculer en conservant ») rend le choix au seul coût.

Chaque jour : RS-06 respecté après la préparation, le matin, la publication, l'exécution et le soir.

### 8.4 À l'écran

Les mêmes faits se lisent dans Disponibilité (périodes, motif, fin prévue ; stocks : déplaçable, en
transit, réel, mouvements, inventaires, réceptions), dans l'assistant de panne (quatre options et leurs
conséquences), dans l'issue du produit à bord, au tableau de bord (produit non soldé, écart d'inventaire,
réception en retard), dans Commandes (à replanifier, date d'origine, ancienneté) et dans la Journée de
chaque date. Captures (lot V6, faites sur doublures avant intégration) : `frontend/docs/captures/v6-*.png`.

### 8.5 Limites connues

- Le stock du jeu est **ressaisi chaque matin** par le script (« couples non renseignés » du jour) : c'est
  un réapprovisionnement implicite, pas le stock continu de RJ-01. Pour une démonstration de stock
  continu, saisir l'inventaire du premier jour seulement et passer par des réceptions.
- Une tournée sans chargement au dépôt replanifiée (recontrôle, nouvelle version) ne garde que ses arrêts
  à faire, recalculés depuis son point de départ (convention V4) ; pour une tournée RJ-03 en cours, les
  heures prévues des arrêts restants peuvent donc être recalculées depuis la position du matin.
