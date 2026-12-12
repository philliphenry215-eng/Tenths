"""NASCAR Cup Series Next Gen coupled chassis physics, perch-to-height model, and track-type intelligence."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from typing import Any, Literal

import numpy as np

from app.cars.base import CanonicalGT3Setup, CarPhysicalPriors, parse_numeric

TrackType = Literal["superspeedway", "short_oval", "intermediate_oval", "road_course"]

# Empirically calibrated baseline 4-corner ShockCollarOffset -> Static Ride Height & Cross Weight Jacobian
# Columns correspond to delta_mm of [LF_collar, RF_collar, LR_collar, RR_collar].
DEFAULT_NEXTGEN_COLLAR_JACOBIAN: dict[str, list[float]] = {
    "lf_rh_mm": [-0.46, -0.48, -0.21, 0.13],
    "rf_rh_mm": [-0.41, -0.66, 0.01, -0.05],
    "lr_rh_mm": [-0.16, -0.08, -0.70, -0.20],
    "rr_rh_mm": [-0.08, -0.16, -0.20, -0.73],
    "cross_weight_pct": [0.65, -0.68, -0.72, 0.68],
}

# Kinematic camber gain rate (deg negative camber gained per inch of wheel compression).
# Front double-wishbone gains steeper negative camber in bump than rear multi-link.
_FRONT_CAMBER_GAIN_DEG_PER_IN = -0.95
_REAR_CAMBER_GAIN_DEG_PER_IN = -0.65
_MM_PER_INCH = 25.4
_NUM_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")

_TRACK_PACE_THRESHOLDS: dict[TrackType, dict[str, Any]] = {
    "superspeedway": {
        "label": "Superspeedway",
        "win_sec": -0.015,
        "hard_limit_sec": 0.025,
        "soft_warn_sec": 0.012,
    },
    "short_oval": {
        "label": "Short Track",
        "win_sec": -0.020,
        "hard_limit_sec": 0.060,
        "soft_warn_sec": 0.025,
    },
    "intermediate_oval": {
        "label": "Intermediate Oval",
        "win_sec": -0.020,
        "hard_limit_sec": 0.060,
        "soft_warn_sec": 0.025,
    },
    "road_course": {
        "label": "Road Course",
        "win_sec": -0.025,
        "hard_limit_sec": 0.120,
        "soft_warn_sec": 0.030,
    },
}


def classify_track_type(
    profile: dict[str, Any] | None,
    track_length_km: float | None = None,
) -> dict[str, Any]:
    """Classify circuit demands purely from telemetry signals (zero hardcoded track names)."""
    if not profile or "speed_mps" not in profile or not profile["speed_mps"]:
        meta = _TRACK_PACE_THRESHOLDS["intermediate_oval"]
        return {
            "track_type": "intermediate_oval",
            "label": meta["label"],
            "full_throttle_pct": 0.0,
            "brake_pct": 0.0,
            "min_speed_mph": 0.0,
            "max_speed_mph": 0.0,
            "mean_speed_mph": 0.0,
            "speed_spread_mph": 0.0,
            "left_turn_share": 1.0,
            "track_length_km": track_length_km,
            **meta,
        }

    spd_mph = np.asarray(profile["speed_mps"], dtype=np.float64) * 2.23693629
    throttle = np.asarray(profile.get("throttle") or np.zeros_like(spd_mph), dtype=np.float64)
    brake = np.asarray(profile.get("brake") or np.zeros_like(spd_mph), dtype=np.float64)
    yaw_rate = np.asarray(profile.get("yaw_rate_rad_s") or np.zeros_like(spd_mph), dtype=np.float64)

    full_throttle_pct = round(float(np.mean(throttle >= 0.95) * 100.0), 1)
    brake_pct = round(float(np.mean(brake >= 0.05) * 100.0), 1)
    min_mph = round(float(np.min(spd_mph)), 1)
    max_mph = round(float(np.max(spd_mph)), 1)
    mean_mph = round(float(np.mean(spd_mph)), 1)
    spread_mph = round(max_mph - min_mph, 1)

    turn_mask = np.abs(yaw_rate) > 0.05
    left_turn_share = round(float(np.mean(yaw_rate[turn_mask] > 0.0)), 3) if np.any(turn_mask) else 0.5

    is_oval = left_turn_share >= 0.90 and spread_mph < 70.0
    tlen = float(track_length_km) if track_length_km is not None else 0.0

    track_type: TrackType
    if not is_oval:
        track_type = "road_course"
    elif full_throttle_pct >= 94.0 and brake_pct <= 1.5 and (spread_mph <= 7.0 or (tlen >= 3.6 and spread_mph <= 14.0)):
        track_type = "superspeedway"
    elif min_mph < 130.0 or brake_pct >= 12.0 or (0.0 < tlen < 1.8 and min_mph < 145.0):
        track_type = "short_oval"
    else:
        track_type = "intermediate_oval"

    meta = _TRACK_PACE_THRESHOLDS[track_type]
    return {
        "track_type": track_type,
        "label": meta["label"],
        "full_throttle_pct": full_throttle_pct,
        "brake_pct": brake_pct,
        "min_speed_mph": min_mph,
        "max_speed_mph": max_mph,
        "mean_speed_mph": mean_mph,
        "speed_spread_mph": spread_mph,
        "left_turn_share": left_turn_share,
        "track_length_km": round(tlen, 3) if track_length_km is not None else None,
        "win_sec": meta["win_sec"],
        "hard_limit_sec": meta["hard_limit_sec"],
        "soft_warn_sec": meta["soft_warn_sec"],
    }


def _nextgen_spring_tuple(ch: dict[str, Any]) -> tuple[float | None, float | None, float | None, float | None]:
    return tuple(
        parse_numeric((ch.get(c) or {}).get("SpringRate"))
        for c in ("LeftFront", "RightFront", "LeftRear", "RightRear")
    )  # type: ignore[return-value]


def _nextgen_collar_tuple(ch: dict[str, Any]) -> tuple[float | None, float | None, float | None, float | None]:
    return tuple(
        parse_numeric((ch.get(c) or {}).get("ShockCollarOffset"))
        for c in ("LeftFront", "RightFront", "LeftRear", "RightRear")
    )  # type: ignore[return-value]


def fit_nextgen_collar_model_from_sessions(sessions: list[dict[str, Any]]) -> dict[str, Any]:
    """Fit empirical 4-corner ShockCollarOffset -> Static Ride Height & Cross Weight sensitivities via Ridge."""
    records: list[dict[str, Any]] = []
    for sess in sessions:
        raw = sess.get("raw_car_setup") or {}
        ch = raw.get("Chassis") if isinstance(raw, dict) else None
        if not isinstance(ch, dict):
            continue
        sp = _nextgen_spring_tuple(ch)
        co = _nextgen_collar_tuple(ch)
        lf_rh = parse_numeric((ch.get("LeftFront") or {}).get("RideHeight"))
        rf_rh = parse_numeric((ch.get("RightFront") or {}).get("RideHeight"))
        rr_rh = parse_numeric((ch.get("RightRear") or {}).get("RideHeight"))
        cw = parse_numeric((ch.get("Front") or {}).get("CrossWeight"))
        nw = parse_numeric((ch.get("Front") or {}).get("NoseWeight"))
        if any(x is None for x in sp) or any(x is None for x in co) or lf_rh is None or rf_rh is None or rr_rh is None or cw is None:
            continue
        records.append({"sp": sp, "co": co, "lf_rh": lf_rh, "rf_rh": rf_rh, "rr_rh": rr_rh, "cw": cw, "nw": nw})

    x_rows: list[list[float]] = []
    y_lf: list[float] = []
    y_rf: list[float] = []
    y_rr: list[float] = []
    y_cw: list[float] = []

    for i in range(len(records)):
        for j in range(i + 1, len(records)):
            a, b = records[i], records[j]
            if a["sp"] != b["sp"] or a["co"] == b["co"] or a["nw"] != b["nw"]:
                continue
            dco = [float(b["co"][k] - a["co"][k]) for k in range(4)]
            if max(abs(val) for val in dco) > 15.0:
                continue
            x_rows.append(dco)
            y_lf.append(float(b["lf_rh"] - a["lf_rh"]))
            y_rf.append(float(b["rf_rh"] - a["rf_rh"]))
            y_rr.append(float(b["rr_rh"] - a["rr_rh"]))
            y_cw.append(float(b["cw"] - a["cw"]))

    jacobian = {k: list(v) for k, v in DEFAULT_NEXTGEN_COLLAR_JACOBIAN.items()}
    rmse_rh: float | None = None
    rmse_cw: float | None = None
    pair_count = len(x_rows)

    if pair_count >= 6:
        x_mat = np.asarray(x_rows, dtype=np.float64)
        ridge = 2.0 * np.eye(4, dtype=np.float64)
        xtx_inv = np.linalg.inv(x_mat.T @ x_mat + ridge)

        rh_errors: list[np.ndarray] = []
        for target_key, y_vals in (("lf_rh_mm", y_lf), ("rf_rh_mm", y_rf), ("rr_rh_mm", y_rr)):
            y_vec = np.asarray(y_vals, dtype=np.float64)
            prior = np.asarray(DEFAULT_NEXTGEN_COLLAR_JACOBIAN[target_key], dtype=np.float64)
            coef = xtx_inv @ (x_mat.T @ y_vec + 2.0 * prior)
            jacobian[target_key] = [round(float(c), 4) for c in coef]
            rh_errors.append(x_mat @ coef - y_vec)

        cw_vec = np.asarray(y_cw, dtype=np.float64)
        cw_prior = np.asarray(DEFAULT_NEXTGEN_COLLAR_JACOBIAN["cross_weight_pct"], dtype=np.float64)
        cw_coef = xtx_inv @ (x_mat.T @ cw_vec + 2.0 * cw_prior)
        jacobian["cross_weight_pct"] = [round(float(c), 4) for c in cw_coef]
        cw_err = x_mat @ cw_coef - cw_vec

        rmse_rh = round(float(np.sqrt(np.mean(np.concatenate(rh_errors) ** 2))), 3)
        rmse_cw = round(float(np.sqrt(np.mean(cw_err ** 2))), 3)

    return {
        "source": "empirical_fitted" if pair_count >= 6 else "physics_prior",
        "pair_count": pair_count,
        "jacobian": jacobian,
        "ride_height_rmse_mm": rmse_rh,
        "cross_weight_rmse_pct": rmse_cw,
    }


def infer_garage_increments_from_sessions(sessions: list[dict[str, Any]]) -> dict[str, Any]:
    """Scan stored Next Gen CarSetup YAML history to auto-discover real iRacing click steps & ranges."""
    tracked_fields: tuple[tuple[str, str, str, str], ...] = (
        ("LeftFront", "ShockCollarOffset", "LF Shock Collar Offset", "mm"),
        ("RightFront", "ShockCollarOffset", "RF Shock Collar Offset", "mm"),
        ("LeftRear", "ShockCollarOffset", "LR Shock Collar Offset", "mm"),
        ("RightRear", "ShockCollarOffset", "RR Shock Collar Offset", "mm"),
        ("RightFront", "SpringRate", "RF Spring Rate", "N/mm"),
        ("RightRear", "SpringRate", "RR Spring Rate", "N/mm"),
        ("Front", "FrontBrakeBias", "Front Brake Bias", "%"),
        ("Rear", "DiffPreload", "Rear Diff Preload", "Nm"),
        ("LeftFront", "Camber", "LF Camber", "deg"),
        ("RightFront", "Camber", "RF Camber", "deg"),
        ("LeftFront", "LsCompression", "Shock Clicks (LS/HS/Slope)", "clicks"),
    )
    vals_by_key: dict[str, set[float]] = defaultdict(set)
    for sess in sessions:
        raw = sess.get("raw_car_setup") or {}
        ch = raw.get("Chassis") if isinstance(raw, dict) else None
        if not isinstance(ch, dict):
            continue
        for grp, fld, _, _ in tracked_fields:
            v = parse_numeric((ch.get(grp) or {}).get(fld))
            if v is not None:
                vals_by_key[f"{grp}.{fld}"].add(round(float(v), 3))

    inferred: list[dict[str, Any]] = []
    for grp, fld, label, unit in tracked_fields:
        s = sorted(vals_by_key[f"{grp}.{fld}"])
        if not s:
            continue
        diffs = sorted({round(s[i + 1] - s[i], 3) for i in range(len(s) - 1) if s[i + 1] - s[i] > 1e-4})
        step_est = diffs[0] if diffs else None
        inferred.append(
            {
                "yaml_key": f"{grp}.{fld}",
                "label": label,
                "unit": unit,
                "unique_count": len(s),
                "min_observed": s[0],
                "max_observed": s[-1],
                "inferred_step": step_est,
            }
        )
    return {
        "session_count": len(sessions),
        "knobs": inferred,
    }


def _collar_spring_cw_factor(setup: CanonicalGT3Setup) -> float:
    springs = [
        v
        for v in (setup.lf_spring_n_mm, setup.rf_spring_n_mm, setup.lr_spring_n_mm, setup.rr_spring_n_mm)
        if v is not None and v > 0
    ]
    if not springs:
        return 1.0
    mean_sp = float(np.mean(springs))
    return float(np.clip((mean_sp / 620.0) ** 0.55, 0.75, 1.35))


def predict_collar_delta_effects(
    base_setup: CanonicalGT3Setup,
    d_collars: tuple[float, float, float, float] | dict[str, float],
    jacobian: dict[str, list[float]] | None = None,
) -> dict[str, float]:
    """Predict exact 4-corner static ride heights, axle averages, rake, and Cross Weight from collar clicks."""
    jac = jacobian or DEFAULT_NEXTGEN_COLLAR_JACOBIAN
    if isinstance(d_collars, dict):
        dvec = np.asarray(
            [
                float(d_collars.get("lf_collar_mm", 0.0)),
                float(d_collars.get("rf_collar_mm", 0.0)),
                float(d_collars.get("lr_collar_mm", 0.0)),
                float(d_collars.get("rr_collar_mm", 0.0)),
            ],
            dtype=np.float64,
        )
    else:
        dvec = np.asarray(d_collars, dtype=np.float64)

    d_lf = float(np.dot(jac["lf_rh_mm"], dvec))
    d_rf = float(np.dot(jac["rf_rh_mm"], dvec))
    d_lr = float(np.dot(jac.get("lr_rh_mm", DEFAULT_NEXTGEN_COLLAR_JACOBIAN["lr_rh_mm"]), dvec))
    d_rr = float(np.dot(jac["rr_rh_mm"], dvec))

    cw_scale = _collar_spring_cw_factor(base_setup)
    d_cw = float(np.dot(jac["cross_weight_pct"], dvec)) * cw_scale

    lf_rh = round(max(12.7, base_setup.lf_rh_mm + d_lf), 2)
    rf_rh = round(max(12.7, base_setup.rf_rh_mm + d_rf), 2)
    lr_rh = round(max(12.7, base_setup.lr_rh_mm + d_lr), 2)
    rr_rh = round(max(12.7, base_setup.rr_rh_mm + d_rr), 2)
    front_rh = round(0.5 * (lf_rh + rf_rh), 2)
    rear_rh = round(0.5 * (lr_rh + rr_rh), 2)
    base_cw = float(base_setup.cross_weight_pct) if base_setup.cross_weight_pct is not None else 52.0
    cross_weight = round(float(np.clip(base_cw + d_cw, 44.0, 62.0)), 2)

    return {
        "lf_rh_mm": lf_rh,
        "rf_rh_mm": rf_rh,
        "lr_rh_mm": lr_rh,
        "rr_rh_mm": rr_rh,
        "front_rh_mm": front_rh,
        "rear_rh_mm": rear_rh,
        "static_rake_mm": round(rear_rh - front_rh, 2),
        "cross_weight_pct": cross_weight,
        "d_cross_weight_pct": round(cross_weight - base_cw, 2),
    }


def plan_collar_clicks_for_goal(
    base_setup: CanonicalGT3Setup,
    goal: Literal["lower_front", "raise_front", "lower_rear", "raise_rear", "add_wedge", "remove_wedge"],
    magnitude: int = 1,
    jacobian: dict[str, list[float]] | None = None,
) -> tuple[dict[str, float], dict[str, float]]:
    """Build clean integer-mm ShockCollarOffset targets that keep Cross Weight controlled."""
    step = max(1, int(abs(magnitude)))
    lf = float(base_setup.lf_collar_mm if base_setup.lf_collar_mm is not None else 108.0)
    rf = float(base_setup.rf_collar_mm if base_setup.rf_collar_mm is not None else 91.0)
    lr = float(base_setup.lr_collar_mm if base_setup.lr_collar_mm is not None else 135.0)
    rr = float(base_setup.rr_collar_mm if base_setup.rr_collar_mm is not None else 105.0)

    deltas: dict[str, float] = {}
    targets: dict[str, float] = {}
    if goal == "lower_front":
        deltas = {"lf_collar_mm": float(step), "rf_collar_mm": float(step)}
        targets = {"lf_collar_mm": lf + step, "rf_collar_mm": rf + step}
    elif goal == "raise_front":
        deltas = {"lf_collar_mm": float(-step), "rf_collar_mm": float(-step)}
        targets = {"lf_collar_mm": lf - step, "rf_collar_mm": rf - step}
    elif goal == "lower_rear":
        deltas = {"lr_collar_mm": float(step), "rr_collar_mm": float(step)}
        targets = {"lr_collar_mm": lr + step, "rr_collar_mm": rr + step}
    elif goal == "raise_rear":
        deltas = {"lr_collar_mm": float(-step), "rr_collar_mm": float(-step)}
        targets = {"lr_collar_mm": lr - step, "rr_collar_mm": rr - step}
    elif goal == "add_wedge":
        deltas = {"lf_collar_mm": float(step), "rf_collar_mm": float(-step)} if step >= 1 else {}
        if step == 1 and base_setup.rr_collar_mm is not None and rr + 1.0 <= 165.0 and lf + 1.0 > 155.0:
            deltas = {"rr_collar_mm": 1.0}
            targets = {"rr_collar_mm": rr + 1.0}
        else:
            # +1 LF collar adds ~0.65–0.8% wedge directly cleanly in a single corner or +/-1 for height neutrality
            deltas = {"lf_collar_mm": float(step), "rf_collar_mm": float(-step)}
            targets = {"lf_collar_mm": lf + step, "rf_collar_mm": rf - step}
    elif goal == "remove_wedge":
        deltas = {"lf_collar_mm": float(-step), "rf_collar_mm": float(step)}
        targets = {"lf_collar_mm": lf - step, "rf_collar_mm": rf + step}

    predicted = predict_collar_delta_effects(base_setup, deltas, jacobian=jacobian)
    return targets, predicted


def compute_nextgen_chassis_snapshot(
    setup: CanonicalGT3Setup,
    lap: dict[str, Any] | None,
    profile: dict[str, Any] | None,
    priors: CarPhysicalPriors,
    track_length_km: float | None = None,
    sessions: list[dict[str, Any]] | None = None,
    shock_analysis: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble full Jarvis static/dynamic 4-corner chassis, camber gain, shock & track snapshot."""
    track_profile = classify_track_type(profile, track_length_km=track_length_km)
    v2 = setup.v2_context or {}

    collar_model = fit_nextgen_collar_model_from_sessions(sessions or [])
    increments = infer_garage_increments_from_sessions(sessions or [])

    corners_meta = (
        ("lf", "Left Front", priors.front_motion_ratio, True),
        ("rf", "Right Front", priors.front_motion_ratio, True),
        ("lr", "Left Rear", priors.rear_motion_ratio, False),
        ("rr", "Right Rear", priors.rear_motion_ratio, False),
    )

    corner_rows: list[dict[str, Any]] = []
    for key, label, mr, is_front in corners_meta:
        collar = getattr(setup, f"{key}_collar_mm", None)
        static_rh = getattr(setup, f"{key}_rh_mm", None)
        spring_n_mm = getattr(setup, f"{key}_spring_n_mm", None)
        cw_n = getattr(setup, f"{key}_corner_weight_n", None)
        static_camber = v2.get(f"{key}_camber_deg")

        hs_avg_rh = lap.get(f"hs_avg_{key}_mm") if lap else None
        min_rh = lap.get(f"min_{key}_mm") if lap else None

        shock_series = (profile or {}).get(f"{key}_shock_comp_mm")
        max_shock_comp_mm = round(float(max(shock_series)), 2) if shock_series else None
        mean_shock_comp_mm = round(float(sum(shock_series) / len(shock_series)), 2) if shock_series else None

        if max_shock_comp_mm is None and static_rh is not None and min_rh is not None:
            max_shock_comp_mm = round(max(0.0, (float(static_rh) - float(min_rh)) * mr), 2)

        static_spring_comp_mm: float | None = None
        if cw_n is not None and spring_n_mm is not None and spring_n_mm > 0 and mr > 0:
            static_spring_comp_mm = round((float(cw_n) / mr) / float(spring_n_mm), 1)

        peak_wheel_travel_mm = round(max_shock_comp_mm / max(mr, 1e-3), 2) if max_shock_comp_mm is not None else None
        camber_rate = _FRONT_CAMBER_GAIN_DEG_PER_IN if is_front else _REAR_CAMBER_GAIN_DEG_PER_IN
        camber_gain_deg: float | None = None
        dynamic_camber_deg: float | None = None
        if peak_wheel_travel_mm is not None:
            camber_gain_deg = round((peak_wheel_travel_mm / _MM_PER_INCH) * camber_rate, 2)
            if static_camber is not None:
                dynamic_camber_deg = round(float(static_camber) + camber_gain_deg, 2)

        corner_rows.append(
            {
                "corner": key,
                "label": label,
                "collar_mm": collar,
                "static_rh_mm": static_rh,
                "static_rh_is_estimated": (key == "lr" and not bool(v2.get("lr_static_rh_reported", True))),
                "rub_block_offset_applied_mm": priors.lr_rh_sensor_offset_mm if key == "lr" else 0.0,
                "hs_avg_rh_mm": hs_avg_rh,
                "min_rh_mm": min_rh,
                "spring_n_mm": spring_n_mm,
                "corner_weight_n": cw_n,
                "static_spring_comp_mm": static_spring_comp_mm,
                "mean_shock_comp_mm": mean_shock_comp_mm,
                "max_shock_comp_mm": max_shock_comp_mm,
                "peak_wheel_travel_mm": peak_wheel_travel_mm,
                "static_camber_deg": static_camber,
                "camber_gain_at_peak_deg": camber_gain_deg,
                "est_dynamic_camber_deg": dynamic_camber_deg,
            }
        )

    return {
        "discipline": priors.discipline,
        "track_profile": track_profile,
        "static_garage": {
            "lf_rh_mm": setup.lf_rh_mm,
            "rf_rh_mm": setup.rf_rh_mm,
            "lr_rh_mm": setup.lr_rh_mm,
            "rr_rh_mm": setup.rr_rh_mm,
            "lr_static_rh_is_estimated": not bool(v2.get("lr_static_rh_reported", True)),
            "cross_weight_pct": setup.cross_weight_pct,
            "nose_weight_pct": setup.nose_weight_pct,
            "front_arb_attached": setup.front_arb_attached,
            "rear_arb_attached": setup.rear_arb_attached,
        },
        "corners": corner_rows,
        "collar_coupling_model": collar_model,
        "inferred_increments": increments,
        "shock_analysis": shock_analysis,
    }
