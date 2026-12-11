"""Scénario multi-jours des pannes et du produit à bord (addendum V2 §4 à §6), lots V1 à V5 intégrés.

Quatre jours de `demo_douala` rejoués par `scripts/demo/run_days.py`, par l'API, avec le vrai moteur :

- jour 1 : panne avec transbordement sur place (RP-02) ;
- jour 2 : panne avec perte du produit (RP-04) ;
- jour 3 : panne avec rechargement au dépôt (RP-01) ; le soir, produit à bord gardé pour la nuit (RS-11) ;
- jour 4 : journée ordinaire ; le produit gardé la veille est une donnée du moteur (RJ-03), qui peut le
  livrer sans y être obligé (question V2I-1).

Chaque jour, la conservation du stock (RS-06) est vérifiée après chaque étape.
"""

from __future__ import annotations

import pytest
import run_days

from tests.e2e.conftest import ADMIN

SCENARIO = {
    "fixture": "demo_douala",
    "days": 4,
    "replan": "all",
    "schedule": [
        {
            "day": 1,
            "incidents": [{"kind": "breakdown", "option": "transfer_on_site", "repair_after_days": 1}],
        },
        {"day": 2, "incidents": [{"kind": "breakdown", "option": "loss", "repair_after_days": 1}]},
        {
            "day": 3,
            "incidents": [
                {"kind": "breakdown", "option": "reload_at_depot", "repair_after_days": 1},
                {"kind": "keep_on_board"},
            ],
        },
    ],
}


@pytest.mark.parametrize("scenario", [SCENARIO])
async def test_RP_01_a_RP_04_RS_06_quatre_jours_de_pannes(api, db, tasks, scenario):
    async def wait(task_id: str) -> str:
        return str((await tasks.run(db, task_id)).id)

    hooks = run_days.Hooks(wait=wait, conservation=run_days.session_conservation(db))
    reports = await run_days.run_days(api, scenario, hooks=hooks, admin=ADMIN)
    assert [r.rank for r in reports] == [1, 2, 3, 4]
    for report in reports:
        assert report.conservation_ok is True, report.lines()
        for incident in report.incidents:
            assert incident.status == "fait", (incident.kind, incident.message)
    messages = {r.rank: [i.message for i in r.incidents] for r in reports}
    assert "transfer_on_site" in messages[1][0] and "loss" in messages[2][0]
    assert "reload_at_depot" in messages[3][0] and "gardé à bord" in messages[3][1]
