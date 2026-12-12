"""Tests for 60Hz Math Engine, Built-In Racing Math Pack, Custom Math Builder, Watch Metrics & Fluid Precision."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.ibt_inspector import _resample_channel_to_grid
from app.services.math_engine import (
    MathFormulaError,
    evaluate_math_formula,
    validate_and_extract_dependencies,
)
from tests.conftest import build_synthetic_ibt


def test_math_engine_ast_safety_and_functions() -> None:
    """Verify arithmetic, racing helpers, safe divide-by-zero, and AST sandbox rejections."""
    n = 120
    t = np.linspace(0.0, 2.0, n)
    arrays = {
        "LFrideHeight": 0.050 + 0.004 * np.sin(2.0 * np.pi * t),
        "RFrideHeight": 0.048 + 0.002 * np.cos(2.0 * np.pi * t),
        "Speed": np.linspace(20.0, 60.0, n),
        "Zeros": np.zeros(n),
    }

    # Arithmetic & avg
    avg_rh = evaluate_math_formula("avg(LFrideHeight, RFrideHeight) * 1000", arrays, dt_sec=1.0 / 60.0)
    expected_avg = 0.5 * (arrays["LFrideHeight"] + arrays["RFrideHeight"]) * 1000.0
    assert np.allclose(avg_rh, expected_avg, atol=1e-6)

    # Smooth & rate/deriv & clamp & if & sqrt
    sm = evaluate_math_formula("smooth(LFrideHeight * 1000, 0.12)", arrays, dt_sec=1.0 / 60.0)
    assert sm.shape == (n,)
    assert np.std(sm) <= np.std(arrays["LFrideHeight"] * 1000.0) + 1e-9

    rt = evaluate_math_formula("rate(Speed)", arrays, dt_sec=2.0 / (n - 1))
    assert np.allclose(rt[5:-5], 20.0, atol=0.2)

    clamped = evaluate_math_formula("clamp(Speed, 25, 45)", arrays)
    assert np.min(clamped) >= 25.0 - 1e-9
    assert np.max(clamped) <= 45.0 + 1e-9

    cond = evaluate_math_formula("if(Speed > 40, 1, 0)", arrays)
    assert set(np.unique(cond)).issubset({0.0, 1.0})

    sq = evaluate_math_formula("sqrt(Speed - 100)", arrays)  # safely clamped at 0
    assert np.allclose(sq, 0.0)

    # Safe divide by zero
    divz = evaluate_math_formula("Speed / Zeros", arrays)
    assert np.allclose(divz, 0.0)

    # Security rejections
    for bad in (
        "__import__('os').system('echo hi')",
        "Speed.__class__",
        "(lambda x: x)(Speed)",
        "[x for x in Speed]",
        "open('secret.txt')",
    ):
        with pytest.raises(MathFormulaError):
            validate_and_extract_dependencies(bad)


def test_resample_precision_avoids_0_1mm_staircase() -> None:
    """Verify _resample_channel_to_grid preserves >4 decimal precision for meter-based ride heights."""
    dist = np.linspace(0.0, 1.0, 250)
    # 0.050123 m -> 50.123 mm (4 decimal places in meters would quantize to 50.1 mm!)
    rh_m = 0.050123 + 0.000456 * np.sin(2.0 * np.pi * dist)
    grid = np.linspace(0.0, 0.999, 1000)
    resampled = _resample_channel_to_grid(dist, rh_m, grid)
    # Mid-curve value must preserve 6 decimals (sub-0.01 mm precision)
    assert resampled[0] == pytest.approx(0.050123, abs=1e-6)
    assert any(abs(v * 1000.0 - round(v * 1000.0, 1)) > 0.01 for v in resampled)


def test_builtin_math_pack_custom_crud_preview_and_watch_flow(tmp_path: Path, temp_db: Path) -> None:
    """Verify built-in pack, custom math CRUD & scopes, live preview, overlay diffs, and engineer alerts."""
    syn1 = build_synthetic_ibt(tmp_path / "gt3_run1.ibt", rear_wing_deg=2)
    syn2 = build_synthetic_ibt(tmp_path / "gt3_run2.ibt", rear_wing_deg=4)
    client = TestClient(app)

    sid1 = client.post("/api/sessions/import", json={"file_path": str(syn1)}).json()["session_id"]
    sid2 = client.post("/api/sessions/import", json={"file_path": str(syn2)}).json()["session_id"]

    # 1. Built-in Math Pack on /api/sessions/{sid}/ibt/channels
    ch_resp = client.get(
        f"/api/sessions/{sid1}/ibt/channels",
        params={
            "lap_number": 1,
            "channels": "Math_AeroRake,Math_FrontAvgRH,Math_CombinedG,Math_LFShockVel,Math_PedalOverlap",
        },
    )
    assert ch_resp.status_code == 200
    ch_map = ch_resp.json()["channels"]
    for key in ("Math_AeroRake", "Math_FrontAvgRH", "Math_CombinedG", "Math_LFShockVel", "Math_PedalOverlap"):
        assert key in ch_map
        assert ch_map[key]["is_math"] is True
        assert len(ch_map[key]["values"]) == 1000
    assert ch_map["Math_FrontAvgRH"]["mean"] > 20.0

    # 2. Live Preview: valid, syntax error, and missing channel
    p_ok = client.post(
        f"/api/sessions/{sid1}/ibt/math/preview",
        json={"lap_number": 1, "formula": "avg(LFrideHeight, RFrideHeight) * 1000", "unit": "mm"},
    )
    assert p_ok.status_code == 200
    assert p_ok.json()["valid"] is True
    assert len(p_ok.json()["preview_values"]) == 120

    p_bad = client.post(
        f"/api/sessions/{sid1}/ibt/math/preview",
        json={"lap_number": 1, "formula": "Speed.__class__", "unit": ""},
    )
    assert p_bad.status_code == 200
    assert p_bad.json()["valid"] is False
    assert p_bad.json()["error"]

    p_miss = client.post(
        f"/api/sessions/{sid1}/ibt/math/preview",
        json={"lap_number": 1, "formula": "NonExistentSensor * 2", "unit": ""},
    )
    assert p_miss.status_code == 200
    assert p_miss.json()["valid"] is False
    assert "NonExistentSensor" in p_miss.json()["missing_channels"]

    # 3. Custom Math CRUD & Scope filtering
    c_gt3 = client.post(
        "/api/ibt/math",
        json={
            "name": "Front Min Height",
            "formula": "min(LFrideHeight, RFrideHeight) * 1000",
            "unit": "mm",
            "description": "Minimum front ride height",
            "scope_type": "car_group",
            "scope_value": "gt3",
            "watch_enabled": True,
            "alert_op": "lt",
            "alert_threshold": 55.0,
            "alert_label": "Front RH below 55 mm",
        },
    )
    assert c_gt3.status_code == 200
    custom_item = c_gt3.json()["math_channel"]
    custom_key = custom_item["channel_key"]
    assert custom_key.startswith("Custom_")

    # Create a different car-scoped formula that shouldn't appear for Ford Mustang GT3
    c_other = client.post(
        "/api/ibt/math",
        json={
            "name": "Ferrari Only Metric",
            "formula": "Speed * 3.6",
            "unit": "km/h",
            "scope_type": "car",
            "scope_value": "ferrari296gt3",
        },
    )
    assert c_other.status_code == 200
    other_id = c_other.json()["math_channel"]["id"]

    # Toggle Watch on built-in Math_AeroRake
    b_pref = client.put(
        "/api/ibt/math/builtin/Math_AeroRake",
        json={"watch_enabled": True, "alert_op": None, "alert_threshold": None},
    )
    assert b_pref.status_code == 200

    # List scoped math for Mustang GT3
    m_list = client.get("/api/ibt/math", params={"car_path": "fordmustanggt3", "car_group": "gt3"}).json()
    custom_keys = [m["channel_key"] for m in m_list["custom"]]
    assert custom_key in custom_keys
    assert "Custom_FerrariOnlyMetric" not in custom_keys

    # Fetch custom math channel via channels endpoint
    ch_custom = client.get(
        f"/api/sessions/{sid1}/ibt/channels",
        params={"lap_number": 1, "channels": custom_key},
    )
    assert ch_custom.status_code == 200
    assert custom_key in ch_custom.json()["channels"]

    # 4. Watch Metrics endpoint & Corner breakdown & Alert zones
    wm_resp = client.get(f"/api/sessions/{sid1}/ibt/watch-metrics", params={"lap_number": 1})
    assert wm_resp.status_code == 200
    metrics = {m["channel_key"]: m for m in wm_resp.json()["metrics"]}
    assert "Math_AeroRake" in metrics
    assert custom_key in metrics
    assert metrics[custom_key]["alert_triggered"] is True
    assert len(metrics[custom_key]["alert_zones"]) >= 1
    assert len(metrics[custom_key]["corners"]) >= 1
    assert "Front RH below 55 mm" in (metrics[custom_key]["alert_summary"] or "")

    # 5. Overlay includes watch_metric_diffs
    ovl = client.get(
        "/api/ibt/overlay",
        params={
            "base_session_id": sid1,
            "base_lap": 1,
            "comp_session_id": sid2,
            "comp_lap": 1,
            "channels": f"Speed,{custom_key}",
        },
    )
    assert ovl.status_code == 200
    ovl_data = ovl.json()
    assert len(ovl_data["watch_metric_diffs"]) >= 2
    assert custom_key in ovl_data["base"]["channels"]

    # 6. Find Speed / Engineer surfaces triggered Watch Metric alerts read-only
    eng = client.get(f"/api/sessions/{sid1}/engineer")
    assert eng.status_code == 200
    alerts = eng.json()["watch_metric_alerts"]
    assert any(a["channel_key"] == custom_key and a["alert_triggered"] for a in alerts)

    # 7. Update & Delete custom math channel
    upd = client.put(
        f"/api/ibt/math/{custom_item['id']}",
        json={"name": "Front Min Height Updated", "clear_alert": True},
    )
    assert upd.status_code == 200
    assert upd.json()["math_channel"]["name"] == "Front Min Height Updated"
    assert upd.json()["math_channel"]["alert_op"] is None

    assert client.delete(f"/api/ibt/math/{other_id}").status_code == 200
    assert client.delete(f"/api/ibt/math/{other_id}").status_code == 404
