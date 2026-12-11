"""Premier scénario multi-jours de bout en bout (RJ-02, RJ-04, RJ-06, lot V5), sans stock V1.

Trois jours consécutifs de `demo_douala` rejoués par l'enchaîneur `scripts/demo/run_days.py`, par l'API,
avec le vrai moteur et les vraies règles :

- jour 1 : deux commandes reportées le matin ; panne d'un camion après son premier arrêt (RP-01, remise
  en service prévue le matin du jour 3) ; dernier arrêt de la journée sauté ;
- jour 2 : le camion en panne reste indisponible (période RJ-02, pas seulement le jour de la panne) ; les
  commandes reportées et celles de l'arrêt sauté sont proposées « à replanifier » avec leur date
  d'origine, puis reprises sur le jour 2 ; un chauffeur est en congé pour la journée ;
- jour 3 : le camion est de nouveau affectable, le chauffeur aussi.

Les incidents de stock (inventaire, réception) et de produit à bord sont des crochets : sautés tant que
les lots V1 et V4 ne sont pas intégrés, comme la vérification RS-06.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
import run_days

from tests.e2e.conftest import ADMIN

SCENARIO = {
    "fixture": "demo_douala",
    "days": 3,
    "replan": "all",
    "schedule": [
        {
            "day": 1,
            "incidents": [
                {"kind": "postpone_orders", "count": 2},
                {"kind": "breakdown", "option": "reload_at_depot", "repair_after_days": 2},
                {"kind": "skip_last_stop"},
            ],
        },
        {
            "day": 2,
            "incidents": [
                {"kind": "driver_unavailable", "days": 1, "reason": "Congé", "period_kind": "leave"},
                {"kind": "count_variance", "product": "SUPER", "variance_l": -300},
                {
                    "kind": "breakdown",
                    "option": "repair_on_site",
                    "params": {"repair_delay_min": 90},
                },
            ],
        },
        {"day": 3, "incidents": [{"kind": "keep_on_board"}]},
    ],
}


async def test_RJ_06_trois_jours_ressources_et_commandes_reportees(api, db, tasks):
    async def wait(task_id: str) -> str:
        return str((await tasks.run(db, task_id)).id)

    hooks = run_days.Hooks(wait=wait, conservation=run_days.session_conservation(db))
    reports = await run_days.run_days(api, SCENARIO, hooks=hooks, admin=ADMIN)
    assert [r.rank for r in reports] == [1, 2, 3]
    day1, day2, day3 = reports
    start = date.fromisoformat(day1.day)
    assert [r.day for r in reports] == [(start + timedelta(days=n)).isoformat() for n in range(3)]

    # ------------------------------------------------------------------ jour 1
    incidents = {i.kind: i for i in day1.incidents}
    assert incidents["postpone_orders"].status == "fait"
    assert incidents["breakdown"].status == "fait", incidents["breakdown"].message
    assert incidents["skip_last_stop"].status == "fait"
    broken = incidents["breakdown"].message.split(" ")[0]
    assert day1.to_replan == 0 and day1.plan_version >= 2  # la panne crée une nouvelle version
    assert day1.orders_by_status.get("postponed") == 2
    assert broken in day1.unavailable_trucks

    # ------------------------------------------------------------------ jour 2
    # RP-06 / RJ-02 : le camion en panne reste indisponible le lendemain, par sa période.
    assert broken in day2.unavailable_trucks
    assert day2.unavailable_trucks[broken].startswith("Panne")
    assert broken not in day2.trucks_used
    # Congé d'un chauffeur pour la journée.
    assert len(day2.unavailable_drivers) == 1
    assert next(iter(day2.unavailable_drivers.values())).startswith("Congé : Congé")
    # RJ-04 : reports et arrêt sauté du jour 1 proposés puis repris sur le jour 2.
    assert day2.to_replan >= 3 and day2.replanned == day2.to_replan
    replanned = [(await api.call("GET", f"/orders/{oid}", "manager")).json() for oid in day2.replanned_ids]
    assert {o["origin_day"] for o in replanned} == {day1.day}
    # Reprises sur le jour 2 ; une reprise encore non servie le jour 2 repart le jour 3 (RJ-04).
    assert any(o["day"] == day2.day for o in replanned)
    assert all(o["day"] == day2.day or o["status"] == "confirmed" for o in replanned)
    # Lots V1 et V4 intégrés : inventaire avec écart (RS-02) et dépannage sur place (RP-03).
    hooked = {i.kind: i for i in day2.incidents}
    assert hooked["count_variance"].status == "fait", hooked["count_variance"].message
    assert hooked["breakdown"].status == "fait", hooked["breakdown"].message

    # ------------------------------------------------------------------ jour 3
    assert broken not in day3.unavailable_trucks  # remis en service le matin du jour 3
    assert not day3.unavailable_drivers
    trucks = await api.get_all("/availability/trucks", "manager", day=day3.day)
    assert next(t for t in trucks if t["plate"] == broken)["assignable"] is True
    assert {i.kind: i.status for i in day3.incidents}["keep_on_board"] in {"fait", "sans objet"}
    # Une commande non servie un jour est proposée le lendemain, avec son ancienneté.
    leftovers = await api.get_all("/orders/to-replan", "manager", day=(start + timedelta(days=3)).isoformat())
    assert all(o["age_days"] >= 1 for o in leftovers)
    assert all(o["status"] in {"confirmed", "postponed"} for o in leftovers)

    # RS-06 : conservation du stock vérifiée à chaque étape de chaque jour.
    for report in reports:
        assert report.conservation_ok is True, report.lines()
        assert any("RS-06 : respecté" in line for line in report.lines())


def test_RJ_06_scenario_yaml_et_erreurs_lisibles():
    """Le scénario d'exemple versionné est celui intégré ; un scénario fautif est refusé en français."""
    example = run_days.read_scenario(
        run_days.Path(run_days.__file__).parent / "scenarios" / "trois_jours.yaml"
    )
    assert run_days.parse_scenario(example) == run_days.parse_scenario(run_days.DEFAULT_SCENARIO)
    parsed = run_days.parse_scenario({"schedule": [{"day": 2, "incidents": [{"kind": "skip_last_stop"}]}]})
    assert (parsed["days"], parsed["fixture"], parsed["replan"]) == (2, "demo_douala", "all")
    with pytest.raises(run_days.DemoError, match="incident inconnu"):
        run_days.parse_scenario({"schedule": [{"day": 1, "incidents": [{"kind": "inondation"}]}]})
    with pytest.raises(run_days.DemoError, match="option de panne inconnue"):
        run_days.parse_scenario(
            {"schedule": [{"day": 1, "incidents": [{"kind": "breakdown", "option": "x"}]}]}
        )
    with pytest.raises(run_days.DemoError, match="`replan`"):
        run_days.parse_scenario({"replan": "parfois"})
