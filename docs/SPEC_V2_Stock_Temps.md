# Tournéo — Addendum V2 : stock dans le temps, produit en transit, pannes, multi-jours

Décisions du responsable du projet du 11/12/2026 (réponse à la question L10-26). Cet addendum **étend le
périmètre** de `SPEC_MVP_Tourneo.md` : là où les deux documents diffèrent, l'addendum l'emporte. Il lève en
particulier, pour le stock et la durée, deux exclusions de la section 4 de la spec : la réconciliation de stock
(écarts d'inventaire, pertes) et la limitation à une journée isolée. Le reste de la section 4 reste exclu.

Identifiants des règles : `RM-08` est **remplacée** par sa version V2 ; les nouvelles règles sont numérotées
`RS-xx` (stock), `RP-xx` (pannes) et `RJ-xx` (multi-jours). Chaque règle a un test qui la cite.

## 1. Trois stocks

Pour chaque produit, à tout instant `t` (UTC, affiché Africa/Douala) :

| Notion | Où | Définition |
|---|---|---|
| **Stock déplaçable** | par (dépôt, produit) | Ce qu'on peut encore charger au dépôt. = dernier inventaire Supply ≤ `t` − chargements depuis cet inventaire + réceptions et retours en cuve depuis cet inventaire. |
| **Stock en transit** | par (camion, compartiment, produit) | Produit chargé, pas encore livré ni clos (retour, transbordement, perte). Il suit le camion, y compris en panne et d'un jour à l'autre. Chaque litre en transit garde son **dépôt d'origine** (celui du chargement). |
| **Stock réel** | par (dépôt d'origine, produit), et total par produit | = déplaçable + en transit rattaché à ce dépôt. **Affiché, aucune règle ne le contrôle.** |

- **RS-01** — Une saisie de Supply est un **inventaire du stock déplaçable au moment constaté** (`occurred_at`, par
  défaut l'heure de saisie). Elle ne compte jamais le produit déjà chargé. Saisir plusieurs fois par jour est permis.
- **RS-02** — Un inventaire fixe le déplaçable ; l'**écart d'inventaire** = valeur saisie − déplaçable calculé
  juste avant. Il est enregistré avec l'inventaire, affiché, jamais bloquant (réconciliation, autrefois §4).
  Sans inventaire antérieur, pas d'écart (premier inventaire).
- **RS-03** — Une **réception** au dépôt (réapprovisionnement) augmente le déplaçable. Elle peut être saisie à
  l'avance (date et heure prévues) : elle compte alors dans les projections à partir de cette heure, et devient
  « réalisée » quand Supply la confirme (avec le volume réel). Une réception prévue non confirmée ne compte que
  dans les projections, pas dans le déplaçable constaté.
- **RS-04** — Unité : **litres observés** partout dans les mouvements (valeur par défaut, question Q3 toujours
  ouverte). Un chargement sort du dépôt son volume observé (`loading_lines.observed_l`) ; le volume à 15 °C reste
  stocké et affiché à titre d'information. L'effet de température apparaît dans les écarts d'inventaire.
- **RS-05** — Les mouvements sont **immuables** : une erreur se corrige par un mouvement d'annulation (référence au
  mouvement annulé) puis un nouveau mouvement. Le journal d'audit les couvre.
- **RS-06** — **Conservation** : pour chaque produit et à tout instant, Σ inventaires initiaux + Σ réceptions
  réalisées + Σ écarts d'inventaire − Σ livraisons − Σ pertes = Σ déplaçable + Σ en transit. Un test vérifie cet
  invariant sur tous les scénarios multi-jours.

## 2. Mouvements de stock

Un mouvement = (`occurred_at`, produit, volume > 0, origine, destination, nature, références). Origine et
destination ∈ {dépôt, compartiment d'un camion, station, extérieur}.

| Nature | Origine → destination | Créé par |
|---|---|---|
| `count` (inventaire) | — (fixe le déplaçable du dépôt) | Supply (écran Disponibilité, import) |
| `receipt` (réception) | extérieur → dépôt | Supply ; `planned` puis `done` |
| `loading` (chargement) | dépôt → compartiment | saisie du bon de chargement (lot chargement) |
| `delivery` (livraison) | compartiment → station | saisie de la livraison d'un arrêt |
| `return` (retour en cuve) | compartiment → dépôt | issue du produit à bord (§4) |
| `transfer` (transbordement) | compartiment → compartiment d'un autre camion | issue du produit à bord / panne |
| `loss` (perte) | compartiment → extérieur | issue du produit à bord / panne ; motif obligatoire |
| `adjustment` (correction) | annule un mouvement (RS-05) | dispatcher, Supply, admin ; motif obligatoire |

## 3. Règles de planification sur le déplaçable

- **RM-08 (V2)** — Pour un plan et pour (dépôt, produit) : Σ volumes planifiés **pas encore chargés** du plan
  (tournées `planned`, `at_depot`) + Σ volumes pas encore chargés des **autres plans publiés** qui chargent à ce
  dépôt pour ce produit avant ou pendant la même période ≤ **déplaçable projeté** au moment de ces chargements.
  Les tournées déjà chargées ne comptent plus : leur volume a déjà quitté le déplaçable. Sans inventaire :
  avertissement « stock non renseigné » (inchangé). Bloquant sinon.
- **RS-07 — Déplaçable projeté** à l'instant `t` = déplaçable constaté maintenant + réceptions prévues avant `t` −
  chargements planifiés (plans publiés, toutes dates) avant `t` et pas encore réalisés. Pour une date future, c'est
  ce que le moteur et RM-08 utilisent.
- **RS-08 — Alerte de pénurie (F6.3 V2)** : même calcul que RM-08 (une seule fonction partagée). Une saisie
  d'inventaire n'est jamais refusée parce qu'elle est inférieure à ce qui est déjà chargé (le chargé n'en fait plus
  partie, RS-01) ; elle déclenche l'alerte si le déplaçable ne couvre plus les chargements prévus.
- **RS-09** — Le moteur reçoit, par (dépôt, produit), le déplaçable projeté disponible pour le plan calculé
  (déduction faite des chargements prévus des autres plans publiés), et, par camion, le **produit déjà à bord**
  (§5).

## 4. Produit à bord non soldé

- **RS-10** — Une tournée terminée (ou interrompue) dont des compartiments contiennent encore du produit (chargé
  − livré > 0, en litres observés) a du **produit à bord non soldé**. Cas typiques : livraison partielle sous le
  seuil, arrêt sauté, panne.
- **RS-11** — Le dispatcher choisit l'**issue**, par compartiment ou en bloc : **retour en cuve** (dans un dépôt,
  pas forcément celui d'origine ; mouvement `return`), **transbordement** (vers un compartiment compatible d'un
  autre camion, RM-05/06/07 ; mouvement `transfer`), **perte** (motif ; mouvement `loss`), ou **garder à bord**
  (le produit reste en transit sur le camion et pourra être livré par une tournée suivante, §5).
- **RS-12** — Tant qu'aucune issue n'est choisie, le produit reste en transit : l'écran le signale (Journée,
  Suivi, Disponibilité) par une alerte « produit à bord non soldé » jusqu'à son issue, y compris les jours suivants.

## 5. Pannes (F6.1 V2)

À la déclaration d'une panne, le dispatcher choisit l'une des quatre options (l'assistant propose les quatre,
avec leurs conséquences calculées) :

| Option | Effet sur les tournées | Effet sur le produit à bord |
|---|---|---|
| **RP-01 Rechargement au dépôt** (comportement actuel) | Les arrêts non livrés passent sur une tournée de remplacement qui charge au dépôt (RM-19). | Reste en transit sur le camion en panne (RS-12) jusqu'à son issue. |
| **RP-02 Transbordement sur place** | Un camion de remplacement se rend au lieu de la panne, reçoit le produit (`transfer`), puis livre les arrêts restants **sans passer au dépôt**. | Transféré ; seuls les compartiments compatibles (RM-05/06/07) ; le reste suit RP-01 ou RS-11. |
| **RP-03 Dépannage** | Le camion est réparé sur place après un délai estimé saisi ; la **même tournée reprend**, horaires décalés et recontrôlés (fenêtres RM-10, durée RM-11). | Reste à bord et sera livré. |
| **RP-04 Perte** | Les arrêts non livrés repassent `confirmed` (reliquat, à replanifier). | Déclaré perdu (`loss`, motif). |

- **RP-05** — Le lieu de la panne (coordonnées GPS saisies, ou à défaut la position estimée entre deux arrêts) sert
  de point de départ pour RP-02 et RP-03. Durée de transbordement : paramètre `transfer_time_min` (table
  `settings`). Délai de dépannage : saisi à la déclaration, modifiable.
- **RP-06** — Un camion en panne est **indisponible jusqu'à sa remise en service** déclarée (date et heure), pas
  seulement pour la journée : il ne revient pas affectable le lendemain tout seul (lève la question L10-3).

## 6. Multi-jours (levée du verrou de la période)

Le prototype gère une **suite de journées** : ce qui se passe un jour pèse sur les suivants.

- **RJ-01** — Stock : le déplaçable, le transit et les réceptions prévues se reportent d'un jour à l'autre
  (§1–§3). Un plan d'une date future est contrôlé sur le déplaçable projeté (RS-07).
- **RJ-02** — Ressources : une indisponibilité a un début et une fin (éventuellement ouverte) ; le statut d'un jour
  en découle. Panne (RP-06), congé, maintenance passent par là.
- **RJ-03** — Produit à bord en début de journée : un camion qui commence J avec du produit en transit peut le
  livrer lors de sa première tournée (compartiments déjà pleins, chargement complémentaire possible dans les autres
  compartiments), au départ de sa position connue (dépôt de rattachement par défaut).
- **RJ-04** — Commandes : une commande non servie, reportée ou au reliquat non livré reste à servir. Elle apparaît
  dans les jours suivants comme « à replanifier » avec sa date d'origine et son ancienneté ; le dispatcher la
  confirme sur une nouvelle date (en lot possible). Une commande urgente reportée garde sa priorité.
- **RJ-05** — Les écrans naviguent dans le temps (jour précédent / suivant, plage de jours) et montrent, pour une
  date future, les projections (stock, ressources, commandes à replanifier).
- **RJ-06** — Scénarios : un enchaîneur de journées (`scripts/demo/run_days.py`) rejoue N jours consécutifs avec
  incidents (pénurie, réception tardive, panne avec chacune des quatre options, produit gardé à bord la nuit,
  écart d'inventaire), vérifie RS-06 à chaque étape et sert de base aux tests de bout en bout multi-jours.

## 7. Ce qui ne change pas

Le reste de la spec MVP s'applique, en particulier : compartiments mono-produit (RM-07), publication et versions
(F5), un chargement par tournée **sauf** RP-02 (tournée sans chargement au dépôt) et RJ-03 (chargement
complémentaire). La section 4 de la spec reste exclue, sauf les deux points levés en tête de cet addendum.
