# Questions et décisions de l'intégration V2 (11/12/2026)

Branche `claude/tourneo-v2-integration`. Valeurs par défaut retenues en attendant la réponse du responsable.

| Id | Question | Défaut retenu |
|---|---|---|
| V2I-1 | **Écoulement du produit à bord (RJ-03).** La spec dit qu'un camion qui commence la journée avec du produit en transit « peut » le livrer. Le moteur le peut, sans obligation : dans le scénario des pannes, le jour 4, la demande est servie par trois autres camions et le produit gardé reste à bord. Faut-il donner priorité à l'écoulement du produit à bord (le livrer d'abord, ou pénaliser un camion chargé laissé au repos) ? | **Tranché le 12/12/2026 par le responsable : oui, mais pas obligatoire** — pour des raisons logistiques, les responsables peuvent en décider autrement. Mis en œuvre comme une priorité souple : le moteur pénalise chaque m³ laissé à bord en début de journée (paramètre `objective_on_board_left_penalty_km_per_m3`, 30 km équivalents par m³ par défaut ; 0 = aucune priorité). La livraison depuis le bord compte, en tournée sans chargement comme en chargement complémentaire. Le responsable lève la priorité pour un calcul (case « Écouler en priorité le produit resté à bord » de l'écran Journée et de « Recalculer en conservant »), modifie le plan à la main sans violation, ou solde le produit autrement (retour en cuve, transbordement). |
| V2I-2 | **Tournée chargée en retard dans l'alerte de pénurie.** Une tournée pas encore chargée dont l'heure de chargement prévue est passée a encore son volume en cuve au moment d'un inventaire saisi plus tard. | Dans l'analyse de pénurie (RS-08), son chargement est projeté au plus tôt à l'heure du dernier inventaire. RM-08 V2 et le moteur gardent la projection à l'heure prévue. |
| V2I-3 | **Bon de chargement sur une tournée sans chargement au dépôt** (transbordement, reprise après dépannage, produit gardé). | Refusé (409 `no_depot_loading`) : le produit est déjà à bord, un bon le ferait sortir une seconde fois du dépôt. La tournée passe « chargée » sans bon. |
| V2I-4 | **Saisie de pénurie** : inventaire au registre seulement (choix du lot V2), ou saisie Supply complète ? | Saisie Supply complète (`record_depot_stock`) : ligne historisée de l'écran Disponibilité **et** inventaire au registre, comme une saisie à l'écran. |
| V2I-5 | **Colonnes des tournées hors dépôt** : V3 et V4 avaient chacun leur migration. | Celles de V3 (`start_location` géographique, `loads_at_depot`, `transfer_at_start`, `on_board`) ; migration `v4_tournee_hors_depot` retirée, code des pannes aligné. Un transbordement porte `transfer_at_start` : sa durée (`transfer_time_min`) est désormais comptée, ce que V4 ne faisait pas. |

## Questions des lots réglées par l'intégration

- **V3-8** (double compte des tournées figées déjà chargées) : réglé, le moteur ne déduit plus une tournée
  figée déjà chargée (`TripD.loaded`) ni une tournée sans chargement au dépôt.
- **V3-10**, pont provisoire de `shortage.py` (lot V2), tolérances de `events/onboard.py` (lot V4) : retirés,
  les modules V1 et V5 sont appelés directement.
- **V4-3** : réponse apportée par la distinction de V3 (`loads_at_depot` / `transfer_at_start` / `on_board`).

## Ajoutées pendant les parcours de navigateur

| Id | Question | Défaut retenu |
|---|---|---|
| V2I-6 | **V1-9 : une tournée publiée d'un jour passé, jamais chargée, pèse-t-elle encore sur le déplaçable projeté ?** Avec « toutes dates », tout plan publié puis abandonné réduisait le stock projeté indéfiniment (constaté : « au mieux 0 L disponibles » après quelques journées de démonstration). | Non : seuls comptent les chargements prévus des plans du jour du dernier inventaire ou après. Une tournée d'un jour antérieur jamais chargée est abandonnée, son produit est dans l'inventaire. Les tournées sans chargement au dépôt ne sont jamais déduites. |
| V2I-7 | **Saisies sans heure pour un jour à venir.** Une saisie Supply ou un constat sans heure est daté de l'heure réelle. Pour un jour simulé dans le futur (démonstrations, parcours de test), il précède les chargements de ce jour. | Inchangé côté produit (l'heure réelle est juste en exploitation) ; les scripts de démonstration et les parcours datent leurs saisies au jour simulé. |
