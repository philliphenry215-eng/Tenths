"""Aero Forces (Total Downforce CL*A, Total Drag CD*A, L/D), Weather/Air Density, Wind & Speed Trade-Off Engine."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from pydantic import BaseModel, Field

from app.cars.base import CanonicalGT3Setup, CarPhysicalPriors, parse_numeric
from app.physics.aero_platform import CalibrationMultipliers, force_from_comp_mm

ISA_AIR_DENSITY_KG_M3 = 1.225
REF_SPEED_MPS = 67.056  # 150 mph (241.4 km/h) standard high-speed aero reference


class WeatherInput(BaseModel):
    """Session weather & atmospheric conditions extracted from .ibt or overridden by user."""

    air_temp_c: float | None = None
    track_temp_c: float | None = None
    air_density_kg_m3: float = ISA_AIR_DENSITY_KG_M3
    air_pressure_pa: float | None = None
    relative_humidity_pct: float | None = None
    wind_vel_mps: float = 0.0
    wind_dir_rad: float = 0.0


class WeatherOverride(BaseModel):
    """Optional user what-if atmospheric overrides in Test Setup (e.g. SS qualifying tailwind)."""

    air_temp_c: float | None = None
    air_pressure_pa: float | None = None
    relative_humidity_pct: float | None = None
    wind_vel_mps: float | None = None
    wind_dir_deg: float | None = None


def compass_label_from_deg(deg: float) -> str:
    dirs = ("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW")
    idx = int(round((deg % 360.0) / 22.5)) % 16
    return dirs[idx]


def compute_air_density_kg_m3(
    air_temp_c: float | None = None,
    air_pressure_pa: float | None = None,
    relative_humidity_pct: float | None = None,
) -> float:
    """Compute humid air density (kg/m^3) using standard Magnus-Tetens vapor pressure formula."""
    t_c = 20.0 if air_temp_c is None else float(air_temp_c)
    p_pa = 101325.0 if air_pressure_pa is None else float(air_pressure_pa)
    rh = 50.0 if relative_humidity_pct is None else max(0.0, min(100.0, float(relative_humidity_pct)))
    t_k = t_c + 273.15
    # Saturation vapor pressure (Pa)
    p_sat = 610.78 * math.exp((17.27 * t_c) / (t_c + 237.3))
    p_v = (rh / 100.0) * p_sat
    p_d = max(10000.0, p_pa - p_v)
    r_d = 287.058
    r_v = 461.495
    rho = (p_d / (r_d * t_k)) + (p_v / (r_v * t_k))
    return round(max(0.85, min(1.50, rho)), 4)


def extract_weather_from_session(session: dict[str, Any]) -> WeatherInput:
    """Build WeatherInput from stored SQLite session columns with safe ISA fallback."""
    air_t = session.get("air_temp_c")
    track_t = session.get("track_temp_c")
    rho = session.get("air_density_kg_m3")
    press = session.get("air_pressure_pa")
    rh = session.get("relative_humidity_pct")
    w_vel = session.get("wind_vel_mps")
    w_dir = session.get("wind_dir_rad")

    resolved_rho = (
        float(rho)
        if rho is not None and 0.85 <= float(rho) <= 1.50
        else compute_air_density_kg_m3(air_t, press, rh)
    )
    return WeatherInput(
        air_temp_c=float(air_t) if air_t is not None else None,
        track_temp_c=float(track_t) if track_t is not None else None,
        air_density_kg_m3=round(resolved_rho, 4),
        air_pressure_pa=float(press) if press is not None else None,
        relative_humidity_pct=float(rh) if rh is not None else None,
        wind_vel_mps=max(0.0, float(w_vel)) if w_vel is not None else 0.0,
        wind_dir_rad=float(w_dir) if w_dir is not None else 0.0,
    )


def extract_weather_from_ibt_channels(
    channels: dict[str, np.ndarray],
    weekend_info: dict[str, Any],
) -> dict[str, float | None]:
    """Read exact atmospheric channels from ParsedIBT (with WeekendInfo YAML fallback)."""
    def _median_chan(name: str) -> float | None:
        arr = channels.get(name)
        if arr is not None and arr.size > 0:
            val = float(np.median(arr))
            if math.isfinite(val):
                return val
        return None

    air_temp = _median_chan("AirTemp")
    if air_temp is None:
        air_temp = parse_numeric(weekend_info.get("TrackAirTemp"))

    air_press = _median_chan("AirPressure")
    if air_press is None:
        hg = parse_numeric(weekend_info.get("TrackAirPressure"))
        if hg is not None:
            air_press = hg * 3386.389

    rel_hum = _median_chan("RelativeHumidity")
    if rel_hum is not None and rel_hum <= 1.05:
        rel_hum = rel_hum * 100.0
    elif rel_hum is None:
        rel_hum = parse_numeric(weekend_info.get("TrackRelativeHumidity"))

    air_density = _median_chan("AirDensity")
    if air_density is None:
        air_density = parse_numeric(weekend_info.get("TrackAirDensity"))
    if air_density is None:
        air_density = compute_air_density_kg_m3(air_temp, air_press, rel_hum)

    wind_vel = _median_chan("WindVel")
    if wind_vel is None:
        wind_vel = parse_numeric(weekend_info.get("TrackWindVel"))

    wind_dir = _median_chan("WindDir")
    if wind_dir is None:
        wind_dir = parse_numeric(weekend_info.get("TrackWindDir"))

    return {
        "air_temp_c": round(air_temp, 2) if air_temp is not None else None,
        "air_density_kg_m3": round(air_density, 4) if air_density is not None else None,
        "air_pressure_pa": round(air_press, 1) if air_press is not None else None,
        "relative_humidity_pct": round(rel_hum, 1) if rel_hum is not None else None,
        "wind_vel_mps": round(max(0.0, wind_vel), 3) if wind_vel is not None else None,
        "wind_dir_rad": round(wind_dir, 4) if wind_dir is not None else None,
    }


def apply_weather_override(base: WeatherInput, override: WeatherOverride | None) -> WeatherInput:
    """Create a modified WeatherInput for 'what-if' qualifying weather / tailwind simulation."""
    if override is None:
        return base
    air_t = override.air_temp_c if override.air_temp_c is not None else base.air_temp_c
    press = override.air_pressure_pa if override.air_pressure_pa is not None else base.air_pressure_pa
    rh = override.relative_humidity_pct if override.relative_humidity_pct is not None else base.relative_humidity_pct
    w_vel = max(0.0, override.wind_vel_mps) if override.wind_vel_mps is not None else base.wind_vel_mps
    w_dir = math.radians(override.wind_dir_deg) if override.wind_dir_deg is not None else base.wind_dir_rad

    # Recompute air density if any thermodynamic input changed; otherwise keep exact baseline density
    thermo_changed = (
        override.air_temp_c is not None
        or override.air_pressure_pa is not None
        or override.relative_humidity_pct is not None
    )
    rho = compute_air_density_kg_m3(air_t, press, rh) if thermo_changed else base.air_density_kg_m3
    return WeatherInput(
        air_temp_c=air_t,
        track_temp_c=base.track_temp_c,
        air_density_kg_m3=rho,
        air_pressure_pa=press,
        relative_humidity_pct=rh,
        wind_vel_mps=w_vel,
        wind_dir_rad=w_dir,
    )


def compute_lap_wind_vectors(
    profile: dict[str, list[float]],
    weather: WeatherInput,
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """Compute per-bin headwind (+ = headwind, - = tailwind) and crosswind (m/s) along the lap."""
    n = len(profile["speed_mps"])
    spd = np.asarray(profile["speed_mps"], dtype=np.float64)
    dist = np.asarray(profile["lap_dist_pct"], dtype=np.float64) * 100.0
    thr = np.asarray(profile.get("throttle", [0.0] * n), dtype=np.float64)

    w_vel = float(weather.wind_vel_mps)
    w_dir_deg = round(math.degrees(weather.wind_dir_rad) % 360.0, 1)
    compass = compass_label_from_deg(w_dir_deg)

    if w_vel < 0.05 or "yaw_north_rad" not in profile or len(profile["yaw_north_rad"]) != n:
        zeros = np.zeros(n, dtype=np.float64)
        return zeros, zeros, {
            "has_heading_map": "yaw_north_rad" in profile and len(profile["yaw_north_rad"]) == n,
            "air_temp_c": weather.air_temp_c,
            "track_temp_c": weather.track_temp_c,
            "air_density_kg_m3": weather.air_density_kg_m3,
            "density_delta_vs_isa_pct": round((weather.air_density_kg_m3 / ISA_AIR_DENSITY_KG_M3 - 1.0) * 100.0, 2),
            "air_pressure_pa": weather.air_pressure_pa,
            "relative_humidity_pct": weather.relative_humidity_pct,
            "wind_vel_mps": round(w_vel, 2),
            "wind_dir_deg": w_dir_deg,
            "wind_compass": compass,
            "hs_avg_headwind_mps": 0.0,
            "peak_tailwind_mps": 0.0,
            "peak_tailwind_pct": None,
            "peak_headwind_mps": 0.0,
            "peak_headwind_pct": None,
            "peak_crosswind_mps": 0.0,
            "wind_impact_summary": (
                "Calm wind conditions—aero drag & downforce are driven cleanly by air density and setup."
                if w_vel < 0.05
                else f"Wind {w_vel * 3.6:.1f} km/h from {compass} (compass heading unavailable for sector breakdown)."
            ),
        }

    yaw_north = np.asarray(profile["yaw_north_rad"], dtype=np.float64)
    # Meteorological wind_dir = direction wind blows FROM.
    # Heading into wind_dir => cos(yaw_north - wind_dir) = +1 => positive headwind.
    rel_angle = yaw_north - float(weather.wind_dir_rad)
    headwind = w_vel * np.cos(rel_angle)
    crosswind = w_vel * np.sin(rel_angle)

    hs_mask = (spd >= 50.0) & (thr >= 0.85)
    if int(np.sum(hs_mask)) < 15:
        hs_mask = spd >= float(np.percentile(spd, 75)) if n > 0 else np.ones(n, dtype=bool)

    hs_head = float(np.mean(headwind[hs_mask])) if np.any(hs_mask) else 0.0
    idx_tail = int(np.argmin(headwind))
    idx_head = int(np.argmax(headwind))
    peak_tail = max(0.0, float(-headwind[idx_tail]))
    peak_head = max(0.0, float(headwind[idx_head]))
    peak_cross = float(np.max(np.abs(crosswind)))

    # Estimate how much the average straightaway head/tailwind shifts high-speed drag
    mean_hs_spd = float(np.mean(spd[hs_mask])) if np.any(hs_mask) else 65.0
    drag_wind_pct = ((max(10.0, mean_hs_spd + hs_head) / max(10.0, mean_hs_spd)) ** 2 - 1.0) * 100.0
    if hs_head <= -0.5:
        wind_note = (
            f"Net tailwind ({abs(hs_head) * 3.6:.1f} km/h avg) on fast straights cuts aero drag ~{abs(drag_wind_pct):.1f}% "
            f"(peak tailwind near {dist[idx_tail]:.0f}% lap)."
        )
    elif hs_head >= 0.5:
        wind_note = (
            f"Net headwind ({hs_head * 3.6:.1f} km/h avg) on fast straights adds ~{drag_wind_pct:.1f}% aero drag "
            f"(peak headwind near {dist[idx_head]:.0f}% lap)."
        )
    else:
        wind_note = (
            f"Wind ({w_vel * 3.6:.1f} km/h from {compass}) balances out across straights "
            f"(tailwind near {dist[idx_tail]:.0f}%, headwind near {dist[idx_head]:.0f}%)."
        )

    return headwind, crosswind, {
        "has_heading_map": True,
        "air_temp_c": weather.air_temp_c,
        "track_temp_c": weather.track_temp_c,
        "air_density_kg_m3": weather.air_density_kg_m3,
        "density_delta_vs_isa_pct": round((weather.air_density_kg_m3 / ISA_AIR_DENSITY_KG_M3 - 1.0) * 100.0, 2),
        "air_pressure_pa": weather.air_pressure_pa,
        "relative_humidity_pct": weather.relative_humidity_pct,
        "wind_vel_mps": round(w_vel, 2),
        "wind_dir_deg": w_dir_deg,
        "wind_compass": compass,
        "hs_avg_headwind_mps": round(hs_head, 2),
        "peak_tailwind_mps": round(peak_tail, 2),
        "peak_tailwind_pct": round(float(dist[idx_tail]), 1),
        "peak_headwind_mps": round(peak_head, 2),
        "peak_headwind_pct": round(float(dist[idx_head]), 1),
        "peak_crosswind_mps": round(peak_cross, 2),
        "wind_impact_summary": wind_note,
    }


def estimate_measured_aero_from_lap(
    profile: dict[str, list[float]],
    setup: CanonicalGT3Setup,
    priors: CarPhysicalPriors,
    weather: WeatherInput,
    has_physics_profile: bool = True,
) -> dict[str, Any]:
    """Measure real aerodynamic downforce (CL*A) and drag (CD*A) directly from clean straightaways in the .ibt lap."""
    spd = np.asarray(profile["speed_mps"], dtype=np.float64)
    ay = np.asarray(profile["lat_accel_mps2"], dtype=np.float64)
    ax = np.asarray(profile["long_accel_mps2"], dtype=np.float64)
    thr = np.asarray(profile["throttle"], dtype=np.float64)
    brk = np.asarray(profile["brake"], dtype=np.float64)

    headwind, _, weather_summary = compute_lap_wind_vectors(profile, weather)
    v_air = np.maximum(0.0, spd + headwind)
    q_dyn = 0.5 * float(weather.air_density_kg_m3) * (v_air ** 2)

    measured_cl_a_front: float | None = None
    measured_cl_a_rear: float | None = None
    measured_cl_a_total: float | None = None
    measured_aero_bal_pct: float | None = None
    aero_stall_detected = False

    if has_physics_profile and "lf_rh_mm" in profile and "rr_rh_mm" in profile:
        # Clean straightaway samples where ride-height compression comes predominantly from aero load
        straight_mask = (np.abs(ay) < 2.5) & (brk < 0.05) & (spd > 28.0) & (np.abs(ax) < 2.2)
        if int(np.sum(straight_mask)) >= 25 and float(np.ptp(q_dyn[straight_mask])) > 600.0:
            lf_sp = setup.lf_spring_n_mm if setup.lf_spring_n_mm is not None else setup.front_spring_n_mm
            rf_sp = setup.rf_spring_n_mm if setup.rf_spring_n_mm is not None else setup.front_spring_n_mm
            lr_sp = setup.lr_spring_n_mm if setup.lr_spring_n_mm is not None else setup.rear_spring_n_mm
            rr_sp = setup.rr_spring_n_mm if setup.rr_spring_n_mm is not None else setup.rear_spring_n_mm

            k_w_lf = lf_sp * (priors.front_motion_ratio ** 2)
            k_w_rf = rf_sp * (priors.front_motion_ratio ** 2)
            k_w_lr = lr_sp * (priors.rear_motion_ratio ** 2)
            k_w_rr = rr_sp * (priors.rear_motion_ratio ** 2)
            if priors.has_bump_rubber_gap:
                gap_w_f = setup.front_bump_gap_mm / priors.front_motion_ratio
                gap_w_r = setup.rear_bump_gap_mm / priors.rear_motion_ratio
                kb_f = priors.front_bump_stiffness_n_mm * (priors.front_motion_ratio ** 2)
                kb_r = priors.rear_bump_stiffness_n_mm * (priors.rear_motion_ratio ** 2)
            else:
                gap_w_f = gap_w_r = 9999.0
                kb_f = kb_r = 0.0

            lf_f = force_from_comp_mm(setup.lf_rh_mm - np.asarray(profile["lf_rh_mm"]), k_w_lf, gap_w_f, kb_f)
            rf_f = force_from_comp_mm(setup.rf_rh_mm - np.asarray(profile["rf_rh_mm"]), k_w_rf, gap_w_f, kb_f)
            lr_f = force_from_comp_mm(setup.lr_rh_mm - np.asarray(profile["lr_rh_mm"]), k_w_lr, gap_w_r, kb_r)
            rr_f = force_from_comp_mm(setup.rr_rh_mm - np.asarray(profile["rr_rh_mm"]), k_w_rr, gap_w_r, kb_r)

            f_front = (lf_f + rf_f)[straight_mask]
            f_rear = (lr_f + rr_f)[straight_mask]
            q_s = q_dyn[straight_mask]

            # Linear regression F = intercept + (CL*A) * q
            q_mean = float(np.mean(q_s))
            denom = float(np.sum((q_s - q_mean) ** 2))
            if denom > 1e-3:
                slope_f = float(np.sum((q_s - q_mean) * (f_front - np.mean(f_front))) / denom)
                slope_r = float(np.sum((q_s - q_mean) * (f_rear - np.mean(f_rear))) / denom)
                if 0.10 <= slope_f <= 2.5 and 0.10 <= slope_r <= 3.0:
                    measured_cl_a_front = round(slope_f, 3)
                    measured_cl_a_rear = round(slope_r, 3)
                    measured_cl_a_total = round(slope_f + slope_r, 3)
                    measured_aero_bal_pct = round(100.0 * slope_f / max(slope_f + slope_r, 1e-6), 1)

            # Check if front splitter/floor stalls at peak speeds (top 15% q slope drops sharply)
            top_q = q_s >= float(np.percentile(q_s, 80))
            mid_q = (q_s >= float(np.percentile(q_s, 35))) & (q_s <= float(np.percentile(q_s, 75)))
            if int(np.sum(top_q)) >= 6 and int(np.sum(mid_q)) >= 8 and measured_cl_a_front is not None:
                cf_rh = np.asarray(profile.get("cfsr_rh_mm", profile["lf_rh_mm"]))[straight_mask]
                if float(np.min(cf_rh[top_q])) < priors.critical_splitter_rh_mm:
                    aero_stall_detected = True

    # Measure effective drag (CD*A) from high-speed full-throttle acceleration curve
    measured_cd_a: float | None = None
    draft_suspected = False
    accel_mask = (thr > 0.96) & (brk < 0.02) & (np.abs(ay) < 2.5) & (spd >= 42.0) & (ax > 0.05) & (ax < 6.0)
    if int(np.sum(accel_mask)) >= 20:
        v_a = spd[accel_mask]
        va_air = v_air[accel_mask]
        ax_a = ax[accel_mask]
        q_a = 0.5 * float(weather.air_density_kg_m3) * (va_air ** 2)
        # Scale NA engine power slightly with air density (~(rho/rho_isa)^0.85)
        density_power_factor = (float(weather.air_density_kg_m3) / ISA_AIR_DENSITY_KG_M3) ** 0.85
        p_wheel_w = priors.engine_power_kw * 1000.0 * density_power_factor
        f_drive = p_wheel_w / np.maximum(v_a, 10.0)
        f_roll = priors.mass_kg * 9.80665 * priors.rolling_resistance_coeff
        f_drag_est = f_drive - f_roll - priors.mass_kg * ax_a
        cd_a_samples = f_drag_est / np.maximum(q_a, 200.0)
        valid_cd = cd_a_samples[(cd_a_samples > 0.20) & (cd_a_samples < 1.80)]
        if valid_cd.size >= 15:
            med_cd = float(np.median(valid_cd))
            measured_cd_a = round(med_cd, 3)
            if has_physics_profile and med_cd < priors.base_cd_a_m2 * 0.72:
                draft_suspected = True

    l_over_d = (
        round(measured_cl_a_total / measured_cd_a, 2)
        if (measured_cl_a_total is not None and measured_cd_a is not None and measured_cd_a > 0.05)
        else None
    )

    return {
        "weather": weather_summary,
        "measured_cl_a_front_m2": measured_cl_a_front,
        "measured_cl_a_rear_m2": measured_cl_a_rear,
        "measured_cl_a_total_m2": measured_cl_a_total,
        "measured_aero_bal_pct": measured_aero_bal_pct,
        "measured_cd_a_m2": measured_cd_a,
        "measured_l_over_d": l_over_d,
        "aero_stall_detected": aero_stall_detected,
        "draft_suspected": draft_suspected,
    }


def _solve_top_speed_mps(
    cd_a_m2: float,
    rho: float,
    headwind_mps: float,
    priors: CarPhysicalPriors,
) -> float:
    """Solve power-limited steady-state straightaway speed: P_wheel = (0.5*rho*CD*A*(v+w)^2 + F_roll)*v."""
    density_power_factor = (rho / ISA_AIR_DENSITY_KG_M3) ** 0.85
    p_wheel_w = priors.engine_power_kw * 1000.0 * density_power_factor
    f_roll = priors.mass_kg * 9.80665 * priors.rolling_resistance_coeff
    # Bisection in [30, 120] m/s (monotonically increasing drag power)
    lo, hi = 30.0, 120.0
    for _ in range(36):
        mid = 0.5 * (lo + hi)
        v_air = max(0.0, mid + headwind_mps)
        p_req = (0.5 * rho * max(0.15, cd_a_m2) * (v_air ** 2) + f_roll) * mid
        if p_req < p_wheel_w:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def simulate_aero_forces_and_speed(
    *,
    profile: dict[str, list[float]],
    base_setup: CanonicalGT3Setup,
    target_setup: CanonicalGT3Setup,
    priors: CarPhysicalPriors,
    multipliers: CalibrationMultipliers,
    base_weather: WeatherInput,
    sim_weather: WeatherInput,
    hs_d_rake_mm: float,
    bottoming_pct_sim: float,
    splitter_stall_pct_sim: float,
) -> dict[str, Any]:
    """Predict Total Downforce, Total Drag, L/D, Top Speed delta, and Straight-vs-Cornering lap time trade-off."""
    # Baseline & Target aerodynamic coefficients (CL*A and CD*A)
    d_wing_base = base_setup.rear_wing_deg - priors.ref_wing_deg
    d_wing_sim = target_setup.rear_wing_deg - priors.ref_wing_deg
    d_wing = target_setup.rear_wing_deg - base_setup.rear_wing_deg

    df_scale = multipliers.aero_df_scale
    cl_a_f_base = max(0.20, priors.base_cl_a_front_m2 - 0.10 * priors.wing_cl_a_rear_per_deg * d_wing_base * df_scale)
    cl_a_r_base = max(0.25, priors.base_cl_a_rear_m2 + priors.wing_cl_a_rear_per_deg * d_wing_base * df_scale)
    cd_a_base = max(0.35, priors.base_cd_a_m2 + priors.wing_cd_a_per_deg * d_wing_base)

    # Target setup shifts from wing + dynamic high-speed rake change
    cl_a_f_sim = max(
        0.20,
        cl_a_f_base
        - 0.10 * priors.wing_cl_a_rear_per_deg * d_wing * df_scale
        + priors.rake_cl_a_front_per_mm * hs_d_rake_mm * df_scale,
    )
    cl_a_r_sim = max(
        0.25,
        cl_a_r_base + priors.wing_cl_a_rear_per_deg * d_wing * df_scale,
    )
    # Apply modest stall penalty if simulated setup pushes splitter/floor into heavy contact
    if splitter_stall_pct_sim > 1.0:
        cl_a_f_sim *= max(0.88, 1.0 - 0.015 * min(8.0, splitter_stall_pct_sim))
    if bottoming_pct_sim > 1.0:
        cl_a_r_sim *= max(0.90, 1.0 - 0.012 * min(8.0, bottoming_pct_sim))

    cd_a_sim = max(
        0.35,
        cd_a_base + priors.wing_cd_a_per_deg * d_wing + priors.rake_cd_a_per_mm * hs_d_rake_mm,
    )

    cl_a_tot_base = cl_a_f_base + cl_a_r_base
    cl_a_tot_sim = cl_a_f_sim + cl_a_r_sim
    ld_base = cl_a_tot_base / max(cd_a_base, 1e-6)
    ld_sim = cl_a_tot_sim / max(cd_a_sim, 1e-6)

    # Forces at standard reference speed (150 mph = 67.056 m/s) using actual session vs simulated air density
    q_ref_base = 0.5 * base_weather.air_density_kg_m3 * (REF_SPEED_MPS ** 2)
    q_ref_sim = 0.5 * sim_weather.air_density_kg_m3 * (REF_SPEED_MPS ** 2)

    df_f_base_n = cl_a_f_base * q_ref_base
    df_r_base_n = cl_a_r_base * q_ref_base
    df_tot_base_n = cl_a_tot_base * q_ref_base
    drag_base_n = cd_a_base * q_ref_base

    df_f_sim_n = cl_a_f_sim * q_ref_sim
    df_r_sim_n = cl_a_r_sim * q_ref_sim
    df_tot_sim_n = cl_a_tot_sim * q_ref_sim
    drag_sim_n = cd_a_sim * q_ref_sim

    # Wind vectors along the actual lap for baseline weather & simulated weather
    base_head, _, base_w_summary = compute_lap_wind_vectors(profile, base_weather)
    sim_head, _, sim_w_summary = compute_lap_wind_vectors(profile, sim_weather)

    spd = np.asarray(profile["speed_mps"], dtype=np.float64)
    thr = np.asarray(profile["throttle"], dtype=np.float64)
    ay = np.asarray(profile["lat_accel_mps2"], dtype=np.float64)
    n = spd.size

    # Top-speed delta on the car's fastest straightaway section
    hs_head_base = float(base_w_summary["hs_avg_headwind_mps"])
    hs_head_sim = float(sim_w_summary["hs_avg_headwind_mps"])
    vmax_base = _solve_top_speed_mps(cd_a_base, base_weather.air_density_kg_m3, hs_head_base, priors)
    vmax_sim = _solve_top_speed_mps(cd_a_sim, sim_weather.air_density_kg_m3, hs_head_sim, priors)
    delta_top_speed_kph = round((vmax_sim - vmax_base) * 3.6, 2)

    # Integrate straight-line vs high-speed cornering lap time trade-off across the real lap profile
    elapsed = np.asarray(profile.get("elapsed_sec", np.linspace(0.0, 90.0, n)), dtype=np.float64)
    dt_bin = np.maximum(0.0, np.gradient(elapsed)) if n > 2 else np.full(n, 0.09)

    straight_mask = (thr > 0.90) & (spd > 38.0) & (np.abs(ay) < 6.0)
    fast_corner_mask = (spd > 42.0) & (np.abs(ay) >= 6.5)

    est_straight_dt = 0.0
    if np.any(straight_mask):
        v_s = spd[straight_mask]
        v_air_b = np.maximum(5.0, v_s + base_head[straight_mask])
        v_air_t = np.maximum(5.0, v_s + sim_head[straight_mask])
        drag_b = 0.5 * base_weather.air_density_kg_m3 * cd_a_base * (v_air_b ** 2)
        drag_t = 0.5 * sim_weather.air_density_kg_m3 * cd_a_sim * (v_air_t ** 2)
        # Density also shifts engine drive force slightly
        p_ratio = (sim_weather.air_density_kg_m3 / max(base_weather.air_density_kg_m3, 0.5)) ** 0.85
        f_drive_b = (priors.engine_power_kw * 1000.0) / np.maximum(v_s, 15.0)
        d_force = (f_drive_b * (p_ratio - 1.0)) - (drag_t - drag_b)  # positive = more forward push
        # Approximate speed response scaled by power-drag equilibrium sensitivity
        rel_dv = np.clip((d_force / np.maximum(f_drive_b, 500.0)) * 0.32, -0.06, 0.06)
        est_straight_dt = float(-np.sum(dt_bin[straight_mask] * rel_dv))

    est_corner_dt = 0.0
    if np.any(fast_corner_mask):
        v_c = spd[fast_corner_mask]
        q_b = 0.5 * base_weather.air_density_kg_m3 * (np.maximum(5.0, v_c + base_head[fast_corner_mask]) ** 2)
        q_t = 0.5 * sim_weather.air_density_kg_m3 * (np.maximum(5.0, v_c + sim_head[fast_corner_mask]) ** 2)
        w_car = priors.mass_kg * 9.80665
        fz_b = w_car + cl_a_tot_base * q_b
        fz_t = w_car + cl_a_tot_sim * q_t
        # Tire load sensitivity exponent ~0.78 -> v_corner ~ sqrt(mu*Fz) => d_v/v ~ 0.39 * d_Fz/Fz
        rel_dv_c = np.clip(0.39 * ((fz_t - fz_b) / np.maximum(fz_b, 1000.0)), -0.05, 0.05)
        est_corner_dt = float(-np.sum(dt_bin[fast_corner_mask] * rel_dv_c))

    est_net_dt = round(est_straight_dt + est_corner_dt, 3)
    est_straight_dt = round(est_straight_dt, 3)
    est_corner_dt = round(est_corner_dt, 3)

    # Plain-English Aero & Speed Trade-off Summary
    if abs(delta_top_speed_kph) < 0.08 and abs(df_tot_sim_n - df_tot_base_n) < 15.0:
        tradeoff_headline = "Aero drag and total downforce are virtually unchanged."
    elif est_net_dt <= -0.03:
        driver_win = "straight-line speed" if est_straight_dt < est_corner_dt else "fast-corner downforce"
        tradeoff_headline = (
            f"Net aero gain (~{est_net_dt:+.2f}s est.) driven by {driver_win}: "
            f"top speed {delta_top_speed_kph:+.1f} km/h, total DF {df_tot_sim_n - df_tot_base_n:+.0f} N."
        )
    elif est_net_dt >= 0.03:
        tradeoff_headline = (
            f"Net aero drag/DF penalty (~{est_net_dt:+.2f}s est.): "
            f"top speed {delta_top_speed_kph:+.1f} km/h, total DF {df_tot_sim_n - df_tot_base_n:+.0f} N."
        )
    else:
        tradeoff_headline = (
            f"Balanced aero trade-off (~{est_net_dt:+.2f}s net): "
            f"straights {est_straight_dt:+.2f}s ({delta_top_speed_kph:+.1f} km/h) vs fast corners {est_corner_dt:+.2f}s."
        )

    return {
        "ref_speed_kph": round(REF_SPEED_MPS * 3.6, 1),
        "cl_a_front_base_m2": round(cl_a_f_base, 3),
        "cl_a_rear_base_m2": round(cl_a_r_base, 3),
        "cl_a_total_base_m2": round(cl_a_tot_base, 3),
        "cd_a_base_m2": round(cd_a_base, 3),
        "l_over_d_base": round(ld_base, 2),
        "cl_a_front_sim_m2": round(cl_a_f_sim, 3),
        "cl_a_rear_sim_m2": round(cl_a_r_sim, 3),
        "cl_a_total_sim_m2": round(cl_a_tot_sim, 3),
        "cd_a_sim_m2": round(cd_a_sim, 3),
        "l_over_d_sim": round(ld_sim, 2),
        "df_front_base_n": round(df_f_base_n, 1),
        "df_rear_base_n": round(df_r_base_n, 1),
        "df_total_base_n": round(df_tot_base_n, 1),
        "drag_base_n": round(drag_base_n, 1),
        "df_front_sim_n": round(df_f_sim_n, 1),
        "df_rear_sim_n": round(df_r_sim_n, 1),
        "df_total_sim_n": round(df_tot_sim_n, 1),
        "drag_sim_n": round(drag_sim_n, 1),
        "delta_df_total_n": round(df_tot_sim_n - df_tot_base_n, 1),
        "delta_drag_n": round(drag_sim_n - drag_base_n, 1),
        "delta_drag_pct": round(((drag_sim_n / max(drag_base_n, 1.0)) - 1.0) * 100.0, 2),
        "delta_top_speed_kph": delta_top_speed_kph,
        "est_straight_dt_sec": est_straight_dt,
        "est_corner_dt_sec": est_corner_dt,
        "est_net_aero_dt_sec": est_net_dt,
        "tradeoff_headline": tradeoff_headline,
        "base_weather": base_w_summary,
        "sim_weather": sim_w_summary,
        "weather_overridden": (
            abs(sim_weather.air_density_kg_m3 - base_weather.air_density_kg_m3) > 1e-4
            or abs(sim_weather.wind_vel_mps - base_weather.wind_vel_mps) > 1e-3
            or abs(sim_weather.wind_dir_rad - base_weather.wind_dir_rad) > 1e-3
        ),
    }
