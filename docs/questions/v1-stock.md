# Questions du lot V1 — Stock (addendum V2)

Zones d'ombre rencontrées, valeur par défaut adoptée en attendant la réponse d'OLA. Aucune ne bloque.

## Registre et reprise

| # | Question | Valeur adoptée |
|---|---|---|
| V1-1 | Une saisie effacée (`available_l` nul, retour à « non renseigné ») a-t-elle un équivalent au registre ? | Non : aucun mouvement. Le déplaçable reste celui du dernier inventaire ; seule la grille `daily_depot_stocks` affiche « non renseigné ». La reprise de l'existant ignore aussi ces effacements. |
| V1-2 | Les saisies reprises de `daily_depot_stocks` portent-elles un écart d'inventaire ? | Non (`variance_l` nul) : les chargements d'avant la V2 ne sont pas au registre, un écart calculé entre deux saisies reprises serait faux. Le rejeu (RS-06) recalcule malgré tout l'écart implicite pour la conservation. |
| V1-3 | `PUT /availability/depot-stocks` avec une valeur identique à la dernière saisie du jour : nouvel inventaire ? | Non (comportement inchangé : pas de ligne d'historique, donc pas d'inventaire) : l'écran enregistre la grille entière, des inventaires fantômes fausseraient les écarts. Un recomptage à valeur identique se saisit par `POST /stock/counts`. |
| V1-4 | Un volume livré supérieur au produit à bord (L6-15 : jamais refusé) : que sort-on du transit ? | Ce qui est à bord seulement ; la part non couverte est notée dans `refs.uncovered_l` du dernier mouvement de la livraison. Effet de température probable (Q3) : il réapparaît dans l'écart d'inventaire suivant. |
| V1-5 | La saisie d'une livraison ne dit pas de quel compartiment sort le produit. | Prélèvement dans les compartiments du camion qui portent ce produit, par ordre de position, puis lots les plus anciens d'abord (premier entré, premier sorti) pour le dépôt d'origine. |
| V1-6 | Heure d'un chargement et d'une livraison au registre. | Chargement : fin, à défaut début, à défaut arrivée au dépôt, à défaut départ prévu de la tournée, à défaut maintenant. Livraison : arrivée réelle à la station. |
| V1-7 | Une annulation (RS-05) vaut-elle depuis l'origine ou à partir de son heure ? | Depuis l'origine : le mouvement annulé ne compte plus du tout (c'était une erreur) ; le mouvement `adjustment` est horodaté au moment de la correction. Annulation refusée (409, RS-06) si elle rendait impossible un prélèvement déjà enregistré (ex. chargement déjà livré). |
| V1-8 | Confirmer une réception prévue : nouveau mouvement ou mise à jour ? | Mise à jour du mouvement prévu (statut `done`, volume et heure réels) : une prévision n'est pas un fait enregistré ; l'heure et le volume prévus restent dans `refs` et dans le journal d'audit. |

## Projection, produit à bord, contrôles

| # | Question | Valeur adoptée |
|---|---|---|
| V1-9 | RS-07 : « déplaçable constaté maintenant » pour une date passée ou future ? | État du registre à l'instant `at` demandé (pour une date future : tout ce qui est déjà enregistré), + réceptions prévues non confirmées d'heure ≤ `at` (en retard comprises), − volumes planifiés des tournées `planned` / `at_depot` sans chargement enregistré des plans **calculés** publiés (toutes dates), d'heure de chargement ≤ `at` (arrivée prévue au dépôt, à défaut départ prévu, à défaut début du jour du plan). Une tournée publiée jamais chargée d'un jour passé continue de compter : à confirmer. |
| V1-10 | RS-10 / RS-12 : quand le produit à bord est-il « non soldé » ? | La tournée qui le porte (dans la version en vigueur de son plan) est `completed`, le camion n'est engagé sur aucune autre tournée publiée (au dépôt, chargée, en cours), et aucune décision « garder à bord » n'a été prise depuis que cette tournée l'a pris en charge. Une tournée suivante qui charge ou livre avec ce camion prend en charge tout son produit à bord. |
| V1-11 | Comment est consignée la décision « garder à bord » (aucun mouvement) ? | Par un événement `on_board_outcome` (payload `outcome: "keep"`, `truck_id`, `compartment_ids` ou nul pour tout le camion) : celui fourni par `event_id`, complété au besoin, sinon un nouvel événement. |
| V1-12 | Charger dans un compartiment qui contient encore un autre produit (reste d'une tournée précédente) ? | Refusé (409, `RM-06`) à l'enregistrement du bon : le reste doit d'abord être soldé (retour, transbordement, perte). Le complément du **même** produit est accepté (RJ-03). Pas de contrôle de capacité sur un chargement (le bon constate ce qui a été chargé). |
| V1-13 | Transbordement vers un autre compartiment du même camion ? | Refusé : l'addendum parle d'un compartiment « d'un autre camion ». Le receveur est contrôlé par RM-06 (vide ou même produit), RM-07 (produit autorisé) et RM-05 (capacité utile, marge de sécurité comprise). |
| V1-14 | `GET /availability/depot-stocks?day=` : à quel instant les trois stocks ? | À la fin du jour J (heure de Douala). `planned_receipts_l` : réceptions prévues après cet instant. |

## Alertes

| # | Question | Valeur adoptée |
|---|---|---|
| V1-15 | Seuil de l'alerte `stock_variance` ? | Paramètre `stock_variance_alert_pct` = 1 % du déplaçable calculé juste avant l'inventaire (écart en valeur absolue, strictement au-delà). Calculé nul ou négatif : tout écart non nul alerte. Inventaires du jour J (heure de Douala). |
| V1-16 | Quand une réception devient-elle `receipt_overdue` ? | Dès que son heure prévue est passée (maintenant) sans confirmation, pour toute réception prévue au plus tard le jour J. Pas de délai de grâce (paramètre à ajouter si OLA le souhaite). |
