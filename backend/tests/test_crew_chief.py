"""Tests for Option A Crew Chief: auto-ingestion (>= 1 complete lap), auto-RSI, 100% earned memory, prompt, and proactive tests."""

from __future__ import annotations

import os
import struct
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.parser import ExtractedLap, LapSummary
from app.physics import CrewBriefRequest, build_crew_chief_brief
from app.services import has_at_least_one_complete_lap, sync_telemetry_library
from tests.conftest import build_synthetic_ibt


def _write_zero_lap_ibt(dest_path: Path) -> Path:
    """Create an .ibt recording that only sits on pit road / covers 20% of a lap (must be skipped)."""
    yaml_text = """---
WeekendInfo:
 TrackName: test track road
 TrackDisplayName: Test Circuit
DriverInfo:
 DriverCarIdx: 0
 Drivers:
 - CarIdx: 0
   CarPath: fordmustanggt3
   CarID: 185
   CarScreenName: Ford Mustang GT3
   CarIsPaceCar: 0
CarSetup:
 Chassis:
  FrontBrakesLights:
   ArbBlades: 4
  Rear:
   RarbBlades: 4
   RearWingAngle: 2 deg
...
"""
    yaml_bytes = yaml_text.encode("cp1252")
    var_specs = [
        ("SessionTime", 5, "d", "s"),
        ("Lap", 2, "i", ""),
        ("LapDistPct", 4, "f", "%"),
        ("OnPitRoad", 1, "B", ""),
        ("Speed", 4, "f", "m/s"),
    ]
    off = 0
    offs = []
    for _, _, fmt, _ in var_specs:
        offs.append(off)
        off += struct.calcsize("<" + fmt)
    buf_len = off

    rows = []
    for i in range(50):
        row = bytearray(buf_len)
        for (_, _, fmt, _), o, val in zip(var_specs, offs, [i * 0.1, 1, 0.05 + i * 0.003, 1, 15.0]):
            struct.pack_into("<" + fmt, row, o, val)
        rows.append(bytes(row))

    header_size, disk_size = 112, 32
    var_off = header_size + disk_size
    si_off = var_off + len(var_specs) * 144
    buf_off = si_off + len(yaml_bytes)
    header = bytearray(header_size)
    struct.pack_into("<10i", header, 0, 2, 1, 10, 1, len(yaml_bytes), si_off, len(var_specs), var_off, 1, buf_len)
    struct.pack_into("<i", header, 52, buf_off)
    sub = struct.pack("<qddii", 1700000000, 0.0, 5.0, 1, len(rows))
    vt = bytearray()
    for (name, vtype, _, unit), o in zip(var_specs, offs):
        vt.extend(struct.pack("<iii?3x32s64s32s", vtype, o, 1, False, name.encode("cp1252"), name.encode("cp1252"), unit.encode("cp1252")))
    dest_path.write_bytes(bytes(header) + sub + bytes(vt) + yaml_bytes + b"".join(rows))
    return dest_path


def _dummy_lap(min_pct: float, max_pct: float, dur: float, is_clean: bool) -> ExtractedLap:
    return ExtractedLap(
        summary=LapSummary(
            lap_number=1,
            row_count=200,
            duration_sec=dur,
            is_clean=is_clean,
            exclusion_reason=None if is_clean else "Spin",
            min_dist_pct=min_pct,
            max_dist_pct=max_pct,
            pit_samples=0,
            fuel_start_l=50.0,
            fuel_end_l=48.0,
            fuel_avg_l=49.0,
            min_speed_mps=5.0 if not is_clean else 20.0,
            max_speed_mps=75.0,
            live_brake_bias_pct=54.0,
            ride_height_source="direct_sensor",
            hs_avg_lf_mm=30.0,
            hs_avg_rf_mm=30.0,
            hs_avg_lr_mm=34.0,
            hs_avg_rr_mm=34.0,
            hs_avg_cfsr_mm=28.0,
            min_lf_mm=20.0,
            min_rf_mm=20.0,
            min_lr_mm=20.0,
            min_rr_mm=20.0,
            min_cfsr_mm=18.0,
            bottoming_pct=0.0,
        ),
        binned_profile={},
    )


def test_complete_lap_gate_accepts_bad_runs_rejects_empty() -> None:
    assert has_at_least_one_complete_lap([_dummy_lap(0.01, 0.99, 95.0, is_clean=True)]) is True
    assert has_at_least_one_complete_lap([_dummy_lap(0.01, 0.99, 102.0, is_clean=False)]) is True  # bad spin lap still teaches!
    assert has_at_least_one_complete_lap([_dummy_lap(0.05, 0.45, 30.0, is_clean=False)]) is False  # incomplete pit snippet skipped


def test_auto_sync_absorbs_good_and_bad_runs_and_skips_incomplete(tmp_path: Path, temp_db: Path) -> None:
    good_ibt = build_synthetic_ibt(tmp_path / "fordmustanggt3_test track road 2026-11-29 10-00-00.ibt", rear_wing_deg=2, rear_arb=4)
    changed_ibt = build_synthetic_ibt(tmp_path / "fordmustanggt3_test track road 2026-11-29 10-20-00.ibt", rear_wing_deg=1, rear_arb=3)
    empty_ibt = _write_zero_lap_ibt(tmp_path / "pit_only.ibt")

    # Backdate mtime > 5s so sync considers files settled (not currently being written by iRacing)
    for f in (good_ibt, changed_ibt, empty_ibt):
        st = f.stat()
        os.utime(f, (st.st_atime - 15, st.st_mtime - 15))

    res = sync_telemetry_library([(tmp_path, "Test Folder")], db_path=temp_db)
    assert res["imported_count"] == 2
    assert res["skipped_incomplete_count"] == 1
    assert set(res["imported_files"]) == {good_ibt.name, changed_ibt.name}
    assert res["total_sessions"] == 2
    assert len(res["auto_calibrated"]) == 1  # auto-RSI ran silently without manual trigger


def test_crew_chief_earned_memory_no_hardcoding_and_driver_prompt(tmp_path: Path, temp_db: Path) -> None:
    p1 = build_synthetic_ibt(tmp_path / "fordmustanggt3_test track road 2026-11-29 09-00-00.ibt", rear_wing_deg=2, front_arb=5, rear_arb=4)
    p2 = build_synthetic_ibt(tmp_path / "fordmustanggt3_test track road 2026-11-29 09-30-00.ibt", rear_wing_deg=2, front_arb=5, rear_arb=3)
    for f in (p1, p2):
        st = f.stat()
        os.utime(f, (st.st_atime - 15, st.st_mtime - 15))

    sync_telemetry_library([(tmp_path, "Test Folder")], db_path=temp_db)

    with TestClient(app) as client:
        ctx_resp = client.get("/api/crew/context")
        assert ctx_resp.status_code == 200
        ctx = ctx_resp.json()
        assert ctx["total_sessions"] == 2
        assert len(ctx["cars"]) == 1
        assert ctx["cars"][0]["car_path"] == "fordmustanggt3"
        assert len(ctx["cars"][0]["tracks"]) == 1

        # Request Crew Chief brief with natural driver feedback + custom tailwind
        brief_resp = client.post(
            "/api/crew/brief",
            json={
                "car_path": "fordmustanggt3",
                "track_name": "test track road",
                "run_mode": "qualifying",
                "starting_strategy": "fastest",
                "driver_prompt": "Car feels tight in mid-corner and I want more top speed",
                "weather_override": {"air_temp_c": 15.0, "wind_vel_mps": 4.0, "wind_dir_deg": 0.0},
            },
        )
        assert brief_resp.status_code == 200
        brief = brief_resp.json()

        # Verify 100% earned memory (only 1 track recorded -> honest status, zero hardcoded Kansas/Kentucky text)
        assert brief["earned_memory"]["total_runs_on_track"] == 2
        assert "1 track" in brief["earned_memory"]["cross_track_status"]
        assert "kansas" not in str(brief["earned_memory"]).lower()
        assert len(brief["earned_memory"]["run_ledger"]) == 2

        # Verify Priority #1 addresses the driver prompt and proactive proposals include test instructions
        proposals = brief["proposals"]
        assert len(proposals) >= 2
        assert proposals[0]["kind"] == "driver_request"
        assert any(p["kind"] in ("explore_frontier", "teach_model") for p in proposals)
        for p in proposals:
            assert p["suggested_test_run"]
            assert p["boundary_warning"]
            assert p["clicks_summary"]

        # Direct call sanity check for CrewBriefRequest
        direct = build_crew_chief_brief(
            CrewBriefRequest(car_path="fordmustanggt3", track_name="test track road", run_mode="race"),
            db_path=temp_db,
        )
        assert direct is not None
        assert direct["run_mode"] == "race"


def _insert_mock_session_with_laps(
    db_path: Path,
    *,
    sha: str,
    file_name: str,
    track_temp_c: float,
    front_arb: float,
    lap_durations: list[float],
    bottoming_pct: float = 0.0,
) -> int:
    """Insert a synthetic session + laps directly for deterministic Q vs Race grading tests."""
    import json
    import sqlite3
    from datetime import datetime, timezone

    from app.cars import get_car_adapter
    from app.db import init_db
    from app.parser.lap_filter import serialize_binned_profile

    init_db(db_path)
    adapter = get_car_adapter("fordmustanggt3", 185)
    setup = adapter.extract_setup(
        {
            "TiresAero": {"AeroBalanceCalc": {"RearWingAngle": "2 deg"}},
            "Chassis": {
                "FrontBrakesLights": {"ArbBlades": int(front_arb)},
                "LeftFront": {"RideHeight": "50.0 mm", "BumpRubberGap": "6 mm", "SpringRate": "195 N/mm"},
                "RightFront": {"RideHeight": "50.0 mm", "BumpRubberGap": "6 mm", "SpringRate": "195 N/mm"},
                "LeftRear": {"RideHeight": "50.0 mm", "BumpRubberGap": "22 mm", "SpringRate": "165 N/mm"},
                "RightRear": {"RideHeight": "50.0 mm", "BumpRubberGap": "22 mm", "SpringRate": "165 N/mm"},
                "Rear": {"RarbBlades": 4, "RearWingAngle": "2 deg"},
                "InCarAdjustments": {"BrakePressureBias": "54.0%"},
                "GearsDifferential": {"DiffPreload": "100 Nm"},
            },
        }
    )
    best_idx = min(range(len(lap_durations)), key=lambda i: lap_durations[i])
    n = 1000
    import numpy as np

    pct = np.linspace(0.0, 0.999, n)
    prof = {
        "lap_dist_pct": [round(float(x), 4) for x in pct],
        "elapsed_sec": [round(float(x * lap_durations[best_idx]), 4) for x in pct],
        "speed_mps": np.full(n, 70.0).tolist(),
        "lf_rh_mm": np.full(n, 30.0).tolist(),
        "rf_rh_mm": np.full(n, 30.0).tolist(),
        "lr_rh_mm": np.full(n, 34.0).tolist(),
        "rr_rh_mm": np.full(n, 34.0).tolist(),
        "cfsr_rh_mm": np.full(n, 28.0).tolist(),
        "steer_rad": (0.20 * np.sin(4 * np.pi * pct)).tolist(),
        "yaw_rate_rad_s": (0.25 * np.sin(4 * np.pi * pct)).tolist(),
        "lat_accel_mps2": (12.0 * np.sin(4 * np.pi * pct)).tolist(),
        "long_accel_mps2": np.zeros(n).tolist(),
        "throttle": np.full(n, 0.85).tolist(),
        "brake": np.zeros(n).tolist(),
        "brake_abs": np.zeros(n).tolist(),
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
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 4, 1)
            """,
            (
                sha,
                file_name,
                f"C:/tmp/{file_name}",
                datetime.now(timezone.utc).isoformat(),
                "fordmustanggt3",
                185,
                "Ford Mustang GT3",
                "test track road",
                "Test Track",
                4.5,
                track_temp_c,
                20.0,
                json.dumps({}),
                setup.model_dump_json(),
                best_idx + 1,
                lap_durations[best_idx],
                len(lap_durations),
                len(lap_durations),
            ),
        )
        sid = int(cur.lastrowid)
        for idx, dur in enumerate(lap_durations, start=1):
            conn.execute(
                """
                INSERT INTO laps (
                    session_id, lap_number, row_count, duration_sec, is_clean, exclusion_reason,
                    min_dist_pct, max_dist_pct, pit_samples, fuel_start_l, fuel_end_l, fuel_avg_l,
                    min_speed_mps, max_speed_mps, live_brake_bias_pct, ride_height_source,
                    hs_avg_lf_mm, hs_avg_rf_mm, hs_avg_lr_mm, hs_avg_rr_mm, hs_avg_cfsr_mm,
                    min_lf_mm, min_rf_mm, min_lr_mm, min_rr_mm, min_cfsr_mm, bottoming_pct,
                    timing_source, is_official_lap, off_track_samples, binned_profile_blob
                ) VALUES (?, ?, 500, ?, 1, NULL, 0.0, 0.999, 0, 50.0, 48.0, 49.0, 22.0, 72.0, 54.0, 'direct_sensor',
                          25.0, 25.0, 26.0, 26.0, 22.0, 10.0, 10.0, 10.0, 10.0, 10.0, ?, 'iracing_official', 1, 0, ?)
                """,
                (sid, idx, dur, bottoming_pct, blob),
            )
    return sid


def test_q_stopwatch_beats_bottoming_and_hill_climbs_until_slower(temp_db: Path) -> None:
    """Faster Q run with higher bottoming must be a Proven Win and trigger Proposal #1 push_winner until peak."""
    # Run 1 (Q baseline): Front ARB 5 -> 90.00s, 0% bottoming
    _insert_mock_session_with_laps(
        temp_db,
        sha="q1",
        file_name="fordmustanggt3_test track road 2026-11-29 10-00-00.ibt",
        track_temp_c=25.0,
        front_arb=5,
        lap_durations=[90.000, 90.100],
        bottoming_pct=0.0,
    )
    # Run 2 (Q test): Front ARB 4 -> 0.08s faster EVEN THOUGH bottoming rose to 3.0%
    _insert_mock_session_with_laps(
        temp_db,
        sha="q2",
        file_name="fordmustanggt3_test track road 2026-11-29 10-15-00.ibt",
        track_temp_c=25.5,
        front_arb=4,
        lap_durations=[89.920, 89.950],
        bottoming_pct=3.0,
    )
    brief = build_crew_chief_brief(
        CrewBriefRequest(car_path="fordmustanggt3", track_name="test track road", run_mode="qualifying"),
        db_path=temp_db,
    )
    assert brief is not None
    em = brief["earned_memory"]
    assert len(em["proven_wins"]) == 1
    assert len(em["proven_limits"]) == 0
    assert brief["proposals"][0]["kind"] == "push_winner"
    # Should keep pushing Front ARB in the winning negative direction (4 -> 3)
    assert brief["proposals"][0]["changes"][0]["key"] == "front_arb_blades"
    assert brief["proposals"][0]["changes"][0]["to_value"] == 3.0

    # Run 3 (Q test): Pushing further to Front ARB 3 is +0.15s slower -> NOW it crossed a hard limit!
    _insert_mock_session_with_laps(
        temp_db,
        sha="q3",
        file_name="fordmustanggt3_test track road 2026-11-29 10-30-00.ibt",
        track_temp_c=25.2,
        front_arb=3,
        lap_durations=[90.070, 90.120],
        bottoming_pct=3.2,
    )
    brief2 = build_crew_chief_brief(
        CrewBriefRequest(
            car_path="fordmustanggt3",
            track_name="test track road",
            run_mode="qualifying",
            starting_strategy="fastest",
        ),
        db_path=temp_db,
    )
    assert brief2 is not None
    assert len(brief2["earned_memory"]["proven_limits"]) == 1
    assert "front_arb_blades" in brief2["earned_memory"]["avoid_rules"]
    # Must NOT propose Front ARB 3 again now that the peak at ARB 4 was proven!
    for p in brief2["proposals"]:
        for ch in p["changes"]:
            if ch["key"] == "front_arb_blades":
                assert ch["to_value"] > 3.0


def test_q_vs_race_temp_separation_and_race_fade_grading(temp_db: Path) -> None:
    """Q vs Race runs separate cleanly, >5.5C temp shift isn't graded, and fast-early/fades-late Race is caught."""
    # Q run baseline (1 lap)
    _insert_mock_session_with_laps(
        temp_db,
        sha="sep_q1",
        file_name="fordmustanggt3_test track road 2026-11-29 08-00-00.ibt",
        track_temp_c=24.0,
        front_arb=5,
        lap_durations=[89.500],
    )
    # Race baseline (6 laps) on Front ARB 5 — shouldn't be graded against Q run!
    _insert_mock_session_with_laps(
        temp_db,
        sha="sep_r1",
        file_name="fordmustanggt3_test track road 2026-11-29 08-20-00.ibt",
        track_temp_c=24.0,
        front_arb=4,
        lap_durations=[90.10, 90.12, 90.15, 90.16, 90.18, 90.20],
    )
    # Race run on hotter track (+8C > 5.5C gate) -> Not Graded (different_conditions)
    _insert_mock_session_with_laps(
        temp_db,
        sha="sep_r2_hot",
        file_name="fordmustanggt3_test track road 2026-11-29 08-45-00.ibt",
        track_temp_c=32.0,
        front_arb=3,
        lap_durations=[90.40, 90.42, 90.44, 90.45, 90.46, 90.48],
    )
    # Race run at same 32C temp on Front ARB 2: faster lap 1-2 (90.20) but heavy late fade (90.95)!
    _insert_mock_session_with_laps(
        temp_db,
        sha="sep_r3_fade",
        file_name="fordmustanggt3_test track road 2026-11-29 09-10-00.ibt",
        track_temp_c=32.2,
        front_arb=2,
        lap_durations=[90.20, 90.25, 90.50, 90.75, 90.95, 91.05],
    )

    brief = build_crew_chief_brief(
        CrewBriefRequest(car_path="fordmustanggt3", track_name="test track road", run_mode="race"),
        db_path=temp_db,
    )
    assert brief is not None
    ledger = brief["earned_memory"]["run_ledger"]
    outcomes_by_id = {row["session_id"]: row["outcome"] for row in ledger}
    # sep_r1 (id=2) must be a Race baseline (NOT falsely compared to sep_q1)
    assert outcomes_by_id[2] == "baseline"
    # sep_r2_hot (id=3) shifted +8C -> different_conditions (NOT graded as Crossed Limit!)
    assert outcomes_by_id[3] == "different_conditions"
    # sep_r3_fade (id=4) was fast early & faded late -> fast_early_fades_late
    assert outcomes_by_id[4] == "fast_early_fades_late"


def test_forward_chief_briefing_and_proposal_branching(temp_db: Path) -> None:
    """Crew Chief brief synthesizes pace progression, unprompted insights, and If Faster / If Slower branches."""
    _insert_mock_session_with_laps(
        temp_db,
        sha="fb1",
        file_name="fordmustanggt3_test track road 2026-11-29 10-00-00.ibt",
        track_temp_c=25.0,
        front_arb=5,
        lap_durations=[90.200, 90.250],
    )
    _insert_mock_session_with_laps(
        temp_db,
        sha="fb2",
        file_name="fordmustanggt3_test track road 2026-11-29 10-20-00.ibt",
        track_temp_c=25.2,
        front_arb=4,
        lap_durations=[90.050, 90.090],
    )

    brief = build_crew_chief_brief(
        CrewBriefRequest(car_path="fordmustanggt3", track_name="test track road", run_mode="qualifying"),
        db_path=temp_db,
    )
    assert brief is not None
    cb = brief.get("chief_briefing")
    assert cb is not None
    assert cb["situation_read"]
    assert "0.150s" in cb["situation_read"] or "0.150s" in (cb["pace_progression"] or "")
    assert cb["pace_progression"] is not None
    assert len(cb["unprompted_insights"]) >= 2

    proposals = brief["proposals"]
    assert len(proposals) >= 1
    for prop in proposals:
        assert prop.get("if_faster_next")
        assert prop.get("if_slower_pivot")

