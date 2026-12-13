"""Tests for Option A Lean Engineer, v2 shock normalization, stint prefs, cross-track & endpoints."""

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
from app.physics import get_car_twin_summary
from app.physics.lean_engineer import build_lean_engineer_brief
from app.services.ibt_inspector import build_multi_lap_shock_histograms


def _oval_profile(
    *,
    n: int = 200,
    min_speed_mps: float = 48.0,
    max_speed_mps: float = 72.0,
    mid_steer_rad: float = 0.72,
    exit_countersteer: bool = False,
    legacy_skewed_shocks: bool = False,
) -> dict[str, object]:
    pct = np.linspace(0.0, 1.0, n, endpoint=False)
    # Two turning zones: 10..40% and 60..90% (oval Turns 1-2 & 3-4)
    t1 = (pct >= 0.10) & (pct <= 0.40)
    t2 = (pct >= 0.60) & (pct <= 0.90)
    turning = t1 | t2

    spd = np.where(turning, min_speed_mps + 4.0, max_speed_mps)
    ay = np.where(turning, 14.5, 0.2)
    yr = np.where(turning, 0.26, 0.0)
    ax = np.zeros(n)
    ax[(pct >= 0.10) & (pct < 0.16)] = -3.2
    ax[(pct >= 0.60) & (pct < 0.66)] = -3.2
    ax[(pct >= 0.28) & (pct <= 0.40)] = 2.0
    ax[(pct >= 0.78) & (pct <= 0.90)] = 2.0

    brk = np.where(((pct >= 0.10) & (pct < 0.16)) | ((pct >= 0.60) & (pct < 0.66)), 0.35, 0.0)
    thr = np.where(brk > 0.1, 0.0, np.where(turning, 0.72, 1.0))
    steer = np.where(turning, mid_steer_rad, 0.02)
    if exit_countersteer:
        exit_zone = (pct >= 0.31) & (pct <= 0.39)
        steer = np.where(exit_zone, -0.35, steer)

    lf_rh = np.where(turning, 14.0, 18.0)
    rf_rh = np.where(turning, 12.0, 20.0)
    lr_rh = np.where(turning, 24.0, 26.0)
    rr_rh = np.where(turning, 22.0, 25.0)

    prof: dict[str, object] = {
        "lap_dist_pct": pct.tolist(),
        "speed_mps": spd.tolist(),
        "throttle": thr.tolist(),
        "brake": brk.tolist(),
        "brake_abs": [0.0] * n,
        "steer_rad": steer.tolist(),
        "yaw_rate_rad_s": yr.tolist(),
        "lat_accel_mps2": ay.tolist(),
        "long_accel_mps2": ax.tolist(),
        "lf_rh_mm": lf_rh.tolist(),
        "rf_rh_mm": rf_rh.tolist(),
        "lr_rh_mm": lr_rh.tolist(),
        "rr_rh_mm": rr_rh.tolist(),
        "cfsr_rh_mm": lf_rh.tolist(),
    }
    if legacy_skewed_shocks:
        # Legacy stored v1 60hz_shock_vel (inverted polarity: stored lo_bump=62.4 means real lo_reb=62.4!)
        bal = {
            "avg_reb_in_s": 0.6,
            "avg_bump_in_s": 0.6,
            "hi_reb_pct": 8.0,
            "lo_reb_pct": 41.0,
            "lo_bump_pct": 42.0,
            "hi_bump_pct": 9.0,
            "total_hi_pct": 17.0,
            "ls_imbalance_pct": 1.0,
            "hs_imbalance_pct": 1.0,
            "hs_shoulder_ratio": 0.25,
            "bin_centers_in_s": [-5.75 + 0.5 * i for i in range(24)],
            "pct_by_bin": [0.0] * 9 + [10.0, 15.0, 16.0, 17.0, 15.0, 10.0] + [1.8] * 9,
        }
        lf_v1 = {
            "avg_reb_in_s": 0.45,
            "avg_bump_in_s": 0.72,
            "hi_reb_pct": 8.0,
            "lo_reb_pct": 20.5,
            "lo_bump_pct": 62.4,
            "hi_bump_pct": 9.1,
            "total_hi_pct": 17.1,
            "ls_imbalance_pct": 41.9,
            "hs_imbalance_pct": 1.1,
            "hs_shoulder_ratio": 0.25,
            "bin_centers_in_s": [-5.75 + 0.5 * i for i in range(24)],
            "pct_by_bin": [0.0] * 12 + [30.0, 20.0, 12.4] + [0.0] * 9,
        }
        prof["shock_histograms"] = {
            "source": "60hz_shock_vel",
            "corners": {"lf": lf_v1, "rf": bal, "lr": bal, "rr": bal},
        }
    return prof


def _insert_synthetic_run(
    db_path: Path,
    *,
    sha: str,
    setup_name: str,
    track_name: str,
    track_display_name: str,
    track_length_km: float = 1.4,
    session_context: str = "solo_practice",
    lf_ls_reb: int = 10,
    lf_ls_comp: int = 5,
    rf_spring: int = 665,
    laps_spec: list[tuple[int, float, bool, str | None, dict[str, object]]],
) -> int:
    init_db(db_path)
    raw_setup = {
        "Tires": {
            "LeftFront": {"ColdPressure": "172 kPa", "LastTempsOMI": "78C, 80C, 82C"},
            "LeftRear": {"ColdPressure": "172 kPa", "LastTempsOMI": "80C, 82C, 84C"},
            "RightFront": {"ColdPressure": "310 kPa", "LastTempsOMI": "92C, 96C, 102C"},
            "RightRear": {"ColdPressure": "296 kPa", "LastTempsOMI": "88C, 91C, 95C"},
        },
        "Chassis": {
            "Front": {"FrontBrakeBias": "48.0%", "CrossWeight": "53.2%"},
            "FrontArb": {"ArbArm": "P3"},
            "Rear": {"ArbArm": "P5"},
            "LeftFront": {
                "RideHeight": "15.0 mm",
                "ShockCollarOffset": "92.0 mm",
                "SpringRate": "600 N/mm",
                "Camber": "+3.1 deg",
                "Caster": "+3.5 deg",
                "ToeIn": "+0.0 mm",
                "LsCompression": f"{lf_ls_comp} clicks",
                "HsCompression": "5 clicks",
                "HsCompSlope": "5 clicks",
                "LsRebound": f"{lf_ls_reb} clicks",
                "HsRebound": "5 clicks",
                "HsRebSlope": "5 clicks",
            },
            "RightFront": {
                "RideHeight": "17.5 mm",
                "ShockCollarOffset": "72.0 mm",
                "SpringRate": f"{rf_spring} N/mm",
                "Camber": "-5.2 deg",
                "Caster": "+4.0 deg",
                "ToeIn": "-1.0 mm",
                "LsCompression": "5 clicks",
                "HsCompression": "5 clicks",
                "HsCompSlope": "5 clicks",
                "LsRebound": "5 clicks",
                "HsRebound": "5 clicks",
                "HsRebSlope": "5 clicks",
            },
            "LeftRear": {
                "ShockCollarOffset": "120.0 mm",
                "SpringRate": "500 N/mm",
                "Camber": "+0.5 deg",
                "ToeIn": "-3.0 mm",
                "LsCompression": "5 clicks",
                "HsCompression": "5 clicks",
                "HsCompSlope": "5 clicks",
                "LsRebound": "5 clicks",
                "HsRebound": "5 clicks",
                "HsRebSlope": "5 clicks",
            },
            "RightRear": {
                "RideHeight": "30.0 mm",
                "ShockCollarOffset": "115.0 mm",
                "SpringRate": "520 N/mm",
                "Camber": "-1.5 deg",
                "ToeIn": "-2.0 mm",
                "LsCompression": "5 clicks",
                "HsCompression": "5 clicks",
                "HsCompSlope": "5 clicks",
                "LsRebound": "5 clicks",
                "HsRebound": "5 clicks",
                "HsRebSlope": "5 clicks",
            },
        },
    }
    adapter = get_car_adapter(car_path="stockcars chevycamarozl12022", car_id=139)
    canonical = adapter.extract_setup(raw_setup, {})
    clean_laps = [x for x in laps_spec if x[2]]
    best = min(clean_laps, key=lambda x: x[1]) if clean_laps else None
    now = datetime.now(timezone.utc).isoformat()

    with sqlite3.connect(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO sessions (
                file_sha256, file_name, file_path, imported_at, recorded_at, session_context,
                car_path, car_id, car_name,
                track_name, track_display_name, track_length_km, track_temp_c,
                setup_name, setup_modified, raw_car_setup_json, canonical_setup_json,
                best_clean_lap_number, best_clean_lap_time_sec, clean_lap_count, total_lap_count,
                timing_version, has_physics_profile
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 4, 1)
            """,
            (
                sha,
                f"{sha}.ibt",
                f"/tmp/{sha}.ibt",
                now,
                now,
                session_context,
                "stockcars chevycamarozl12022",
                139,
                "NASCAR Cup Series Chevrolet Camaro ZL1",
                track_name,
                track_display_name,
                track_length_km,
                32.0,
                setup_name,
                1,
                json.dumps(raw_setup),
                canonical.model_dump_json(),
                best[0] if best else None,
                best[1] if best else None,
                len(clean_laps),
                len(laps_spec),
            ),
        )
        sid = int(cur.lastrowid)
        for lnum, dur, is_clean, reason, prof in laps_spec:
            spd = prof["speed_mps"]
            conn.execute(
                """
                INSERT INTO laps (
                    session_id, lap_number, row_count, duration_sec, is_clean, exclusion_reason,
                    min_dist_pct, max_dist_pct, pit_samples,
                    min_speed_mps, max_speed_mps, ride_height_source,
                    hs_avg_lf_mm, hs_avg_rf_mm, hs_avg_lr_mm, hs_avg_rr_mm, hs_avg_cfsr_mm,
                    min_lf_mm, min_rf_mm, min_lr_mm, min_rr_mm, min_cfsr_mm, bottoming_pct,
                    binned_profile_blob
                ) VALUES (?, ?, ?, ?, ?, ?, 0.0, 0.99, 0, ?, ?, 'direct', 14.0, 12.0, 24.0, 22.0, 13.0, 11.0, 9.0, 20.0, 19.0, 10.0, 0.0, ?)
                """,
                (
                    sid,
                    lnum,
                    len(spd),
                    dur,
                    1 if is_clean else 0,
                    reason,
                    float(min(spd)),
                    float(max(spd)),
                    sqlite3.Binary(serialize_binned_profile(prof)),
                ),
            )
    return sid


def test_lean_engineer_dedup_spin_shocks_chain_stint_and_cross_track(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "lean_test.db"
    monkeypatch.setenv("TENTHS_DB_PATH", str(db_path))

    # Build a run with skewed LF v1 shocks, tight center -> countersteer exit snap, and 6-lap stint fade
    stint_laps = [
        (i + 1, 22.25 + 0.06 * i, True, None, _oval_profile(exit_countersteer=True, legacy_skewed_shocks=True))
        for i in range(6)
    ]
    # Run 1 (best R1.1 solo practice)
    s_best = _insert_synthetic_run(
        db_path,
        sha="r11_long",
        setup_name="IOWA_R1.1.sto",
        track_name="iowa 2025 oval",
        track_display_name="Iowa Speedway",
        session_context="solo_practice",
        laps_spec=stint_laps,
    )
    # Run 2 (identical R1.1 setup that spun on Lap 2 -> 1/3 clean!)
    _insert_synthetic_run(
        db_path,
        sha="r11_spin",
        setup_name="IOWA_R1.1.sto",
        track_name="iowa 2025 oval",
        track_display_name="Iowa Speedway",
        session_context="solo_practice",
        laps_spec=[
            (1, 22.6, True, None, _oval_profile()),
            (2, 12.1, False, "incomplete", _oval_profile(exit_countersteer=True)),
            (3, 8.4, False, "incomplete", _oval_profile(exit_countersteer=True)),
        ],
    )
    # Run 3 (2nd unique setup, race context)
    _insert_synthetic_run(
        db_path,
        sha="r10_race",
        setup_name="IOWA_R1.0.sto",
        track_name="iowa 2025 oval",
        track_display_name="Iowa Speedway",
        session_context="race",
        rf_spring=680,
        laps_spec=[
            (1, 22.35, True, None, _oval_profile(max_speed_mps=74.0)),
            (2, 22.40, True, None, _oval_profile(max_speed_mps=74.0)),
        ],
    )
    # Track 2 (Phoenix-like short/flat oval) for Cross-Track Playbook
    _insert_synthetic_run(
        db_path,
        sha="phx_1",
        setup_name="PHX_BASE.sto",
        track_name="phoenix 2021 oval",
        track_display_name="Phoenix Raceway",
        track_length_km=1.6,
        rf_spring=640,
        laps_spec=[
            (1, 26.5, True, None, _oval_profile(min_speed_mps=46.0, max_speed_mps=71.0)),
            (2, 26.4, True, None, _oval_profile(min_speed_mps=46.0, max_speed_mps=71.0)),
        ],
    )
    # Track 3 (Pocono-like 2.5-mi big_speedway) -> must NEVER match short oval Iowa!
    _insert_synthetic_run(
        db_path,
        sha="poc_1",
        setup_name="POC_BASE.sto",
        track_name="pocono 2020 oval",
        track_display_name="Pocono Raceway",
        track_length_km=4.03,
        laps_spec=[
            (1, 52.5, True, None, _oval_profile(min_speed_mps=68.0, max_speed_mps=88.0)),
            (2, 52.4, True, None, _oval_profile(min_speed_mps=68.0, max_speed_mps=88.0)),
        ],
    )

    brief = build_lean_engineer_brief("stockcars chevycamarozl12022", "iowa 2025 oval", db_path=db_path)
    assert brief is not None
    assert brief["run_audit"]["total_runs"] == 3
    assert brief["run_audit"]["unique_setup_count"] == 2
    assert brief["run_audit"]["duplicate_run_count"] == 1
    assert brief["run_audit"]["spin_abort_count"] == 1
    assert "Lap 3" in brief["run_audit"]["spin_abort_runs"][0]["reason"] or "Lap 2" in brief["run_audit"]["spin_abort_runs"][0]["reason"]

    # Legacy v1 histogram flipped properly -> LF LS Rebound 62.4% vs LS Bump 20.5% -> recommends 10 -> 8!
    lf_shock = next(c for c in brief["telemetry_findings"]["shock_priority"]["corners"] if c["corner"] == "lf")
    assert lf_shock["histogram"]["lo_reb_pct"] == 62.4
    assert lf_shock["status"] == "excessive_ls_reb"
    assert lf_shock["suggested_clicks"]["lf_ls_reb"] == 8.0

    # Priority #1 move is Shocks
    assert brief["recommended_moves"][0]["category"] == "Shocks"
    assert any(ch["to_val"] == 8.0 for ch in brief["recommended_moves"][0]["changes"] if "LsRebound" in ch["key"])

    # Tight Center -> Too Much Wheel -> Loose Off chain detected
    assert brief["telemetry_findings"]["handling_chain"]["pattern"] == "tight_center_loose_off"

    # Practice vs Race populated
    assert brief["practice_vs_race"]["has_comparison"] is True
    assert brief["practice_vs_race"]["race"]["max_speed_mph"] > brief["practice_vs_race"]["solo_practice"]["max_speed_mph"]

    # Cross-track playbook finds ONLY same-class Phoenix (>=65%) with philosophy compare & seed, NOT 4.03km Pocono!
    pb = brief["cross_track_playbook"]
    assert pb["current_track_signature"]["track_class"] == "short_oval"
    assert pb["sparse_notice"] is not None
    matches = pb["matches"]
    assert len(matches) == 1
    assert matches[0]["track_name"] == "phoenix 2021 oval"
    assert matches[0]["same_class"] is True
    assert matches[0]["similarity_pct"] >= 65.0
    assert matches[0]["turn_count"] == 2
    assert matches[0]["philosophy_compare"] is not None
    assert any(ch["key"] == "Chassis.RightFront.SpringRate" for ch in matches[0]["seed_changes"])

    others = pb["other_tracks"]
    poc = next(o for o in others if o["track_name"] == "pocono 2020 oval")
    assert poc["same_class"] is False
    assert poc["similarity_pct"] <= 45.0

    # Diagnostic DOE active (<4 unique setups), seeded with LF shocks, not random cold pressure
    assert brief["test_plan"]["mode"] == "diagnostic_seeded"
    assert any("Rebound" in f["label"] for f in brief["test_plan"]["seeded_factors"])

    # Multi-lap shock service returns normalized v2 data
    sh = build_multi_lap_shock_histograms([{"session_id": s_best, "lap_number": 1}], db_path=db_path)
    assert sh["sign_version"] == 2
    assert sh["laps"][0]["histograms"]["corners"]["lf"]["lo_reb_pct"] == 62.4

    # REST API round-trip: PUT stint-prefs, GET brief, POST /ibt/shocks, PATCH meta session_context
    client = TestClient(app)
    r_pref = client.put(
        "/api/engineer/stint-prefs",
        json={
            "car_path": "stockcars chevycamarozl12022",
            "track_name": "iowa 2025 oval",
            "mode": "long_run",
            "qual_laps": 2,
            "long_run_laps": 70,
        },
    )
    assert r_pref.status_code == 200
    assert r_pref.json()["long_run_laps"] == 70

    r_brief = client.get(
        "/api/engineer/brief",
        params={"car_path": "stockcars chevycamarozl12022", "track_name": "iowa 2025 oval"},
    )
    assert r_brief.status_code == 200
    assert r_brief.json()["stint_prefs"]["target_laps"] == 70

    r_shocks = client.post("/api/ibt/shocks", json={"laps": [{"session_id": s_best, "lap_number": 1}]})
    assert r_shocks.status_code == 200
    assert r_shocks.json()["laps"][0]["histograms"]["corners"]["lf"]["lo_reb_pct"] == 62.4

    r_meta = client.patch(f"/api/sessions/{s_best}/meta", json={"session_context": "qualifying"})
    assert r_meta.status_code == 200
    assert r_meta.json()["session"]["session_context"] == "qualifying"

    # Garage & Tech Limit check: Rear ARB is maxed at P5, so never recommend 6! Soften Front ARB P3 -> P2 instead.
    bal_move = next(m for m in brief["recommended_moves"] if m["category"] == "Balance & Stint")
    assert all(ch["key"] != "Chassis.Rear.ArbArm" for ch in bal_move["changes"])
    assert any(ch["key"] == "Chassis.FrontArb.ArbArm" and ch["to_val"] == 2.0 for ch in bal_move["changes"])

    # Custom track tech override (e.g. Front ARB min=3, RF Spring min=665) clamps both brief & Twin summary
    upsert_car_tech_rules(
        car_path="stockcars chevycamarozl12022",
        track_name="iowa 2025 oval",
        knob_limits={
            "Chassis.FrontArb.ArbArm": {"min": 3, "max": 5},
            "Chassis.RightFront.SpringRate": {"min": 665, "max": 805},
        },
        output_limits={},
        db_path=db_path,
    )
    clamped_brief = build_lean_engineer_brief("stockcars chevycamarozl12022", "iowa 2025 oval", db_path=db_path)
    assert clamped_brief is not None
    assert clamped_brief["tech_rules_summary"]["total_active_count"] == 2
    assert clamped_brief["tech_rules_summary"]["has_track_override"] is True
    clamped_bal = next((m for m in clamped_brief["recommended_moves"] if m["category"] == "Balance & Stint"), None)
    if clamped_bal is not None:
        for ch in clamped_bal["changes"]:
            if ch["key"] == "Chassis.FrontArb.ArbArm":
                assert ch["to_val"] >= 3.0
            if ch["key"] == "Chassis.RightFront.SpringRate":
                assert ch["to_val"] >= 665.0

    twin_sum = get_car_twin_summary("stockcars chevycamarozl12022", track_name="iowa 2025 oval", db_path=db_path)
    assert twin_sum["knob_specs"]["Chassis.FrontArb.ArbArm"]["min_bound"] == 3.0
    assert twin_sum["knob_specs"]["Chassis.Rear.ArbArm"]["max_bound"] == 5.0

    # Perch sign verification: Next Gen ShockCollarOffset + drops RH, - raises RH.
    # High HS front RH (>=18 mm, 0% bottoming) must INCREASE ShockCollarOffset to lower front nose.
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE laps SET hs_avg_lf_mm = 25.0, hs_avg_rf_mm = 25.0, bottoming_pct = 0.0 WHERE session_id = ?", (s_best,))
    drop_brief = build_lean_engineer_brief("stockcars chevycamarozl12022", "iowa 2025 oval", db_path=db_path)
    assert drop_brief is not None
    aero_drop = next(m for m in drop_brief["recommended_moves"] if m["id"] == "move_aero_platform")
    for ch in aero_drop["changes"]:
        if "ShockCollarOffset" in ch["key"]:
            assert ch["to_val"] > ch["from_val"]

    # When bottoming is high (>=2.5%), Lift Front Platform must DECREASE ShockCollarOffset to raise nose.
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE laps SET bottoming_pct = 5.0 WHERE session_id = ?", (s_best,))
    lift_brief = build_lean_engineer_brief("stockcars chevycamarozl12022", "iowa 2025 oval", db_path=db_path)
    assert lift_brief is not None
    aero_lift = next(m for m in lift_brief["recommended_moves"] if m["id"] == "move_aero_platform")
    assert "Lift Front" in aero_lift["title"]
    for ch in aero_lift["changes"]:
        if "ShockCollarOffset" in ch["key"]:
            assert ch["to_val"] < ch["from_val"]
