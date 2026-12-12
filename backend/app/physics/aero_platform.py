"""Module A: Aero Platform, dynamic ride heights, rake, aero balance, and bottoming detection."""

from __future__ import annotations

from typing import Any

import numpy as np
from pydantic import BaseModel, Field

from app.cars.base import CanonicalGT3Setup, CarPhysicalPriors

_AIR_DENSITY_KG_M3 = 1.225
MULTIPLIER_MIN = 0.4
MULTIPLIER_MAX = 2.5


class CalibrationMultipliers(BaseModel):
    """Physically bounded RSI multipliers applied on top of GT3 priors."""

    aero_df_scale: float = Field(default=1.0, ge=MULTIPLIER_MIN, le=MULTIPLIER_MAX)
    pitch_scale: float = Field(default=1.0, ge=MULTIPLIER_MIN, le=MULTIPLIER_MAX)
    bump_stop_scale: float = Field(default=1.0, ge=MULTIPLIER_MIN, le=MULTIPLIER_MAX)
    roll_lltd_scale: float = Field(default=1.0, ge=MULTIPLIER_MIN, le=MULTIPLIER_MAX)
    aero_balance_scale: float = Field(default=1.0, ge=MULTIPLIER_MIN, le=MULTIPLIER_MAX)
    brake_bias_scale: float = Field(default=1.0, ge=MULTIPLIER_MIN, le=MULTIPLIER_MAX)
    diff_preload_scale: float = Field(default=1.0, ge=MULTIPLIER_MIN, le=MULTIPLIER_MAX)

    @classmethod
    def from_dict_clamped(cls, data: dict[str, float] | None) -> "CalibrationMultipliers":
        if not data:
            return cls()
        kwargs: dict[str, float] = {}
        for field_name in cls.model_fields:
            raw = float(data.get(field_name, 1.0))
            kwargs[field_name] = min(MULTIPLIER_MAX, max(MULTIPLIER_MIN, raw))
        return cls(**kwargs)


class BottomingZone(BaseModel):
    """Contiguous track distance interval where ride height hits bottoming/stall threshold."""

    start_pct: float
    end_pct: float
    min_rh_mm: float
    location_label: str


class AeroPlatformResult(BaseModel):
    """Outputs and traces from Module A Aero Platform simulation."""

    lf_rh_base_mm: list[float]
    rf_rh_base_mm: list[float]
    lr_rh_base_mm: list[float]
    rr_rh_base_mm: list[float]
    cfsr_rh_base_mm: list[float]

    lf_rh_sim_mm: list[float]
    rf_rh_sim_mm: list[float]
    lr_rh_sim_mm: list[float]
    rr_rh_sim_mm: list[float]
    cfsr_rh_sim_mm: list[float]

    rake_base_mm: list[float]
    rake_sim_mm: list[float]
    d_aero_bal_pct: list[float]

    hs_avg_lf_base_mm: float
    hs_avg_rf_base_mm: float
    hs_avg_lr_base_mm: float
    hs_avg_rr_base_mm: float
    hs_avg_cfsr_base_mm: float

    hs_avg_lf_sim_mm: float
    hs_avg_rf_sim_mm: float
    hs_avg_lr_sim_mm: float
    hs_avg_rr_sim_mm: float
    hs_avg_cfsr_sim_mm: float

    min_lf_base_mm: float
    min_rf_base_mm: float
    min_lr_base_mm: float
    min_rr_base_mm: float
    min_cfsr_base_mm: float

    min_lf_sim_mm: float
    min_rf_sim_mm: float
    min_lr_sim_mm: float
    min_rr_sim_mm: float
    min_cfsr_sim_mm: float

    bottoming_pct_base: float
    bottoming_pct_sim: float
    splitter_stall_pct_base: float
    splitter_stall_pct_sim: float
    mean_d_aero_bal_pct: float
    hs_d_aero_bal_pct: float
    bottoming_zones_sim: list[BottomingZone]
    splitter_zones_sim: list[BottomingZone]


def force_from_comp_mm(
    comp_mm: np.ndarray,
    k_w: float,
    gap_w_mm: float,
    k_bump_w: float,
) -> np.ndarray:
    """Piecewise spring + bump-stop force (N) from wheel compression (mm)."""
    comp = np.maximum(0.0, comp_mm)
    excess = np.maximum(0.0, comp - gap_w_mm)
    return k_w * comp + k_bump_w * excess


def comp_from_force_mm(
    force_n: np.ndarray,
    k_w: float,
    gap_w_mm: float,
    k_bump_w: float,
) -> np.ndarray:
    """Analytical inverse of piecewise spring + bump-stop curve (wheel compression in mm)."""
    f = np.maximum(0.0, force_n)
    f_engage = k_w * gap_w_mm
    linear_comp = f / max(k_w, 1e-6)
    stiff_comp = (f + k_bump_w * gap_w_mm) / max(k_w + k_bump_w, 1e-6)
    return np.where(f <= f_engage, linear_comp, stiff_comp)


def _find_zones(
    dist_pct: np.ndarray,
    values_mm: np.ndarray,
    threshold_mm: float,
    label_prefix: str,
) -> list[BottomingZone]:
    mask = values_mm <= threshold_mm
    if not np.any(mask):
        return []

    zones: list[BottomingZone] = []
    idx = 0
    n = len(mask)
    while idx < n:
        if not mask[idx]:
            idx += 1
            continue
        start = idx
        while idx + 1 < n and mask[idx + 1]:
            idx += 1
        end = idx
        zones.append(
            BottomingZone(
                start_pct=round(float(dist_pct[start] * 100.0), 1),
                end_pct=round(float(dist_pct[end] * 100.0), 1),
                min_rh_mm=round(float(np.min(values_mm[start : end + 1])), 2),
                location_label=f"{label_prefix} ({dist_pct[start] * 100.0:.1f}%–{dist_pct[end] * 100.0:.1f}%)",
            )
        )
        idx += 1

    zones.sort(key=lambda z: z.min_rh_mm)
    return zones[:5]


def _arr(profile: dict[str, list[float]], key: str) -> np.ndarray:
    return np.asarray(profile[key], dtype=np.float64)


def simulate_aero_platform(
    profile: dict[str, list[float]],
    base_setup: CanonicalGT3Setup,
    target_setup: CanonicalGT3Setup,
    priors: CarPhysicalPriors,
    multipliers: CalibrationMultipliers,
    lltd_base: float,
    lltd_target: float,
    air_density_kg_m3: float = _AIR_DENSITY_KG_M3,
    headwind_mps: np.ndarray | None = None,
) -> AeroPlatformResult:
    """Predict dynamic corner ride heights, splitter clearance, rake, and aero balance deltas."""
    dist_pct = _arr(profile, "lap_dist_pct")
    speed = _arr(profile, "speed_mps")
    a_y = _arr(profile, "lat_accel_mps2")
    a_x = _arr(profile, "long_accel_mps2")

    lf_base = _arr(profile, "lf_rh_mm")
    rf_base = _arr(profile, "rf_rh_mm")
    lr_base = _arr(profile, "lr_rh_mm")
    rr_base = _arr(profile, "rr_rh_mm")
    cfsr_base = _arr(profile, "cfsr_rh_mm") if "cfsr_rh_mm" in profile else 0.5 * (lf_base + rf_base)

    # Wheel rates (N/mm at tire contact patch — supports asymmetric corner springs & coil-only cars)
    lf_sp_b = base_setup.lf_spring_n_mm if base_setup.lf_spring_n_mm is not None else base_setup.front_spring_n_mm
    rf_sp_b = base_setup.rf_spring_n_mm if base_setup.rf_spring_n_mm is not None else base_setup.front_spring_n_mm
    lr_sp_b = base_setup.lr_spring_n_mm if base_setup.lr_spring_n_mm is not None else base_setup.rear_spring_n_mm
    rr_sp_b = base_setup.rr_spring_n_mm if base_setup.rr_spring_n_mm is not None else base_setup.rear_spring_n_mm

    lf_sp_t = target_setup.lf_spring_n_mm if target_setup.lf_spring_n_mm is not None else target_setup.front_spring_n_mm
    rf_sp_t = target_setup.rf_spring_n_mm if target_setup.rf_spring_n_mm is not None else target_setup.front_spring_n_mm
    lr_sp_t = target_setup.lr_spring_n_mm if target_setup.lr_spring_n_mm is not None else target_setup.rear_spring_n_mm
    rr_sp_t = target_setup.rr_spring_n_mm if target_setup.rr_spring_n_mm is not None else target_setup.rear_spring_n_mm

    k_w_lf_base = lf_sp_b * (priors.front_motion_ratio ** 2)
    k_w_rf_base = rf_sp_b * (priors.front_motion_ratio ** 2)
    k_w_lr_base = lr_sp_b * (priors.rear_motion_ratio ** 2)
    k_w_rr_base = rr_sp_b * (priors.rear_motion_ratio ** 2)

    k_w_lf_targ = lf_sp_t * (priors.front_motion_ratio ** 2)
    k_w_rf_targ = rf_sp_t * (priors.front_motion_ratio ** 2)
    k_w_lr_targ = lr_sp_t * (priors.rear_motion_ratio ** 2)
    k_w_rr_targ = rr_sp_t * (priors.rear_motion_ratio ** 2)

    if priors.has_bump_rubber_gap:
        gap_w_f_base = base_setup.front_bump_gap_mm / priors.front_motion_ratio
        gap_w_f_targ = target_setup.front_bump_gap_mm / priors.front_motion_ratio
        gap_w_r_base = base_setup.rear_bump_gap_mm / priors.rear_motion_ratio
        gap_w_r_targ = target_setup.rear_bump_gap_mm / priors.rear_motion_ratio
        k_bump_f = priors.front_bump_stiffness_n_mm * (priors.front_motion_ratio ** 2) * multipliers.bump_stop_scale
        k_bump_r = priors.rear_bump_stiffness_n_mm * (priors.rear_motion_ratio ** 2) * multipliers.bump_stop_scale
    else:
        gap_w_f_base = gap_w_f_targ = gap_w_r_base = gap_w_r_targ = 9999.0
        k_bump_f = k_bump_r = 0.0

    # Dynamic pressure & setup deltas (using actual session air density + headwind/tailwind airspeed)
    v_air = np.maximum(0.0, speed + headwind_mps) if headwind_mps is not None and headwind_mps.size == speed.size else speed
    q_dyn = 0.5 * float(air_density_kg_m3) * (v_air ** 2)
    d_wing = target_setup.rear_wing_deg - base_setup.rear_wing_deg
    d_static_rake = target_setup.static_rake_mm - base_setup.static_rake_mm
    d_lltd = lltd_target - lltd_base

    # Aero load deltas per corner (N)
    # Positive d_wing compresses rear significantly and slightly unloads/pitches front via aero leverage
    df_rear_wing = 0.5 * q_dyn * priors.wing_cl_a_rear_per_deg * d_wing * multipliers.aero_df_scale
    df_front_wing = -0.10 * df_rear_wing
    # Positive rake slightly increases front splitter downforce
    df_front_rake = 0.5 * q_dyn * 0.004 * d_static_rake * multipliers.aero_df_scale

    # Lateral load transfer redistribution (+a_y loads RF & RR)
    df_lat_f = (priors.mass_kg * a_y * priors.cg_height_m / priors.front_track_m) * d_lltd
    df_lat_r = (priors.mass_kg * a_y * priors.cg_height_m / priors.rear_track_m) * d_lltd

    df_corners = {
        "lf": df_front_wing + df_front_rake - df_lat_f,
        "rf": df_front_wing + df_front_rake + df_lat_f,
        "lr": df_rear_wing + df_lat_r,
        "rr": df_rear_wing - df_lat_r,
    }

    # Pitch weighting when springs/bump-stops change under heavy braking/acceleration
    pitch_weight = np.where(np.abs(a_x) > 1.5, multipliers.pitch_scale, 1.0)

    corner_specs = {
        "lf": (lf_base, base_setup.lf_rh_mm, target_setup.lf_rh_mm, k_w_lf_base, k_w_lf_targ, gap_w_f_base, gap_w_f_targ, k_bump_f),
        "rf": (rf_base, base_setup.rf_rh_mm, target_setup.rf_rh_mm, k_w_rf_base, k_w_rf_targ, gap_w_f_base, gap_w_f_targ, k_bump_f),
        "lr": (lr_base, base_setup.lr_rh_mm, target_setup.lr_rh_mm, k_w_lr_base, k_w_lr_targ, gap_w_r_base, gap_w_r_targ, k_bump_r),
        "rr": (rr_base, base_setup.rr_rh_mm, target_setup.rr_rh_mm, k_w_rr_base, k_w_rr_targ, gap_w_r_base, gap_w_r_targ, k_bump_r),
    }

    sim_corners: dict[str, np.ndarray] = {}
    for cname, (rh_b, s_b, s_t, kw_b, kw_t, gb, gt, kb) in corner_specs.items():
        df_c = df_corners[cname]
        if abs(s_t - s_b) < 1e-6 and abs(kw_t - kw_b) < 1e-6 and abs(gt - gb) < 1e-6 and np.allclose(df_c, 0.0):
            sim_corners[cname] = rh_b.copy()
            continue

        comp_b = np.maximum(0.0, s_b - rh_b)
        f_b = force_from_comp_mm(comp_b, kw_b, gb, kb)
        comp_t = comp_from_force_mm(f_b + df_c, kw_t, gt, kb)
        d_comp = comp_t - comp_b
        # Apply pitch_scale specifically to longitudinal spring/bump compliance delta
        if abs(kw_t - kw_b) > 1e-6 or abs(gt - gb) > 1e-6:
            d_comp = d_comp * pitch_weight
        sim_corners[cname] = rh_b + (s_t - s_b) - d_comp

    lf_sim = sim_corners["lf"]
    rf_sim = sim_corners["rf"]
    lr_sim = sim_corners["lr"]
    rr_sim = sim_corners["rr"]

    d_front_axle = 0.5 * ((lf_sim - lf_base) + (rf_sim - rf_base))
    cfsr_sim = cfsr_base + d_front_axle

    rake_base = 0.5 * (lr_base + rr_base) - 0.5 * (lf_base + rf_base)
    rake_sim = 0.5 * (lr_sim + rr_sim) - 0.5 * (lf_sim + rf_sim)
    d_rake = rake_sim - rake_base

    d_aero_bal = multipliers.aero_balance_scale * (
        priors.wing_aero_bal_per_deg * d_wing + priors.rake_aero_bal_per_mm * d_rake
    )

    hs_mask = speed >= 65.0
    if int(np.sum(hs_mask)) < 20 and speed.size > 0:
        hs_mask = speed >= float(np.percentile(speed, 80))

    min_corner_base = np.minimum(np.minimum(lf_base, rf_base), np.minimum(lr_base, rr_base))
    min_corner_sim = np.minimum(np.minimum(lf_sim, rf_sim), np.minimum(lr_sim, rr_sim))

    return AeroPlatformResult(
        lf_rh_base_mm=[round(float(x), 3) for x in lf_base],
        rf_rh_base_mm=[round(float(x), 3) for x in rf_base],
        lr_rh_base_mm=[round(float(x), 3) for x in lr_base],
        rr_rh_base_mm=[round(float(x), 3) for x in rr_base],
        cfsr_rh_base_mm=[round(float(x), 3) for x in cfsr_base],
        lf_rh_sim_mm=[round(float(x), 3) for x in lf_sim],
        rf_rh_sim_mm=[round(float(x), 3) for x in rf_sim],
        lr_rh_sim_mm=[round(float(x), 3) for x in lr_sim],
        rr_rh_sim_mm=[round(float(x), 3) for x in rr_sim],
        cfsr_rh_sim_mm=[round(float(x), 3) for x in cfsr_sim],
        rake_base_mm=[round(float(x), 3) for x in rake_base],
        rake_sim_mm=[round(float(x), 3) for x in rake_sim],
        d_aero_bal_pct=[round(float(x), 4) for x in d_aero_bal],
        hs_avg_lf_base_mm=round(float(np.mean(lf_base[hs_mask])), 2),
        hs_avg_rf_base_mm=round(float(np.mean(rf_base[hs_mask])), 2),
        hs_avg_lr_base_mm=round(float(np.mean(lr_base[hs_mask])), 2),
        hs_avg_rr_base_mm=round(float(np.mean(rr_base[hs_mask])), 2),
        hs_avg_cfsr_base_mm=round(float(np.mean(cfsr_base[hs_mask])), 2),
        hs_avg_lf_sim_mm=round(float(np.mean(lf_sim[hs_mask])), 2),
        hs_avg_rf_sim_mm=round(float(np.mean(rf_sim[hs_mask])), 2),
        hs_avg_lr_sim_mm=round(float(np.mean(lr_sim[hs_mask])), 2),
        hs_avg_rr_sim_mm=round(float(np.mean(rr_sim[hs_mask])), 2),
        hs_avg_cfsr_sim_mm=round(float(np.mean(cfsr_sim[hs_mask])), 2),
        min_lf_base_mm=round(float(np.min(lf_base)), 2),
        min_rf_base_mm=round(float(np.min(rf_base)), 2),
        min_lr_base_mm=round(float(np.min(lr_base)), 2),
        min_rr_base_mm=round(float(np.min(rr_base)), 2),
        min_cfsr_base_mm=round(float(np.min(cfsr_base)), 2),
        min_lf_sim_mm=round(float(np.min(lf_sim)), 2),
        min_rf_sim_mm=round(float(np.min(rf_sim)), 2),
        min_lr_sim_mm=round(float(np.min(lr_sim)), 2),
        min_rr_sim_mm=round(float(np.min(rr_sim)), 2),
        min_cfsr_sim_mm=round(float(np.min(cfsr_sim)), 2),
        bottoming_pct_base=round(float(np.mean(min_corner_base <= 0.0) * 100.0), 3),
        bottoming_pct_sim=round(float(np.mean(min_corner_sim <= 0.0) * 100.0), 3),
        splitter_stall_pct_base=round(float(np.mean(cfsr_base <= priors.critical_splitter_rh_mm) * 100.0), 3),
        splitter_stall_pct_sim=round(float(np.mean(cfsr_sim <= priors.critical_splitter_rh_mm) * 100.0), 3),
        mean_d_aero_bal_pct=round(float(np.mean(d_aero_bal)), 3),
        hs_d_aero_bal_pct=round(float(np.mean(d_aero_bal[hs_mask])), 3),
        bottoming_zones_sim=_find_zones(dist_pct, min_corner_sim, 0.0, "Floor Contact"),
        splitter_zones_sim=_find_zones(dist_pct, cfsr_sim, priors.critical_splitter_rh_mm, "Splitter Clearance"),
    )
