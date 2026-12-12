"""FastAPI REST endpoint tests covering import, upload, baseline inspection & A/B comparison."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from tests.conftest import REAL_BASE_IBT, REAL_MOD_IBT, build_synthetic_ibt


def test_health_and_car_endpoints(temp_db: Path) -> None:
    with TestClient(app) as client:
        r_health = client.get("/api/health")
        assert r_health.status_code == 200
        assert r_health.json()["status"] == "ok"

        r_cars = client.get("/api/cars")
        assert r_cars.status_code == 200
        car_paths = [c["car_path"] for c in r_cars.json()["cars"]]
        assert "fordmustanggt3" in car_paths

        r_mustang = client.get("/api/cars/fordmustanggt3")
        assert r_mustang.status_code == 200
        assert len(r_mustang.json()["parameters"]) == 11

        r_local = client.get("/api/local-files")
        assert r_local.status_code == 200
        assert r_local.json()["folder"] == "Telemetry Files"
        assert isinstance(r_local.json()["files"], list)


def test_import_idempotency_upload_and_baseline(temp_db: Path, tmp_path: Path) -> None:
    syn_path = build_synthetic_ibt(tmp_path / "syn_base.ibt")

    with TestClient(app) as client:
        r1 = client.post("/api/sessions/import", json={"file_path": str(syn_path)})
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["already_existed"] is False
        assert d1["clean_lap_count"] == 1
        assert d1["best_clean_lap_number"] == 2
        sid = d1["session_id"]

        # Re-importing identical file should be idempotent
        r2 = client.post("/api/sessions/import", json={"file_path": str(syn_path)})
        assert r2.status_code == 200
        assert r2.json()["already_existed"] is True
        assert r2.json()["session_id"] == sid

        # Inspect baseline
        r_base = client.get(f"/api/sessions/{sid}/baseline")
        assert r_base.status_code == 200
        payload = r_base.json()
        assert payload["canonical_setup"]["effective_brake_bias_pct"] == pytest.approx(52.5)
        assert payload["canonical_setup"]["brake_bias_source"] == "live_telemetry"
        assert len(payload["live_override_notes"]) == 1
        assert payload["calibration"]["status"] == "uncalibrated"
        assert len(payload["profile"]["lap_dist_pct"]) == 1000

        # Upload a modified synthetic file via multipart endpoint
        mod_path = build_synthetic_ibt(tmp_path / "syn_mod.ibt", rear_wing_deg=1, rear_arb=2)
        with open(mod_path, "rb") as fh:
            r_up = client.post(
                "/api/sessions/upload",
                files={"file": ("daytona_mod_upload.ibt", fh, "application/octet-stream")},
            )
        assert r_up.status_code == 200
        assert r_up.json()["file_name"] == "daytona_mod_upload.ibt"


@pytest.mark.skipif(not REAL_BASE_IBT.is_file() or not REAL_MOD_IBT.is_file(), reason="Real Daytona .ibt files not present")
def test_real_daytona_import_and_fuel_matched_compare(temp_db: Path) -> None:
    with TestClient(app) as client:
        r_base = client.post("/api/sessions/import", json={"file_path": str(REAL_BASE_IBT)})
        assert r_base.status_code == 200
        base_id = r_base.json()["session_id"]

        # With only 1 session imported, simulation starts uncalibrated
        r_sim_uncal = client.post(
            "/api/simulate",
            json={
                "session_id": base_id,
                "click_deltas": {
                    "rear_wing_deg": -1,
                    "front_arb_blades": -2,
                    "rear_arb_blades": -2,
                    "rear_bump_gap_mm": -4,
                },
                "use_calibration": True,
            },
        )
        assert r_sim_uncal.status_code == 200
        sim_uncal = r_sim_uncal.json()
        assert sim_uncal["calibration"]["status"] == "uncalibrated"
        assert len(sim_uncal["garage_change_sheet"]["changes"]) == 4
        assert len(sim_uncal["race_engineer_summary"]) >= 3

        # Importing the 2nd Daytona session automatically runs Auto-RSI Calibration
        r_mod = client.post("/api/sessions/import", json={"file_path": str(REAL_MOD_IBT)})
        assert r_mod.status_code == 200
        mod_id = r_mod.json()["session_id"]

        r_cmp = client.get(f"/api/sessions/compare?base_id={base_id}&mod_id={mod_id}&match_fuel=true")
        assert r_cmp.status_code == 200
        cmp_data = r_cmp.json()

        # Fuel-matched mode should match Baseline Lap 2 against Modified Lap 4
        assert cmp_data["baseline"]["lap"]["lap_number"] == 2
        assert cmp_data["modified"]["lap"]["lap_number"] == 4
        assert len(cmp_data["live_override_notes"]) >= 1
        assert "54.0%" in cmp_data["live_override_notes"][0]

        deltas = cmp_data["telemetry_deltas"]
        assert deltas["lap_time_sec"] < -0.7
        assert deltas["hs_avg_lr_mm"] > 1.5
        assert deltas["hs_avg_rr_mm"] > 1.5
        assert deltas["min_rr_mm"] > 1.5  # Lifted from -1.58 mm bottoming to +0.60 mm clean

        diffs = {d["key"]: d for d in cmp_data["v1_setup_diffs"]}
        assert diffs["rear_wing_deg"]["delta_value"] == pytest.approx(-1.0)
        assert diffs["rear_bump_gap_mm"]["delta_value"] == pytest.approx(-4.0)
        assert "effective_brake_bias_pct" not in diffs

        assert cmp_data["rsi_pair_eligibility"]["eligible_for_rsi_calibration"] is True

        r_status = client.get("/api/calibration/fordmustanggt3?track_name=daytona%202011%20road")
        assert r_status.status_code == 200
        st_data = r_status.json()
        assert st_data["active"]["status"] == "calibrated_car_track"
        assert len(st_data["audits"]) >= 1
        assert st_data["audits"][0]["accepted"] is True
        assert st_data["audits"][0]["pred_rh_rmse_after_mm"] <= st_data["audits"][0]["pred_rh_rmse_before_mm"]
        assert st_data["observed_bounds"]["rear_wing_deg"]["min_observed"] == pytest.approx(1.0)
        assert st_data["observed_bounds"]["rear_wing_deg"]["max_observed"] == pytest.approx(2.0)

        r_sim_off = client.post(
            "/api/simulate",
            json={
                "session_id": base_id,
                "click_deltas": {"rear_wing_deg": -1, "rear_bump_gap_mm": -4},
                "use_calibration": False,
            },
        )
        assert r_sim_off.status_code == 200
        assert r_sim_off.json()["calibration"]["status"] == "uncalibrated"

        r_sim_cal = client.post(
            "/api/simulate",
            json={
                "session_id": base_id,
                "click_deltas": {"rear_wing_deg": -1, "rear_bump_gap_mm": -4},
                "use_calibration": True,
            },
        )
        assert r_sim_cal.status_code == 200
        assert r_sim_cal.json()["calibration"]["status"] == "calibrated_car_track"


def test_user_settings_persistence_and_validation(temp_db: Path) -> None:
    with TestClient(app) as client:
        r_init = client.get("/api/settings")
        assert r_init.status_code == 200
        init_payload = r_init.json()
        assert init_payload["has_saved_settings"] is False
        assert init_payload["settings"] == {
            "units": "metric",
            "theme": "S4SGoldBlue",
            "font_scale": 1.0,
            "high_contrast": False,
            "default_tab": "reader",
            "show_experimental_tabs": False,
        }

        r_put = client.put(
            "/api/settings",
            json={
                "units": "standard",
                "font_scale": 1.3,
                "high_contrast": True,
                "theme": "StealthDark",
                "default_tab": "setup",
                "show_experimental_tabs": True,
            },
        )
        assert r_put.status_code == 200
        put_payload = r_put.json()
        assert put_payload["has_saved_settings"] is True
        assert put_payload["settings"] == {
            "units": "standard",
            "theme": "StealthDark",
            "font_scale": 1.3,
            "high_contrast": True,
            "default_tab": "setup",
            "show_experimental_tabs": True,
        }

        r_read = client.get("/api/settings")
        assert r_read.status_code == 200
        assert r_read.json()["has_saved_settings"] is True
        assert r_read.json()["settings"]["units"] == "standard"
        assert r_read.json()["settings"]["font_scale"] == pytest.approx(1.3)

        # Partial update with integer JSON 1 for font_scale should preserve existing fields
        r_partial = client.put("/api/settings", json={"font_scale": 1})
        assert r_partial.status_code == 200
        partial_settings = r_partial.json()["settings"]
        assert partial_settings["font_scale"] == pytest.approx(1.0)
        assert partial_settings["units"] == "standard"
        assert partial_settings["high_contrast"] is True

        # Invalid units or font_scale should be rejected with 422
        r_bad_unit = client.put("/api/settings", json={"units": "furlongs"})
        assert r_bad_unit.status_code == 422

        r_bad_scale = client.put("/api/settings", json={"font_scale": 5.0})
        assert r_bad_scale.status_code == 422
