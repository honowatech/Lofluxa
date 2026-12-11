/**
 * Textes de la page « Stocks » (addendum V2, lot V6) et des éléments de stock partagés entre écrans
 * (issue du produit à bord, correspondance de compartiments, alertes RS-02 / RS-03 / RS-12).
 */
const plural = (n: number, one: string, many: string) => (n === 1 ? `1 ${one}` : `${n} ${many}`);

export const stockTexts = {
  subtitle: "Stock déplaçable, en transit et réel, inventaires, réceptions et mouvements",
  /** Différence entre les trois stocks, en une phrase (exigence de l'écran). */
  explanation:
    "Déplaçable : ce qu'on peut encore charger au dépôt ; en transit : le produit chargé sur les camions, ni livré ni soldé, rattaché à son dépôt d'origine ; réel : déplaçable + en transit, affiché sans qu'aucune règle ne le contrôle.",
  readOnly: "Lecture seule : votre rôle ne permet pas de saisir d'inventaire ni de réception.",

  instant: {
    label: "Instant",
    day: "Jour de l'instant",
    time: "Heure de l'instant",
    now: "Maintenant",
    previousDay: "Instant : jour précédent",
    nextDay: "Instant : jour suivant",
    invalid: "Heure invalide (HH:MM)",
    projection: (when: string) =>
      `Projection au ${when} : déplaçable projeté = déplaçable constaté maintenant + réceptions prévues avant cet instant − chargements planifiés non réalisés (RS-07).`,
    past: (when: string) => `Stocks constatés au ${when}.`,
  },

  tabs: {
    stocks: "Trois stocks",
    receipts: "Réceptions",
    movements: "Mouvements",
    onBoard: "Produit à bord",
  },

  table: {
    caption: "Stocks par dépôt et par produit",
    depot: "Dépôt",
    product: "Produit",
    movable: "Déplaçable",
    movableProjected: "Déplaçable projeté",
    inTransit: "En transit",
    real: "Réel",
    lastCount: "Dernier inventaire",
    variance: "Écart",
    plannedReceipts: "Réceptions prévues",
    actions: "Actions",
    notEntered: "Non renseigné",
    noCount: "Aucun inventaire",
    totalFor: (product: string) => `Total ${product}`,
    totals: "Total par produit",
    empty: "Aucun stock connu à cet instant",
    emptyHint: "Saisissez un premier inventaire pour un dépôt et un produit.",
    count: "Inventaire",
    countFor: (depot: string, product: string) => `Saisir l'inventaire — ${depot}, ${product}`,
    newCount: "Nouvel inventaire",
    variancePositive: "Écart d'inventaire positif",
    varianceNegative: "Écart d'inventaire négatif",
  },

  count: {
    title: "Inventaire du stock déplaçable",
    description:
      "RS-01 : saisissez ce qui peut encore être chargé au dépôt, au moment constaté. Ne comptez pas le produit déjà chargé sur les camions.",
    depot: "Dépôt",
    product: "Produit",
    movable: "Déplaçable constaté",
    day: "Jour du constat",
    time: "Heure du constat",
    timeHint: "Par défaut : maintenant.",
    computed: (value: string) => `Déplaçable calculé avant ce constat : ${value}`,
    computedUnknown: "Aucun inventaire antérieur : pas d'écart (premier inventaire).",
    expectedVariance: (value: string) => `Écart d'inventaire attendu (RS-02) : ${value}`,
    submit: "Enregistrer l'inventaire",
    saved: (variance: string | null) =>
      variance === null
        ? "Inventaire enregistré (premier inventaire : pas d'écart)."
        : `Inventaire enregistré — écart d'inventaire : ${variance} (RS-02).`,
    failed: "L'inventaire n'a pas été enregistré",
    neverRefused:
      "Une saisie inférieure à ce qui est déjà prévu au chargement n'est jamais refusée : elle déclenche l'alerte de pénurie (RS-08).",
  },

  receipts: {
    caption: "Réceptions au dépôt",
    intro:
      "RS-03 : une réception prévue compte dans les projections à partir de son heure prévue ; elle n'entre dans le déplaçable constaté qu'une fois confirmée.",
    new: "Nouvelle réception prévue",
    expectedAt: "Prévue le",
    doneAt: "Réalisée le",
    depot: "Dépôt",
    product: "Produit",
    volume: "Volume",
    status: "Statut",
    author: "Saisie par",
    statuses: {
      planned: "Prévue",
      overdue: "En retard",
      done: "Réalisée",
      cancelled: "Annulée",
    },
    confirm: "Confirmer",
    confirmTitle: "Confirmer la réception",
    confirmDescription: (what: string) =>
      `${what} — saisissez le volume réellement reçu et l'heure de réception.`,
    confirmVolume: "Volume reçu",
    confirmDay: "Jour de réception",
    confirmTime: "Heure de réception",
    confirmSubmit: "Confirmer la réception",
    confirmed: "Réception confirmée : le déplaçable a augmenté.",
    createTitle: "Nouvelle réception prévue",
    createDay: "Jour prévu",
    createTime: "Heure prévue",
    createSubmit: "Enregistrer la réception prévue",
    created: "Réception prévue enregistrée : elle compte dans les projections.",
    empty: "Aucune réception sur la période",
    overdueCount: (n: number) => plural(n, "réception en retard", "réceptions en retard"),
  },

  movements: {
    caption: "Mouvements de stock",
    intro:
      "RS-05 : les mouvements sont immuables. Une erreur se corrige par une annulation motivée, puis par un nouveau mouvement.",
    filters: {
      depot: "Dépôt",
      product: "Produit",
      truck: "Camion",
      kind: "Nature",
      from: "Du",
      to: "Au",
      all: "Tous",
      allKinds: "Toutes",
      reset: "Réinitialiser les filtres",
    },
    at: "Date et heure",
    kind: "Nature",
    status: "Statut",
    product: "Produit",
    volume: "Volume",
    flow: "Origine → destination",
    refs: "Références",
    reason: "Motif",
    variance: "Écart",
    author: "Auteur",
    trip: "Tournée",
    event: "Événement",
    cancels: "Annule un mouvement",
    outside: "Extérieur",
    compartment: (plate: string, position: number | null) =>
      position === null ? plate : `${plate} · C${position}`,
    cancel: "Annuler",
    cancelTitle: "Annuler le mouvement",
    cancelDescription: (what: string) =>
      `${what}. L'annulation crée un mouvement de correction qui le référence (RS-05) ; saisissez ensuite le bon mouvement.`,
    cancelReason: "Motif de l'annulation",
    cancelReasonPlaceholder: "Ex. volume saisi deux fois",
    cancelSubmit: "Annuler le mouvement",
    cancelled: "Mouvement annulé : une correction a été enregistrée.",
    empty: "Aucun mouvement ne correspond aux filtres",
    kinds: {
      count: "Inventaire",
      receipt: "Réception",
      loading: "Chargement",
      delivery: "Livraison",
      return: "Retour en cuve",
      transfer: "Transbordement",
      loss: "Perte",
      adjustment: "Correction",
    },
    statuses: { planned: "Prévu", done: "Réalisé", cancelled: "Annulé" },
  },

  onBoard: {
    caption: "Produit à bord par camion",
    intro:
      "RS-10 : produit chargé et ni livré ni soldé. Tant qu'aucune issue n'est choisie pour une tournée terminée, il reste en transit et l'alerte « produit à bord non soldé » demeure (RS-12).",
    onlyUnsettled: "Non soldé seulement",
    all: "Tout le produit à bord",
    truck: "Camion",
    compartment: "Compartiment",
    product: "Produit",
    origin: "Dépôt d'origine",
    volume: "Volume",
    since: "Chargé le",
    trip: "Tournée",
    unsettled: "Non soldé",
    inTransit: "En transit",
    settle: "Choisir l'issue",
    empty: "Aucun produit à bord à cet instant",
    emptyUnsettled: "Aucun produit à bord non soldé",
    truckTotal: (volume: string, n: number) => `${volume} dans ${plural(n, "compartiment", "compartiments")}`,
  },

  /** Boîte « Issue du produit à bord » (RS-11), partagée par Stocks, Suivi et l'alerte RS-12. */
  settle: {
    title: (plate: string) => `Issue du produit à bord — ${plate}`,
    description:
      "RS-11 : choisissez l'issue, par compartiment ou en bloc. Tant qu'aucune issue n'est choisie, le produit reste en transit (RS-12).",
    compartments: "Compartiments concernés",
    allCompartments: "Tout le camion",
    compartmentLine: (position: number, product: string, volume: string, origin: string | null) =>
      `C${position} — ${product} — ${volume}${origin ? ` (origine ${origin})` : ""}`,
    outcome: "Issue",
    outcomes: {
      return: "Retour en cuve",
      transfer: "Transbordement",
      loss: "Perte",
      keep: "Garder à bord",
    },
    outcomeHints: {
      return: "Le produit retourne dans un dépôt (pas forcément celui d'origine) et augmente son déplaçable.",
      transfer:
        "Le produit passe dans un compartiment compatible d'un autre camion (RM-05, RM-06, RM-07 contrôlées par le serveur).",
      loss: "Le produit est déclaré perdu ; le motif est obligatoire.",
      keep: "Le produit reste en transit sur le camion et pourra être livré par une tournée suivante (RJ-03).",
    },
    depot: "Dépôt de retour",
    toTruck: "Camion d'arrivée",
    reason: "Motif de la perte",
    reasonPlaceholder: "Ex. fuite constatée au retour",
    time: "Heure de l'issue",
    noneSelected: "Sélectionnez au moins un compartiment.",
    reasonRequired: "Le motif est obligatoire pour une perte.",
    depotRequired: "Choisissez le dépôt de retour.",
    truckRequired: "Choisissez le camion d'arrivée.",
    mapIncomplete: "Chaque compartiment doit avoir un compartiment d'arrivée compatible.",
    submit: "Confirmer l'issue",
    submitting: "Enregistrement…",
    done: (outcome: string) => `Issue enregistrée : ${outcome}.`,
    failed: "L'issue n'a pas été enregistrée",
  },

  /** Correspondance de compartiments (transbordement RS-11 et RP-02). */
  compartmentMap: {
    title: "Correspondance des compartiments",
    from: "Compartiment de départ",
    to: "Compartiment d'arrivée",
    choose: "Choisir…",
    option: (position: number, capacity: string, products: string | null) =>
      `C${position} — ${capacity}${products ? ` — ${products}` : ""}`,
    incompatible: {
      product: "produit non admis",
      capacity: "capacité insuffisante",
      occupied: "déjà chargé",
      taken: "déjà choisi",
    },
    auto: "Proposition automatique",
    none: "Aucun compartiment compatible",
    loading: "Chargement des compartiments…",
  },

  /** Alertes nouvelles (Journée, cloche) — CONTRATS §9.2. */
  alerts: {
    rules: { on_board_unsettled: "RS-12", stock_variance: "RS-02", receipt_overdue: "RS-03" },
    titles: {
      on_board_unsettled: "Produit à bord non soldé",
      stock_variance: "Écart d'inventaire",
      receipt_overdue: "Réception prévue non confirmée",
    },
  },

  noTruck: "—",
} as const;
