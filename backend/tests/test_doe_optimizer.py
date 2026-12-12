"""Tests for DOE Lab: GP surrogate optimization, orthogonal matrix generation, and run auto-matching."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from app.cars import get_car_adapter
from app.db import init_db
from app.main import app
from app.parser.lap_filter import serialize_binned_profile
from app.physics import DoeAnalyzeRequest, analyze_doe_track


def _insert_raw_nextgen_session(
    db_path: Path,
    *,
    sha: str,
    file_name: str,
    lap_time_sec: float,
    max_speed_mps: float = 88.0,
    track_temp_c: float = 38.0,
    rf_pressure_kpa: float = 345.0,
    front_toe_mm: float = -1.0,
    rf_camber_deg: float = -5.5,
    lr_collar_mm: float = 128.0,
    rf_ls_reb: int = 1,
) -> int:
    init_db(db_path)
    raw_setup = {
        "Tires": {
            "LeftFront": {"ColdPressure": "172 kPa"},
            "LeftRear": {"ColdPressure": "172 kPa"},
            "RightFront": {"ColdPressure": f"{rf_pressure_kpa:g} kPa"},
            "RightRear": {"ColdPressure": "310 kPa"},
        },
        "Chassis": {
            "Front": {"FrontBrakeBias": "47.2%", "CrossWeight": "56.9%"},
            "LeftFront": {
                "RideHeight": "15.0 mm",
                "ShockCollarOffset": "134 mm",
                "SpringRate": "805 N/mm",
                "Camber": "+3.1 deg",
                "ToeIn": "+0 mm",
            },
            "RightFront": {
                "RideHeight": "19.8 mm",
                "ShockCollarOffset": "116 mm",
                "SpringRate": "805 N/mm",
                "Camber": f"{rf_camber_deg:+.1f} deg",
                "ToeIn": f"{front_toe_mm:+.1f} mm",
                "LsRebound": f"{rf_ls_reb} clicks",
            },
            "LeftRear": {
                "ShockCollarOffset": f"{lr_collar_mm:g} mm",
                "SpringRate": "805 N/mm",
                "Camber": "+0.2 deg",
                "ToeIn": "-4 mm",
            },
            "RightRear": {
                "RideHeight": "32.2 mm",
                "ShockCollarOffset": "112 mm",
                "SpringRate": "805 N/mm",
                "Camber": "-1.6 deg",
                "ToeIn": "+4 mm",
            },
            "FrontArb": {"ArbArm": "P5 (stiff)", "Attach": 0},
            "Rear": {"ArbArm": "P5 (stiff)", "ArbPreload": "0.0 Nm", "DiffPreload": "0 Nm", "Attach": 1},
        },
    }
    setup = get_car_adapter("stockcars chevycamarozl12022", 164).extract_setup(raw_setup)
    pct = np.linspace(0.0, 0.999, 100)
    prof = {
        "lap_dist_pct": [round(float(x), 4) for x in pct],
        "elapsed_sec": [round(float(x * lap_time_sec), 4) for x in pct],
        "speed_mps": np.full(100, max_speed_mps).tolist(),
        "lf_rh_mm": np.full(100, 15.0).tolist(),
        "rf_rh_mm": np.full(100, 18.0).tolist(),
        "lr_rh_mm": np.full(100, 18.0).tolist(),
        "rr_rh_mm": np.full(100, 26.0).tolist(),
        "cfsr_rh_mm": np.full(100, 15.0).tolist(),
        "steer_rad": np.zeros(100).tolist(),
        "yaw_rate_rad_s": np.zeros(100).tolist(),
        "lat_accel_mps2": np.zeros(100).tolist(),
        "long_accel_mps2": np.zeros(100).tolist(),
        "throttle": np.ones(100).tolist(),
        "brake": np.zeros(100).tolist(),
        "brake_abs": np.zeros(100).tolist(),
    }
    blob = sqlite3.Binary(serialize_binned_profile(prof))
    with sqlite3.connect(str(db_path)) as conn:
        cur = conn.execute(
            """
            INSERT INTO sessions (
                file_sha256, file_name, file_path, imported_at, car_path, car_id, car_name,
                track_name, track_display_name, track_length_km, track_temp_c, air_temp_c,
                raw_car_setup_json, canonical_setup_json, best_clean_lap_number, best_clean_lap_time_sec,
                clean_lap_count, total_lap_count, timing_version, has_physics_profile
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 1, 1, 5, 1)
            """,
            (
                sha,
                file_name,
                f"C:/tmp/{file_name}",
                datetime.now(timezone.utc).isoformat(),
                "stockcars chevycamarozl12022",
                164,
                "NASCAR Next Gen Chevrolet Camaro ZL1",
                "daytona 2011 oval",
                "Daytona International Speedway",
                4.02,
                track_temp_c,
                25.0,
                json.dumps(raw_setup),
                setup.model_dump_json(),
                lap_time_sec,
            ),
        )
        sid = int(cur.lastrowid)
        conn.execute(
            """
            INSERT INTO laps (
                session_id, lap_number, row_count, duration_sec, is_clean, exclusion_reason,
                min_dist_pct, max_dist_pct, pit_samples, fuel_start_l, fuel_end_l, fuel_avg_l,
                min_speed_mps, max_speed_mps, live_brake_bias_pct, ride_height_source,
                hs_avg_lf_mm, hs_avg_rf_mm, hs_avg_lr_mm, hs_avg_rr_mm, hs_avg_cfsr_mm,
                min_lf_mm, min_rf_mm, min_lr_mm, min_rr_mm, min_cfsr_mm, bottoming_pct,
                timing_source, is_official_lap, off_track_samples, binned_profile_blob
            ) VALUES (?, 1, 200, ?, 1, NULL, 0.0, 0.999, 0, 10.0, 8.0, 9.0, 85.0, ?, 47.2, 'direct_sensor',
                      15.0, 18.0, 18.0, 26.0, 15.0, 8.0, 8.0, 8.0, 12.0, 8.0, 0.0, 'iracing_official', 1, 0, ?)
            """,
            (sid, lap_time_sec, max_speed_mps, blob),
        )
    return sid


def _true_lap_time(p_kpa: float, toe_mm: float, cam_deg: float, collar_mm: float) -> float:
    # Smooth synthetic Daytona Q bowl with optimum near RF P=380 kPa, Toe=0 mm, Camber=-4.2 deg, LR Collar=125 mm
    return (
        49.760
        + 0.00008 * ((p_kpa - 380.0) ** 2)
        + 0.028 * ((toe_mm - 0.0) ** 2)
        + 0.035 * ((cam_deg - (-4.2)) ** 2)
        + 0.014 * ((collar_mm - 125.0) ** 2)
    )


def test_doe_surrogate_recovers_nonlinear_optimum_on_synthetic_data(temp_db: Path) -> None:
    """With 12 structured runs across 4 knobs, GP surrogate fits with high LOO R2 and formulates faster setup."""
    samples = [
        (330.0, -3.0, -6.0, 130.0),
        (330.0, 1.0, -3.0, 123.0),
        (360.0, -2.0, -5.5, 129.0),
        (360.0, 0.0, -3.5, 127.0),
        (395.0, -2.0, -3.5, 128.0),
        (395.0, 1.0, -5.5, 124.0),
        (345.0, -1.0, -5.0, 126.0),
        (370.0, -1.0, -4.5, 124.0),
        (385.0, 1.0, -4.0, 127.0),
        (355.0, 0.0, -4.0, 129.0),
        (375.0, -1.0, -5.0, 125.0),
        (350.0, 0.0, -4.8, 126.0),
    ]
    for i, (p_kpa, toe_mm, cam_deg, collar_mm) in enumerate(samples, start=1):
        lt = _true_lap_time(p_kpa, toe_mm, cam_deg, collar_mm)
        _insert_raw_nextgen_session(
            temp_db,
            sha=f"doe_fit_{i}",
            file_name=f"ng_daytona_{i}.ibt",
            lap_time_sec=lt,
            rf_pressure_kpa=p_kpa,
            front_toe_mm=toe_mm,
            rf_camber_deg=cam_deg,
            lr_collar_mm=collar_mm,
        )

    res = analyze_doe_track(
        DoeAnalyzeRequest(
            car_path="stockcars chevycamarozl12022",
            track_name="daytona 2011 oval",
            objective="lap_time",
            ignore_incidental_drift=False,
        ),
        db_path=temp_db,
    )
    assert res is not None
    assert res["included_run_count"] == 12
    assert res["active_knob_count"] == 4
    assert res["loo_r2"] is not None and res["loo_r2"] > 0.70
    assert res["confidence_tier"] == "high"
    assert len(res["formulated_setups"]) >= 1

    best_formulated = res["formulated_setups"][0]
    assert best_formulated["predicted_metric"] < res["base_metric"]
    # Ground-truth check: formulated optimum must genuinely be faster on true objective than best training sample
    tv = best_formulated["target_values"]
    true_formulated = _true_lap_time(
        tv["Tires.RightFront.ColdPressure"],
        tv["Chassis.RightFront.ToeIn"],
        tv["Chassis.RightFront.Camber"],
        tv["Chassis.LeftRear.ShockCollarOffset"],
    )
    assert true_formulated < res["base_metric"]


def test_doe_orthogonal_matrix_generation_persistence_and_auto_match(temp_db: Path) -> None:
    """L8 orthogonal matrix has uncorrelated columns, persists in SQLite, and auto-matches logged .ibt runs."""
    _insert_raw_nextgen_session(
        temp_db,
        sha="mat_base",
        file_name="ng_daytona_base.ibt",
        lap_time_sec=49.900,
        rf_pressure_kpa=345.0,
        front_toe_mm=-1.0,
        rf_camber_deg=-5.5,
        lr_collar_mm=128.0,
        rf_ls_reb=1,
    )
    client = TestClient(app)

    gen = client.post(
        "/api/doe/matrix/generate",
        json={
            "car_path": "stockcars chevycamarozl12022",
            "track_name": "daytona 2011 oval",
            "name": "Daytona Q Untested Matrix",
            "objective": "lap_time",
            "factors": [
                {"key": "Tires.RightFront.ColdPressure", "low_value": 330.0, "high_value": 360.0},
                {"key": "Chassis.RightFront.ToeIn", "low_value": -2.0, "high_value": 0.0},
                {"key": "Chassis.RightFront.Camber", "low_value": -5.5, "high_value": -4.5},
                {"key": "Chassis.RightFront.LsRebound", "low_value": 1.0, "high_value": 5.0},
            ],
            "save_study": True,
        },
    )
    assert gen.status_code == 200
    study = gen.json()["study"]
    assert study["total_runs"] == 8
    assert study["completed_count"] == 0

    # Verify strict column orthogonality across all 4 factors (+/-1 balance + 0 dot products)
    fkeys = [f["key"] for f in study["factors"]]
    signs = np.array([[1.0 if row["levels"][fk] == "HIGH" else -1.0 for fk in fkeys] for row in study["matrix"]])
    assert np.all(signs.sum(axis=0) == 0.0)
    gram = signs.T @ signs
    assert np.allclose(gram, 8.0 * np.eye(4))

    # Insert a newly completed run matching Matrix Row #1
    row1 = study["matrix"][0]["target_values"]
    _insert_raw_nextgen_session(
        temp_db,
        sha="mat_run1",
        file_name="ng_daytona_row1.ibt",
        lap_time_sec=49.840,
        rf_pressure_kpa=row1["Tires.RightFront.ColdPressure"],
        front_toe_mm=row1["Chassis.RightFront.ToeIn"],
        rf_camber_deg=row1["Chassis.RightFront.Camber"],
        rf_ls_reb=int(round(row1["Chassis.RightFront.LsRebound"])),
    )

    listed = client.get("/api/doe/studies", params={"car_path": "stockcars chevycamarozl12022"})
    assert listed.status_code == 200
    studies = listed.json()["studies"]
    assert len(studies) == 1
    assert studies[0]["completed_count"] == 1
    assert studies[0]["matrix"][0]["status"] == "completed"
    assert abs(studies[0]["matrix"][0]["matched_metric"] - 49.840) < 1e-3

    deleted = client.delete(f"/api/doe/studies/{study['id']}")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True


def test_doe_handles_underdetermined_small_sample_honestly(temp_db: Path) -> None:
    """Few runs relative to many varying knobs must report 'underdetermined' honestly without crashing."""
    _insert_raw_nextgen_session(temp_db, sha="u1", file_name="u1.ibt", lap_time_sec=49.95, rf_pressure_kpa=340.0, front_toe_mm=-1.0, rf_camber_deg=-5.5, lr_collar_mm=127.0)
    _insert_raw_nextgen_session(temp_db, sha="u2", file_name="u2.ibt", lap_time_sec=49.90, rf_pressure_kpa=345.0, front_toe_mm=0.0, rf_camber_deg=-5.0, lr_collar_mm=128.0)
    _insert_raw_nextgen_session(temp_db, sha="u3", file_name="u3.ibt", lap_time_sec=49.93, rf_pressure_kpa=350.0, front_toe_mm=1.0, rf_camber_deg=-4.5, lr_collar_mm=129.0)

    client = TestClient(app)
    resp = client.post(
        "/api/doe/analyze",
        json={
            "car_path": "stockcars chevycamarozl12022",
            "track_name": "daytona 2011 oval",
            "objective": "lap_time",
            "ignore_incidental_drift": False,
        },
    )
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["confidence_tier"] == "underdetermined"
    assert len(payload["auto_pick_untested_keys"]) >= 2


def test_doe_matrix_auto_match_forgives_iracing_garage_snapping(temp_db: Path) -> None:
    """Span-aware matching credits a run within iRacing rounding/cap snap (e.g. 805 vs 814 spring) while rejecting opposite side."""
    from app.db.database import create_doe_study
    from app.physics.doe_optimizer import match_study_runs_to_sessions

    _insert_raw_nextgen_session(
        temp_db,
        sha="snap_r1",
        file_name="ng_snap_r1.ibt",
        lap_time_sec=50.221,
        lr_collar_mm=126.0,
    )
    # Inject real iRacing 805 N/mm ceiling + ±0.5 mm rounded collar against 814 N/mm & 454 N/mm targets
    raw_override = {
        "Tires": {"LeftFront": {"ColdPressure": "172 kPa"}, "LeftRear": {"ColdPressure": "172 kPa"}, "RightFront": {"ColdPressure": "345 kPa"}, "RightRear": {"ColdPressure": "310 kPa"}},
        "Chassis": {
            "RightRear": {"SpringRate": "805 N/mm", "ShockCollarOffset": "114 mm"},
            "RightFront": {"SpringRate": "805 N/mm", "ShockCollarOffset": "118 mm"},
            "LeftRear": {"SpringRate": "455 N/mm", "ShockCollarOffset": "126 mm"},
            "LeftFront": {"SpringRate": "805 N/mm", "ShockCollarOffset": "132 mm"},
        },
    }
    study = create_doe_study(
        name="Snap Tolerance Check",
        car_path="stockcars chevycamarozl12022",
        track_name="daytona 2011 oval",
        objective="lap_time",
        base_session_id=None,
        factors=[
            {"key": "Chassis.LeftRear.SpringRate", "label": "LR Spring", "unit": "N/mm", "step": 9.0, "base_value": 805.0, "low_value": 454.0, "high_value": 814.0},
            {"key": "Chassis.RightFront.SpringRate", "label": "RF Spring", "unit": "N/mm", "step": 8.0, "base_value": 805.0, "low_value": 549.0, "high_value": 813.0},
            {"key": "Chassis.LeftRear.ShockCollarOffset", "label": "LR Shock Collar", "unit": "mm", "step": 1.0, "base_value": 128.0, "low_value": 126.0, "high_value": 130.0},
        ],
        matrix=[
            {
                "run_number": 1,
                "levels": {"Chassis.LeftRear.SpringRate": "LOW", "Chassis.RightFront.SpringRate": "HIGH", "Chassis.LeftRear.ShockCollarOffset": "LOW"},
                "target_values": {"Chassis.LeftRear.SpringRate": 454.0, "Chassis.RightFront.SpringRate": 813.0, "Chassis.LeftRear.ShockCollarOffset": 126.0},
                "changes_from_base": [],
            },
            {
                "run_number": 2,
                "levels": {"Chassis.LeftRear.SpringRate": "HIGH", "Chassis.RightFront.SpringRate": "LOW", "Chassis.LeftRear.ShockCollarOffset": "HIGH"},
                "target_values": {"Chassis.LeftRear.SpringRate": 814.0, "Chassis.RightFront.SpringRate": 549.0, "Chassis.LeftRear.ShockCollarOffset": 130.0},
                "changes_from_base": [],
            },
        ],
        db_path=temp_db,
    )
    matched = match_study_runs_to_sessions(
        study,
        [{"id": 99, "file_name": "ng_snap_r1.ibt", "best_clean_lap_time_sec": 50.221, "raw_car_setup": raw_override}],
    )
    assert matched["completed_count"] == 1
    assert matched["matrix"][0]["status"] == "completed"
    assert matched["matrix"][1]["status"] == "pending"


def test_doe_tech_rules_persistence_and_track_override(temp_db: Path) -> None:
    """Tech rules save per car default with track override and work cleanly through FastAPI REST."""
    _insert_raw_nextgen_session(temp_db, sha="tr1", file_name="tr1.ibt", lap_time_sec=49.9)
    client = TestClient(app)

    put_def = client.put(
        "/api/doe/tech-rules",
        json={
            "car_path": "stockcars chevycamarozl12022",
            "track_name": "",
            "output_limits": {"lf_rh_mm": {"min": 12.7, "max": 76.2}, "rf_rh_mm": {"min": 12.7, "max": 76.2}},
            "knob_limits": {"Tires.LeftFront.ColdPressure": {"min": 150.0, "max": 380.0}},
        },
    )
    assert put_def.status_code == 200
    assert put_def.json()["tech_rules"]["effective"]["output_limits"]["lf_rh_mm"]["min"] == 12.7

    put_ovr = client.put(
        "/api/doe/tech-rules",
        json={
            "car_path": "stockcars chevycamarozl12022",
            "track_name": "daytona 2011 oval",
            "output_limits": {"lf_rh_mm": {"min": 13.5, "max": 76.2}},
            "knob_limits": {},
        },
    )
    assert put_ovr.status_code == 200
    eff = put_ovr.json()["tech_rules"]["effective"]
    assert eff["output_limits"]["lf_rh_mm"]["min"] == 13.5
    assert eff["output_limits"]["rf_rh_mm"]["min"] == 12.7
    assert eff["knob_limits"]["Tires.LeftFront.ColdPressure"]["min"] == 150.0

    del_ovr = client.delete(
        "/api/doe/tech-rules",
        params={"car_path": "stockcars chevycamarozl12022", "track_name": "daytona 2011 oval"},
    )
    assert del_ovr.status_code == 200
    assert del_ovr.json()["deleted"] is True


def test_doe_tech_guardrails_filter_optimum_and_autorepair_matrix(temp_db: Path) -> None:
    """Empirical collar/spring -> RH predictor catches sub-0.5in violations and auto-repairs DOE matrix rows."""
    from app.db.database import upsert_car_tech_rules
    from app.physics import DoeFactorInput, DoeMatrixRequest, generate_doe_matrix

    # Insert 12 varied Next Gen collar + spring sessions with realistic LF static RH coupling:
    # Base: LF_c=134 -> LF_RH=15.0 mm (~0.59 in). Soft spring or higher LF collar drops LF static RH below 12.7 mm (0.50 in).
    rng = np.random.default_rng(7)
    init_db(temp_db)
    for i in range(12):
        lf_c = float(130 + (i % 5) * 2)
        rf_c = float(114 + (i % 4) * 2)
        lr_c = float(126 + (i % 3) * 2)
        rr_c = float(110 + (i % 4) * 2)
        lf_k = float(600 + (i % 4) * 70)
        lf_rh = 15.0 - 1.2 * (lf_c - 134.0) + 0.4 * (rf_c - 116.0) - 8.0 * (1000.0 / lf_k - 1000.0 / 805.0)
        rf_rh = 19.8 - 1.1 * (rf_c - 116.0) + 0.3 * (lf_c - 134.0)
        rr_rh = 32.2 - 1.0 * (rr_c - 112.0)
        raw_setup = {
            "Tires": {"LeftFront": {"ColdPressure": "172 kPa"}, "LeftRear": {"ColdPressure": "172 kPa"}, "RightFront": {"ColdPressure": "345 kPa"}, "RightRear": {"ColdPressure": "310 kPa"}},
            "Chassis": {
                "Front": {"FrontBrakeBias": "47.2%", "CrossWeight": "56.9%"},
                "LeftFront": {"RideHeight": f"{lf_rh:.2f} mm", "ShockCollarOffset": f"{lf_c:g} mm", "SpringRate": f"{lf_k:g} N/mm", "Camber": "+3.1 deg", "ToeIn": "+0 mm"},
                "RightFront": {"RideHeight": f"{rf_rh:.2f} mm", "ShockCollarOffset": f"{rf_c:g} mm", "SpringRate": "805 N/mm", "Camber": "-5.5 deg", "ToeIn": "-1 mm"},
                "LeftRear": {"ShockCollarOffset": f"{lr_c:g} mm", "SpringRate": "805 N/mm", "Camber": "+0.2 deg", "ToeIn": "-4 mm"},
                "RightRear": {"RideHeight": f"{rr_rh:.2f} mm", "ShockCollarOffset": f"{rr_c:g} mm", "SpringRate": "805 N/mm", "Camber": "-1.6 deg", "ToeIn": "+4 mm"},
                "FrontArb": {"ArbArm": "P5", "Attach": 0},
                "Rear": {"ArbArm": "P5", "ArbPreload": "0.0 Nm", "DiffPreload": "0 Nm", "Attach": 1},
            },
        }
        from app.cars import get_car_adapter
        from app.parser.lap_filter import serialize_binned_profile

        setup = get_car_adapter("stockcars chevycamarozl12022", 164).extract_setup(raw_setup)
        lt = 49.90 + 0.015 * abs(lf_c - 134.0) + 0.01 * rng.random()
        pct = np.linspace(0.0, 0.999, 50)
        blob = sqlite3.Binary(serialize_binned_profile({
            "lap_dist_pct": pct.tolist(),
            "elapsed_sec": (pct * lt).tolist(),
            "speed_mps": np.full(50, 88.0).tolist(),
            "lf_rh_mm": np.full(50, 15.0).tolist(),
            "rf_rh_mm": np.full(50, 18.0).tolist(),
            "lr_rh_mm": np.full(50, 18.0).tolist(),
            "rr_rh_mm": np.full(50, 26.0).tolist(),
            "cfsr_rh_mm": np.full(50, 15.0).tolist(),
            "steer_rad": np.zeros(50).tolist(),
            "yaw_rate_rad_s": np.zeros(50).tolist(),
            "lat_accel_mps2": np.zeros(50).tolist(),
            "long_accel_mps2": np.zeros(50).tolist(),
            "throttle": np.ones(50).tolist(),
            "brake": np.zeros(50).tolist(),
            "brake_abs": np.zeros(50).tolist(),
        }))
        with sqlite3.connect(str(temp_db)) as conn:
            cur = conn.execute(
                """
                INSERT INTO sessions (
                    file_sha256, file_name, file_path, imported_at, car_path, car_id, car_name,
                    track_name, track_display_name, track_length_km, track_temp_c, air_temp_c,
                    raw_car_setup_json, canonical_setup_json, best_clean_lap_number, best_clean_lap_time_sec,
                    clean_lap_count, total_lap_count, timing_version, has_physics_profile
                ) VALUES (?, ?, ?, ?, 'stockcars chevycamarozl12022', 164, 'NASCAR Next Gen',
                          'daytona 2011 oval', 'Daytona', 4.02, 38.0, 25.0, ?, ?, 1, ?, 1, 1, 5, 1)
                """,
                (f"tc_{i}", f"tc_{i}.ibt", f"C:/tmp/tc_{i}.ibt", datetime.now(timezone.utc).isoformat(), json.dumps(raw_setup), setup.model_dump_json(), lt),
            )
            sid = int(cur.lastrowid)
            conn.execute(
                """
                INSERT INTO laps (
                    session_id, lap_number, row_count, duration_sec, is_clean, exclusion_reason,
                    min_dist_pct, max_dist_pct, pit_samples, fuel_start_l, fuel_end_l, fuel_avg_l,
                    min_speed_mps, max_speed_mps, live_brake_bias_pct, ride_height_source,
                    hs_avg_lf_mm, hs_avg_rf_mm, hs_avg_lr_mm, hs_avg_rr_mm, hs_avg_cfsr_mm,
                    min_lf_mm, min_rf_mm, min_lr_mm, min_rr_mm, min_cfsr_mm, bottoming_pct,
                    timing_source, is_official_lap, off_track_samples, binned_profile_blob
                ) VALUES (?, 1, 50, ?, 1, NULL, 0.0, 0.999, 0, 10.0, 8.0, 9.0, 85.0, 88.0, 47.2, 'direct_sensor',
                          15.0, 18.0, 18.0, 26.0, 15.0, 8.0, 8.0, 8.0, 12.0, 8.0, 0.0, 'iracing_official', 1, 0, ?)
                """,
                (sid, lt, blob),
            )

    upsert_car_tech_rules(
        car_path="stockcars chevycamarozl12022",
        track_name="",
        output_limits={"lf_rh_mm": {"min": 12.7, "max": 76.2}, "rf_rh_mm": {"min": 12.7, "max": 76.2}, "rr_rh_mm": {"min": 12.7, "max": 76.2}},
        db_path=temp_db,
    )

    mat = generate_doe_matrix(
        DoeMatrixRequest(
            car_path="stockcars chevycamarozl12022",
            track_name="daytona 2011 oval",
            factors=[
                DoeFactorInput(key="Chassis.LeftFront.ShockCollarOffset", low_value=130.0, high_value=140.0),
                DoeFactorInput(key="Chassis.LeftFront.SpringRate", low_value=450.0, high_value=805.0),
            ],
            save_study=True,
            auto_repair_tech=True,
        ),
        db_path=temp_db,
    )
    assert mat is not None
    # High LF collar (140) + soft LF spring (450) drops LF RH well below 12.7 mm, so auto_repair_tech must repair it
    assert any(r["tech_status"] == "repaired" for r in mat["matrix"])
    for r in mat["matrix"]:
        assert r["predicted_outputs"]["lf_rh_mm"] >= 12.7 - 1e-2

    # Verify Failed Tech swaps in a moderated replacement row via API
    client = TestClient(app)
    fail_resp = client.post(f"/api/doe/studies/{mat['id']}/rows/1/fail-tech", json={"reason": "LF failed 0.500 min"})
    assert fail_resp.status_code == 200
    updated_study = fail_resp.json()["study"]
    assert updated_study["matrix"][0]["status"] == "failed_tech"
    assert updated_study["matrix"][-1]["is_replacement_for"] == 1
    assert updated_study["matrix"][-1]["run_number"] == len(mat["matrix"]) + 1
