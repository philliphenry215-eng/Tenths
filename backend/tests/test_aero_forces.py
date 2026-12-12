"""Tests for Aero Drag (CD*A), Total Downforce (CL*A), Air Density, Tailwind/Headwind, and Speed Trade-Offs."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.cars import get_car_adapter
from app.main import app
from app.parser import extract_and_filter_laps, read_ibt
from app.physics import (
    CalibrationMultipliers,
    WeatherInput,
    WeatherOverride,
    apply_setup_changes,
    apply_weather_override,
    compute_air_density_kg_m3,
    estimate_measured_aero_from_lap,
    extract_weather_from_ibt_channels,
    simulate_aero_forces_and_speed,
)
from tests.conftest import REPO_ROOT, build_synthetic_ibt

REAL_LATEST_IBT = REPO_ROOT / "Telemetry Files" / "fordmustanggt3_daytona 2011 road 2026-11-25 22-33-44.ibt"


def _make_ss_oval_profile(heading_rad: float = math.pi) -> dict[str, list[float]]:
    """Build a simple high-speed straight + fast banking profile heading due South (pi rad)."""
    n = 1000
    pct = np.linspace(0.0, 0.999, n)
    spd = np.full(n, 78.0)  # ~174 mph
    thr = np.full(n, 1.0)
    brk = np.zeros(n)
    ay = np.zeros(n)
    ay[250:450] = 14.0  # fast banked turn
    ay[750:950] = 14.0
    ax = np.full(n, 0.3)
    yaw_north = np.full(n, heading_rad)
    return {
        "lap_dist_pct": pct.tolist(),
        "elapsed_sec": np.linspace(0.0, 50.0, n).tolist(),
        "speed_mps": spd.tolist(),
        "throttle": thr.tolist(),
        "brake": brk.tolist(),
        "lat_accel_mps2": ay.tolist(),
        "long_accel_mps2": ax.tolist(),
        "yaw_north_rad": yaw_north.tolist(),
        "lf_rh_mm": np.full(n, 30.0).tolist(),
        "rf_rh_mm": np.full(n, 30.0).tolist(),
        "lr_rh_mm": np.full(n, 34.0).tolist(),
        "rr_rh_mm": np.full(n, 34.0).tolist(),
        "cfsr_rh_mm": np.full(n, 28.0).tolist(),
    }


def test_wing_trim_drag_downforce_and_speed_tradeoff(tmp_path: Path) -> None:
    """Trimming rear wing must reduce drag & downforce, raise top speed, and improve straight time vs fast corners."""
    syn = build_synthetic_ibt(tmp_path / "wing_test.ibt", rear_wing_deg=4)
    ibt = read_ibt(syn)
    adapter = get_car_adapter("fordmustanggt3", 185)
    base_setup = adapter.extract_setup(ibt.car_setup, ibt.driver_info)
    low_wing = apply_setup_changes(base_setup, adapter, target_values={"rear_wing_deg": 1.0})

    prof = _make_ss_oval_profile()
    calm = WeatherInput(air_temp_c=20.0, air_density_kg_m3=1.204, wind_vel_mps=0.0, wind_dir_rad=0.0)
    res = simulate_aero_forces_and_speed(
        profile=prof,
        base_setup=base_setup,
        target_setup=low_wing,
        priors=adapter.priors,
        multipliers=CalibrationMultipliers(),
        base_weather=calm,
        sim_weather=calm,
        hs_d_rake_mm=0.0,
        bottoming_pct_sim=0.0,
        splitter_stall_pct_sim=0.0,
    )
    assert res["cd_a_sim_m2"] < res["cd_a_base_m2"]
    assert res["df_total_sim_n"] < res["df_total_base_n"]
    assert res["delta_drag_pct"] < -5.0
    assert res["delta_top_speed_kph"] > 1.5
    assert res["est_straight_dt_sec"] < 0.0
    assert res["est_corner_dt_sec"] > 0.0


def test_superspeedway_tailwind_vs_headwind_and_air_density(tmp_path: Path) -> None:
    """Tailwind on a Southbound straight must boost top speed & cut straight time; headwind must do the opposite."""
    syn = build_synthetic_ibt(tmp_path / "ss_wind.ibt", rear_wing_deg=2)
    ibt = read_ibt(syn)
    adapter = get_car_adapter("fordmustanggt3", 185)
    setup = adapter.extract_setup(ibt.car_setup, ibt.driver_info)

    # Car heading South (180 deg = pi rad):
    # Wind FROM North (0 deg) => blowing South => PURE TAILWIND
    # Wind FROM South (180 deg) => blowing North => PURE HEADWIND
    prof = _make_ss_oval_profile(heading_rad=math.pi)
    calm = WeatherInput(air_temp_c=20.0, air_density_kg_m3=1.204, wind_vel_mps=0.0, wind_dir_rad=0.0)
    tailwind = apply_weather_override(calm, WeatherOverride(wind_vel_mps=4.5, wind_dir_deg=0.0))
    headwind = apply_weather_override(calm, WeatherOverride(wind_vel_mps=4.5, wind_dir_deg=180.0))

    res_tail = simulate_aero_forces_and_speed(
        profile=prof,
        base_setup=setup,
        target_setup=setup,
        priors=adapter.priors,
        multipliers=CalibrationMultipliers(),
        base_weather=calm,
        sim_weather=tailwind,
        hs_d_rake_mm=0.0,
        bottoming_pct_sim=0.0,
        splitter_stall_pct_sim=0.0,
    )
    res_head = simulate_aero_forces_and_speed(
        profile=prof,
        base_setup=setup,
        target_setup=setup,
        priors=adapter.priors,
        multipliers=CalibrationMultipliers(),
        base_weather=calm,
        sim_weather=headwind,
        hs_d_rake_mm=0.0,
        bottoming_pct_sim=0.0,
        splitter_stall_pct_sim=0.0,
    )

    assert res_tail["delta_top_speed_kph"] > 5.0
    assert res_tail["est_straight_dt_sec"] < 0.0
    assert res_head["delta_top_speed_kph"] < -5.0
    assert res_head["est_straight_dt_sec"] > 0.0

    # Hotter air lowers air density -> lowers both downforce and drag at reference speed
    rho_cool = compute_air_density_kg_m3(air_temp_c=10.0, air_pressure_pa=101325.0, relative_humidity_pct=40.0)
    rho_hot = compute_air_density_kg_m3(air_temp_c=35.0, air_pressure_pa=101325.0, relative_humidity_pct=70.0)
    assert rho_hot < rho_cool
    hot_w = apply_weather_override(calm, WeatherOverride(air_temp_c=35.0, relative_humidity_pct=70.0))
    cool_w = apply_weather_override(calm, WeatherOverride(air_temp_c=10.0, relative_humidity_pct=40.0))
    res_hot_vs_cool = simulate_aero_forces_and_speed(
        profile=prof,
        base_setup=setup,
        target_setup=setup,
        priors=adapter.priors,
        multipliers=CalibrationMultipliers(),
        base_weather=cool_w,
        sim_weather=hot_w,
        hs_d_rake_mm=0.0,
        bottoming_pct_sim=0.0,
        splitter_stall_pct_sim=0.0,
    )
    assert res_hot_vs_cool["df_total_sim_n"] < res_hot_vs_cool["df_total_base_n"]
    assert res_hot_vs_cool["drag_sim_n"] < res_hot_vs_cool["drag_base_n"]


@pytest.mark.skipif(not REAL_LATEST_IBT.is_file(), reason="Real Daytona .ibt file not present")
def test_real_daytona_weather_and_measured_aero_api(temp_db: Path) -> None:
    """Real Daytona .ibt extracts exact AirDensity, WindDir/Vel, YawNorth, measured aero, and supports weather_override."""
    ibt = read_ibt(REAL_LATEST_IBT, compute_hash=False)
    w_meta = extract_weather_from_ibt_channels(ibt.channels, ibt.weekend_info)
    assert w_meta["air_density_kg_m3"] == pytest.approx(1.200, abs=0.01)
    assert w_meta["wind_vel_mps"] == pytest.approx(2.235, abs=0.05)

    client = TestClient(app)
    sid = client.post("/api/sessions/import", json={"file_path": str(REAL_LATEST_IBT)}).json()["session_id"]

    ov = client.get(f"/api/sessions/{sid}/ibt/overview")
    assert ov.status_code == 200
    aero_t = ov.json()["aero_telemetry"]
    assert aero_t is not None
    assert aero_t["weather"]["has_heading_map"] is True
    assert aero_t["weather"]["wind_compass"] == "SE"
    assert aero_t["measured_cl_a_total_m2"] is not None
    assert aero_t["measured_cd_a_m2"] is not None

    # Test /api/simulate with custom tailwind weather override
    sim_resp = client.post(
        "/api/simulate",
        json={
            "session_id": sid,
            "weather_override": {"air_temp_c": 12.0, "wind_vel_mps": 6.0, "wind_dir_deg": 45.0},
        },
    )
    assert sim_resp.status_code == 200
    af = sim_resp.json()["aero_forces"]
    assert af["weather_overridden"] is True
    assert af["sim_weather"]["air_density_kg_m3"] > af["base_weather"]["air_density_kg_m3"]
