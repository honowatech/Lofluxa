/**
 * Priorité d'écoulement du produit resté à bord (RJ-03, décision V2I-1) : active par défaut, réglée par le
 * paramètre `objective_on_board_left_penalty_km_per_m3`. Le responsable peut la lever pour un calcul :
 * la surcharge ponctuelle met la pénalité à 0 et le moteur choisit au seul coût.
 */
export const ON_BOARD_PRIORITY_SETTING = "objective_on_board_left_penalty_km_per_m3";

export function onBoardPriorityParams(enabled: boolean): Record<string, number> | undefined {
  return enabled ? undefined : { [ON_BOARD_PRIORITY_SETTING]: 0 };
}
