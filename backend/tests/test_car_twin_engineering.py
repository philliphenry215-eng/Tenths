"""Tests for the Car-Wide 4-Corner Digital Twin, Engineering Simulator, and A/B Setup Debrief."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from app.cars import get_car_adapter
from app.db import init_db, upsert_car_tech_rules
from app.main import app
from app.parser.lap_filter import serialize_binned_profile
from app.physics import (
    DoeAnalyzeRequest,
    EngineeringSimulateRequest,
    analyze_doe_track,
    build_ab_engineering_debrief,
    fit_car_digital_twin,
    get_car_twin_summary,
    simulate_car_twin_setup,
    synthesize_hybrid_engineering_plans,
)


def _insert_twin_nextgen_session(
    db_path: Path,
    *,
    sha: str,
    file_name: str,
    setup_name: str,
    track_name: str,
    track_display_name: str,
    max_speed_mps: float,
    lf_collar: float,
    rf_collar: float,
    lr_collar: float,
    rr_collar: float,
    lf_spring: float,
    rf_spring: float,
    lr_spring: float,
    rr_spring: float,
    rf_camber: float = -5.5,
    lap_time_sec: float = 30.2,
) -> int:
    init_db(db_path)
    # Physical coupled 4-corner response formulas for synthetic validation
    lf_rh = 15.0 + 1.15 * (lf_collar - 134.0) + 1200.0 * (1.0 / lf_spring - 1.0 / 600.0)
    rf_rh = 19.5 + 1.15 * (rf_collar - 116.0) + 1200.0 * (1.0 / rf_spring - 1.0 / 600.0)
    rr_rh = 32.0 + 1.20 * (rr_collar - 112.0) + 1100.0 * (1.0 / rr_spring - 1.0 / 500.0)
    wedge_twist = (lf_collar - 134.0) - (rf_collar - 116.0) - (lr_collar - 128.0) + (rr_collar - 112.0)
    cw = 55.0 - 0.14 * wedge_twist + 0.004 * ((rf_spring + lr_spring) - (lf_spring + rr_spring))

    q_fac = (max_speed_mps ** 2) / 1000.0
    hs_lf = max(2.0, lf_rh - 0.85 * q_fac * (600.0 / lf_spring))
    hs_rf = max(2.0, rf_rh - 0.95 * q_fac * (600.0 / rf_spring))
    hs_lr = max(4.0, 26.0 + 1.1 * (lr_collar - 128.0) - 0.55 * q_fac * (500.0 / lr_spring))
    hs_rr = max(4.0, rr_rh - 0.65 * q_fac * (500.0 / rr_spring))

    raw_setup = {
        "Tires": {
            "LeftFront": {"ColdPressure": "172 kPa", "LastTempsOMI": "78C, 80C, 82C"},
            "LeftRear": {"ColdPressure": "172 kPa", "LastTempsOMI": "80C, 82C, 84C"},
            "RightFront": {"ColdPressure": "345 kPa", "LastTempsOMI": "92C, 96C, 102C"},
            "RightRear": {"ColdPressure": "310 kPa", "LastTempsOMI": "88C, 91C, 95C"},
        },
        "Chassis": {
            "Front": {"FrontBrakeBias": "47.2%", "CrossWeight": f"{cw:.2f}%"},
            "LeftFront": {
                "RideHeight": f"{lf_rh:.2f} mm",
                "ShockCollarOffset": f"{lf_collar:.1f} mm",
                "SpringRate": f"{lf_spring:.0f} N/mm",
                "Camber": "+3.1 deg",
                "Caster": "+3.5 deg",
                "ToeIn": "+0.0 mm",
            },
            "RightFront": {
                "RideHeight": f"{rf_rh:.2f} mm",
                "ShockCollarOffset": f"{rf_collar:.1f} mm",
                "SpringRate": f"{rf_spring:.0f} N/mm",
                "Camber": f"{rf_camber:+.1f} deg",
                "Caster": "+4.0 deg",
                "ToeIn": "-1.0 mm",
                "LsRebound": "3 clicks",
            },
            "LeftRear": {
                "ShockCollarOffset": f"{lr_collar:.1f} mm",
                "SpringRate": f"{lr_spring:.0f} N/mm",
                "Camber": "+0.5 deg",
                "ToeIn": "-3.0 mm",
            },
            "RightRear": {
                "RideHeight": f"{rr_rh:.2f} mm",
                "ShockCollarOffset": f"{rr_collar:.1f} mm",
                "SpringRate": f"{rr_spring:.0f} N/mm",
                "Camber": "-1.8 deg",
                "ToeIn": "+3.0 mm",
            },
            "FrontArb": {"ArbArm": "P4", "Attach": 1},
            "Rear": {"ArbArm": "P3", "ArbPreload": "0.0 Nm", "DiffPreload": "10 Nm", "Attach": 1},
        },
    }
    setup = get_car_adapter("stockcars chevycamarozl12022", 164).extract_setup(raw_setup)
    pct = np.linspace(0.0, 0.999, 100)
    steer = np.where((pct > 0.20) & (pct < 0.45), -0.35, 0.0)
    yr = np.where((pct > 0.20) & (pct < 0.45), 0.22, 0.0)
    ay = np.where((pct > 0.20) & (pct < 0.45), 14.0, 0.2)
    spd = np.where((pct > 0.20) & (pct < 0.45), max_speed_mps - 12.0, max_speed_mps)
    prof = {
        "lap_dist_pct": [round(float(x), 4) for x in pct],
        "elapsed_sec": [round(float(x * lap_time_sec), 4) for x in pct],
        "speed_mps": [round(float(v), 3) for v in spd],
        "lf_rh_mm": np.full(100, hs_lf).tolist(),
        "rf_rh_mm": np.full(100, hs_rf).tolist(),
        "lr_rh_mm": np.full(100, hs_lr).tolist(),
        "rr_rh_mm": np.full(100, hs_rr).tolist(),
        "cfsr_rh_mm": np.full(100, hs_lf).tolist(),
        "steer_rad": steer.tolist(),
        "yaw_rate_rad_s": yr.tolist(),
        "lat_accel_mps2": ay.tolist(),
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
                file_sha256, file_name, file_path, imported_at, recorded_at, car_path, car_id, car_name,
                track_name, track_display_name, track_length_km, track_temp_c, air_temp_c,
                setup_name, raw_car_setup_json, canonical_setup_json,
                best_clean_lap_number, best_clean_lap_time_sec, clean_lap_count, total_lap_count,
                timing_version, has_physics_profile
            ) VALUES (?, ?, ?, ?, ?, ?, 164, 'NASCAR Cup Series Chevrolet Camaro ZL1',
                      ?, ?, 2.41, 35.0, 22.0, ?, ?, ?, 1, ?, 1, 1, 5, 1)
            """,
            (
                sha,
                file_name,
                str(db_path.parent / file_name),
                datetime.now(timezone.utc).isoformat(),
                "2026-04-01 18:00:00",
                "stockcars chevycamarozl12022",
                track_name,
                track_display_name,
                setup_name,
                json.dumps(raw_setup),
                setup.model_dump_json(),
                lap_time_sec,
            ),
        )
        sid = int(cur.lastrowid)
        conn.execute(
            """
            INSERT INTO laps (
                session_id, lap_number, row_count, duration_sec, is_clean,
                min_dist_pct, max_dist_pct, pit_samples, fuel_start_l, fuel_end_l, fuel_avg_l,
                max_speed_mps, min_speed_mps, live_brake_bias_pct, ride_height_source,
                hs_avg_lf_mm, hs_avg_rf_mm, hs_avg_lr_mm, hs_avg_rr_mm, hs_avg_cfsr_mm,
                min_lf_mm, min_rf_mm, min_lr_mm, min_rr_mm, min_cfsr_mm,
                bottoming_pct, timing_source, is_official_lap, off_track_samples, binned_profile_blob
            ) VALUES (?, 1, 100, ?, 1, 0.0, 0.999, 0, 10.0, 8.0, 9.0, ?, ?, 47.2, 'direct_sensor',
                      ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, 'iracing_official', 1, 0, ?)
            """,
            (
                sid,
                lap_time_sec,
                max_speed_mps,
                max_speed_mps - 12.0,
                round(hs_lf, 2),
                round(hs_rf, 2),
                round(hs_lr, 2),
                round(hs_rr, 2),
                round(hs_lf, 2),
                round(max(1.5, hs_lf - 2.0), 2),
                round(max(1.5, hs_rf - 2.0), 2),
                round(max(2.0, hs_lr - 2.0), 2),
                round(max(2.0, hs_rr - 2.0), 2),
                round(max(1.5, hs_lf - 2.0), 2),
                blob,
            ),
        )
        conn.commit()
    return sid


def _insert_gt3_session(
    db_path: Path,
    *,
    sha: str,
    file_name: str,
    front_rh_mm: float,
    rear_rh_mm: float,
    wing_deg: float,
    lap_time_sec: float,
) -> int:
    init_db(db_path)
    raw_setup = {
        "Chassis": {
            "Front": {"ArbBlades": 2, "BrakePressureBias": "53.5%", "BumpRubberGap": "14 mm"},
            "Rear": {"ArbBlades": 3, "DiffPreload": "40 Nm", "BumpRubberGap": "18 mm"},
            "LeftFront": {"RideHeight": f"{front_rh_mm:.1f} mm", "SpringRate": "165 N/mm", "Camber": "-3.2 deg", "CornerWeight": "3400 N"},
            "RightFront": {"RideHeight": f"{front_rh_mm:.1f} mm", "SpringRate": "165 N/mm", "Camber": "-3.2 deg", "CornerWeight": "3400 N"},
            "LeftRear": {"RideHeight": f"{rear_rh_mm:.1f} mm", "SpringRate": "155 N/mm", "Camber": "-2.2 deg", "CornerWeight": "3600 N"},
            "RightRear": {"RideHeight": f"{rear_rh_mm:.1f} mm", "SpringRate": "155 N/mm", "Camber": "-2.2 deg", "CornerWeight": "3600 N"},
        },
        "TiresAero": {
            "AeroSettings": {"RearWingAngle": f"{wing_deg:.1f} deg"},
            "LeftFront": {"ColdPressure": "152 kPa", "LastTempsOMI": "76C, 80C, 83C"},
            "RightFront": {"ColdPressure": "152 kPa", "LastTempsOMI": "76C, 80C, 83C"},
            "LeftRear": {"ColdPressure": "152 kPa", "LastTempsOMI": "74C, 78C, 81C"},
            "RightRear": {"ColdPressure": "152 kPa", "LastTempsOMI": "74C, 78C, 81C"},
        },
    }
    setup = get_car_adapter("fordmustanggt3", 185).extract_setup(raw_setup)
    pct = np.linspace(0.0, 0.999, 100)
    prof = {
        "lap_dist_pct": [round(float(x), 4) for x in pct],
        "elapsed_sec": [round(float(x * lap_time_sec), 4) for x in pct],
        "speed_mps": np.full(100, 74.0).tolist(),
        "lf_rh_mm": np.full(100, front_rh_mm - 12.0).tolist(),
        "rf_rh_mm": np.full(100, front_rh_mm - 12.0).tolist(),
        "lr_rh_mm": np.full(100, rear_rh_mm - 14.0).tolist(),
        "rr_rh_mm": np.full(100, rear_rh_mm - 14.0).tolist(),
        "cfsr_rh_mm": np.full(100, front_rh_mm - 12.0).tolist(),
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
                setup_name, raw_car_setup_json, canonical_setup_json,
                best_clean_lap_number, best_clean_lap_time_sec, clean_lap_count, total_lap_count,
                timing_version, has_physics_profile
            ) VALUES (?, ?, ?, ?, 'fordmustanggt3', 185, 'Ford Mustang GT3',
                      'daytona road', 'Daytona Road', 5.73, 30.0, 22.0, ?, ?, ?, 1, ?, 1, 1, 5, 1)
            """,
            (
                sha,
                file_name,
                str(db_path.parent / file_name),
                datetime.now(timezone.utc).isoformat(),
                file_name.replace(".ibt", ""),
                json.dumps(raw_setup),
                setup.model_dump_json(),
                lap_time_sec,
            ),
        )
        sid = int(cur.lastrowid)
        conn.execute(
            """
            INSERT INTO laps (
                session_id, lap_number, row_count, duration_sec, is_clean,
                min_dist_pct, max_dist_pct, pit_samples, fuel_start_l, fuel_end_l, fuel_avg_l,
                max_speed_mps, min_speed_mps, live_brake_bias_pct, ride_height_source,
                hs_avg_lf_mm, hs_avg_rf_mm, hs_avg_lr_mm, hs_avg_rr_mm, hs_avg_cfsr_mm,
                min_lf_mm, min_rf_mm, min_lr_mm, min_rr_mm, min_cfsr_mm,
                bottoming_pct, timing_source, is_official_lap, off_track_samples, binned_profile_blob
            ) VALUES (?, 1, 100, ?, 1, 0.0, 0.999, 0, 20.0, 18.0, 19.0, 74.0, 32.0, 53.5, 'direct_sensor',
                      ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, 'iracing_official', 1, 0, ?)
            """,
            (
                sid,
                lap_time_sec,
                front_rh_mm - 12.0,
                front_rh_mm - 12.0,
                rear_rh_mm - 14.0,
                rear_rh_mm - 14.0,
                front_rh_mm - 12.0,
                front_rh_mm - 16.0,
                front_rh_mm - 16.0,
                rear_rh_mm - 18.0,
                rear_rh_mm - 18.0,
                front_rh_mm - 16.0,
                blob,
            ),
        )
        conn.commit()
    return sid


def test_car_wide_twin_fit_simulation_and_debrief(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "twin_test.db"
    monkeypatch.setenv("TENTHS_DB_PATH", str(db_path))

    # Seed 14 runs across 2 tracks with varied 4-corner collars, springs & cambers
    rng = np.random.default_rng(7)
    sids: list[int] = []
    for i in range(14):
        is_charlotte = i < 9
        sid = _insert_twin_nextgen_session(
            db_path,
            sha=f"twin_sha_{i}",
            file_name=f"run_{i}.ibt",
            setup_name=f"Setup_{i}",
            track_name="charlotte oval" if is_charlotte else "daytona oval",
            track_display_name="Charlotte Motor Speedway" if is_charlotte else "Daytona International Speedway",
            max_speed_mps=81.0 if is_charlotte else 89.0,
            lf_collar=130.0 + float(rng.integers(0, 10)),
            rf_collar=112.0 + float(rng.integers(0, 10)),
            lr_collar=124.0 + float(rng.integers(0, 10)),
            rr_collar=108.0 + float(rng.integers(0, 10)),
            lf_spring=520.0 + float(rng.integers(0, 5)) * 35.0,
            rf_spring=520.0 + float(rng.integers(0, 5)) * 35.0,
            lr_spring=440.0 + float(rng.integers(0, 5)) * 35.0,
            rr_spring=440.0 + float(rng.integers(0, 5)) * 35.0,
            rf_camber=-5.0 - 0.3 * (i % 4),
            lap_time_sec=(29.9 - 0.05 * i) if is_charlotte else (47.2 - 0.04 * i),
        )
        sids.append(sid)

    # Set a static cross weight tech cap so we test violation reporting too
    upsert_car_tech_rules(
        car_path="stockcars chevycamarozl12022",
        track_name="",
        knob_limits={},
        output_limits={"lf_rh_mm": {"min": 10.0, "max": 35.0}},
        db_path=db_path,
    )

    twin1 = fit_car_digital_twin("stockcars chevycamarozl12022", db_path=db_path)
    twin2 = fit_car_digital_twin("stockcars chevycamarozl12022", db_path=db_path)
    assert twin1 is twin2  # Cache hit!
    assert twin1["track_count"] == 2
    assert twin1["model_accuracy"]["lf_rh_mm"]["loo_r2"] > 0.85
    assert twin1["model_accuracy"]["cross_weight_pct"]["loo_r2"] > 0.85
    assert twin1["model_accuracy"]["hs_avg_rf_mm"]["loo_r2"] > 0.85

    summary = get_car_twin_summary(
        "stockcars chevycamarozl12022",
        track_name="charlotte oval",
        baseline_session_id=sids[0],
        db_path=db_path,
    )
    assert summary["total_runs"] == 14
    assert len(summary["similar_tracks"]) == 1
    assert summary["knob_specs"]["Chassis.LeftFront.ShockCollarOffset"]["zone"] == "left_front"
    assert summary["knob_specs"]["Chassis.LeftFront.ShockCollarOffset"]["step"] == 0.3969

    # Zero-click simulation must reproduce exact baseline identity
    sim_zero = simulate_car_twin_setup(
        EngineeringSimulateRequest(
            car_path="stockcars chevycamarozl12022",
            baseline_session_id=sids[0],
            target_knobs={},
        ),
        db_path=db_path,
    )
    assert sim_zero["changed_count"] == 0
    assert sim_zero["corners"]["lf"]["shock_margin_mode"] == "floor"
    assert sim_zero["corners"]["lf"]["static_rh_delta_mm"] == 0.0
    assert sim_zero["corners"]["rf"]["hs_avg_rh_delta_mm"] == 0.0

    # Raising LF collar + softening RF camber -> LF rises statically & dynamically, RF O-M-I shifts
    base_lf_col = summary["baseline_knobs"]["Chassis.LeftFront.ShockCollarOffset"]
    base_rf_camb = summary["baseline_knobs"]["Chassis.RightFront.Camber"]
    sim_mod = simulate_car_twin_setup(
        EngineeringSimulateRequest(
            car_path="stockcars chevycamarozl12022",
            baseline_session_id=sids[0],
            target_knobs={
                "Chassis.LeftFront.ShockCollarOffset": base_lf_col + 5.0,
                "Chassis.RightFront.Camber": base_rf_camb - 0.8,
            },
        ),
        db_path=db_path,
    )
    assert sim_mod["changed_count"] == 2
    assert sim_mod["corners"]["lf"]["static_rh_delta_mm"] > 2.0
    assert sim_mod["corners"]["lf"]["hs_avg_rh_delta_mm"] > 1.5
    assert sim_mod["corners"]["rf"]["dynamic_camber_delta_deg"] < -0.5
    assert sim_mod["tire_omi"]["rf"]["inner_c"] > sim_mod["tire_omi"]["rf"]["base_omi_c"][2]

    # Car-agnostic A/B Debrief
    debrief = build_ab_engineering_debrief(sids[0], sids[1], db_path=db_path)
    assert len(debrief["setup_diffs"]) >= 2
    assert len(debrief["corner_comparisons"]) >= 1
    assert debrief["base_knobs"] and debrief["mod_knobs"]

    # REST endpoints smoke check via TestClient
    client = TestClient(app)
    r_sum = client.get(
        "/api/engineering/twin-summary",
        params={"car_path": "stockcars chevycamarozl12022", "track_name": "charlotte oval"},
    )
    assert r_sum.status_code == 200
    assert r_sum.json()["total_runs"] == 14

    r_sim = client.post(
        "/api/engineering/simulate",
        json={
            "car_path": "stockcars chevycamarozl12022",
            "baseline_session_id": sids[0],
            "target_knobs": {"Chassis.LeftFront.ShockCollarOffset": base_lf_col + 3.0},
        },
    )
    assert r_sim.status_code == 200
    assert r_sim.json()["changed_count"] == 1

    r_deb = client.get(
        "/api/engineering/debrief",
        params={"session_a_id": sids[0], "session_b_id": sids[1]},
    )
    assert r_deb.status_code == 200
    assert r_deb.json()["summary"]["diff_count"] >= 2

    r_set = client.put("/api/settings", json={"default_tab": "doe"})
    assert r_set.status_code == 200
    assert r_set.json()["settings"]["default_tab"] == "doe"


def test_gt3_twin_bump_margin_and_wing_aero(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "gt3_twin.db"
    monkeypatch.setenv("TENTHS_DB_PATH", str(db_path))

    sid1 = _insert_gt3_session(
        db_path, sha="gt3_1", file_name="gt3_base.ibt", front_rh_mm=54.0, rear_rh_mm=66.0, wing_deg=3.0, lap_time_sec=106.5
    )
    _insert_gt3_session(
        db_path, sha="gt3_2", file_name="gt3_wing.ibt", front_rh_mm=52.0, rear_rh_mm=68.0, wing_deg=6.0, lap_time_sec=106.1
    )

    sim = simulate_car_twin_setup(
        EngineeringSimulateRequest(
            car_path="fordmustanggt3",
            baseline_session_id=sid1,
            target_knobs={"TiresAero.AeroSettings.RearWingAngle": 6.0},
        ),
        db_path=db_path,
    )
    assert "to bump stop" in sim["corners"]["lf"]["shock_margin_label"]
    assert sim["aero"]["drag_delta_pct"] > 0.0
    assert sim["aero"]["top_speed_delta_kph"] < 0.0
    assert sim["aero"]["downforce_delta_pct"] > 0.0


def test_cross_setup_hybrid_synthesizer_and_doe_novelty(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "synth_test.db"
    monkeypatch.setenv("TENTHS_DB_PATH", str(db_path))

    # Build 6 runs across 2 distinct setup packages on Daytona:
    # Package A ("Speedy_Q"): highest top speed (90.5 m/s) & tighter corner min speed
    # Package B ("Grip_Q"): slightly slower straight (89.4 m/s) but higher min corner speed & softer springs/camber
    for i in range(3):
        _insert_twin_nextgen_session(
            db_path,
            sha=f"pkg_a_{i}",
            file_name=f"pkg_a_{i}.ibt",
            setup_name="Speedy_Q",
            track_name="daytona 2011 oval",
            track_display_name="Daytona International Speedway",
            max_speed_mps=90.2 + 0.15 * i,
            lf_collar=134.0 + i,
            rf_collar=116.0,
            lr_collar=128.0,
            rr_collar=112.0,
            lf_spring=700.0,
            rf_spring=700.0,
            lr_spring=600.0,
            rr_spring=600.0,
            rf_camber=-4.5,
            lap_time_sec=49.85 + 0.02 * i,
        )
    for i in range(3):
        _insert_twin_nextgen_session(
            db_path,
            sha=f"pkg_b_{i}",
            file_name=f"pkg_b_{i}.ibt",
            setup_name="Grip_Q",
            track_name="daytona 2011 oval",
            track_display_name="Daytona International Speedway",
            max_speed_mps=89.0,
            lf_collar=129.0,
            rf_collar=111.0,
            lr_collar=123.0 + i,
            rr_collar=107.0,
            lf_spring=520.0,
            rf_spring=560.0,
            lr_spring=440.0,
            rr_spring=475.0,
            rf_camber=-5.6,
            lap_time_sec=49.90 + 0.02 * i,
        )
    # Give Package B better min corner speed & tire O-M-I balance in DB for clear pillar separation
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            "UPDATE laps SET min_speed_mps = 84.5 WHERE session_id IN (SELECT id FROM sessions WHERE setup_name = 'Grip_Q')"
        )
        conn.execute(
            "UPDATE laps SET min_speed_mps = 78.0 WHERE session_id IN (SELECT id FROM sessions WHERE setup_name = 'Speedy_Q')"
        )
        conn.commit()

    synth = synthesize_hybrid_engineering_plans(
        car_path="stockcars chevycamarozl12022",
        track_name="daytona 2011 oval",
        db_path=db_path,
    )
    assert synth["clean_run_count"] == 6
    pillars_by_id = {p["id"]: p for p in synth["pillars"]}
    assert pillars_by_id["straight_aero"]["winner_setup_name"] == "Speedy_Q"
    assert pillars_by_id["corner_grip"]["winner_setup_name"] == "Grip_Q"
    assert len(synth["hybrids"]) >= 1
    for h in synth["hybrids"]:
        assert h["changed_count"] >= 1
        assert "twin_preview" in h

    client = TestClient(app)
    resp = client.get(
        "/api/engineering/synthesize",
        params={"car_path": "stockcars chevycamarozl12022", "track_name": "daytona 2011 oval"},
    )
    assert resp.status_code == 200
    assert len(resp.json()["hybrids"]) >= 1

    # Verify DOE skips ergonomic brake bias and requires novel formulated combos (never clones)
    doe_res = analyze_doe_track(
        DoeAnalyzeRequest(
            car_path="stockcars chevycamarozl12022",
            track_name="daytona 2011 oval",
            objective="lap_time",
        ),
        db_path=db_path,
    )
    assert "Chassis.Front.FrontBrakeBias" not in doe_res["active_knob_keys"]
    for cand in doe_res["formulated_setups"]:
        assert cand["knobs_different_from_nearest"] >= 1
