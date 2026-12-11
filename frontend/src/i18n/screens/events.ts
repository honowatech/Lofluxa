/** Textes de l'écran « events » (vague 2). Seul le lot propriétaire de l'écran modifie ce fichier. */
const plural = (n: number, one: string, many: string) => (n > 1 ? many : one);

export const eventsTexts = {
  subtitle: (day: string, count: number) => `${day} — ${count} ${plural(count, "événement", "événements")}`,
  readOnlyNotice:
    "Lecture seule : la réaffectation et le traitement d'une pénurie sont réservés au dispatcher, la déclaration d'une pénurie à Supply.",
  feedLabel: "Fil des événements de la journée",
  refresh: "Actualiser",
  empty: {
    title: "Aucun événement ce jour",
    description:
      "Les pannes, réaffectations, pénuries, modifications du plan, publications, chargements et livraisons apparaîtront ici, dans l'ordre où ils se produisent.",
    filteredTitle: "Aucun événement pour ces filtres",
    filteredDescription: "Élargissez la sélection des types d'événements.",
    resetFilters: "Afficher tous les types",
  },

  filters: {
    label: "Filtrer par type d'événement",
    all: "Tous",
  },

  types: {
    truck_breakdown: "Panne de camion",
    driver_unavailable: "Chauffeur indisponible",
    product_shortage: "Pénurie produit",
    manual_edit: "Modification du plan",
    publish: "Publication",
    replan: "Recalcul",
    loading_recorded: "Chargement",
    delivery_recorded: "Livraison",
  },

  feed: {
    otherDay: (date: string) => `Événement daté du ${date}, hors du jour affiché`,
    enteredAt: (time: string) => `· saisi à ${time}`,
    enteredOn: (date: string, time: string) => `· saisi le ${date} à ${time}`,
    enteredTitle: "Heure de saisie dans le journal, distincte de l'heure de l'événement",
    by: (name: string) => `par ${name}`,
    system: "Système",
    trip: (seq: number | null | undefined, plate: string | null | undefined) =>
      [seq != null ? `Tournée n° ${seq}` : "Tournée", plate].filter(Boolean).join(" · "),
    planVersion: (version: number) => `Plan v${version}`,
    reason: (text: string) => `Motif : ${text}`,
    comment: (text: string) => `Commentaire : ${text}`,
    shortageStatus: { open: "À traiter", resolved: "Résolue", no_impact: "Sans impact" },
    resolve: "Traiter la pénurie",
    viewImpact: "Voir l'impact",
    links: {
      plan: "Voir le plan",
      trip: "Suivre la tournée",
      loading: "Voir le chargement",
    },
  },

  actions: {
    reassign: "Assistant de réaffectation",
    shortage: "Déclarer une pénurie",
  },

  /** Explication par code d'erreur du serveur (le message du serveur est affiché en complément). */
  errorCodes: {
    rule_violation: "Une règle métier s'oppose à ce choix : voir le détail ci-dessous.",
    plan_not_published:
      "Un événement ne se déclare que sur une tournée d'un plan publié : rechargez le journal, le plan a changé.",
    trip_completed: "Cette tournée est terminée : il n'y a plus rien à réaffecter.",
    no_pending_stops:
      "Tous les arrêts de cette tournée sont déjà livrés ou sautés : rien à transférer (RM-19).",
    stock_below_loaded:
      "Le stock saisi est le stock total du jour : il ne peut pas être inférieur à ce qui est déjà chargé.",
    shortage_not_open: "Cette pénurie n'est plus à traiter : elle est déjà résolue ou sans impact.",
    trip_already_loaded: "Cette tournée est déjà chargée : la pénurie ne la concerne plus.",
    trip_started:
      "Cette tournée a déjà des arrêts réalisés : elle ne peut plus être modifiée par ce traitement.",
    nothing_left_to_load:
      "Le stock restant ne laisse rien à cette tournée : choisissez « reporter » ou « changer de dépôt ».",
    trip_not_impacted: "Le stock couvre déjà cette tournée : il n'y a rien à réduire.",
  },

  eventTime: {
    hint: "Heure de Douala, le jour J. Vide : maintenant.",
    invalid: "Heure invalide : saisir HH:mm (ex. 09:10).",
    shortage: "Heure du constat",
    resolve: "Heure de la décision",
  },

  /** Phrases communes aux écrans de fin (réaffectation, résolution). */
  planResult: {
    published: (version: number) => `Version ${version} du plan publiée.`,
    draftBlocked: (version: number, blocking: number) =>
      `Version ${version} en brouillon : ${blocking} ${plural(blocking, "violation bloquante", "violations bloquantes")} à corriger avant publication. La version publiée précédente reste la référence du terrain.`,
    draft: (version: number) =>
      `Version ${version} du plan en brouillon (un brouillon était déjà en préparation) : à publier depuis l'écran du plan.`,
    openPlan: (version: number) => `Ouvrir le plan (v${version})`,
    violationsTitle: "Violations de la nouvelle version",
  },

  assistant: {
    title: "Assistant de réaffectation",
    description: "Panne de camion ou chauffeur indisponible sur une tournée publiée.",
    stepOf: (step: number, total: number) => `Étape ${step} sur ${total}`,
    steps: {
      kind: "Incident",
      trip: "Tournée concernée",
      replacement: "Remplaçant",
      confirm: "Confirmation",
    },
    next: "Suivant",
    previous: "Retour",
    confirm: "Confirmer la réaffectation",
    confirming: "Réaffectation…",
    kinds: {
      label: "Type d'incident",
      truck: "Camion en panne",
      truckHint:
        "Les arrêts non livrés passent sur une nouvelle tournée du camion de remplacement, à recharger au dépôt.",
      driver: "Chauffeur indisponible",
      driverHint: "La tournée garde son camion et son chargement ; un autre chauffeur la reprend.",
    },
    trips: {
      label: "Tournée concernée",
      loadingPlans: "Chargement des tournées publiées…",
      none: "Aucun plan publié ce jour : il n'y a aucune tournée à réaffecter.",
      nonePending: "aucun arrêt à transférer",
      option: (seq: number, plate: string | null, driver: string | null) =>
        `Tournée n° ${seq} — ${plate ?? "camion ?"} — ${driver ?? "sans chauffeur"}`,
      stops: (pending: number, total: number) =>
        `${pending} ${plural(pending, "arrêt", "arrêts")} à livrer sur ${total}`,
      checking: "Vérification de la tournée…",
      draftInProgress: (version: number) =>
        `Une version ${version} du plan est déjà en préparation : la réaffectation s'y ajoutera, sans publication automatique.`,
    },
    rm19: {
      title: "RM-19 — seuls les arrêts « à livrer » sont transférés",
      toTransfer: (n: number) => `${plural(n, "Arrêt transféré", "Arrêts transférés")} (${n})`,
      kept: (n: number) =>
        `${plural(n, "Arrêt déjà traité, conservé", "Arrêts déjà traités, conservés")} sur la tournée d'origine (${n})`,
      noneKept: "Aucun arrêt n'a encore été livré : toute la tournée est transférée.",
    },
    replacement: {
      truckLabel: "Camion de remplacement",
      driverLabel: "Chauffeur de remplacement",
      driverForTruck: (plate: string) => `Chauffeur de la tournée de remplacement (${plate})`,
      driverRequired: "Ce camion n'a pas de chauffeur pour la journée : choisissez un chauffeur.",
      defaultDriver: (name: string | null) =>
        name ? `Chauffeur proposé : ${name}` : "Chauffeur proposé par le serveur",
      defaultDriverHint: "Chauffeur affecté au camion pour la journée, sinon celui de la tournée d'origine.",
      loading: "Recherche des remplaçants disponibles…",
      evaluating: "Évaluation des chauffeurs pour ce camion…",
      noTruck: "Aucun camion de remplacement n'est connu pour cette tournée.",
      noDriver: "Aucun chauffeur de remplacement n'est connu pour cette tournée.",
      capacity: (liters: string) => `Capacité ${liters}`,
      assignedDriver: (name: string) => `Chauffeur du jour : ${name}`,
      assignedTruck: (plate: string) => `Camion du jour : ${plate}`,
      otherTrips: (seqs: number[]) =>
        `Déjà sur ${plural(seqs.length, "la tournée", "les tournées")} n° ${seqs.join(", ")}`,
      ineligible: "Non éligible",
    },
    chained: (seq: number, version: number, kind: "truck" | "driver") =>
      `Suite du même incident : tournée n° ${seq}, sur la version ${version} du plan. ${kind === "truck" ? "Le camion" : "Le chauffeur"} de remplacement est repris s'il reste éligible.`,
    time: "Heure de l'incident",
    timeHint: "Heure de Douala, le jour J. Vide : maintenant. Les remplaçants sont évalués à cette heure.",
    reason: "Motif",
    reasonPlaceholder: "Ex. : crevaison sur l'axe Ndokoti",
    recap: {
      title: "Récapitulatif",
      incident: "Incident",
      trip: "Tournée",
      currentTruck: "Camion en panne",
      currentDriver: "Chauffeur indisponible",
      newTruck: "Camion de remplacement",
      newDriver: "Chauffeur de remplacement",
      stops: "Arrêts à reprendre",
      effect:
        "La réaffectation crée une nouvelle version du plan, la recontrôle et inscrit l'événement au journal. Sans violation bloquante, elle est publiée aussitôt.",
    },
    done: {
      title: "Réaffectation enregistrée",
      transferred: (moved: number, kept: number) =>
        `${moved} ${plural(moved, "arrêt transféré", "arrêts transférés")}` +
        (kept > 0
          ? `, ${kept} ${plural(kept, "conservé", "conservés")} sur la tournée d'origine (RM-19).`
          : "."),
      othersTitle: (kind: "truck" | "driver", n: number) =>
        `${kind === "truck" ? "Ce camion" : "Ce chauffeur"} a encore ${n} ${plural(n, "tournée planifiée", "tournées planifiées")}`,
      othersHint: (version: number) =>
        `Traitez-les tout de suite : même incident, même remplaçant proposé, sur la version ${version} en cours. Tant qu'une tournée garde la ressource indisponible, le plan ne peut pas être publié sans violation.`,
      otherTrip: (seq: number) => `Tournée n° ${seq}`,
      otherPending: (n: number) => `${n} ${plural(n, "arrêt", "arrêts")} à livrer`,
      treat: (seq: number) => `Traiter la tournée n° ${seq}`,
      toast: "Réaffectation enregistrée",
      reload:
        "La tournée de remplacement repart du dépôt : elle doit y être chargée (son chargement se saisit une fois la nouvelle version publiée).",
      openLoading: "Ouvrir son chargement",
    },
    failed: "Réaffectation refusée",
  },

  shortage: {
    title: "Déclarer une pénurie produit",
    description:
      "Supply met à jour le stock du jour d'un produit au dépôt : les tournées que le stock restant ne couvre plus sont signalées au dispatcher.",
    depot: "Dépôt",
    product: "Produit",
    choose: "Choisir…",
    newStock: "Nouveau stock disponible",
    newStockHint:
      "Stock TOTAL du jour (pas le restant), en litres : ce qui est déjà chargé en fait partie. Il ne peut donc pas être inférieur au volume déjà chargé.",
    submit: "Déclarer",
    submitting: "Déclaration…",
    failed: "Déclaration refusée",
    required: "Dépôt, produit et stock sont obligatoires.",
    done: {
      title: "Stock mis à jour",
      toast: "Pénurie déclarée",
      none: "Aucune tournée impactée : le stock restant couvre les volumes encore à charger.",
      toResolve:
        "Le dispatcher doit maintenant réduire, reporter ou changer de dépôt pour chaque tournée impactée.",
      another: "Déclarer une autre pénurie",
    },
  },

  impact: {
    title: "Pénurie produit — tournées impactées",
    stock: (product: string, depot: string) => `${product} au dépôt ${depot}`,
    figures: {
      available: "Stock du jour",
      loaded: "Déjà chargé",
      remaining: "Reste",
      toLoad: "Encore à charger",
      shortfall: "Manque",
    },
    status: { open: "À traiter", resolved: "Résolue", no_impact: "Sans impact" },
    impactedTitle: (n: number) => `${n} ${plural(n, "tournée impactée", "tournées impactées")}`,
    none: "Plus aucune tournée n'est impactée par cette pénurie.",
    planned: "Prévu",
    covered: "Couvert",
    shortfall: "Manque",
    orders: (n: number) => `${n} ${plural(n, "commande", "commandes")} du produit`,
    decision: (seq: number) => `Décision pour la tournée n° ${seq}`,
    later: "Ne pas traiter maintenant",
    actions: {
      reduce: "Réduire au volume couvert",
      postpone: "Reporter les commandes du produit",
      change_depot: "Changer de dépôt",
    },
    actionHints: {
      reduce:
        "Réduction proportionnelle de toutes les livraisons du produit ; le reliquat redevient à planifier.",
      postpone: "Toutes les commandes du produit de la tournée passent « reportée », dès la décision.",
      change_depot:
        "Toute la tournée charge au nouveau dépôt (RM-01) ; horaires et stock y sont recontrôlés.",
    },
    newDepot: (seq: number) => `Nouveau dépôt pour la tournée n° ${seq}`,
    depotOption: (code: string, name: string, remaining: string | null, sufficient: boolean | null) =>
      `${code} — ${name}` +
      (remaining !== null ? ` · reste ${remaining}` : " · stock non renseigné") +
      (sufficient === true ? " · suffisant" : sufficient === false ? " · insuffisant" : ""),
    insufficientDepot:
      "Le stock de ce dépôt ne couvre pas la tournée : la nouvelle version restera bloquée (RM-08).",
    noAlternative: "Aucun autre dépôt actif.",
    alreadyDecided: (text: string) => `Décision enregistrée : ${text}`,
    nothingChosen: "Choisissez une décision pour au moins une tournée.",
    depotRequired: "Choisissez le nouveau dépôt.",
    submit: "Appliquer les décisions",
    submitting: "Application…",
    failed: "Décisions refusées",
    readOnly: "Le traitement d'une pénurie est réservé au dispatcher.",
    done: {
      title: "Décisions appliquées",
      toast: "Pénurie traitée",
      resolved: "La pénurie est résolue : plus aucune tournée n'est impactée.",
      stillOpen: (n: number) =>
        `${n} ${plural(n, "tournée reste impactée", "tournées restent impactées")} : poursuivez le traitement.`,
      continue: "Traiter les tournées restantes",
    },
  },
  /** Addendum V2 (lot V6) : nouveaux types d'événement, panne à quatre options, remise en service. */
  typesV2: {
    stock_count: "Inventaire",
    stock_receipt: "Réception",
    on_board_outcome: "Issue du produit à bord",
    truck_repaired: "Remise en service",
  } as Record<string, string>,
  actionsV2: {
    breakdown: "Déclarer une panne",
    repaired: "Remise en service",
  },

  breakdown: {
    title: "Panne de camion — quatre options",
    description:
      "Déclarez la panne, situez-la, comparez les quatre options et leurs conséquences calculées, puis confirmez (F6.1 V2).",
    steps: { trip: "Tournée", location: "Lieu", options: "Options", confirm: "Confirmation" },
    stepOf: (n: number, total: number) => `Étape ${n} sur ${total}`,
    tripLabel: "Tournée du camion en panne",
    tripsNone: "Aucune tournée publiée ce jour.",
    loadingPlans: "Chargement des tournées publiées…",
    time: "Heure de la panne",
    timeHint: "Heure de Douala, jour J. Vide : maintenant.",
    reason: "Description de la panne",
    reasonPlaceholder: "Ex. crevaison, moteur, freins…",
    location: {
      label: "Lieu de la panne (RP-05)",
      estimated: "Position estimée",
      estimatedHint: "Le serveur situe le camion entre deux arrêts, d'après les heures de la tournée.",
      entered: "Coordonnées GPS saisies",
      enteredHint: "Point de départ du camion de transbordement (RP-02) et de la reprise (RP-03).",
      lat: "Latitude",
      lon: "Longitude",
      invalid: "Coordonnées invalides (latitude −90 à 90, longitude −180 à 180).",
      used: (lat: string, lon: string) => `Lieu retenu : ${lat}, ${lon}`,
      usedEstimated: (label: string) => `Lieu estimé : ${label}`,
    },
    repairDelay: "Délai de dépannage estimé (RP-03)",
    repairDelayHint: "Minutes ; modifiable. Recalcule les horaires de l'option « dépannage ».",
    minutes: "min",
    loadingOptions: "Calcul des conséquences des quatre options…",
    optionsLegend: "Choisissez une option",
    options: {
      reload_at_depot: { code: "RP-01", title: "Rechargement au dépôt" },
      transfer_on_site: { code: "RP-02", title: "Transbordement sur place" },
      repair_on_site: { code: "RP-03", title: "Dépannage sur place" },
      loss: { code: "RP-04", title: "Perte du produit" },
    },
    unavailable: "Indisponible",
    available: "Possible",
    stops: (n: number) =>
      n === 0 ? "Aucun arrêt touché" : n === 1 ? "1 arrêt touché" : `${n} arrêts touchés`,
    stopOutcome: {
      replacement: "remplaçant",
      same_trip: "même tournée",
      remainder: "reliquat",
    } as Record<string, string>,
    newArrival: (time: string) => `arrivée ${time}`,
    onBoard: "Produit à bord",
    onBoardNone: "Aucun produit à bord",
    fate: {
      stays: "reste en transit",
      transferred: "transbordé",
      delivered: "livré par la même tournée",
      lost: "perdu",
    } as Record<string, string>,
    candidates: (eligible: number, total: number) =>
      total === 0 ? "Pas de camion de remplacement" : `${eligible} camion(s) possible(s) sur ${total}`,
    violations: (n: number) => (n === 0 ? "Aucune violation" : n === 1 ? "1 violation" : `${n} violations`),
    violationsTitle: "Violations de l'option",
    chooseTruck: "Camion de remplacement (RP-01)",
    chooseTransferTruck: "Camion de transbordement (RP-02)",
    candidateLine: (plate: string, driver: string | null, compartments: number | null) =>
      [plate, driver, compartments !== null ? `${compartments} compartiment(s) compatibles` : null]
        .filter(Boolean)
        .join(" · "),
    ineligible: "non éligible",
    lossReason: "Motif de la perte (RP-04)",
    lossReasonPlaceholder: "Ex. citerne percée, produit contaminé",
    required: {
      truck: "Choisissez le camion.",
      map: "Chaque compartiment à bord doit avoir un compartiment d'arrivée compatible.",
      reason: "Le motif est obligatoire pour une perte.",
      delay: "Saisissez un délai de dépannage (minutes).",
      option: "Choisissez une option disponible.",
    },
    recap: {
      title: "Récapitulatif",
      trip: "Tournée",
      option: "Option",
      location: "Lieu",
      time: "Heure",
      now: "maintenant",
      truck: "Camion",
      delay: "Délai de dépannage",
      reason: "Motif",
    },
    previous: "Précédent",
    next: "Suivant",
    confirm: "Déclarer la panne",
    confirming: "Déclaration…",
    failed: "Déclaration refusée",
    done: {
      title: "Panne déclarée",
      toast: "Panne déclarée",
      onBoardStays: "Le produit à bord reste en transit sur le camion en panne jusqu'à son issue (RS-12).",
      settle: "Choisir l'issue du produit à bord",
      unavailableUntilRepaired:
        "Le camion reste indisponible jusqu'à sa remise en service déclarée, y compris les jours suivants (RP-06).",
    },
  },

  repaired: {
    title: "Remise en service d'un camion",
    description:
      "RP-06 : un camion en panne reste indisponible jusqu'à cette déclaration ; il redevient affectable à partir de l'heure saisie.",
    truck: "Camion en panne",
    none: "Aucun camion déclaré en panne.",
    day: "Jour de remise en service",
    time: "Heure",
    submit: "Déclarer la remise en service",
    done: (plate: string) => `${plate} remis en service.`,
  },
} as const;
