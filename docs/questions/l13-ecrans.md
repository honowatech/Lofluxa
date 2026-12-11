# Questions du lot L13 — Écrans Chargement, Suivi des livraisons, Journal des événements

Zones d'ombre rencontrées, valeur par défaut adoptée en attendant la réponse. Aucune ne bloque.

## Écran 7 — Chargement

| # | Question | Choix fait |
|---|---|---|
| L13-1 | Qui écrit sur l'écran Chargement ? L'API ouvre `POST /trips/{id}/loading` et `PUT /trips/{id}/status` à `fleet` et `dispatcher`, mais `CAPABILITIES["loading.write"]` (socle, `lib/auth/roles.ts`) ne cite que `fleet`. | L'écran ouvre l'écriture à `fleet`, `dispatcher` et `admin` (`useCan("loading.write")` ou rôle `dispatcher`). À aligner dans `roles.ts` à l'intégration. |
| L13-2 | RM-13 en direct : un compartiment planifié mais pas encore saisi doit-il déjà alerter ? | Aucun avertissement tant que rien n'est saisi ; dès la première ligne, les compartiments non saisis sont annoncés « non chargé (−100 %) », comme le serveur les comptera (L6-2). |
| L13-3 | Précision d'affichage du volume à 15 °C. | Centième de litre dans le formulaire (précision enregistrée, L6-1), litre entier dans les listes. |
| L13-4 | L6-4 (volumes planifiés en litres observés comparés à un volume à 15 °C) : à 24–30 °C, la seule correction de température consomme 1,1 à 1,8 % de la tolérance de 2 %. Sur le jeu d'essai, un chargement strictement conforme au plan frôle l'avertissement, et un écart de 1 % au compteur le déclenche. | Rien de corrigé côté écran (règle appliquée telle quelle). À trancher avec OLA avant la journée B, sinon presque toutes les tournées porteront un RM-13. |
| L13-5 | Envoi de la fiche : destinataires proposés. | Une case par station de la tournée (adresse du gérant, `stations.contact_email`), cochée par défaut, plus un champ d'adresses libres ; l'écran envoie toujours la liste explicite. Les stations sans adresse sont signalées avant et après l'envoi. |
| L13-6 | Heure de départ réelle au passage à « En cours ». | Champ facultatif ; vide = heure du serveur (L6-18). Les heures saisies sont des heures locales du **jour du plan**. |
| L13-7 | Deux plans publiés le même jour (plan initial + plan des reliquats, L5-7) : deux « Tournée 1 ». | Résolu : `GET /loadings` renvoie `plan_display_label` et `plan_is_current` (11/12, écart E3 / L15-23 : `plan_version` seul donnait « Plan v1 » aux deux plans) ; les écrans 7 et 8 affichent « Plan n° 1 du jour — version 1 · Publié, en vigueur » sur chaque tournée et dans l'en-tête de la tournée ouverte dès que plusieurs plans publiés coexistent. |
| L13-7b | Décomposition de l'écart RM-13 (température / volume chargé). | Affichée par compartiment et au total, en direct (même convention que le serveur : écart = [15 °C − observé] + [observé − planifié]) puis avec les valeurs et la phrase `gap_explanation` du serveur après enregistrement. Répond en pratique à L13-4 : l'agent voit quelle part de l'écart vient de la température. |

## Écran 8 — Suivi des livraisons

| # | Question | Choix fait |
|---|---|---|
| L13-8 | « Retard par rapport à l'heure prévue » : quelle référence, quel seuil ? | Écart arrivée réelle − arrivée prévue de l'arrêt ; pour la tournée, écart du dernier arrêt atteint (à défaut, du départ du dépôt ; du retour une fois terminée). Aucun seuil : tout retard ≥ 1 min est affiché en orange, l'avance ou l'heure exacte en vert. |
| L13-9 | Volume livré proposé par défaut. | Le volume planifié de la commande (cas courant), modifiable. Un volume à 0 est accepté avec la mention « la commande repart à replanifier » (L6-16). |
| L13-10 | Heure d'arrivée d'un arrêt sauté. | Facultative (l'API l'accepte vide) ; motif obligatoire. |
| L13-11 | Kilomètres réels à la clôture. | Saisis en kilomètres (une décimale possible), envoyés en mètres ; facultatifs comme côté API. Confirmation avant clôture car elle n'est pas réversible (L6-12). |
| L13-12 | Source des données : aucune route ne liste les arrêts d'une tournée hors du plan complet. | `GET /loadings?day=` pour les tournées, `GET /plans/{plan_id}` (un appel par plan publié du jour) pour les arrêts. |

## Écran 6 — Journal des événements (aligné sur les routes réelles du lot L10)

Les types viennent de `api.gen.ts` (`EventOut`, `EventResultOut`, `ReplacementOptionsOut`, `ShortageOut`, `ResolveOut`) ;
tous les appels sont dans `frontend/src/features/events/api.ts`.

| # | Question | Choix fait |
|---|---|---|
| L13-13 | F6.3 attribue la déclaration d'une pénurie à Supply (`POST /events/product-shortage` : `supply`, `admin`), mais `supply` ne voit pas l'écran Journal (`SCREEN_ROLES.events` du socle). | Le bouton « Déclarer une pénurie » n'apparaît que pour `supply` et `admin` ; tant que `roles.ts` n'ouvre pas l'écran à Supply, seule l'administration peut déclarer par l'écran. À trancher : ouvrir le Journal à Supply, ou placer la déclaration dans l'écran Disponibilité. |
| L13-14 | Pénurie : `day` est facultatif côté API (défaut : aujourd'hui). | L'écran envoie toujours le jour J affiché. `new_available_l` est présenté comme le stock **total** du jour. |
| L13-15 | Traitement d'une pénurie : « réduire » et « reporter » acceptent un détail par commande. | L'écran s'en tient aux valeurs par défaut du serveur (réduction proportionnelle, report de toutes les commandes du produit) ; « changer de dépôt » propose les `alternative_depots` en signalant s'ils suffisent. Faut-il une saisie par commande ? |
| L13-16 | Champs facultatifs des réaffectations (`occurred_at`, `reason`, `publish`). | Motif et heure de l'incident proposés (les remplaçants sont évalués à cette heure) ; `publish` jamais envoyé (comportement par défaut du serveur : publication si aucune violation bloquante). |
| L13-17 | Panne de camion : chauffeur de remplacement. | Chauffeur proposé par le serveur retenu par défaut ; obligatoire si `driver_required`. Les chauffeurs sont réévalués pour le camion choisi (`replacement_truck_id`). |
| L13-18 | Nouvelle version restée en brouillon (violations bloquantes) après une réaffectation. | Signalée dans l'assistant avec ses violations et un lien vers le plan ; le lien « Ouvrir son chargement » de la tournée de remplacement n'est proposé qu'une fois la version publiée (un brouillon n'apparaît pas dans `GET /loadings`). |
| L13-19 | Liens du journal vers les autres écrans. | `/suivi?trip=<id>`, `/chargement?trip=<id>` (lus par les écrans 7 et 8 de ce lot) et `/plan?plan=<id>` (à confirmer avec le lot Plan). |

## Constats sur l'API et le socle (non modifiés)

- **`POST /imports/{kind}/preview` puis `POST /imports/{batch_id}/apply` immédiat** : constaté une fois un 404
  « Lot d'import introuvable » sur l'`apply` envoyé aussitôt après un `preview` 201 (script `e2e/l13-seed.ts`,
  import `depots`). Attendu : lot visible dès la réponse du `preview`. Non reproduit à la demande ; le script réessaie.
- **Fichier modèle `data/templates/orders.xlsx`** : lignes datées du 12/01/2027 ; l'import avec un autre `day` est
  rejeté (« La date ne correspond pas à la journée importée »). Le script de mise en données crée donc ses commandes
  par `POST /orders`. Les fichiers modèles ne contiennent que 2 stations, 2 camions (dont 1 en maintenance) et
  2 chauffeurs (dont 1 au repos) : trop peu pour une démonstration, le script ajoute 8 stations, 4 camions, 4 chauffeurs.
- **`/auth/login` limité à 10 par minute et par adresse** : un enchaînement de parcours e2e peut l'atteindre ;
  le script de mise en données ne se connecte qu'une fois.
- **Socle, démarrage de session** (`lib/auth/session.ts`, `bootstrap`) : si le `GET /me` initial est interrompu
  (rechargement ou navigation pendant le chargement), les jetons sont effacés et l'utilisateur renvoyé à la
  connexion. Attendu : n'effacer les jetons que sur un refus d'authentification, pas sur une erreur réseau.
- **`GET /stops/{id}`** : pas de lecture unitaire d'un arrêt ; `StopOut` du plan ne porte pas `contact_email`
  (l'écran 7 lit `/stations` pour proposer les destinataires).
- **Corrigés depuis par le back-end** (constats du premier rendu) : `resolve` avec `reduce` dans n'importe quel ordre de
  tournées ; `occurred_at` accepté par `product-shortage` et `resolve` (proposé dans les formulaires) ; clôture sans
  heure de retour sur une journée datée dans le futur ; libellé de plan dans `GET /loadings`.
- **Toujours ouverts côté socle** : `loading.write` limité à `fleet` et écran Journal invisible pour `supply` dans
  `lib/auth/roles.ts` (contournement conservé à l'écran 7 ; pénurie déclarée en `admin` dans le parcours e2e).
- **Jeu de données des parcours** : tout ce que `e2e/l13-seed.ts` crée est préfixé `L13` (stations `L13-…`, camions
  `L13 …`, permis `L13-…`, noms suffixés « (L13) ») et le script est rejouable sur une base remplie par d'autres lots.

## Reprise (semaine du 28/11) — choix et constats ajoutés

| # | Question | Choix fait |
|---|---|---|
| L13-20 | Enchaînement d'une panne sur les autres tournées du camion : le serveur ne publie pas de lui-même un brouillon déjà existant. | Pour la suite d'un même incident, l'assistant envoie `publish: true`, uniquement si le brouillon est né de l'étape précédente (`version_created`) : la version est publiée dès qu'elle n'a plus de violation bloquante. À confirmer avec le lot L10. |
| L13-21 | Livraison partielle (défaut D8 en cours de correction) : comment reconnaître une commande livrée en partie ? | D'après la réponse de l'API seulement : un volume livré > 0 sur une commande dont le statut n'est pas « livrée » → mention « Livrée en partie : reliquat à replanifier ». **Vérifié contre la vraie API le 11/12** (`l13-execution.e2e.ts`) : livraison à 90 % du volume (sous le seuil de 98 % de L6), commande repassée `confirmed`, `remaining_l` = demandé − livré, mention affichée et conservée après rechargement. **Écart trouvé et corrigé** : la notification « Commande livrée en partie : reliquat à replanifier. » (et la confirmation d'enregistrement) n'apparaissait pas, car les rappels de `mutate` ne sont pas appelés quand la carte est remontée pendant le rechargement ; `StopCard` utilise `mutateAsync`. Invisible sur doublure. |
| L13-22 | Journal, écart E5 : heure de l'événement et heure de saisie. | La date est affichée avec l'heure quand l'événement n'est pas daté du jour J. `EventOut` n'expose pas d'heure de saisie (`created_at`) : la distinction événement / saisie reste impossible côté écran, et l'ordre du fil mélange toujours les deux. **Résolu par L10 (11/12, L10-27)** : `created_at` exposé, fil trié sur l'heure de l'événement, « 08:10 · saisi à 09:05 » quand elles diffèrent. |

- **`POST /events/product-shortage` après une panne** : le gasoil déjà chargé sur la tournée d'origine n'est plus compté
  (« Déjà chargé 0 L », un stock de 1 L est accepté). Attendu : refus `stock_below_loaded`. Peut être voulu
  (rechargement au dépôt, question L10-1) : à trancher. **Corrigé par L10 (11/12, L10-26)** : valeur prudente,
  le produit chargé sur la tournée d'origine reste compté ; refus `stock_below_loaded`.
- **Jeu d'essai des parcours** : `e2e/l13-seed.ts` n'utilise plus que les ressources du lot (deux dépôts `L13-DEPOT-A/B`,
  stations, camions, chauffeurs) ; les dépôts, camions et chauffeurs des autres lots sont neutralisés pour le seul jour
  du parcours (stock à 0, indisponibilité du jour). Le parcours des événements crée un camion de réserve `L13 777 EV`.
- **Catalogue** : adoptés `Steps`, `SegmentedProgress`, `FilterChip`, `formatSigned`, `formatSignedPercent`,
  `Notice tone="success"`. Gardés localement : la pastille de type d'événement (`StatusBadge kind="event"` n'a pas
  d'icône) et la carte radio de l'assistant (pas d'équivalent).
