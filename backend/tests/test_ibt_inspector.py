"""Tests for exact iRacing/MoTeC lap timing, any-car IBT Reader, 2-lap overlays, and Q vs Race boundary pushing."""

from __future__ import annotations

import sqlite3
import struct
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.cars import get_car_adapter
from app.db import CURRENT_TIMING_VERSION, get_db_path, get_session, get_session_laps
from app.main import app
from app.parser import extract_and_filter_laps, read_ibt
from app.physics.engineer import build_engineer_report
from app.services import refresh_stale_sessions_timing
from tests.conftest import REPO_ROOT, build_synthetic_ibt

REAL_LATEST_IBT = REPO_ROOT / "Telemetry Files" / "fordmustanggt3_daytona 2011 road 2026-11-25 22-33-44.ibt"
REAL_NOV25_IBT = REPO_ROOT / "Telemetry Files" / "fordmustanggt3_daytona 2011 road 2026-11-25 21-17-42.ibt"


def _build_synthetic_truck_ibt(dest_path: Path) -> Path:
    """Create a minimal non-GT3 NASCAR Truck .ibt file with custom oval YAML + official LapLastLapTime."""
    yaml_text = """---
WeekendInfo:
 TrackName: kansas oval
 TrackDisplayName: Kansas Speedway
 TrackLength: 2.4140 km
DriverInfo:
 DriverCarIdx: 0
 DriverSetupName: kansas_truck_q.sto
 DriverSetupIsModified: 1
 Drivers:
 - CarIdx: 0
   UserName: Oval Driver
   CarPath: trucks silverado2019
   CarID: 109
   CarScreenName: NASCAR Truck Chevrolet Silverado
   CarIsPaceCar: 0
CarSetup:
 Tires:
  LeftFront:
   ColdPressure: 172 kPa
   LastHotPressure: 210 kPa
   LastTempsOMI: 78C, 82C, 85C
  RightFront:
   ColdPressure: 310 kPa
   LastHotPressure: 365 kPa
   LastTempsIMO: 96C, 93C, 89C
 Chassis:
  Front:
   CrossWeight: 52.4%
   TrackBarHeight: 203.2 mm
  LeftFront:
   SpringRate: 140 N/mm
   Camber: +4.2 deg
  RightFront:
   SpringRate: 210 N/mm
   Camber: -5.1 deg
...
"""
    yaml_bytes = yaml_text.encode("cp1252")
    var_specs = [
        ("SessionTime", 5, "d", "s"),
        ("Lap", 2, "i", ""),
        ("LapDistPct", 4, "f", "%"),
        ("LapCurrentLapTime", 4, "f", "s"),
        ("LapLastLapTime", 4, "f", "s"),
        ("OnPitRoad", 1, "B", ""),
        ("PlayerTrackSurface", 2, "i", ""),
        ("Speed", 4, "f", "m/s"),
        ("RPM", 4, "f", "revs/min"),
        ("Throttle", 4, "f", "%"),
        ("Brake", 4, "f", "%"),
        ("SteeringWheelAngle", 4, "f", "rad"),
        ("YawRate", 4, "f", "rad/s"),
        ("LatAccel", 4, "f", "m/s^2"),
        ("LongAccel", 4, "f", "m/s^2"),
        ("FuelLevel", 4, "f", "l"),
        ("TrackTempCrew", 4, "f", "C"),
    ]

    tick_rate = 10
    offset = 0
    offsets: list[int] = []
    for _, _, fmt, _ in var_specs:
        offsets.append(offset)
        offset += struct.calcsize("<" + fmt)
    buf_len = offset

    # Build Lap 1 (30.0s, official 29.876s), Lap 2 (30.5s, official 30.412s), Lap 3 (short 2s so Lap 2 LLT settles)
    rows: list[bytes] = []
    t = 0.0
    dt = 1.0 / tick_rate

    def _pack_row(
        lap: int,
        pct: float,
        lct: float,
        llt: float,
        spd: float,
        rpm: float,
        thr: float,
        brk: float,
        fuel: float,
    ) -> bytes:
        row = bytearray(buf_len)
        vals = [t, lap, pct, lct, llt, 0, 3, spd, rpm, thr, brk, -0.18, -0.25, -14.5, 0.4, fuel, 34.0]
        for ( _, _, fmt, _), off, val in zip(var_specs, offsets, vals):
            struct.pack_into("<" + fmt, row, off, val)
        return bytes(row)

    # Lap 1: 300 ticks
    for i in range(300):
        rows.append(_pack_row(1, i / 300.0, i * dt, 0.0, 79.0, 7200.0, 0.96, 0.0, 42.0 - i * 0.004))
        t += dt
    # Lap 2: 305 ticks; LLT for Lap 1 settles after tick 10
    for i in range(305):
        lct = 30.0 + i * dt if i < 10 else (i - 10) * dt
        llt = 0.0 if i < 10 else 29.876
        rows.append(_pack_row(2, i / 305.0, lct, llt, 77.5, 7050.0, 0.92, 0.0, 40.8 - i * 0.004))
        t += dt
    # Lap 3: 30 ticks; LLT for Lap 2 settles after tick 8
    for i in range(30):
        lct = 30.5 + i * dt if i < 8 else (i - 8) * dt
        llt = 29.876 if i < 8 else 30.412
        rows.append(_pack_row(3, i / 300.0, lct, llt, 78.0, 7100.0, 0.95, 0.0, 39.5))
        t += dt

    header_size = 112
    disk_size = 32
    var_hdr_off = header_size + disk_size
    si_off = var_hdr_off + len(var_specs) * 144
    buf_off = si_off + len(yaml_bytes)

    header = bytearray(header_size)
    struct.pack_into(
        "<10i",
        header,
        0,
        2,
        1,
        tick_rate,
        1,
        len(yaml_bytes),
        si_off,
        len(var_specs),
        var_hdr_off,
        1,
        buf_len,
    )
    struct.pack_into("<i", header, 52, buf_off)

    sub = struct.pack("<qddii", 1700000000, 0.0, t, 3, len(rows))
    var_table = bytearray()
    for (name, vtype, _, unit), off in zip(var_specs, offsets):
        entry = struct.pack(
            "<iii?3x32s64s32s",
            vtype,
            off,
            1,
            False,
            name.encode("cp1252"),
            name.encode("cp1252"),
            unit.encode("cp1252"),
        )
        var_table.extend(entry)

    dest_path.write_bytes(bytes(header) + sub + bytes(var_table) + yaml_bytes + b"".join(rows))
    return dest_path


@pytest.mark.skipif(
    not REAL_LATEST_IBT.is_file() or not REAL_NOV25_IBT.is_file(),
    reason="Real Daytona .ibt files not present",
)
def test_exact_iracing_official_lap_timing_on_real_daytona_files() -> None:
    """Lap durations must match iRacing/MoTeC official LapLastLapTime to <= 1ms."""
    ibt_latest = read_ibt(REAL_LATEST_IBT)
    laps_latest = {l.summary.lap_number: l.summary for l in extract_and_filter_laps(ibt_latest)}

    assert laps_latest[21].timing_source == "iracing_official"
    assert laps_latest[21].is_official_lap is True
    assert laps_latest[21].duration_sec == pytest.approx(105.1526, abs=0.001)

    assert laps_latest[22].timing_source == "iracing_official"
    assert laps_latest[22].is_official_lap is True
    assert laps_latest[22].duration_sec == pytest.approx(104.9017, abs=0.001)

    # Out-lap (Lap 19) invalidated by iRacing (-1.0) -> falls back to S/F interpolation
    assert laps_latest[19].is_official_lap is False

    ibt_nov25 = read_ibt(REAL_NOV25_IBT)
    laps_nov25 = {l.summary.lap_number: l.summary for l in extract_and_filter_laps(ibt_nov25)}
    assert laps_nov25[1].duration_sec == pytest.approx(106.2573, abs=0.001)
    assert laps_nov25[2].duration_sec == pytest.approx(105.5799, abs=0.001)
    assert laps_nov25[3].duration_sec == pytest.approx(105.1550, abs=0.001)


def test_any_car_nascar_truck_ibt_reader_and_overlay(tmp_path: Path, temp_db: Path) -> None:
    """Non-GT3 cars (NASCAR Trucks) import cleanly with exact times, full YAML setup, channels, and 2-lap overlay."""
    truck_ibt = _build_synthetic_truck_ibt(tmp_path / "kansas_truck.ibt")
    client = TestClient(app)

    imp = client.post("/api/sessions/import", json={"file_path": str(truck_ibt)})
    assert imp.status_code == 200
    body = imp.json()
    sid = body["session_id"]
    assert body["car_path"] == "trucks silverado2019"
    assert body["has_physics_profile"] is False
    assert body["best_clean_lap_time_sec"] == pytest.approx(29.876, abs=0.001)

    # Complete IBT Reader overview
    ov = client.get(f"/api/sessions/{sid}/ibt/overview")
    assert ov.status_code == 200
    ov_data = ov.json()
    assert ov_data["session"]["has_physics_profile"] is False
    assert ov_data["file_meta"]["file_available_on_disk"] is True
    lap_by_num = {l["lap_number"]: l for l in ov_data["laps"]}
    assert lap_by_num[1]["duration_sec"] == pytest.approx(29.876, abs=0.001)
    assert lap_by_num[1]["timing_source"] == "iracing_official"
    assert lap_by_num[2]["duration_sec"] == pytest.approx(30.412, abs=0.001)
    assert len(ov_data["stint_dropoff"]) == 2
    # Full YAML setup sheet includes NASCAR-specific TrackBarHeight & CrossWeight
    all_setup_labels = {
        it["label"] for sec in ov_data["setup_sections"] for it in sec["items"]
    }
    assert "Track Bar Height" in all_setup_labels
    assert "Cross Weight" in all_setup_labels

    # Arbitrary channel read (RPM & Speed)
    ch = client.get(f"/api/sessions/{sid}/ibt/channels", params={"lap_number": 1, "channels": "Speed,RPM"})
    assert ch.status_code == 200
    ch_data = ch.json()
    assert "RPM" in ch_data["channels"]
    assert ch_data["channels"]["RPM"]["mean"] == pytest.approx(7200.0, abs=5.0)

    # 2-Lap Overlay (Lap 1 vs Lap 2)
    ovl = client.get(
        "/api/ibt/overlay",
        params={
            "base_session_id": sid,
            "base_lap": 1,
            "comp_session_id": sid,
            "comp_lap": 2,
            "channels": "Speed,RPM",
        },
    )
    assert ovl.status_code == 200
    ovl_data = ovl.json()
    assert ovl_data["total_delta_sec"] == pytest.approx(30.412 - 29.876, abs=0.002)
    assert len(ovl_data["time_delta_sec"]) == 1000
    assert ovl_data["time_delta_sec"][-1] == pytest.approx(30.412 - 29.876, abs=0.01)


def test_stale_timing_version_auto_refresh_in_place(tmp_path: Path, temp_db: Path) -> None:
    """Sessions previously stored with timing_version=1 automatically upgrade in-place when .ibt exists."""
    truck_ibt = _build_synthetic_truck_ibt(tmp_path / "upgrade_test.ibt")
    client = TestClient(app)
    sid = client.post("/api/sessions/import", json={"file_path": str(truck_ibt)}).json()["session_id"]

    # Simulate an older DB row from before timing_version=2 with stale lap time
    db_file = get_db_path()
    with sqlite3.connect(str(db_file)) as conn:
        conn.execute("UPDATE sessions SET timing_version = 1, best_clean_lap_time_sec = 30.100 WHERE id = ?", (sid,))
        conn.execute("UPDATE laps SET duration_sec = 30.100, timing_source = 'tick_span' WHERE session_id = ? AND lap_number = 1", (sid,))

    refreshed = refresh_stale_sessions_timing(session_id=sid)
    assert refreshed == 1

    sess = get_session(sid)
    assert sess is not None
    assert sess["timing_version"] == CURRENT_TIMING_VERSION
    assert sess["best_clean_lap_time_sec"] == pytest.approx(29.876, abs=0.001)
    laps = {l["lap_number"]: l for l in get_session_laps(sid)}
    assert laps[1]["timing_source"] == "iracing_official"


def test_find_speed_qualifying_vs_race_always_pushes_boundaries(tmp_path: Path, temp_db: Path) -> None:
    """Even when a GT3 baseline has no leaks, Find Speed must still propose boundary-pushing experiments."""
    syn = build_synthetic_ibt(tmp_path / "gt3_clean.ibt", rear_wing_deg=3, front_arb=5, rear_arb=3)
    client = TestClient(app)
    sid = client.post("/api/sessions/import", json={"file_path": str(syn)}).json()["session_id"]

    q_resp = client.get(f"/api/sessions/{sid}/engineer", params={"run_mode": "qualifying"})
    r_resp = client.get(f"/api/sessions/{sid}/engineer", params={"run_mode": "race"})
    assert q_resp.status_code == 200
    assert r_resp.status_code == 200

    q_data = q_resp.json()
    r_data = r_resp.json()
    assert q_data["run_mode"] == "qualifying"
    assert r_data["run_mode"] == "race"
    assert q_data["has_physics_profile"] is True

    # Both modes must return actionable experiments with clear boundary warnings
    assert len(q_data["experiments"]) >= 1
    assert any(e["kind"] == "push_boundary" for e in q_data["experiments"])
    for exp in q_data["experiments"]:
        assert exp["why_faster"]
        assert exp["boundary_warning"]

    assert len(r_data["experiments"]) >= 1
    assert "Qualifying" in q_data["headline_verdict"]
    assert "Race" in r_data["headline_verdict"]
    assert q_data["stint_analysis"]["clean_lap_count"] == 1
    assert "Qualifying" in q_data["stint_analysis"]["short_vs_long_summary"]
    assert "long-run" in r_data["stint_analysis"]["short_vs_long_summary"].lower()


def test_workbench_session_meta_fast_laps_and_multi_overlay(tmp_path: Path, temp_db: Path) -> None:
    """Test starring/notes, fast lap listing, same-run & cross-run multi-lap overlay, and setup blueprint."""
    truck_a = _build_synthetic_truck_ibt(tmp_path / "trucks_kansas 2026-11-30 21-15-00.ibt")
    gt3_b = build_synthetic_ibt(tmp_path / "gt3_daytona 2026-11-30 22-05-00.ibt", rear_wing_deg=4, front_arb=5)
    client = TestClient(app)

    sid_a = client.post("/api/sessions/import", json={"file_path": str(truck_a)}).json()["session_id"]
    sid_b = client.post("/api/sessions/import", json={"file_path": str(gt3_b)}).json()["session_id"]

    # recorded_at inferred from filename & sorted newest first
    sess_list = client.get("/api/sessions").json()["sessions"]
    by_id = {s["id"]: s for s in sess_list}
    assert by_id[sid_a]["recorded_at"] == "2026-11-30T21:15:00"
    assert by_id[sid_b]["recorded_at"] == "2026-11-30T22:05:00"
    assert by_id[sid_a]["is_starred"] is False

    # PATCH /api/sessions/{id}/meta
    meta_resp = client.patch(
        f"/api/sessions/{sid_a}/meta",
        json={"is_starred": True, "driver_note": "Strong turn-in at Kansas"},
    )
    assert meta_resp.status_code == 200
    assert meta_resp.json()["session"]["is_starred"] is True
    assert meta_resp.json()["session"]["driver_note"] == "Strong turn-in at Kansas"

    # GET /api/sessions/{id}/laps fast summary
    laps_resp = client.get(f"/api/sessions/{sid_a}/laps")
    assert laps_resp.status_code == 200
    laps_data = laps_resp.json()
    assert len(laps_data["laps"]) >= 2

    # POST /api/ibt/multi-overlay with 2 laps from the SAME run + 1 lap from ANOTHER run
    ovl = client.post(
        "/api/ibt/multi-overlay",
        json={
            "laps": [
                {"session_id": sid_a, "lap_number": 1},
                {"session_id": sid_a, "lap_number": 2},
                {"session_id": sid_b, "lap_number": 1},
            ],
            "ref_index": 0,
            "channels": ["Speed", "Throttle", "Brake"],
            "points": 500,
        },
    )
    assert ovl.status_code == 200
    ovl_json = ovl.json()
    assert len(ovl_json["laps"]) == 3
    assert ovl_json["laps"][0]["is_reference"] is True
    assert ovl_json["laps"][0]["total_delta_sec"] == 0.0
    assert ovl_json["laps"][1]["total_delta_sec"] == pytest.approx(30.412 - 29.876, abs=0.005)
    assert len(ovl_json["setup_diff_groups"]) == 1

    # GET /api/sessions/{id}/setup-blueprint on both Truck/Oval and GT3 schemas
    bp_truck = client.get(f"/api/sessions/{sid_a}/setup-blueprint")
    assert bp_truck.status_code == 200
    bp_truck_json = bp_truck.json()
    assert bp_truck_json["zones"]["front"]["groups"]
    assert bp_truck_json["zones"]["left_front"]["tire_temps"]["labels"] == ["O", "M", "I"]
    assert bp_truck_json["zones"]["right_front"]["tire_temps"]["labels"] == ["I", "M", "O"]

    gt3_c = build_synthetic_ibt(tmp_path / "gt3_daytona_mod 2026-11-30 22-30-00.ibt", rear_wing_deg=6, front_arb=3)
    sid_c = client.post("/api/sessions/import", json={"file_path": str(gt3_c)}).json()["session_id"]
    bp_gt3 = client.get(
        f"/api/sessions/{sid_b}/setup-blueprint",
        params={"compare_session_ids": str(sid_c)},
    )
    assert bp_gt3.status_code == 200
    bp_gt3_json = bp_gt3.json()
    assert bp_gt3_json["changed_count"] >= 2
    assert bp_gt3_json["zones"]["front"]["groups"]
    assert bp_gt3_json["zones"]["left_front"]["groups"]
    assert bp_gt3_json["zones"]["right_front"]["groups"]
    assert bp_gt3_json["zones"]["left_rear"]["groups"]
    assert bp_gt3_json["zones"]["right_rear"]["groups"]
    assert bp_gt3_json["zones"]["rear"]["groups"]


@pytest.mark.skipif(not REAL_LATEST_IBT.is_file(), reason="Real Daytona .ibt file not present")
def test_real_daytona_ibt_track_map_gps_extraction(temp_db: Path) -> None:
    """Verify real Daytona .ibt yields GPS track_map coordinates in multi-overlay."""
    client = TestClient(app)
    sid = client.post("/api/sessions/import", json={"file_path": str(REAL_LATEST_IBT)}).json()["session_id"]
    laps = client.get(f"/api/sessions/{sid}/laps").json()["laps"]
    clean = [l for l in laps if l["is_clean"]]
    assert len(clean) >= 2
    ovl = client.post(
        "/api/ibt/multi-overlay",
        json={
            "laps": [
                {"session_id": sid, "lap_number": clean[0]["lap_number"]},
                {"session_id": sid, "lap_number": clean[1]["lap_number"]},
            ],
            "ref_index": 0,
            "channels": ["Speed", "Throttle", "Brake", "SteeringWheelAngle"],
            "points": 600,
        },
    )
    assert ovl.status_code == 200
    data = ovl.json()
    assert data["track_map"] is not None
    assert data["track_map"]["source"] == "gps"
    assert len(data["track_map"]["x"]) == 360
