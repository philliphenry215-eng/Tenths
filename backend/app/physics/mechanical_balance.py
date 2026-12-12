"""Module B: Mechanical Balance (LLTD, speed-weighted aero blend, Entry/Mid/Exit phases)."""

from __future__ import annotations

import math
from typing import Literal

import numpy as np
from pydantic import BaseModel

from app.cars.base import CanonicalGT3Setup, CarPhysicalPriors
from app.physics.aero_platform import AeroPlatformResult, CalibrationMultipliers


class PhaseBalanceSummary(BaseModel):
    """Understeer/oversteer summary for one corner phase or speed regime."""

    phase: str
    sample_count: int
    baseline_us_deg: float
    simulated_us_deg: float
    delta_us_deg: float
    shift_label: Literal["More Understeer", "More Oversteer", "Neutral / Minimal Change"]
    feel_strength: Literal["Unchanged", "Subtle", "Noticeable", "Big Shift", "Aggressive"] = "Unchanged"


def classify_feel_strength(
    delta_us_deg: float,
) -> Literal["Unchanged", "Subtle", "Noticeable", "Big Shift", "Aggressive"]:
    """Translate raw degree shift into driver-friendly feel magnitude."""
    mag = abs(delta_us_deg)
    if mag < 0.03:
        return "Unchanged"
    if mag < 0.12:
        return "Subtle"
    if mag < 0.28:
        return "Noticeable"
    if mag < 0.55:
        return "Big Shift"
    return "Aggressive"


class MechanicalBalanceResult(BaseModel):
    """Outputs and traces from Module B Mechanical Balance simulation."""

    lltd_front_base: float
    lltd_front_sim: float
    d_lltd_front: float

    us_base_deg: list[float]
    us_sim_deg: list[float]
    d_us_deg: list[float]

    phase_labels: list[str]
    phases: dict[str, PhaseBalanceSummary]


def compute_axle_roll_stiffness(setup: CanonicalGT3Setup, priors: CarPhysicalPriors) -> tuple[float, float]:
    """Compute front and rear total roll stiffness (Nm/deg) from springs (left/right aware) + ARB blades."""
    deg_to_rad = math.pi / 180.0
    lf_sp = setup.lf_spring_n_mm if setup.lf_spring_n_mm is not None else setup.front_spring_n_mm
    rf_sp = setup.rf_spring_n_mm if setup.rf_spring_n_mm is not None else setup.front_spring_n_mm
    lr_sp = setup.lr_spring_n_mm if setup.lr_spring_n_mm is not None else setup.rear_spring_n_mm
    rr_sp = setup.rr_spring_n_mm if setup.rr_spring_n_mm is not None else setup.rear_spring_n_mm

    # Convert N/mm -> N/m (* 1000)
    k_w_lf_nm = lf_sp * (priors.front_motion_ratio ** 2) * 1000.0
    k_w_rf_nm = rf_sp * (priors.front_motion_ratio ** 2) * 1000.0
    k_w_lr_nm = lr_sp * (priors.rear_motion_ratio ** 2) * 1000.0
    k_w_rr_nm = rr_sp * (priors.rear_motion_ratio ** 2) * 1000.0

    k_spring_phi_f = 0.25 * (k_w_lf_nm + k_w_rf_nm) * (priors.front_track_m ** 2) * deg_to_rad
    k_spring_phi_r = 0.25 * (k_w_lr_nm + k_w_rr_nm) * (priors.rear_track_m ** 2) * deg_to_rad

    k_arb_phi_f = (
        0.0
        if setup.front_arb_attached is False
        else priors.front_arb_base_roll_nm_deg * (0.45 + 0.25 * max(0.0, setup.front_arb_blades))
    )
    k_arb_phi_r = (
        0.0
        if setup.rear_arb_attached is False
        else priors.rear_arb_base_roll_nm_deg * (0.45 + 0.25 * max(0.0, setup.rear_arb_blades))
    )

    return (k_spring_phi_f + k_arb_phi_f), (k_spring_phi_r + k_arb_phi_r)


def compute_front_lltd(setup: CanonicalGT3Setup, priors: CarPhysicalPriors) -> float:
    """Compute Front Lateral Load Transfer Distribution (0..1)."""
    k_phi_f, k_phi_r = compute_axle_roll_stiffness(setup, priors)
    return k_phi_f / max(k_phi_f + k_phi_r, 1e-6)


def segment_corner_phases(profile: dict[str, list[float]]) -> dict[str, np.ndarray]:
    """Tag turning samples into Entry, Mid-Corner, and Exit (excluding straight/oval cruising)."""
    speed = np.asarray(profile["speed_mps"], dtype=np.float64)
    steer = np.asarray(profile["steer_rad"], dtype=np.float64)
    yaw_rate = np.asarray(profile["yaw_rate_rad_s"], dtype=np.float64)
    a_y = np.asarray(profile["lat_accel_mps2"], dtype=np.float64)
    a_x = np.asarray(profile["long_accel_mps2"], dtype=np.float64)
    throttle = np.asarray(profile["throttle"], dtype=np.float64)
    brake = np.asarray(profile["brake"], dtype=np.float64)

    turning = (speed > 15.0) & (np.abs(a_y) > 3.5) & (np.abs(yaw_rate) > 0.08) & (np.abs(steer) > 0.10)
    entry = turning & ((brake > 0.05) | (a_x < -1.5))
    exit_mask = turning & (~entry) & (throttle >= 0.50) & (a_x >= 0.3)
    mid = turning & (~entry) & (~exit_mask)
    straight = ~turning

    return {
        "turning": turning,
        "entry": entry,
        "mid": mid,
        "exit": exit_mask,
        "straight": straight,
        "low_speed": turning & (speed < 38.9),
        "high_speed": turning & (speed >= 38.9),
    }


def compute_baseline_understeer_deg(
    profile: dict[str, list[float]],
    priors: CarPhysicalPriors,
    turning_mask: np.ndarray | None = None,
) -> np.ndarray:
    """Signed kinematic understeer angle (deg): positive = understeer for both left & right turns."""
    speed = np.asarray(profile["speed_mps"], dtype=np.float64)
    steer = np.asarray(profile["steer_rad"], dtype=np.float64)
    yaw_rate = np.asarray(profile["yaw_rate_rad_s"], dtype=np.float64)

    if turning_mask is None:
        turning_mask = segment_corner_phases(profile)["turning"]

    wheel_steer = steer / max(priors.steering_ratio, 1e-3)
    ackermann = priors.wheelbase_m * yaw_rate / np.maximum(speed, 1.0)
    raw_us = np.degrees(np.sign(yaw_rate) * (wheel_steer - ackermann))
    return np.where(turning_mask, raw_us, 0.0)


def _classify_shift(delta_deg: float) -> Literal["More Understeer", "More Oversteer", "Neutral / Minimal Change"]:
    if delta_deg >= 0.02:
        return "More Understeer"
    if delta_deg <= -0.02:
        return "More Oversteer"
    return "Neutral / Minimal Change"


def _bump_engagement_ratio(
    rh_left: np.ndarray,
    rh_right: np.ndarray,
    static_rh: float,
    bump_gap_mm: float,
    motion_ratio: float,
) -> np.ndarray:
    gap_w = bump_gap_mm / max(motion_ratio, 1e-3)
    comp = np.maximum(0.0, static_rh - np.minimum(rh_left, rh_right))
    return np.clip((comp - gap_w) / 10.0, 0.0, 1.0)


def simulate_mechanical_balance(
    profile: dict[str, list[float]],
    base_setup: CanonicalGT3Setup,
    target_setup: CanonicalGT3Setup,
    aero_result: AeroPlatformResult,
    priors: CarPhysicalPriors,
    multipliers: CalibrationMultipliers,
) -> MechanicalBalanceResult:
    """Predict corner-phase understeer/oversteer shifts from LLTD, aero balance, bias, and diff."""
    masks = segment_corner_phases(profile)
    turning = masks["turning"]
    entry = masks["entry"]
    mid = masks["mid"]
    exit_mask = masks["exit"]

    speed = np.asarray(profile["speed_mps"], dtype=np.float64)
    a_y = np.asarray(profile["lat_accel_mps2"], dtype=np.float64)
    brake = np.asarray(profile["brake"], dtype=np.float64)
    throttle = np.asarray(profile["throttle"], dtype=np.float64)

    lltd_base = compute_front_lltd(base_setup, priors)
    lltd_target = compute_front_lltd(target_setup, priors)
    d_lltd = lltd_target - lltd_base

    us_base = compute_baseline_understeer_deg(profile, priors, turning_mask=turning)

    d_wedge = (
        float(target_setup.cross_weight_pct) - float(base_setup.cross_weight_pct)
        if (target_setup.cross_weight_pct is not None and base_setup.cross_weight_pct is not None)
        else 0.0
    )

    # Check exact zero-change identity
    if (
        abs(d_lltd) < 1e-8
        and abs(d_wedge) < 1e-6
        and np.allclose(aero_result.d_aero_bal_pct, 0.0)
        and abs(target_setup.front_bump_gap_mm - base_setup.front_bump_gap_mm) < 1e-6
        and abs(target_setup.rear_bump_gap_mm - base_setup.rear_bump_gap_mm) < 1e-6
        and abs(target_setup.effective_brake_bias_pct - base_setup.effective_brake_bias_pct) < 1e-6
        and abs(target_setup.diff_preload_nm - base_setup.diff_preload_nm) < 1e-6
    ):
        d_us = np.zeros_like(us_base)
    else:
        # 1. Mechanical LLTD contribution (+d_lltd -> more understeer across turning)
        corner_load_w = np.clip(np.abs(a_y) / 14.0, 0.3, 1.5)
        d_us_lltd = multipliers.roll_lltd_scale * 8.5 * d_lltd * corner_load_w

        # 2. Progressive bump-stop engagement delta in corners (GT3 / bump-stop cars only)
        d_us_bump = np.zeros_like(us_base)
        if priors.has_bump_rubber_gap:
            f_eng_base = _bump_engagement_ratio(
                np.asarray(aero_result.lf_rh_base_mm),
                np.asarray(aero_result.rf_rh_base_mm),
                base_setup.front_rh_mm,
                base_setup.front_bump_gap_mm,
                priors.front_motion_ratio,
            )
            f_eng_sim = _bump_engagement_ratio(
                np.asarray(aero_result.lf_rh_sim_mm),
                np.asarray(aero_result.rf_rh_sim_mm),
                target_setup.front_rh_mm,
                target_setup.front_bump_gap_mm,
                priors.front_motion_ratio,
            )
            r_eng_base = _bump_engagement_ratio(
                np.asarray(aero_result.lr_rh_base_mm),
                np.asarray(aero_result.rr_rh_base_mm),
                base_setup.rear_rh_mm,
                base_setup.rear_bump_gap_mm,
                priors.rear_motion_ratio,
            )
            r_eng_sim = _bump_engagement_ratio(
                np.asarray(aero_result.lr_rh_sim_mm),
                np.asarray(aero_result.rr_rh_sim_mm),
                target_setup.rear_rh_mm,
                target_setup.rear_bump_gap_mm,
                priors.rear_motion_ratio,
            )
            # Only add explicit bump-stop stiffness shift when bump gap actually changed
            d_gap_f = target_setup.front_bump_gap_mm - base_setup.front_bump_gap_mm
            d_gap_r = target_setup.rear_bump_gap_mm - base_setup.rear_bump_gap_mm
            if abs(d_gap_f) > 1e-6:
                # Smaller gap -> positive engagement change -> more understeer
                d_us_bump += multipliers.bump_stop_scale * 0.25 * (f_eng_sim - f_eng_base) - 0.03 * d_gap_f * np.maximum(f_eng_sim, 0.15)
            if abs(d_gap_r) > 1e-6:
                # Smaller rear gap -> rear engages earlier -> more oversteer
                d_us_bump -= multipliers.bump_stop_scale * 0.25 * (r_eng_sim - r_eng_base) - 0.03 * d_gap_r * np.maximum(r_eng_sim, 0.15)

        # 3. Speed-weighted aero balance shift (+% front aero -> more oversteer = negative d_us)
        d_aero_bal = np.asarray(aero_result.d_aero_bal_pct, dtype=np.float64)
        d_us_aero = -0.14 * d_aero_bal * ((speed / 55.0) ** 2)

        # 4. Brake bias entry stability (+forward bias -> more entry understeer)
        d_bias = target_setup.effective_brake_bias_pct - base_setup.effective_brake_bias_pct
        entry_weight = np.where(entry, np.clip(0.5 + brake, 0.5, 1.5), 0.0)
        d_us_bias = multipliers.brake_bias_scale * 0.22 * d_bias * entry_weight

        # 5. Diff preload (+Nm -> off-throttle entry & early apex stability / understeer)
        d_diff = target_setup.diff_preload_nm - base_setup.diff_preload_nm
        diff_weight = np.where(entry | mid, np.clip(1.0 - 0.7 * throttle, 0.3, 1.0), np.where(exit_mask, 0.2, 0.0))
        d_us_diff = multipliers.diff_preload_scale * 0.005 * d_diff * diff_weight

        # 6. Cross weight / wedge (+% RF+LR diagonal -> tighter/+understeer on left turns, looser on right turns)
        yaw_rate = np.asarray(profile["yaw_rate_rad_s"], dtype=np.float64)
        turn_sign = np.where(yaw_rate >= 0.0, 1.0, -1.0)
        d_us_wedge = multipliers.roll_lltd_scale * 0.35 * d_wedge * turn_sign * corner_load_w

        d_us = np.where(turning, d_us_lltd + d_us_bump + d_us_aero + d_us_bias + d_us_diff + d_us_wedge, 0.0)

    us_sim = us_base + d_us

    phase_labels: list[str] = []
    for idx in range(len(speed)):
        if entry[idx]:
            phase_labels.append("entry")
        elif mid[idx]:
            phase_labels.append("mid")
        elif exit_mask[idx]:
            phase_labels.append("exit")
        else:
            phase_labels.append("straight")

    summaries: dict[str, PhaseBalanceSummary] = {}
    for key in ("entry", "mid", "exit", "low_speed", "high_speed"):
        m = masks[key]
        cnt = int(np.sum(m))
        if cnt == 0:
            summaries[key] = PhaseBalanceSummary(
                phase=key,
                sample_count=0,
                baseline_us_deg=0.0,
                simulated_us_deg=0.0,
                delta_us_deg=0.0,
                shift_label="Neutral / Minimal Change",
                feel_strength="Unchanged",
            )
            continue
        b_mean = round(float(np.mean(us_base[m])), 3)
        s_mean = round(float(np.mean(us_sim[m])), 3)
        d_mean = round(s_mean - b_mean, 3)
        summaries[key] = PhaseBalanceSummary(
            phase=key,
            sample_count=cnt,
            baseline_us_deg=b_mean,
            simulated_us_deg=s_mean,
            delta_us_deg=d_mean,
            shift_label=_classify_shift(d_mean),
            feel_strength=classify_feel_strength(d_mean),
        )

    return MechanicalBalanceResult(
        lltd_front_base=round(lltd_base, 4),
        lltd_front_sim=round(lltd_target, 4),
        d_lltd_front=round(d_lltd, 4),
        us_base_deg=[round(float(x), 4) for x in us_base],
        us_sim_deg=[round(float(x), 4) for x in us_sim],
        d_us_deg=[round(float(x), 4) for x in d_us],
        phase_labels=phase_labels,
        phases=summaries,
    )
