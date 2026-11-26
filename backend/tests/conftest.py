"""Shared fixtures and synthetic .ibt binary generator for Tenths tests."""

from __future__ import annotations

import struct
from pathlib import Path

import numpy as np
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
REAL_BASE_IBT = REPO_ROOT / "Telemetry Files" / "fordmustanggt3_daytona 2011 road 2026-11-24 21-55-16.ibt"
REAL_MOD_IBT = REPO_ROOT / "Telemetry Files" / "fordmustanggt3_daytona 2011 road 2026-11-24 22-09-18.ibt"


def build_synthetic_ibt(
    dest_path: Path,
    *,
    tick_rate: int = 10,
    yaml_bias_pct: float = 54.0,
    live_bias_pct: float = 52.5,
    rear_wing_deg: int = 2,
    front_arb: int = 5,
    rear_arb: int = 4,
    zero_ride_heights: bool = False,
) -> Path:
    """Write a minimal valid iRacing .ibt binary file containing cp1252 YAML and 3 laps."""
    yaml_text = f"""---
WeekendInfo:
 TrackName: test track road
 TrackDisplayName: Test Circuit — GP
 TrackLength: 4.5000 km
DriverInfo:
 DriverCarIdx: 0
 DriverSetupName: test_base.sto
 DriverSetupIsModified: 0
 Drivers:
 - CarIdx: 0
   UserName: Test Driver
   CarPath: fordmustanggt3
   CarID: 185
   CarScreenName: Ford Mustang GT3
   CarIsPaceCar: 0
CarSetup:
 TiresAero:
  AeroBalanceCalc:
   FrontRhAtSpeed: 39 mm
   RearRhAtSpeed: 32 mm
   RearWingAngle: {rear_wing_deg} degrees
   FrontDownforce: 43.2%
 Chassis:
  FrontBrakesLights:
   ArbBlades: {front_arb}
   TotalToeIn: -3.0 mm
   CenterFrontSplitterHeight: 50.1 mm
  LeftFront:
   RideHeight: 50.1 mm
   BumpRubberGap: 6 mm
   SpringRate: 195 N/mm
   Camber: -4.0 deg
  RightFront:
   RideHeight: 50.1 mm
   BumpRubberGap: 6 mm
   SpringRate: 195 N/mm
   Camber: -4.0 deg
  LeftRear:
   RideHeight: 50.0 mm
   BumpRubberGap: 25 mm
   SpringRate: 165 N/mm
   Camber: -3.3 deg
   ToeIn: +1.5 mm
  RightRear:
   RideHeight: 50.0 mm
   BumpRubberGap: 25 mm
   SpringRate: 165 N/mm
   Camber: -3.3 deg
   ToeIn: +1.5 mm
  Rear:
   RarbBlades: {rear_arb}
   RearWingAngle: {rear_wing_deg} degrees
  InCarAdjustments:
   BrakePressureBias: {yaml_bias_pct:.1f}%
   AbsSetting: 4 (ABS)
   TcSetting: 4 (TC)
   ThrottleShapeSetting: 6 (THR)
  GearsDifferential:
   DiffPreload: 100 Nm
...
"""
    yaml_bytes = yaml_text.encode("cp1252")

    # Define channels (name, irsdk_type, struct_fmt, unit)
    var_specs = [
        ("SessionTime", 5, "d", "s"),
        ("Lap", 2, "i", ""),
        ("LapDistPct", 4, "f", "%"),
        ("LapDist", 4, "f", "m"),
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
        ("CFSRrideHeight", 4, "f", "m"),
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

    # Lap 1: 150 rows out-lap (pit road on first 40 rows)
    # Lap 2: 300 rows clean flying lap (30.0s @ 10 Hz)
    # Lap 3: 120 rows incomplete (0.0 -> 0.55)
    rows_bytes = bytearray()
    dt = 1.0 / tick_rate
    t = 100.0

    def append_lap_rows(lap_num: int, n_rows: int, pct_start: float, pct_end: float, pit_rows: int) -> None:
        nonlocal t
        pcts = np.linspace(pct_start, pct_end, n_rows)
        for i, pct in enumerate(pcts):
            pit = 1 if i < pit_rows else 0
            spd = 25.0 + 50.0 * (0.5 - 0.5 * np.cos(2 * np.pi * pct))
            if pit:
                spd = 18.0
            sd_front = 0.005 + 0.015 * ((spd / 75.0) ** 2)
            sd_rear = 0.004 + 0.018 * ((spd / 75.0) ** 2)
            if zero_ride_heights:
                lf_rh = rf_rh = lr_rh = rr_rh = cfsr_rh = 0.0
            else:
                lf_rh = 0.0501 - sd_front / 0.64
                rf_rh = 0.0501 - sd_front / 0.64
                lr_rh = 0.0500 - sd_rear / 0.76
                rr_rh = 0.0500 - sd_rear / 0.76
                cfsr_rh = 0.5 * (lf_rh + rf_rh)

            if spd < 32.0:
                th_val, br_val, ax_val = 0.05, 0.55, -8.0   # Entry braking
            elif spd < 44.0:
                th_val, br_val, ax_val = 0.20, 0.0, 0.0     # Mid-corner apex coasting
            else:
                th_val, br_val, ax_val = 0.85, 0.0, 2.5     # Exit throttle

            vals = (
                t,
                lap_num,
                float(pct),
                float(pct * 4500.0),
                pit,
                float(spd),
                th_val,
                br_val,
                float(0.25 * np.sin(4 * np.pi * pct)),
                float(0.30 * np.sin(4 * np.pi * pct)),
                float(12.0 * np.sin(4 * np.pi * pct)),
                ax_val,
                float(lf_rh),
                float(rf_rh),
                float(lr_rh),
                float(rr_rh),
                float(cfsr_rh),
                float(sd_front),
                float(sd_front),
                float(sd_rear),
                float(sd_rear),
                float(live_bias_pct),
                float(105.0 - 0.005 * i),
                22.0,
                18.0,
            )
            rows_bytes.extend(struct.pack(row_fmt, *vals))
            t += dt

    append_lap_rows(1, 150, 0.05, 0.999, pit_rows=40)
    append_lap_rows(2, 300, 0.001, 0.999, pit_rows=0)
    append_lap_rows(3, 120, 0.001, 0.55, pit_rows=0)

    total_records = 150 + 300 + 120
    var_header_offset = 144
    session_info_offset = var_header_offset + len(var_specs) * 144
    buf_offset = session_info_offset + len(yaml_bytes)

    header = bytearray(112)
    struct.pack_into(
        "<10i",
        header,
        0,
        2,  # ver
        1,  # status
        tick_rate,
        1,  # sessionInfoUpdate
        len(yaml_bytes),
        session_info_offset,
        len(var_specs),
        var_header_offset,
        1,  # numBuf
        buf_len,
    )
    struct.pack_into("<2i", header, 48, 0, buf_offset)

    sub_header = struct.pack("<qddii", 1764000000, 100.0, t, 3, total_records)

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


@pytest.fixture()
def temp_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate SQLite database per test via TENTHS_DB_PATH."""
    db_file = tmp_path / "test_tenths.db"
    monkeypatch.setenv("TENTHS_DB_PATH", str(db_file))
    return db_file
