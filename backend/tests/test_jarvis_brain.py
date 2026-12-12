"""Tests for Step 3 Ask Jarvis Engineering Brain: What-If physics, camber/springs, shocks, SS strategy & API."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.db import init_db
from app.main import app
from app.physics import JarvisAskRequest, answer_jarvis_question
from tests.test_nascar_nextgen import _build_synthetic_nextgen_ibt


def test_jarvis_what_if_rf_spring_and_lf_collar_pocono(tmp_path: Path, temp_db: Path) -> None:
    """Verify Standard-unit multi-knob What-If converts +100 lbs RF spring & +2 clicks LF collar cleanly."""
    init_db(temp_db)
    ibt_path = _build_synthetic_nextgen_ibt(
        tmp_path / "stockcars chevycamarozl12022_pocono 2016 2026-11-29 16-48-19.ibt",
        rf_spring_n_mm=700.0,
        cross_weight_pct=52.3,
    )
    client = TestClient(app)
    imp = client.post("/api/sessions/import", json={"file_path": str(ibt_path)})
    assert imp.status_code == 200

    res = answer_jarvis_question(
        JarvisAskRequest(
            car_path="stockcars chevycamarozl12022",
            track_name="pocono 2016",
            question="What happens to my dynamic RF height and camber if I go +100 lbs on RF spring and +2 clicks on LF collar?",
            run_mode="qualifying",
        ),
        db_path=temp_db,
    )
    assert res is not None
    assert res.intent == "what_if_simulation"
    assert res.target_values is not None
    assert res.target_values["rf_spring_n_mm"] == 717.5
    assert res.target_values["lf_collar_mm"] == 110.0

    change_keys = {c["key"]: c["delta_value"] for c in res.garage_changes}
    assert change_keys["rf_spring_n_mm"] == 17.5
    assert change_keys["lf_collar_mm"] == 2.0

    metric_labels = [m.label for m in res.metrics]
    assert any("Right Front Dynamic HS Avg RH" in lbl for lbl in metric_labels)
    assert any("Right Front Est. Peak Dynamic Camber" in lbl for lbl in metric_labels)
    assert any("Cross Weight" in lbl for lbl in metric_labels)


def test_jarvis_goal_solver_shock_camber_and_http_api(tmp_path: Path, temp_db: Path) -> None:
    """Verify Goal Solver, Camber/Spring query, Shock query, and POST /api/crew/ask validation."""
    init_db(temp_db)
    ibt_path = _build_synthetic_nextgen_ibt(
        tmp_path / "stockcars chevycamarozl12022_pocono 2016 2026-11-29 16-48-19.ibt",
    )
    client = TestClient(app)
    client.post("/api/sessions/import", json={"file_path": str(ibt_path)})

    # 1. Empty question -> HTTP 400
    bad = client.post(
        "/api/crew/ask",
        json={
            "car_path": "stockcars chevycamarozl12022",
            "track_name": "pocono 2016",
            "question": "   ",
        },
    )
    assert bad.status_code == 400

    # 2. Unknown car -> HTTP 404
    missing = client.post(
        "/api/crew/ask",
        json={
            "car_path": "unknown_car_xyz",
            "track_name": "pocono 2016",
            "question": "How do I find 0.05s here?",
        },
    )
    assert missing.status_code == 404

    # 3. Coupled Goal Solver over HTTP ("Take out wedge without changing front height")
    goal_resp = client.post(
        "/api/crew/ask",
        json={
            "car_path": "stockcars chevycamarozl12022",
            "track_name": "pocono 2016",
            "run_mode": "qualifying",
            "question": "Take out wedge without changing front height",
        },
    )
    assert goal_resp.status_code == 200
    goal_data = goal_resp.json()
    assert goal_data["intent"] == "goal_solver"
    chg = {c["key"]: c["delta_value"] for c in goal_data["garage_changes"]}
    assert chg["lf_collar_mm"] == -1.0
    assert chg["rf_collar_mm"] == 1.0

    # 4. Camber & spring compression query
    cam_resp = client.post(
        "/api/crew/ask",
        json={
            "car_path": "stockcars chevycamarozl12022",
            "track_name": "pocono 2016",
            "question": "What is my static spring compression and dynamic camber gain?",
        },
    )
    assert cam_resp.status_code == 200
    cam_data = cam_resp.json()
    assert cam_data["intent"] == "camber_spring_query"
    assert len(cam_data["metrics"]) == 4

    # 5. Shock histogram guide query
    shk_resp = client.post(
        "/api/crew/ask",
        json={
            "car_path": "stockcars chevycamarozl12022",
            "track_name": "pocono 2016",
            "question": "Read my shock histograms",
        },
    )
    assert shk_resp.status_code == 200
    shk_data = shk_resp.json()
    assert shk_data["intent"] == "shock_query"
    assert len(shk_data["metrics"]) == 4

    # 6. Crew Chief brief endpoint returns proactive chief_briefing + branching playbook on Next Gen
    brief_resp = client.post(
        "/api/crew/brief",
        json={
            "car_path": "stockcars chevycamarozl12022",
            "track_name": "pocono 2016",
            "run_mode": "qualifying",
        },
    )
    assert brief_resp.status_code == 200
    brief_data = brief_resp.json()
    cb = brief_data.get("chief_briefing")
    assert cb is not None
    assert cb["situation_read"]
    assert len(cb["unprompted_insights"]) >= 2
    assert brief_data["proposals"]
    for p in brief_data["proposals"]:
        assert p.get("if_faster_next")
        assert p.get("if_slower_pivot")
