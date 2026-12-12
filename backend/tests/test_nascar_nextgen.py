"""Tests for NASCAR Cup Series Next Gen (Chevy/Ford/Toyota), -0.5\" LR rub-block offset, and oval Crew Chief."""

from __future__ import annotations

import struct
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from app.cars import get_car_adapter, has_dedicated_adapter
from app.db import get_lap_with_profile, get_session, init_db
from app.main import app
from app.parser import extract_and_filter_laps, read_ibt
from app.physics import (
    CrewBriefRequest,
    apply_setup_changes,
    build_crew_chief_brief,
    build_engineer_report,
    run_simulation,
)
from app.services import get_ibt_lap_channels, get_ibt_overview, refresh_stale_sessions_timing


def _build_synthetic_nextgen_ibt(
    dest_path: Path,
    *,
    car_path: str = "stockcars chevycamarozl12022",
    car_id: int = 139,
    car_screen_name: str = "NASCAR Chevrolet Camaro ZL1",
    raw_lr_rh_m: float = 0.03678,  # 36.78 mm raw -> 24.08 mm after -12.7 mm rub block offset
    raw_rr_rh_m: float = 0.02550,
    raw_lf_rh_m: float = 0.03250,
    raw_rf_rh_m: float = 0.03850,
    cross_weight_pct: float = 52.3,
    rf_spring_n_mm: float = 700.0,
    front_arb_arm: str = "P3",
    rear_arb_arm: str = "P5 (stiff)",
    yaml_bias_pct: float = 41.2,
    live_bias_pct: float = 41.2,
) -> Path:
    """Create a valid iRacing NASCAR Next Gen .ibt binary file matching real YAML structure."""
    yaml_text = f"""---
WeekendInfo:
 TrackName: pocono 2016
 TrackDisplayName: Pocono Raceway
 TrackLength: 4.0230 km
DriverInfo:
 DriverCarIdx: 0
 DriverSetupName: pocono_nextgen_test.sto
 DriverSetupIsModified: 0
 Drivers:
 - CarIdx: 0
   UserName: Oval Driver
   CarPath: {car_path}
   CarID: {car_id}
   CarScreenName: {car_screen_name}
   CarIsPaceCar: 0
CarSetup:
 Tires:
  LeftFront:
   ColdPressure: 145 kPa
   LastTempsOMI: 90C, 91C, 92C
   TreadRemaining: 99%, 99%, 99%
  RightFront:
   ColdPressure: 320 kPa
   LastTempsIMO: 108C, 110C, 111C
   TreadRemaining: 95%, 94%, 93%
  LeftRear:
   ColdPressure: 145 kPa
   LastTempsOMI: 88C, 89C, 90C
   TreadRemaining: 99%, 99%, 99%
  RightRear:
   ColdPressure: 295 kPa
   LastTempsIMO: 101C, 102C, 103C
   TreadRemaining: 96%, 96%, 95%
 Chassis:
  Front:
   NoseWeight: 50.5%
   CrossWeight: {cross_weight_pct:.1f}%
   SteeringPinion: 60 mm/rev
   SteeringOffset: +0 deg
   FrontMc: 23.7 mm
   RearMc: 21.2 mm
   FrontBrakeBias: {yaml_bias_pct:.1f}%
  LeftFront:
   CornerWeight: 3899 N
   RideHeight: 36.09 mm
   ShockCollarOffset: 108 mm
   SpringRate: 210 N/mm
   Camber: +4.0 deg
   ToeIn: -1 mm
   Caster: +11.5 deg
  RightFront:
   CornerWeight: 4244 N
   RideHeight: 45.70 mm
   ShockCollarOffset: 76 mm
   SpringRate: {rf_spring_n_mm:.0f} N/mm
   Camber: -5.5 deg
   ToeIn: -2 mm
   Caster: +12.5 deg
  FrontArb:
   Diameter: 51 mm
   ArbArm: {front_arb_arm}
   Preload: -6.3 Nm
   Attach: 1
  LeftRear:
   CornerWeight: 4186 N
   ShockCollarOffset: 135 mm
   SpringRate: 525 N/mm
   Camber: +3.5 deg
   ToeIn: +4 mm
  RightRear:
   CornerWeight: 3797 N
   RideHeight: 40.41 mm
   ShockCollarOffset: 100 mm
   SpringRate: 788 N/mm
   Camber: -3.2 deg
   ToeIn: +1 mm
  Rear:
   FinalDriveRatio: 3.58
   DiffPreload: 102 Nm
   Diameter: 51 mm
   ArbArm: {rear_arb_arm}
   ArbPreload: -33.5 Nm
   Attach: 1
...
"""
    yaml_bytes = yaml_text.encode("cp1252")

    var_specs = [
        ("SessionTime", 5, "d", "s"),
        ("Lap", 2, "i", ""),
        ("LapDistPct", 4, "f", "%"),
        ("OnPitRoad", 1, "B", ""),
        ("Speed", 4, "f", "m/s"),
        ("Throttle", 4, "f", "%"),
        ("Brake", 4, "f", "%"),
        ("SteeringWheelAngle", 4, "f", "rad"),
        ("YawRate", 4, "f", "rad/s"),
        ("LatAccel", 4, "f", "m/s^2"),
        ("LongAccel", 4, "f", "m/s^2"),
        ("LFrideHeight", 4, "f", "m"),
        ("RFrideHeight", 4, "f", "m"),
        ("LRrideHeight", 4, "f", "m"),
        ("RRrideHeight", 4, "f", "m"),
        ("LFshockDefl", 4, "f", "m"),
        ("RFshockDefl", 4, "f", "m"),
        ("LRshockDefl", 4, "f", "m"),
        ("RRshockDefl", 4, "f", "m"),
        ("dcBrakeBias", 4, "f", ""),
        ("FuelLevel", 4, "f", "l"),
        ("TrackTempCrew", 4, "f", "C"),
        ("AirTemp", 4, "f", "C"),
    ]

    offsets: list[int] = []
    cur_off = 0
    for _name, _vtype, fmt, _unit in var_specs:
        offsets.append(cur_off)
        cur_off += struct.calcsize("<" + fmt)
    buf_len = cur_off
    row_fmt = "<" + "".join(fmt for _, _, fmt, _ in var_specs)

    tick_rate = 10
    dt = 1.0 / tick_rate
    t = 10.0
    rows_bytes = bytearray()

    # Single clean flying oval lap (500 rows = 50.0s @ 10Hz) with 3 left-hand oval corners
    n_rows = 500
    pcts = np.linspace(0.001, 0.999, n_rows)
    for i, pct in enumerate(pcts):
        in_turn = (0.18 <= pct <= 0.34) or (0.50 <= pct <= 0.64) or (0.78 <= pct <= 0.92)
        is_entry = (0.18 <= pct < 0.22) or (0.50 <= pct < 0.54) or (0.78 <= pct < 0.82)
        is_mid = (0.22 <= pct < 0.28) or (0.54 <= pct < 0.59) or (0.82 <= pct < 0.87)
        if in_turn:
            spd = 66.0 + 6.0 * (1.0 - np.sin(np.pi * ((pct % 0.16) / 0.16)))
            steer = 0.28
            yaw = 0.24
            ay = 16.0
            if is_entry:
                thr, brk, ax = 0.15, 0.25, -3.5
            elif is_mid:
                thr, brk, ax = 0.45, 0.0, 0.0
            else:
                thr, brk, ax = 0.95, 0.0, 1.2
        else:
            spd = 86.0
            steer = 0.01
            yaw = 0.01
            ay = 0.5
            thr, brk, ax = 1.0, 0.0, 0.4

        # Dynamic compression varies cleanly with speed/banking so _has_signal is True
        comp = 0.003 * ((spd / 86.0) ** 2)
        vals = (
            t,
            1,
            float(pct),
            0,
            float(spd),
            thr,
            brk,
            steer,
            yaw,
            ay,
            ax,
            float(raw_lf_rh_m - comp),
            float(raw_rf_rh_m - comp),
            float(raw_lr_rh_m - comp),
            float(raw_rr_rh_m - comp),
            float(0.010 + comp),
            float(0.012 + comp),
            float(0.010 + comp),
            float(0.012 + comp),
            float(live_bias_pct),
            float(62.0 - 0.004 * i),
            28.0,
            21.0,
        )
        rows_bytes.extend(struct.pack(row_fmt, *vals))
        t += dt

    var_header_offset = 144
    session_info_offset = var_header_offset + len(var_specs) * 144
    buf_offset = session_info_offset + len(yaml_bytes)

    header = bytearray(112)
    struct.pack_into(
        "<10i",
        header,
        0,
        2,
        1,
        tick_rate,
        1,
        len(yaml_bytes),
        session_info_offset,
        len(var_specs),
        var_header_offset,
        1,
        buf_len,
    )
    struct.pack_into("<2i", header, 48, 0, buf_offset)
    sub_header = struct.pack("<qddii", 1764000000, 10.0, t, 1, n_rows)

    var_table = bytearray()
    for (name, vtype, _fmt, unit), off in zip(var_specs, offsets):
        var_table.extend(
            struct.pack(
                "<iii?3x32s64s32s",
                vtype,
                off,
                1,
                False,
                name.encode("cp1252")[:31],
                name.encode("cp1252")[:63],
                unit.encode("cp1252")[:31],
            )
        )

    dest_path.write_bytes(bytes(header) + sub_header + bytes(var_table) + yaml_bytes + bytes(rows_bytes))
    return dest_path


def test_nextgen_chevy_ford_toyota_adapters_share_scan_and_parse_yaml(tmp_path: Path) -> None:
    """Chevy, Ford, and Toyota Next Gen adapters must all resolve, share scan priors, and parse real YAML."""
    cases = [
        ("stockcars chevycamarozl12022", 139),
        ("stockcars fordmustang2022", 140),
        ("stockcars toyotacamry2022", 141),
        ("stockcars fordmustang2024", None),
        ("stockcars toyotacamry2024", None),
    ]
    for path, cid in cases:
        assert has_dedicated_adapter(car_path=path, car_id=cid) is True
        adapter = get_car_adapter(car_path=path, car_id=cid)
        assert adapter.priors.discipline == "nascar_nextgen"
        assert adapter.priors.lr_rh_sensor_offset_mm == -12.7
        assert adapter.priors.has_adjustable_wing is False
        assert adapter.priors.has_bump_rubber_gap is False

    ibt_path = _build_synthetic_nextgen_ibt(tmp_path / "pocono.ibt")
    ibt = read_ibt(ibt_path)
    adapter = get_car_adapter(car_path="stockcars chevycamarozl12022", car_id=139)
    setup = adapter.extract_setup(ibt.car_setup, ibt.driver_info, live_brake_bias_pct=41.2)

    assert setup.lf_spring_n_mm == 210.0
    assert setup.rf_spring_n_mm == 700.0
    assert setup.lr_spring_n_mm == 525.0
    assert setup.rr_spring_n_mm == 788.0
    assert setup.cross_weight_pct == 52.3
    assert setup.front_arb_blades == 3.0  # P3 -> 3
    assert setup.rear_arb_blades == 5.0  # P5 (stiff) -> 5
    assert setup.diff_preload_nm == 102.0
    assert setup.effective_brake_bias_pct == 41.2
    # Derived LeftRear static height subtracts 12.7 mm rub-block offset from RR 40.41 mm -> 27.71 mm
    assert abs(setup.lr_rh_mm - (40.41 - 12.7)) < 0.05

    spec_keys = {s.key for s in adapter.parameter_specs()}
    assert "lf_collar_mm" in spec_keys
    assert "rf_collar_mm" in spec_keys
    assert "lr_collar_mm" in spec_keys
    assert "rr_collar_mm" in spec_keys
    assert "rf_ls_reb" in spec_keys
    assert "rf_spring_n_mm" in spec_keys
    assert "front_rh_mm" not in spec_keys
    assert "rear_rh_mm" not in spec_keys
    assert "cross_weight_pct" not in spec_keys
    assert "rear_wing_deg" not in spec_keys
    assert "front_bump_gap_mm" not in spec_keys


def test_nextgen_lr_rub_block_half_inch_subtraction_in_parser_and_ibt_reader(tmp_path: Path, temp_db: Path) -> None:
    """LRrideHeight must have 12.7 mm (0.5\") subtracted in both parsed laps and IBT Reader without double-subtracting."""
    init_db(temp_db)
    raw_lr_m = 0.03678  # on straightaway: raw_lr_m - 0.003 = 33.78 mm -> adjusted 21.08 mm
    ibt_path = _build_synthetic_nextgen_ibt(
        tmp_path / "pocono_rub.ibt",
        raw_lr_rh_m=raw_lr_m,
    )

    client = TestClient(app)
    imp = client.post("/api/sessions/import", json={"file_path": str(ibt_path)})
    assert imp.status_code == 200
    payload = imp.json()
    sid = payload["session_id"]
    assert payload["has_physics_profile"] is True

    # 1. Verify stored parsed lap has -12.7 mm applied vs raw LRrideHeight
    ibt = read_ibt(ibt_path)
    raw_lr_mm_vals = ibt.channels["LRrideHeight"] * 1000.0
    raw_min_lr = float(np.min(raw_lr_mm_vals))
    lap_rec = get_lap_with_profile(sid, 1, db_path=temp_db)
    assert lap_rec is not None
    assert abs(lap_rec["min_lr_mm"] - (raw_min_lr - 12.7)) < 0.15

    # 2. Verify IBT Reader live file channel read applies -0.0127 m exactly once & tags desc
    ov = get_ibt_overview(sid, db_path=temp_db)
    assert ov is not None
    lr_cat = next(c for c in ov["channels_catalog"] if c["name"] == "LRrideHeight")
    assert "rub block" in lr_cat["desc"].lower()

    ch_live = get_ibt_lap_channels(sid, 1, ["LRrideHeight", "RRrideHeight"], db_path=temp_db)
    assert ch_live is not None
    assert abs(ch_live["channels"]["LRrideHeight"]["min"] - (float(np.min(ibt.channels["LRrideHeight"])) - 0.0127)) < 0.0005
    assert "rub block" in ch_live["channels"]["LRrideHeight"]["desc"].lower()

    # 3. Remove .ibt file so IBT Reader uses stored profile fallback — must NOT double-subtract!
    ibt_path.unlink()
    ch_fallback = get_ibt_lap_channels(sid, 1, ["LRrideHeight", "RRrideHeight"], db_path=temp_db)
    assert ch_fallback is not None
    assert abs(ch_fallback["channels"]["LRrideHeight"]["min"] - ch_live["channels"]["LRrideHeight"]["min"]) < 0.0005
    assert "rub block" in ch_fallback["channels"]["LRrideHeight"]["desc"].lower()


def test_nextgen_wedge_and_asymmetric_spring_physics_and_crew_chief(tmp_path: Path, temp_db: Path) -> None:
    """Verify oval directional physics (+Cross Weight -> tighter) and Next Gen Crew Chief / Engineer coaching."""
    init_db(temp_db)
    ibt_path = _build_synthetic_nextgen_ibt(tmp_path / "pocono_phys.ibt", cross_weight_pct=52.3, rf_spring_n_mm=700.0)
    client = TestClient(app)
    sid = client.post("/api/sessions/import", json={"file_path": str(ibt_path)}).json()["session_id"]

    sess = get_session(sid, db_path=temp_db)
    assert sess is not None
    lap = get_lap_with_profile(sid, 1, db_path=temp_db)
    assert lap is not None

    adapter = get_car_adapter(car_path=sess["car_path"], car_id=sess.get("car_id"))
    base_setup = adapter.extract_setup(sess["raw_car_setup"], {"DriverSetupName": sess.get("setup_name")}, live_brake_bias_pct=41.2)

    # Coupled Shock Collar Offset (+1 mm LF, -1 mm RF) -> adds Cross Weight & tightens mid-corner
    assert base_setup.lf_collar_mm is not None and base_setup.rf_collar_mm is not None
    more_wedge = apply_setup_changes(
        base_setup,
        adapter,
        target_values={
            "lf_collar_mm": base_setup.lf_collar_mm + 1.0,
            "rf_collar_mm": base_setup.rf_collar_mm - 1.0,
        },
    )
    assert more_wedge.cross_weight_pct is not None and more_wedge.cross_weight_pct > base_setup.cross_weight_pct
    sim_wedge = run_simulation(lap["binned_profile"], base_setup, more_wedge, adapter)
    assert sim_wedge["balance_summary"]["phases"]["mid"]["delta_us_deg"] > 0.05

    # Detached Front ARB removes front ARB roll stiffness contribution
    detached_arb = base_setup.model_copy(update={"front_arb_attached": False})
    from app.physics.mechanical_balance import compute_front_lltd
    assert compute_front_lltd(detached_arb, adapter.priors) < compute_front_lltd(base_setup, adapter.priors)

    # Stiffening only Right Front spring raises RF height on straights while leaving LF straightaway height unchanged
    stiff_rf = apply_setup_changes(base_setup, adapter, target_values={"rf_spring_n_mm": 752.5})
    sim_rf = run_simulation(lap["binned_profile"], base_setup, stiff_rf, adapter)
    ay_arr = np.asarray(lap["binned_profile"]["lat_accel_mps2"], dtype=np.float64)
    straight_idx = np.where(np.abs(ay_arr) < 1.5)[0]
    lf_b = np.asarray(sim_rf["traces"]["lf_rh_base_mm"])[straight_idx]
    lf_s = np.asarray(sim_rf["traces"]["lf_rh_sim_mm"])[straight_idx]
    rf_b = np.asarray(sim_rf["traces"]["rf_rh_base_mm"])[straight_idx]
    rf_s = np.asarray(sim_rf["traces"]["rf_rh_sim_mm"])[straight_idx]
    assert float(np.mean(rf_s - rf_b)) > 0.25
    assert abs(float(np.mean(lf_s - lf_b))) < 0.05

    # Engineer report runs cleanly on Next Gen without requesting wing, bump gap, or fake read-only RH knobs
    report = build_engineer_report(sid, db_path=temp_db)
    assert report is not None
    assert report.has_physics_profile is True
    for exp in report.experiments:
        keys = {ch["key"] for ch in exp.changes}
        assert "rear_wing_deg" not in keys
        assert "front_bump_gap_mm" not in keys
        assert "rear_bump_gap_mm" not in keys
        assert "front_rh_mm" not in keys
        assert "rear_rh_mm" not in keys
        assert "cross_weight_pct" not in keys

    # Crew Chief answers natural oval prompt ("Car feels tight mid-corner") using real Next Gen Collar knobs
    brief = build_crew_chief_brief(
        CrewBriefRequest(
            car_path="stockcars chevycamarozl12022",
            track_name="pocono 2016",
            driver_prompt="Car feels tight in the center of the corner",
        ),
        db_path=temp_db,
    )
    assert brief is not None
    assert brief["has_physics_profile"] is True
    assert len(brief["proposals"]) >= 1
    first_keys = {ch["key"] for ch in brief["proposals"][0]["changes"]}
    assert "lf_collar_mm" in first_keys
    assert "rf_collar_mm" in first_keys


def test_nextgen_superspeedway_closed_loop_daytona_regression(tmp_path: Path, temp_db: Path) -> None:
    """Daytona SS regression: +0.076s slower lowering front collars marks crossed_limit, blocks repeat, pivots, and never suggests brake bias/detached ARB."""
    init_db(temp_db)

    def _write_daytona_ss(dest: Path, *, lap_sec: float, lf_co: int, rf_co: int, lr_co: int, rr_co: int, cw: float) -> Path:
        yaml_text = f"""---
WeekendInfo:
 TrackName: daytona 2011 oval
 TrackDisplayName: Daytona International Speedway
 TrackLength: 4.0230 km
DriverInfo:
 DriverCarIdx: 0
 DriverSetupName: daytona_ss_q.sto
 DriverSetupIsModified: 1
 Drivers:
 - CarIdx: 0
   UserName: Oval Driver
   CarPath: stockcars chevycamarozl12022
   CarID: 139
   CarScreenName: NASCAR Cup Series Chevrolet Camaro ZL1
   CarIsPaceCar: 0
CarSetup:
 Chassis:
  Front:
   NoseWeight: 48.3%
   CrossWeight: {cw:.1f}%
   FrontBrakeBias: 47.2%
  LeftFront:
   CornerWeight: 3436 N
   RideHeight: {15.0 - (lf_co - 134) * 1.7:.2f} mm
   ShockCollarOffset: {lf_co} mm
   SpringRate: 805 N/mm
   LsCompression: 10 clicks
   HsCompression: 1 clicks
   HsCompSlope: 1 clicks
   LsRebound: 10 clicks
   HsRebound: 1 clicks
   HsRebSlope: 1 clicks
   Camber: +3.1 deg
  RightFront:
   CornerWeight: 4349 N
   RideHeight: {19.9 - (rf_co - 117) * 1.3:.2f} mm
   ShockCollarOffset: {rf_co} mm
   SpringRate: 805 N/mm
   LsCompression: 10 clicks
   HsCompression: 10 clicks
   HsCompSlope: 10 clicks
   LsRebound: 1 clicks
   HsRebound: 10 clicks
   HsRebSlope: 10 clicks
   Camber: -5.5 deg
  FrontArb:
   Diameter: 51 mm
   ArbArm: P5 (stiff)
   Attach: 0
  LeftRear:
   CornerWeight: 4821 N
   ShockCollarOffset: {lr_co} mm
   SpringRate: 805 N/mm
   LsCompression: 10 clicks
   HsCompression: 10 clicks
   HsCompSlope: 10 clicks
   LsRebound: 10 clicks
   HsRebound: 10 clicks
   HsRebSlope: 10 clicks
   Camber: +0.2 deg
  RightRear:
   CornerWeight: 3520 N
   RideHeight: {32.2 - (rr_co - 110):.2f} mm
   ShockCollarOffset: {rr_co} mm
   SpringRate: 805 N/mm
   LsCompression: 10 clicks
   HsCompression: 10 clicks
   HsCompSlope: 10 clicks
   LsRebound: 10 clicks
   HsRebound: 10 clicks
   HsRebSlope: 10 clicks
   Camber: -1.6 deg
  Rear:
   FinalDriveRatio: 3.517
   DiffPreload: 0 Nm
   Diameter: 51 mm
   ArbArm: P5 (stiff)
   Attach: 1
...
"""
        yaml_bytes = yaml_text.encode("cp1252")
        var_specs = [
            ("SessionTime", 5, "d", "s"),
            ("Lap", 2, "i", ""),
            ("LapDistPct", 4, "f", "%"),
            ("OnPitRoad", 1, "B", ""),
            ("Speed", 4, "f", "m/s"),
            ("Throttle", 4, "f", "%"),
            ("Brake", 4, "f", "%"),
            ("SteeringWheelAngle", 4, "f", "rad"),
            ("YawRate", 4, "f", "rad/s"),
            ("LatAccel", 4, "f", "m/s^2"),
            ("LongAccel", 4, "f", "m/s^2"),
            ("LFrideHeight", 4, "f", "m"),
            ("RFrideHeight", 4, "f", "m"),
            ("LRrideHeight", 4, "f", "m"),
            ("RRrideHeight", 4, "f", "m"),
            ("LFshockDefl", 4, "f", "m"),
            ("RFshockDefl", 4, "f", "m"),
            ("LRshockDefl", 4, "f", "m"),
            ("RRshockDefl", 4, "f", "m"),
            ("FuelLevel", 4, "f", "l"),
        ]
        offs, cur = [], 0
        for _, _, fmt, _ in var_specs:
            offs.append(cur)
            cur += struct.calcsize("<" + fmt)
        row_fmt = "<" + "".join(fmt for _, _, fmt, _ in var_specs)
        n_rows = 500
        dt = lap_sec / n_rows
        t = 5.0
        rows_bytes = bytearray()
        pcts = np.linspace(0.001, 0.999, n_rows)
        for pct in pcts:
            in_turn = (0.15 <= pct <= 0.42) or (0.60 <= pct <= 0.88)
            spd = 79.4 if in_turn else 80.4
            yaw = 0.22 if in_turn else 0.01
            ay = 14.0 if in_turn else 0.4
            comp = 0.008 if in_turn else 0.004
            rows_bytes.extend(struct.pack(
                row_fmt, t, 1, float(pct), 0, spd, 1.0, 0.0, 0.12 if in_turn else 0.01, yaw, ay, 0.0,
                0.012 - comp, 0.014 - comp, 0.025 - comp, 0.026 - comp,
                0.010 + comp, 0.014 + comp, 0.010 + comp, 0.014 + comp, 70.0
            ))
            t += dt
        vh_off = 144
        si_off = vh_off + len(var_specs) * 144
        buf_off = si_off + len(yaml_bytes)
        hdr = bytearray(112)
        struct.pack_into("<10i", hdr, 0, 2, 1, int(round(1.0 / dt)), 1, len(yaml_bytes), si_off, len(var_specs), vh_off, 1, cur)
        struct.pack_into("<2i", hdr, 48, 0, buf_off)
        sub = struct.pack("<qddii", 1764000000, 5.0, t, 1, n_rows)
        vt = bytearray()
        for (name, vtype, _, unit), off in zip(var_specs, offs):
            vt.extend(struct.pack("<iii?3x32s64s32s", vtype, off, 1, False, name.encode("cp1252")[:31], name.encode("cp1252")[:63], unit.encode("cp1252")[:31]))
        dest.write_bytes(bytes(hdr) + sub + bytes(vt) + yaml_bytes + bytes(rows_bytes))
        return dest

    p1 = _write_daytona_ss(
        tmp_path / "stockcars chevycamarozl12022_daytona 2011 oval 2026-11-29 21-41-59.ibt",
        lap_sec=49.896, lf_co=134, rf_co=117, lr_co=127, rr_co=110, cw=56.9,
    )
    p2 = _write_daytona_ss(
        tmp_path / "stockcars chevycamarozl12022_daytona 2011 oval 2026-11-29 21-54-47.ibt",
        lap_sec=49.972, lf_co=135, rf_co=118, lr_co=129, rr_co=110, cw=55.1,
    )
    client = TestClient(app)
    client.post("/api/sessions/import", json={"file_path": str(p1)})
    client.post("/api/sessions/import", json={"file_path": str(p2)})

    for strat in ("fastest", "latest"):
        brief = build_crew_chief_brief(
            CrewBriefRequest(
                car_path="stockcars chevycamarozl12022",
                track_name="daytona 2011 oval",
                run_mode="qualifying",
                starting_strategy=strat,
            ),
            db_path=temp_db,
        )
        assert brief is not None
        assert brief["chassis_snapshot"]["track_profile"]["track_type"] == "superspeedway"
        assert len(brief["earned_memory"]["proven_limits"]) == 1
        for prop in brief["proposals"]:
            chg_map = {ch["key"]: float(ch["delta_value"]) for ch in prop["changes"]}
            assert "effective_brake_bias_pct" not in chg_map
            assert "front_arb_blades" not in chg_map  # Front ARB Attach == 0!
            assert "front_rh_mm" not in chg_map
            assert "rear_rh_mm" not in chg_map
            # Never repeat lowering both front collars when that just went +0.076s slower!
            assert not (chg_map.get("lf_collar_mm", 0.0) > 0 and chg_map.get("rf_collar_mm", 0.0) > 0)
