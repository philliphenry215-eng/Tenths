"""Car-Wide 4-Corner Digital Twin, Engineering Simulator & A/B Setup Debrief.

Learns static chassis geometry (ride heights, cross weight) and dynamic on-track behavior
(high-speed ride heights, minimum ground clearance, dynamic camber, balance, aero trade-offs,
and tire O-M-I response) across ALL recorded runs for a car — even across different tracks —
using coupled 4-corner physics features + fast closed-form analytic LOO Universal Kriging.
"""

from __future__ import annotations

import math
import re
from typing import Any

import numpy as np
from pydantic import BaseModel, Field
from scipy.linalg import inv as scipy_inv, solve

from app.cars import get_car_adapter
from app.db.database import (
    get_car_tech_rules,
    get_db_path,
    get_lap_with_profile,
    get_session,
    get_session_laps,
    list_sessions_with_raw_setup,
)
from app.physics.aero_forces import estimate_measured_aero_from_lap, extract_weather_from_session
from app.physics.doe_optimizer import (
    _OUTPUT_LABELS,
    _apply_knob_tech_limits,
    _extract_static_outputs,
    _parse_numeric_and_unit,
    _session_knob_values,
    evaluate_tech_compliance,
    extract_numeric_garage_knobs,
    infer_knob_specs_from_sessions,
)
from app.physics.mechanical_balance import compute_axle_roll_stiffness, compute_baseline_understeer_deg, segment_corner_phases
from app.physics.nextgen_chassis import (
    _FRONT_CAMBER_GAIN_DEG_PER_IN,
    _REAR_CAMBER_GAIN_DEG_PER_IN,
    classify_track_type,
)
from app.physics.shock_analyzer import compute_lap_shock_histograms_from_profile
from app.services.ibt_inspector import _detect_lap_corner_segments

_CORNERS: tuple[tuple[str, str, str], ...] = (
    ("lf", "LeftFront", "Left Front"),
    ("rf", "RightFront", "Right Front"),
    ("lr", "LeftRear", "Left Rear"),
    ("rr", "RightRear", "Right Rear"),
)
_FLOAT_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")

# In-memory cache: (db_path_str, car_path, session_count, max_session_id) -> fitted twin dict
_TWIN_CACHE: dict[tuple[str, str, int, int], dict[str, Any]] = {}
_STATIC_GP_CACHE: dict[tuple[int, str, str], dict[str, Any]] = {}


class EngineeringSimulateRequest(BaseModel):
    """Inputs for simulating a target garage setup in the 4-Corner Setup Designer."""

    car_path: str
    baseline_session_id: int
    target_knobs: dict[str, float] = Field(default_factory=dict)
    target_speed_mps: float | None = None
    lap_number: int | None = None


def _parse_temp_omi_c(raw: Any) -> list[float] | None:
    """Parse iRacing LastTempsOMI string (e.g. '82C, 86C, 90C' or F) into [O, M, I] in °C."""
    if not raw:
        return None
    s = str(raw)
    nums = [float(x) for x in _FLOAT_RE.findall(s)]
    if len(nums) < 3:
        return None
    vals = nums[:3]
    is_f = ("F" in s.upper()) and ("C" not in s.upper())
    if is_f:
        vals = [(v - 32.0) * 5.0 / 9.0 for v in vals]
    return [round(float(v), 1) for v in vals]


def _extract_cross_weight_enhanced(raw_setup: dict[str, Any] | None) -> dict[str, float]:
    """Extract static outputs with fallback corner-weight / InCarAdjustments Cross Weight."""
    out = _extract_static_outputs(raw_setup)
    if not isinstance(raw_setup, dict):
        return out
    if "cross_weight_pct" not in out:
        for path in (("InCarAdjustments", "CrossWeight"), ("Chassis", "Rear", "CrossWeight")):
            cur: Any = raw_setup
            for seg in path:
                cur = cur.get(seg) if isinstance(cur, dict) else None
            parsed = _parse_numeric_and_unit("CrossWeight", cur)
            if parsed is not None:
                out["cross_weight_pct"] = round(float(parsed[0]), 3)
                break
    if "cross_weight_pct" not in out:
        cw_vals: dict[str, float] = {}
        chassis = raw_setup.get("Chassis") or {}
        for short, sec, _ in _CORNERS:
            block = chassis.get(sec) if isinstance(chassis, dict) else None
            parsed = _parse_numeric_and_unit("CornerWeight", (block or {}).get("CornerWeight"))
            if parsed is not None:
                cw_vals[short] = float(parsed[0])
        if len(cw_vals) == 4:
            tot = sum(cw_vals.values())
            if tot > 100.0:
                out["cross_weight_pct"] = round(100.0 * (cw_vals["rf"] + cw_vals["lr"]) / tot, 3)
    return out


def _knob_zone(key: str) -> str:
    """Assign a setup knob key to a 4-corner blueprint zone."""
    parts = key.split(".")
    sec = parts[1].lower() if len(parts) >= 2 else key.lower()
    if "leftfront" in sec:
        return "left_front"
    if "rightfront" in sec:
        return "right_front"
    if "leftrear" in sec:
        return "left_rear"
    if "rightrear" in sec:
        return "right_rear"
    if "front" in sec or "splitter" in sec or "nose" in sec:
        return "front"
    if "rear" in sec or "wing" in sec:
        return "rear"
    if any(tok in sec for tok in ("incar", "gear", "diff", "brake", "steering", "fuel")):
        return "center"
    return "other"


def _decorate_knob_specs(specs: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Attach car zone tag & coaching hints cleanly to each inferred knob spec."""
    out: dict[str, dict[str, Any]] = {}
    for k, sp in specs.items():
        item = dict(sp)
        item["zone"] = _knob_zone(k)
        out[k] = item
    return out


def _trend_features(Xn: np.ndarray, mode: str) -> np.ndarray:
    """Design matrix for linear ridge mean function in Universal Kriging."""
    n = Xn.shape[0]
    if mode == "linear":
        return np.column_stack([np.ones(n), Xn])
    return np.ones((n, 1), dtype=float)


def _fit_analytic_gp(
    X_raw: np.ndarray,
    y: np.ndarray,
) -> dict[str, Any] | None:
    """Fit Universal Kriging surrogate using exact closed-form analytic LOO CV (O(n^3) per grid step)."""
    n, d = X_raw.shape
    if n < 6 or d == 0:
        return None
    mu_x = np.mean(X_raw, axis=0)
    std_x = np.std(X_raw, axis=0)
    active = std_x > 1e-8
    if not np.any(active):
        return None

    Xa = X_raw[:, active]
    mu_a = mu_x[active]
    std_a = std_x[active]
    Xn = (Xa - mu_a) / std_a
    da = Xa.shape[1]

    y_arr = np.asarray(y, dtype=float)
    mu_y = float(np.mean(y_arr))
    ss_tot = float(np.sum((y_arr - mu_y) ** 2))
    if ss_tot < 1e-10:
        return {
            "active_mask": active,
            "mu_x": mu_a,
            "std_x": std_a,
            "corr_w": np.ones(da, dtype=float),
            "Xn": Xn,
            "P_tr": np.ones((n, 1)),
            "w": np.array([mu_y]),
            "alpha": np.zeros(n),
            "K_inv": np.eye(n),
            "mode": "const",
            "ell": 2.0,
            "sn2": 0.01,
            "sigma2": 1e-6,
            "loo_rmse": 0.0,
            "loo_r2": 1.0,
            "n": n,
        }

    # Feature-relevance weights suppress unrelated knobs when sample count is moderate
    y_centered = y_arr - mu_y
    y_norm = max(float(np.sqrt(ss_tot)), 1e-8)
    corr_list: list[float] = []
    for j in range(da):
        col = Xn[:, j]
        c_norm = float(np.linalg.norm(col))
        r_j = abs(float(col @ y_centered) / (c_norm * y_norm)) if c_norm > 1e-8 else 0.0
        corr_list.append(max(0.15, min(1.0, r_j * 1.4)))
    corr_w = np.asarray(corr_list, dtype=float)
    Xw = Xn * corr_w[None, :]
    d2 = np.sum((Xw[:, None, :] - Xw[None, :, :]) ** 2, axis=-1)

    # Precompute kernel inverses once per (ell, sn2) using fast scipy.linalg.inv
    eye_n = np.eye(n, dtype=float)
    k_inv_grid: list[tuple[float, float, np.ndarray, np.ndarray]] = []
    for ell in (0.8, 1.3, 2.1, 3.2, 4.5):
        K_base = np.exp(-0.5 * d2 / (ell ** 2))
        for sn2 in (0.002, 0.01, 0.05, 0.2):
            try:
                K_inv = scipy_inv(K_base + (sn2 + 1e-6) * eye_n, check_finite=False)
                diag = np.maximum(np.diag(K_inv), 1e-8)
                k_inv_grid.append((ell, sn2, K_inv, diag))
            except Exception:
                continue

    modes = ["const", "linear"] if n >= 8 else ["const"]
    best: dict[str, Any] | None = None
    best_rmse = float("inf")

    for mode in modes:
        P = _trend_features(Xn, mode)
        p_dim = P.shape[1]
        lam_choices = (0.0,) if mode == "const" else (0.002, 0.05, 0.4, 2.0)
        for lam_t in lam_choices:
            reg = np.diag([0.0] + [lam_t] * (p_dim - 1)) if p_dim > 1 else np.zeros((1, 1))
            try:
                w = np.asarray(solve(P.T @ P + reg, P.T @ y_arr, assume_a="pos"), dtype=float)
            except Exception:
                w = np.linalg.pinv(P.T @ P + reg) @ (P.T @ y_arr)
            r = y_arr - P @ w
            r_var = max(float(np.var(r)), 1e-9)

            for ell, sn2, K_inv, diag in k_inv_grid:
                alpha = K_inv @ r
                # Closed-form analytic LOO error on residual
                loo_err = alpha / diag
                rmse = float(np.sqrt(np.mean(loo_err ** 2)))
                if rmse < best_rmse:
                    best_rmse = rmse
                    loo_r2 = 1.0 - float(np.sum(loo_err ** 2)) / ss_tot
                    sigma2 = max(r_var, rmse ** 2, 1e-6)
                    best = {
                        "active_mask": active,
                        "mu_x": mu_a,
                        "std_x": std_a,
                        "corr_w": corr_w,
                        "Xn": Xw,
                        "P_tr": P,
                        "w": w,
                        "alpha": alpha,
                        "K_inv": K_inv,
                        "mode": mode,
                        "ell": ell,
                        "sn2": sn2,
                        "sigma2": sigma2,
                        "loo_rmse": round(rmse, 4),
                        "loo_r2": round(max(-1.0, min(0.9999, loo_r2)), 4),
                        "n": n,
                    }
    return best


def _predict_analytic_gp(model: dict[str, Any], x_raw: np.ndarray) -> tuple[float, float]:
    """Predict posterior mean and uncertainty std for one feature vector."""
    xa = np.asarray(x_raw, dtype=float)[model["active_mask"]]
    xn = (xa - model["mu_x"]) / model["std_x"]
    P_c = np.concatenate([[1.0], xn]) if model["mode"] == "linear" else np.array([1.0])
    mean_trend = float(P_c @ model["w"])

    xw = xn * model["corr_w"]
    d2_c = np.sum((model["Xn"] - xw[None, :]) ** 2, axis=-1)
    k_c = np.exp(-0.5 * d2_c / (model["ell"] ** 2))
    pred = mean_trend + float(k_c @ model["alpha"])
    var_red = float(k_c @ model["K_inv"] @ k_c)
    std = math.sqrt(max(float(model["sigma2"]) * max(1e-6, 1.0 - var_red), 1e-8))
    return pred, std


def _build_coupled_feature_vector(
    kv: dict[str, float],
    feature_keys: list[str],
    medians: dict[str, float],
    has_collar_springs: bool,
    speed_mps: float | None = None,
    include_speed: bool = False,
) -> np.ndarray:
    """Build physics-coupled 4-corner feature vector for static or dynamic GP."""
    vals: list[float] = []

    def g(k: str) -> float:
        return float(kv.get(k, medians.get(k, 0.0)))

    if has_collar_springs:
        c_lf = g("Chassis.LeftFront.ShockCollarOffset")
        c_rf = g("Chassis.RightFront.ShockCollarOffset")
        c_lr = g("Chassis.LeftRear.ShockCollarOffset")
        c_rr = g("Chassis.RightRear.ShockCollarOffset")
        s_lf = max(20.0, g("Chassis.LeftFront.SpringRate"))
        s_rf = max(20.0, g("Chassis.RightFront.SpringRate"))
        s_lr = max(20.0, g("Chassis.LeftRear.SpringRate"))
        s_rr = max(20.0, g("Chassis.RightRear.SpringRate"))
        vals.extend([
            c_lf, c_rf, c_lr, c_rr,
            1000.0 / s_lf, 1000.0 / s_rf, 1000.0 / s_lr, 1000.0 / s_rr,
            (c_lf - c_rf - c_lr + c_rr),  # Diagonal wedge collar twist
            (s_lf + s_rr) - (s_rf + s_lr),  # Diagonal stiffness wedge coupling
            0.5 * (s_lf + s_rf),
            0.5 * (s_lr + s_rr),
        ])

    for fk in feature_keys:
        if has_collar_springs and (fk.endswith(".ShockCollarOffset") or fk.endswith(".SpringRate")):
            continue
        vals.append(g(fk))

    if include_speed:
        spd = float(speed_mps if speed_mps is not None else medians.get("__speed_mps__", 75.0))
        vals.append((spd ** 2) / 1000.0)
        vals.append(spd)

    return np.asarray(vals, dtype=float)


def fit_car_digital_twin(
    car_path: str,
    all_sessions: list[dict[str, Any]] | None = None,
    db_path: Any = None,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Train (or fetch cached) 4-corner Car-Wide Digital Twin across all sessions for a car."""
    resolved_db = str(get_db_path(db_path))
    sessions = (
        list(all_sessions)
        if all_sessions is not None
        else list_sessions_with_raw_setup(car_path, db_path=resolved_db)
    )
    max_id = max((int(s["id"]) for s in sessions), default=0)
    cache_key = (resolved_db, car_path, len(sessions), max_id)
    if use_cache and cache_key in _TWIN_CACHE:
        return _TWIN_CACHE[cache_key]

    knob_specs = _decorate_knob_specs(infer_knob_specs_from_sessions(sessions))
    kv_list: list[dict[str, float]] = []
    static_list: list[dict[str, float]] = []
    for s in sessions:
        kv_list.append(_session_knob_values(s))
        static_list.append(_extract_cross_weight_enhanced(s.get("raw_car_setup")))

    collar_keys = (
        "Chassis.LeftFront.ShockCollarOffset",
        "Chassis.RightFront.ShockCollarOffset",
        "Chassis.LeftRear.ShockCollarOffset",
        "Chassis.RightRear.ShockCollarOffset",
        "Chassis.LeftFront.SpringRate",
        "Chassis.RightFront.SpringRate",
        "Chassis.LeftRear.SpringRate",
        "Chassis.RightRear.SpringRate",
    )
    collar_cov = sum(1 for kv in kv_list if all(k in kv for k in collar_keys))
    has_collar_springs = len(kv_list) >= 6 and collar_cov >= max(6, int(0.5 * len(kv_list)))

    # Rank informative numeric chassis/aero/tire features for coupling
    candidate_keys = list(knob_specs.keys())
    selected_feature_keys: list[str] = []
    medians: dict[str, float] = {}
    speeds = [float(s["best_lap_max_speed_mps"]) for s in sessions if s.get("best_lap_max_speed_mps") is not None]
    medians["__speed_mps__"] = float(np.median(speeds)) if speeds else 75.0

    for k in candidate_keys:
        vals = [kv[k] for kv in kv_list if k in kv]
        if len(vals) >= max(4, int(0.5 * len(sessions))):
            medians[k] = float(np.median(vals))
            if float(np.std(vals)) > 1e-6:
                selected_feature_keys.append(k)

    # Cap extra feature count proportionally to sample count to avoid overfitting small histories
    max_extra = max(6, min(26, max(1, len(sessions) // 4)))
    selected_feature_keys.sort(key=lambda k: -float((knob_specs.get(k) or {}).get("priority_score", 0)))
    feature_keys = selected_feature_keys[:max_extra]

    static_metrics = ("lf_rh_mm", "rf_rh_mm", "lr_rh_mm", "rr_rh_mm", "cross_weight_pct")
    dynamic_metrics = (
        "hs_avg_lf_mm", "hs_avg_rf_mm", "hs_avg_lr_mm", "hs_avg_rr_mm", "hs_avg_cfsr_mm",
        "min_lf_mm", "min_rf_mm", "min_lr_mm", "min_rr_mm", "min_cfsr_mm",
    )

    static_models: dict[str, dict[str, Any]] = {}
    dynamic_models: dict[str, dict[str, Any]] = {}
    accuracy: dict[str, dict[str, Any]] = {}

    # Fit static geometry GP models
    for m in static_metrics:
        rows_x: list[np.ndarray] = []
        rows_y: list[float] = []
        for idx, s in enumerate(sessions):
            if m not in static_list[idx]:
                continue
            kv = kv_list[idx]
            if has_collar_springs and not all(k in kv for k in collar_keys):
                continue
            rows_x.append(_build_coupled_feature_vector(kv, feature_keys, medians, has_collar_springs, include_speed=False))
            rows_y.append(float(static_list[idx][m]))
        if len(rows_x) >= 6:
            gp = _fit_analytic_gp(np.vstack(rows_x), np.asarray(rows_y, dtype=float))
            if gp is not None:
                static_models[m] = gp
                accuracy[m] = {
                    "n": gp["n"],
                    "loo_r2": gp["loo_r2"],
                    "loo_rmse": gp["loo_rmse"],
                    "unit": "%" if "pct" in m else "mm",
                    "group": "static",
                }

    # Fit cross-track dynamic ride height GP models (conditioned on setup + speed regime)
    for m in dynamic_metrics:
        rows_x = []
        rows_y = []
        for idx, s in enumerate(sessions):
            y_val = s.get(m)
            spd = s.get("best_lap_max_speed_mps")
            if y_val is None or spd is None:
                continue
            kv = kv_list[idx]
            if has_collar_springs and not all(k in kv for k in collar_keys):
                continue
            rows_x.append(
                _build_coupled_feature_vector(
                    kv,
                    feature_keys,
                    medians,
                    has_collar_springs,
                    speed_mps=float(spd),
                    include_speed=True,
                )
            )
            rows_y.append(float(y_val))
        if len(rows_x) >= 8:
            gp = _fit_analytic_gp(np.vstack(rows_x), np.asarray(rows_y, dtype=float))
            if gp is not None:
                dynamic_models[m] = gp
                accuracy[m] = {
                    "n": gp["n"],
                    "loo_r2": gp["loo_r2"],
                    "loo_rmse": gp["loo_rmse"],
                    "unit": "mm",
                    "group": "dynamic_min" if m.startswith("min_") else "dynamic_hs",
                }

    # Aggregate track coverage stats
    by_track: dict[str, dict[str, Any]] = {}
    for s in sessions:
        t_name = str(s.get("track_name") or "")
        rec = by_track.setdefault(
            t_name,
            {
                "track_name": t_name,
                "track_display_name": s.get("track_display_name") or t_name,
                "track_length_km": s.get("track_length_km"),
                "run_count": 0,
                "dynamic_count": 0,
                "best_lap_time_sec": None,
                "max_speed_mps": None,
            },
        )
        rec["run_count"] += 1
        if s.get("hs_avg_lf_mm") is not None:
            rec["dynamic_count"] += 1
        lt = s.get("best_clean_lap_time_sec")
        if lt is not None and (rec["best_lap_time_sec"] is None or float(lt) < float(rec["best_lap_time_sec"])):
            rec["best_lap_time_sec"] = round(float(lt), 3)
        spd = s.get("best_lap_max_speed_mps")
        if spd is not None and (rec["max_speed_mps"] is None or float(spd) > float(rec["max_speed_mps"])):
            rec["max_speed_mps"] = round(float(spd), 2)

    twin = {
        "car_path": car_path,
        "session_count": len(sessions),
        "dynamic_session_count": sum(1 for s in sessions if s.get("hs_avg_lf_mm") is not None),
        "track_count": len(by_track),
        "tracks": sorted(by_track.values(), key=lambda r: (-int(r["run_count"]), str(r["track_display_name"]))),
        "has_collar_springs": has_collar_springs,
        "feature_keys": feature_keys,
        "medians": medians,
        "knob_specs": knob_specs,
        "static_models": static_models,
        "dynamic_models": dynamic_models,
        "model_accuracy": accuracy,
    }
    if use_cache:
        _TWIN_CACHE[cache_key] = twin
    return twin


def fit_static_gp_bundle(all_sessions: list[dict[str, Any]]) -> dict[str, Any]:
    """Fit Car-Wide coupled static GP predictors (used by DOE & Designer)."""
    if len(all_sessions) < 8:
        return {}
    import hashlib

    sig = hashlib.blake2b(
        repr(
            [
                (
                    s.get("id"),
                    s.get("file_name"),
                    s.get("imported_at"),
                    s.get("best_clean_lap_time_sec"),
                )
                for s in all_sessions
            ]
        ).encode("utf-8"),
        digest_size=8,
    ).hexdigest()
    car_key = str(all_sessions[0].get("car_path") or "")
    cache_key = (len(all_sessions), car_key, sig)
    if cache_key in _STATIC_GP_CACHE:
        return _STATIC_GP_CACHE[cache_key]
    specs = infer_knob_specs_from_sessions(all_sessions)
    kv_list = [_session_knob_values(s) for s in all_sessions]
    st_list = [_extract_cross_weight_enhanced(s.get("raw_car_setup")) for s in all_sessions]

    collar_keys = (
        "Chassis.LeftFront.ShockCollarOffset",
        "Chassis.RightFront.ShockCollarOffset",
        "Chassis.LeftRear.ShockCollarOffset",
        "Chassis.RightRear.ShockCollarOffset",
        "Chassis.LeftFront.SpringRate",
        "Chassis.RightFront.SpringRate",
        "Chassis.LeftRear.SpringRate",
        "Chassis.RightRear.SpringRate",
    )
    has_cs = sum(1 for kv in kv_list if all(k in kv for k in collar_keys)) >= max(6, int(0.5 * len(kv_list)))
    medians: dict[str, float] = {}
    cand: list[str] = []
    for k in specs:
        vals = [kv[k] for kv in kv_list if k in kv]
        if len(vals) >= max(4, int(0.5 * len(all_sessions))):
            medians[k] = float(np.median(vals))
            if float(np.std(vals)) > 1e-6:
                cand.append(k)
    cand.sort(key=lambda k: -float((specs.get(k) or {}).get("priority_score", 0)))
    feature_keys = cand[: max(6, min(24, max(1, len(all_sessions) // 4)))]

    models: dict[str, dict[str, Any]] = {}
    for m in ("lf_rh_mm", "rf_rh_mm", "lr_rh_mm", "rr_rh_mm", "cross_weight_pct"):
        rx: list[np.ndarray] = []
        ry: list[float] = []
        for idx in range(len(all_sessions)):
            if m not in st_list[idx]:
                continue
            kv = kv_list[idx]
            if has_cs and not all(k in kv for k in collar_keys):
                continue
            rx.append(_build_coupled_feature_vector(kv, feature_keys, medians, has_cs, include_speed=False))
            ry.append(float(st_list[idx][m]))
        if len(rx) >= 8:
            gp = _fit_analytic_gp(np.vstack(rx), np.asarray(ry, dtype=float))
            if gp is not None:
                models[m] = gp

    bundle = {
        "has_collar_springs": has_cs,
        "feature_keys": feature_keys,
        "medians": medians,
        "models": models,
    }
    if len(_STATIC_GP_CACHE) > 24:
        _STATIC_GP_CACHE.clear()
    _STATIC_GP_CACHE[cache_key] = bundle
    return bundle


def predict_twin_static_bundle(
    twin: dict[str, Any],
    target_kv: dict[str, float],
    base_kv: dict[str, float],
    base_static: dict[str, float],
) -> tuple[dict[str, float], dict[str, float]]:
    """Delta-anchored Car-Wide Twin prediction for static ride heights & cross weight."""
    out = dict(base_static)
    stds: dict[str, float] = {}
    # Direct RH knobs when explicitly present (e.g., GT3 cars)
    for k, m in (
        ("Chassis.LeftFront.RideHeight", "lf_rh_mm"),
        ("Chassis.RightFront.RideHeight", "rf_rh_mm"),
        ("Chassis.LeftRear.RideHeight", "lr_rh_mm"),
        ("Chassis.RightRear.RideHeight", "rr_rh_mm"),
    ):
        if k in target_kv:
            out[m] = round(float(target_kv[k]), 2)

    static_models: dict[str, dict[str, Any]] = (twin.get("static_models") or twin.get("models") or {})
    if not static_models:
        return out, stds

    fk = twin["feature_keys"]
    med = twin["medians"]
    has_cs = bool(twin["has_collar_springs"])
    x_base = _build_coupled_feature_vector(base_kv, fk, med, has_cs, include_speed=False)
    x_targ = _build_coupled_feature_vector(target_kv, fk, med, has_cs, include_speed=False)

    for m, gp in static_models.items():
        # Prefer direct RideHeight knob when no collars exist
        if not has_cs and m != "cross_weight_pct" and any(k.endswith(".RideHeight") for k in target_kv):
            continue
        if m not in base_static:
            continue
        p_b, _ = _predict_analytic_gp(gp, x_base)
        p_t, s_t = _predict_analytic_gp(gp, x_targ)
        out[m] = round(float(base_static[m]) + (p_t - p_b), 2)
        stds[m] = round(float(gp.get("loo_rmse") or s_t), 2)

    return out, stds


def get_car_twin_summary(
    car_path: str,
    track_name: str | None = None,
    baseline_session_id: int | None = None,
    db_path: Any = None,
) -> dict[str, Any]:
    """Return full Engineering & DOE workspace state for a car (+ optional track & baseline)."""
    resolved_db = get_db_path(db_path)
    sessions = list_sessions_with_raw_setup(car_path, db_path=resolved_db)
    if not sessions:
        return {
            "car_path": car_path,
            "car_name": car_path,
            "discipline": "gt3",
            "total_runs": 0,
            "dynamic_runs": 0,
            "track_count": 0,
            "tracks": [],
            "similar_tracks": [],
            "model_accuracy": {},
            "sessions": [],
            "baseline_session_id": None,
            "baseline_setup_name": None,
            "baseline_knobs": {},
            "knob_specs": {},
            "tech_rules": get_car_tech_rules(car_path, track_name=track_name, db_path=resolved_db),
        }

    twin = fit_car_digital_twin(car_path, all_sessions=sessions, db_path=resolved_db)
    adapter = get_car_adapter(car_path)
    tech_rules = get_car_tech_rules(car_path, track_name=track_name, db_path=resolved_db)
    knob_specs = _decorate_knob_specs(_apply_knob_tech_limits(twin["knob_specs"], tech_rules))

    track_sessions = [s for s in sessions if not track_name or s.get("track_name") == track_name]
    if not track_sessions:
        track_sessions = list(sessions)

    # Pick baseline session (explicit > newest clean run on track)
    chosen = None
    if baseline_session_id is not None:
        chosen = next((s for s in sessions if int(s["id"]) == int(baseline_session_id)), None)
    if chosen is None:
        track_sorted = sorted(
            track_sessions,
            key=lambda s: (
                0 if s.get("best_clean_lap_time_sec") is not None else 1,
                -(int(s["id"])),
            ),
        )
        chosen = track_sorted[0]

    chosen_kv = _session_knob_values(chosen)

    # Rank similar tracks in car history by speed & track length proximity
    sel_track_rec = next((t for t in twin["tracks"] if t["track_name"] == (track_name or chosen.get("track_name"))), None)
    similar_tracks: list[dict[str, Any]] = []
    if sel_track_rec is not None:
        ref_spd = float(sel_track_rec.get("max_speed_mps") or 75.0)
        ref_len = float(sel_track_rec.get("track_length_km") or 2.4)
        for tr in twin["tracks"]:
            if tr["track_name"] == sel_track_rec["track_name"]:
                continue
            sp = float(tr.get("max_speed_mps") or ref_spd)
            ln = float(tr.get("track_length_km") or ref_len)
            dist = abs(sp - ref_spd) / 18.0 + abs(ln - ref_len) / 1.5
            sim = round(max(10.0, 100.0 * math.exp(-0.55 * dist)), 1)
            similar_tracks.append({**tr, "similarity_pct": sim})
        similar_tracks.sort(key=lambda t: (-float(t["similarity_pct"]), -int(t["run_count"])))

    session_items: list[dict[str, Any]] = []
    for s in reversed(sessions):  # Newest first for dropdowns
        st_out = _extract_cross_weight_enhanced(s.get("raw_car_setup"))
        session_items.append({
            "id": int(s["id"]),
            "file_name": s.get("file_name"),
            "setup_name": s.get("setup_name"),
            "recorded_at": s.get("recorded_at"),
            "imported_at": s.get("imported_at"),
            "track_name": s.get("track_name"),
            "track_display_name": s.get("track_display_name"),
            "track_length_km": s.get("track_length_km"),
            "track_temp_c": s.get("track_temp_c"),
            "best_clean_lap_number": s.get("best_clean_lap_number"),
            "best_clean_lap_time_sec": s.get("best_clean_lap_time_sec"),
            "best_lap_max_speed_mps": s.get("best_lap_max_speed_mps"),
            "best_lap_min_speed_mps": s.get("best_lap_min_speed_mps"),
            "clean_lap_count": s.get("clean_lap_count"),
            "is_starred": bool(s.get("is_starred")),
            "static_outputs": st_out,
            "hs_avg_lf_mm": s.get("hs_avg_lf_mm"),
            "hs_avg_rf_mm": s.get("hs_avg_rf_mm"),
            "hs_avg_lr_mm": s.get("hs_avg_lr_mm"),
            "hs_avg_rr_mm": s.get("hs_avg_rr_mm"),
            "min_lf_mm": s.get("min_lf_mm"),
            "min_rf_mm": s.get("min_rf_mm"),
            "min_lr_mm": s.get("min_lr_mm"),
            "min_rr_mm": s.get("min_rr_mm"),
        })

    return {
        "car_path": car_path,
        "car_name": chosen.get("car_name") or adapter.display_name,
        "discipline": adapter.priors.discipline,
        "total_runs": twin["session_count"],
        "dynamic_runs": twin["dynamic_session_count"],
        "track_count": twin["track_count"],
        "tracks": twin["tracks"],
        "similar_tracks": similar_tracks[:6],
        "model_accuracy": twin["model_accuracy"],
        "sessions": session_items,
        "baseline_session_id": int(chosen["id"]),
        "baseline_setup_name": chosen.get("setup_name") or chosen.get("file_name"),
        "baseline_knobs": chosen_kv,
        "knob_specs": knob_specs,
        "tech_rules": tech_rules,
    }


def _apply_knob_map_to_canonical(
    base_canon: Any,
    target_kv: dict[str, float],
    base_kv: dict[str, float],
    pred_static: dict[str, float],
) -> Any:
    """Create a modified CanonicalGT3Setup copy reflecting edited garage knobs."""
    mod = base_canon.model_copy(deep=True)
    # Apply direct knob mappings where changed
    direct_map = {
        "Chassis.LeftFront.SpringRate": "lf_spring_n_mm",
        "Chassis.RightFront.SpringRate": "rf_spring_n_mm",
        "Chassis.LeftRear.SpringRate": "lr_spring_n_mm",
        "Chassis.RightRear.SpringRate": "rr_spring_n_mm",
        "Chassis.LeftFront.ShockCollarOffset": "lf_collar_mm",
        "Chassis.RightFront.ShockCollarOffset": "rf_collar_mm",
        "Chassis.LeftRear.ShockCollarOffset": "lr_collar_mm",
        "Chassis.RightRear.ShockCollarOffset": "rr_collar_mm",
        "Chassis.FrontArb.ArbArm": "front_arb_blades",
        "Chassis.RearArb.ArbArm": "rear_arb_blades",
        "Chassis.Front.ArbBlades": "front_arb_blades",
        "Chassis.Rear.ArbBlades": "rear_arb_blades",
        "Chassis.Front.BumpRubberGap": "front_bump_gap_mm",
        "Chassis.Rear.BumpRubberGap": "rear_bump_gap_mm",
        "Chassis.Front.DiffPreload": "diff_preload_nm",
        "Chassis.Rear.DiffPreload": "diff_preload_nm",
        "TiresAero.AeroSettings.RearWingAngle": "rear_wing_deg",
        "Chassis.Front.FrontBrakeBias": "effective_brake_bias_pct",
        "InCarAdjustments.BrakePressureBias": "effective_brake_bias_pct",
    }
    for kv_key, field_name in direct_map.items():
        if kv_key in target_kv and hasattr(mod, field_name):
            setattr(mod, field_name, float(target_kv[kv_key]))
    if "Chassis.FrontArb.Attach" in target_kv:
        mod.front_arb_attached = bool(target_kv["Chassis.FrontArb.Attach"] >= 0.5)
    if "Chassis.RearArb.Attach" in target_kv:
        mod.rear_arb_attached = bool(target_kv["Chassis.RearArb.Attach"] >= 0.5)
    if "lf_rh_mm" in pred_static:
        mod.lf_rh_mm = float(pred_static["lf_rh_mm"])
    if "rf_rh_mm" in pred_static:
        mod.rf_rh_mm = float(pred_static["rf_rh_mm"])
    if "lr_rh_mm" in pred_static:
        mod.lr_rh_mm = float(pred_static["lr_rh_mm"])
    if "rr_rh_mm" in pred_static:
        mod.rr_rh_mm = float(pred_static["rr_rh_mm"])
    if "cross_weight_pct" in pred_static:
        mod.cross_weight_pct = float(pred_static["cross_weight_pct"])
    mod.front_rh_mm = round(0.5 * (mod.lf_rh_mm + mod.rf_rh_mm), 2)
    mod.rear_rh_mm = round(0.5 * (mod.lr_rh_mm + mod.rr_rh_mm), 2)
    mod.static_rake_mm = round(mod.rear_rh_mm - mod.front_rh_mm, 2)
    if mod.lf_spring_n_mm is not None and mod.rf_spring_n_mm is not None:
        mod.front_spring_n_mm = round(0.5 * (mod.lf_spring_n_mm + mod.rf_spring_n_mm), 2)
    if mod.lr_spring_n_mm is not None and mod.rr_spring_n_mm is not None:
        mod.rear_spring_n_mm = round(0.5 * (mod.lr_spring_n_mm + mod.rr_spring_n_mm), 2)
    return mod


def _solve_top_speed_mps(power_w: float, cd_a: float, rho: float, c_rr_n: float) -> float:
    """Solve v where power_w / v = 0.5*rho*cd_a*v^2 + c_rr_n (Newton iteration)."""
    v = 75.0
    k = max(0.05, 0.5 * rho * cd_a)
    for _ in range(18):
        f = k * (v ** 3) + c_rr_n * v - power_w
        df = 3.0 * k * (v ** 2) + c_rr_n
        v_next = max(25.0, v - f / max(df, 1.0))
        if abs(v_next - v) < 1e-4:
            return v_next
        v = v_next
    return v


def _extract_session_tire_temps(raw_setup: dict[str, Any] | None) -> dict[str, list[float]]:
    ta = (raw_setup or {}).get("TiresAero") or (raw_setup or {}).get("Tires") or {}
    out: dict[str, list[float]] = {}
    for short, sec, _ in _CORNERS:
        block = ta.get(sec) if isinstance(ta, dict) else None
        if not isinstance(block, dict):
            continue
        vals = _parse_temp_omi_c(block.get("LastTempsOMI") or block.get("LastTempsIMO"))
        if vals:
            out[short] = vals
    return out


def simulate_car_twin_setup(
    req: EngineeringSimulateRequest,
    db_path: Any = None,
    *,
    preloaded_sessions: list[dict[str, Any]] | None = None,
    preloaded_twin: dict[str, Any] | None = None,
    preloaded_tech_rules: dict[str, Any] | None = None,
    preloaded_laps: list[dict[str, Any]] | None = None,
    preloaded_lap_full: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Simulate any garage setup adjustment using the Car-Wide 4-Corner Digital Twin + Physics."""
    resolved_db = get_db_path(db_path)
    sessions = (
        preloaded_sessions
        if preloaded_sessions is not None
        else list_sessions_with_raw_setup(req.car_path, db_path=resolved_db)
    )
    base_sess = next((s for s in sessions if int(s["id"]) == int(req.baseline_session_id)), None)
    if base_sess is None:
        base_sess = get_session(req.baseline_session_id, db_path=resolved_db)
    if base_sess is None:
        raise ValueError(f"Baseline session {req.baseline_session_id} not found.")

    twin = (
        preloaded_twin
        if preloaded_twin is not None
        else fit_car_digital_twin(req.car_path, all_sessions=sessions or [base_sess], db_path=resolved_db)
    )
    adapter = get_car_adapter(req.car_path)
    priors = adapter.priors
    tech_rules = (
        preloaded_tech_rules
        if preloaded_tech_rules is not None
        else get_car_tech_rules(req.car_path, track_name=base_sess.get("track_name"), db_path=resolved_db)
    )
    knob_specs = _decorate_knob_specs(_apply_knob_tech_limits(twin["knob_specs"], tech_rules))

    base_kv = _session_knob_values(base_sess)
    target_kv = dict(base_kv)
    for k, v in (req.target_knobs or {}).items():
        if k in base_kv or k in knob_specs:
            target_kv[k] = float(v)

    base_static = _extract_cross_weight_enhanced(base_sess.get("raw_car_setup"))
    pred_static, static_rmse = predict_twin_static_bundle(twin, target_kv, base_kv, base_static)

    # Supplement static RH prediction with spring/collar physics if twin had sparse coverage
    if not twin["static_models"]:
        for short, sec, _ in _CORNERS:
            m = f"{short}_rh_mm"
            col_k = f"Chassis.{sec}.ShockCollarOffset"
            if col_k in target_kv and col_k in base_kv and m in base_static:
                pred_static[m] = round(base_static[m] - (target_kv[col_k] - base_kv[col_k]) * 1.15, 2)

    # Check tech rules (using twin prediction inside compliance payload)
    comp = evaluate_tech_compliance(
        target_kv=target_kv,
        base_kv=base_kv,
        base_static=base_static,
        static_model={"envelope": {}, "slopes": {}},
        tech_rules=tech_rules,
        specs=knob_specs,
    )
    # Re-evaluate output_limits against our stronger Car-Wide Twin prediction
    eff_out_lims = ((tech_rules or {}).get("effective") or {}).get("output_limits") or {}
    violations = [v for v in comp["violations"] if not v.startswith("Est.")]
    for m, rng in eff_out_lims.items():
        if m not in pred_static or not isinstance(rng, dict):
            continue
        val = float(pred_static[m])
        lbl = _OUTPUT_LABELS.get(m, m)
        unit = "%" if "pct" in m else "mm"
        if rng.get("min") is not None and val < float(rng["min"]) - 1e-3:
            violations.append(f"Est. {lbl} {val:.2f} < min {float(rng['min']):g} {unit}")
        if rng.get("max") is not None and val > float(rng["max"]) + 1e-3:
            violations.append(f"Est. {lbl} {val:.2f} > max {float(rng['max']):g} {unit}")

    # Load baseline lap & telemetry profile for dynamic anchoring + shock histograms + cornering
    lap_num = req.lap_number or base_sess.get("best_clean_lap_number")
    laps = (
        preloaded_laps
        if preloaded_laps is not None
        else get_session_laps(base_sess["id"], db_path=resolved_db)
    )
    lap_row = next((l for l in laps if lap_num is not None and l["lap_number"] == lap_num), None)
    if lap_row is None and laps:
        clean = [l for l in laps if l.get("is_clean")]
        lap_row = min(clean or laps, key=lambda l: float(l.get("duration_sec") or l.get("lap_time_sec") or 9999.0))
    if (
        preloaded_lap_full is not None
        and lap_row is not None
        and preloaded_lap_full.get("lap_number") == lap_row.get("lap_number")
    ):
        lap_full = preloaded_lap_full
    else:
        lap_full = (
            get_lap_with_profile(int(base_sess["id"]), int(lap_row["lap_number"]), db_path=resolved_db)
            if lap_row
            else None
        )
    profile = (lap_full or {}).get("binned_profile") or (lap_full or {}).get("profile") or {}

    base_spd_mps = float(
        req.target_speed_mps
        or base_sess.get("best_lap_max_speed_mps")
        or (lap_row or {}).get("max_speed_mps")
        or twin["medians"].get("__speed_mps__", 75.0)
    )

    # Canonical baseline & modified setups for physics sub-engines
    raw_setup = base_sess.get("raw_car_setup") or {}
    base_canon = adapter.extract_setup(
        raw_setup,
        driver_info=None,
        live_brake_bias_pct=(lap_row or {}).get("live_brake_bias_pct"),
    )
    mod_canon = _apply_knob_map_to_canonical(base_canon, target_kv, base_kv, pred_static)

    # Predict High-Speed Avg & Minimum dynamic ride heights (delta-anchored to baseline lap!)
    dyn_base: dict[str, float] = {}
    dyn_sim: dict[str, float] = {}
    dyn_rmse: dict[str, float] = {}

    dyn_keys = (
        "hs_avg_lf_mm", "hs_avg_rf_mm", "hs_avg_lr_mm", "hs_avg_rr_mm", "hs_avg_cfsr_mm",
        "min_lf_mm", "min_rf_mm", "min_lr_mm", "min_rr_mm", "min_cfsr_mm",
    )
    x_base_dyn = _build_coupled_feature_vector(
        base_kv, twin["feature_keys"], twin["medians"], twin["has_collar_springs"], speed_mps=base_spd_mps, include_speed=True
    )
    x_targ_dyn = _build_coupled_feature_vector(
        target_kv, twin["feature_keys"], twin["medians"], twin["has_collar_springs"], speed_mps=base_spd_mps, include_speed=True
    )
    dynamic_models: dict[str, dict[str, Any]] = twin.get("dynamic_models") or {}

    for dm in dyn_keys:
        actual = base_sess.get(dm)
        if actual is None and lap_row is not None:
            actual = lap_row.get(dm)
        if actual is None:
            # Fallback from static RH if dynamic metric was never logged
            corner = dm.split("_")[-2]  # lf/rf/lr/rr/cfsr
            st_key = f"{'lf' if corner == 'cfsr' else corner}_rh_mm"
            st_base = base_static.get(st_key, getattr(base_canon, "lf_rh_mm", 55.0))
            actual = max(2.0, st_base - (18.0 if dm.startswith("hs_avg_") else 28.0))
        dyn_base[dm] = round(float(actual), 2)

        if dm in dynamic_models:
            p_b, _ = _predict_analytic_gp(dynamic_models[dm], x_base_dyn)
            p_t, s_t = _predict_analytic_gp(dynamic_models[dm], x_targ_dyn)
            dyn_sim[dm] = round(max(0.0, float(actual) + (p_t - p_b)), 2)
            dyn_rmse[dm] = round(float(dynamic_models[dm].get("loo_rmse") or s_t), 2)
        else:
            # Physics spring scaling fallback
            corner = dm.split("_")[-2]
            c_key = "lf" if corner == "cfsr" else corner
            st_key = f"{c_key}_rh_mm"
            d_st = pred_static.get(st_key, 0.0) - base_static.get(st_key, pred_static.get(st_key, 0.0))
            sp_b = float(getattr(base_canon, f"{c_key}_spring_n_mm", None) or base_canon.front_spring_n_mm)
            sp_t = float(getattr(mod_canon, f"{c_key}_spring_n_mm", None) or mod_canon.front_spring_n_mm)
            base_drop = max(0.0, base_static.get(st_key, 55.0) - float(actual))
            drop_sim = base_drop * (sp_b / max(sp_t, 10.0)) ** 0.55
            st_sim = pred_static.get(st_key, base_static.get(st_key, 55.0) + d_st)
            dyn_sim[dm] = round(max(0.0, st_sim - drop_sim), 2)
            dyn_rmse[dm] = 3.5

    # Readout 1: Dynamic Camber & Shock Travel / Bump-Stop Margin per corner
    histograms = compute_lap_shock_histograms_from_profile(profile) if profile else None
    hist_corners = (histograms or {}).get("corners") or {}
    corners_out: dict[str, dict[str, Any]] = {}
    for short, sec, label in _CORNERS:
        st_b = round(float(base_static.get(f"{short}_rh_mm", getattr(base_canon, f"{short}_rh_mm", 55.0))), 2)
        hs_b = dyn_base[f"hs_avg_{short}_mm"]
        hs_s = dyn_sim[f"hs_avg_{short}_mm"]
        if f"{short}_rh_mm" in pred_static:
            st_s = round(float(pred_static[f"{short}_rh_mm"]), 2)
        else:
            col_k = f"Chassis.{sec}.ShockCollarOffset"
            if col_k in target_kv and col_k in base_kv and abs(target_kv[col_k] - base_kv[col_k]) > 1e-4:
                st_s = round(st_b - (target_kv[col_k] - base_kv[col_k]) * 1.1 + (hs_s - hs_b) * 0.25, 2)
            else:
                st_s = round(st_b + (hs_s - hs_b) * 0.4, 2)
        mn_b = dyn_base[f"min_{short}_mm"]
        mn_s = dyn_sim[f"min_{short}_mm"]

        camb_k = f"Chassis.{sec}.Camber"
        camb_b = float(base_kv.get(camb_k, 0.0))
        camb_s = float(target_kv.get(camb_k, camb_b))
        gain_per_in = _FRONT_CAMBER_GAIN_DEG_PER_IN if short in ("lf", "rf") else _REAR_CAMBER_GAIN_DEG_PER_IN
        comp_b_in = max(0.0, st_b - hs_b) / 25.4
        comp_s_in = max(0.0, st_s - hs_s) / 25.4
        dyn_camb_b = round(camb_b + gain_per_in * comp_b_in, 2)
        dyn_camb_s = round(camb_s + gain_per_in * comp_s_in, 2)

        # Bump-stop / travel margin
        mr = priors.front_motion_ratio if short in ("lf", "rf") else priors.rear_motion_ratio
        if priors.has_bump_rubber_gap:
            gap_mm = mod_canon.front_bump_gap_mm if short in ("lf", "rf") else mod_canon.rear_bump_gap_mm
            comp_max_mm = max(0.0, st_s - mn_s)
            margin_mm = round((gap_mm / max(mr, 0.2)) - comp_max_mm, 2)
            margin_label = f"{margin_mm:+.1f} mm to bump stop"
        else:
            crit = priors.critical_splitter_rh_mm if short in ("lf", "rf") else 8.0
            margin_mm = round(mn_s - crit, 2)
            margin_label = f"{margin_mm:.1f} mm above floor"

        h_c = hist_corners.get(short) or {}
        corners_out[short] = {
            "corner": short,
            "label": label,
            "static_rh_base_mm": st_b,
            "static_rh_sim_mm": st_s,
            "static_rh_delta_mm": round(st_s - st_b, 2),
            "hs_avg_rh_base_mm": hs_b,
            "hs_avg_rh_sim_mm": hs_s,
            "hs_avg_rh_delta_mm": round(hs_s - hs_b, 2),
            "min_rh_base_mm": mn_b,
            "min_rh_sim_mm": mn_s,
            "min_rh_delta_mm": round(mn_s - mn_b, 2),
            "dynamic_drop_base_mm": round(st_b - hs_b, 2),
            "dynamic_drop_sim_mm": round(st_s - hs_s, 2),
            "static_camber_base_deg": round(camb_b, 2),
            "static_camber_sim_deg": round(camb_s, 2),
            "dynamic_camber_base_deg": dyn_camb_b,
            "dynamic_camber_sim_deg": dyn_camb_s,
            "dynamic_camber_delta_deg": round(dyn_camb_s - dyn_camb_b, 2),
            "shock_margin_mm": margin_mm,
            "shock_margin_label": margin_label,
            "shock_margin_mode": "bump_stop" if priors.has_bump_rubber_gap else "floor",
            "shock_hi_pct_base": h_c.get("total_hi_pct"),
            "shock_hs_imb_pct_base": h_c.get("hs_imbalance_pct"),
            "hs_rmse_mm": dyn_rmse.get(f"hs_avg_{short}_mm"),
            "min_rmse_mm": dyn_rmse.get(f"min_{short}_mm"),
        }

    # Dynamic Rake & Platform Summary
    front_hs_b = 0.5 * (dyn_base["hs_avg_lf_mm"] + dyn_base["hs_avg_rf_mm"])
    rear_hs_b = 0.5 * (dyn_base["hs_avg_lr_mm"] + dyn_base["hs_avg_rr_mm"])
    front_hs_s = 0.5 * (dyn_sim["hs_avg_lf_mm"] + dyn_sim["hs_avg_rf_mm"])
    rear_hs_s = 0.5 * (dyn_sim["hs_avg_lr_mm"] + dyn_sim["hs_avg_rr_mm"])
    dyn_rake_b = round(rear_hs_b - front_hs_b, 2)
    dyn_rake_s = round(rear_hs_s - front_hs_s, 2)
    d_dyn_rake = round(dyn_rake_s - dyn_rake_b, 2)

    cw_b = round(float(base_static.get("cross_weight_pct", base_canon.cross_weight_pct or 50.0)), 2)
    cw_s = round(float(pred_static.get("cross_weight_pct", cw_b)), 2)
    d_cw = round(cw_s - cw_b, 2)

    # Readout 2: Mid-Corner Balance (Tight / Loose) & Steering Load
    k_f_b, k_r_b = compute_axle_roll_stiffness(base_canon, priors)
    k_f_s, k_r_s = compute_axle_roll_stiffness(mod_canon, priors)
    lltd_b = round(100.0 * k_f_b / max(k_f_b + k_r_b, 1e-6), 2)
    lltd_s = round(100.0 * k_f_s / max(k_f_s + k_r_s, 1e-6), 2)
    d_lltd = lltd_s - lltd_b

    d_bias = float(mod_canon.effective_brake_bias_pct) - float(base_canon.effective_brake_bias_pct)
    d_diff = float(mod_canon.diff_preload_nm) - float(base_canon.diff_preload_nm)
    d_wing = float(mod_canon.rear_wing_deg) - float(base_canon.rear_wing_deg)

    # Positive delta_us_deg = Tighter (More Understeer); Negative = Freer (More Oversteer)
    d_us_entry = round(0.085 * d_lltd + 0.14 * d_cw + 0.12 * d_bias + 0.008 * d_diff - 0.035 * d_dyn_rake + 0.06 * d_wing, 3)
    d_us_mid = round(0.115 * d_lltd + 0.18 * d_cw - 0.045 * d_dyn_rake + 0.075 * d_wing, 3)
    d_us_exit = round(0.075 * d_lltd + 0.11 * d_cw - 0.014 * d_diff - 0.035 * d_dyn_rake + 0.055 * d_wing, 3)

    base_mid_us = None
    if profile and len(profile.get("speed_mps") or []) >= 40:
        masks = segment_corner_phases(profile)
        us_arr = compute_baseline_understeer_deg(profile, priors, masks["turning"])
        if int(np.sum(masks["mid"])) >= 5:
            base_mid_us = round(float(np.mean(us_arr[masks["mid"]])), 2)

    if d_us_mid >= 0.10:
        bal_label = "Noticeably Tighter (More Understeer)"
    elif d_us_mid >= 0.03:
        bal_label = "Slightly Tighter Mid-Corner"
    elif d_us_mid <= -0.10:
        bal_label = "Noticeably Freer (More Rotation)"
    elif d_us_mid <= -0.03:
        bal_label = "Slightly Freer (More Turn-In)"
    else:
        bal_label = "Balanced / Minimal Shift"

    # Steering Load delta (caster + front spring + front downforce balance + camber)
    d_caster = (
        0.5 * (float(target_kv.get("Chassis.LeftFront.Caster", 0.0)) - float(base_kv.get("Chassis.LeftFront.Caster", 0.0)))
        + 0.5 * (float(target_kv.get("Chassis.RightFront.Caster", 0.0)) - float(base_kv.get("Chassis.RightFront.Caster", 0.0)))
    )
    d_front_sp = (float(mod_canon.front_spring_n_mm) - float(base_canon.front_spring_n_mm)) / max(float(base_canon.front_spring_n_mm), 20.0)
    steer_load_delta_pct = round(1.8 * d_caster + 12.0 * d_front_sp + 0.55 * d_dyn_rake, 1)

    # Readout 3: Straight-Line Top Speed & Aero Efficiency (Downforce / Drag)
    weather = extract_weather_from_session(base_sess)
    meas_aero = (
        estimate_measured_aero_from_lap(profile, base_canon, priors, weather, has_physics_profile=bool(profile.get("lf_rh_mm")))
        if len(profile.get("speed_mps") or []) >= 40
        else {}
    )
    cl_f_b = float(meas_aero.get("measured_cl_a_front_m2") or priors.base_cl_a_front_m2)
    cl_r_b = float(meas_aero.get("measured_cl_a_rear_m2") or priors.base_cl_a_rear_m2)
    cd_a_b = float(meas_aero.get("measured_cd_a_m2") or priors.base_cd_a_m2)
    cl_tot_b = max(0.3, cl_f_b + cl_r_b)
    aero_bal_b = round(100.0 * cl_f_b / cl_tot_b, 1)

    d_front_hs = front_hs_s - front_hs_b
    cl_f_s = max(0.15, cl_f_b + priors.rake_cl_a_front_per_mm * d_dyn_rake - 0.004 * d_front_hs)
    cl_r_s = max(0.20, cl_r_b + priors.wing_cl_a_rear_per_deg * d_wing - 0.0018 * (rear_hs_s - rear_hs_b))
    cd_a_s = max(0.25, cd_a_b + priors.wing_cd_a_per_deg * d_wing + priors.rake_cd_a_per_mm * d_dyn_rake + 0.0015 * (0.5 * (d_front_hs + (rear_hs_s - rear_hs_b))))
    cl_tot_s = cl_f_s + cl_r_s
    aero_bal_s = round(100.0 * cl_f_s / max(cl_tot_s, 1e-6), 1)

    p_wheel = priors.engine_power_kw * 1000.0 * ((weather.air_density_kg_m3 / 1.225) ** 0.85)
    c_rr = priors.mass_kg * 9.80665 * priors.rolling_resistance_coeff
    v_top_model_b = _solve_top_speed_mps(p_wheel, cd_a_b, weather.air_density_kg_m3, c_rr)
    v_top_model_s = _solve_top_speed_mps(p_wheel, cd_a_s, weather.air_density_kg_m3, c_rr)
    v_top_b = base_spd_mps
    v_top_s = max(25.0, base_spd_mps + (v_top_model_s - v_top_model_b))

    # Readout 4: Tire Temp Spread (O-M-I Balance) per corner
    base_temps = _extract_session_tire_temps(raw_setup)
    tire_omi: dict[str, dict[str, Any]] = {}
    for short, sec, label in _CORNERS:
        omi_b = base_temps.get(short) or [82.0, 84.0, 86.0]
        camb_d = float(target_kv.get(f"Chassis.{sec}.Camber", 0.0)) - float(base_kv.get(f"Chassis.{sec}.Camber", 0.0))
        dyn_camb_d = corners_out[short]["dynamic_camber_delta_deg"]
        eff_camb_d = 0.6 * camb_d + 0.4 * dyn_camb_d
        press_kpa_d = float(target_kv.get(f"TiresAero.{sec}.ColdPressure", 0.0)) - float(base_kv.get(f"TiresAero.{sec}.ColdPressure", 0.0))
        cw_sign = 1.0 if short in ("rf", "lr") else -1.0
        load_temp_d = 0.35 * cw_sign * d_cw

        # Negative camber shifts heat Inner (+I) and cools Outer (-O)
        o_sim = round(omi_b[0] + 2.2 * eff_camb_d + load_temp_d - 0.025 * press_kpa_d, 1)
        m_sim = round(omi_b[1] + 0.055 * press_kpa_d + load_temp_d, 1)
        i_sim = round(omi_b[2] - 2.4 * eff_camb_d + load_temp_d - 0.020 * press_kpa_d, 1)

        spread = round(i_sim - o_sim, 1)
        crown = round(m_sim - 0.5 * (o_sim + i_sim), 1)
        if abs(crown) >= 4.0:
            t_status = "Over-Inflated Center" if crown > 0 else "Under-Inflated Edges"
        elif spread >= 10.0:
            t_status = "Inner Edge Hot"
        elif spread <= -3.5:
            t_status = "Outer Edge Hot"
        else:
            t_status = "Balanced O-M-I"

        tire_omi[short] = {
            "corner": short,
            "label": label,
            "base_omi_c": omi_b,
            "sim_omi_c": [o_sim, m_sim, i_sim],
            "outer_c": o_sim,
            "middle_c": m_sim,
            "inner_c": i_sim,
            "spread_i_minus_o_c": spread,
            "crown_c": crown,
            "status": t_status,
            "has_measured_baseline": short in base_temps,
        }

    # Garage Change Sheet (clicks & direction)
    changes: list[dict[str, Any]] = []
    for k, val_t in target_kv.items():
        if k not in base_kv:
            continue
        val_b = float(base_kv[k])
        delta = round(float(val_t) - val_b, 4)
        if abs(delta) < 1e-5:
            continue
        sp = knob_specs.get(k) or {}
        step = float(sp.get("step") or 1.0)
        clicks = round(delta / step, 1) if step > 1e-6 else None
        changes.append({
            "key": k,
            "label": sp.get("label") or k,
            "unit": sp.get("unit") or "",
            "zone": sp.get("zone") or _knob_zone(k),
            "baseline_value": round(val_b, 4),
            "target_value": round(float(val_t), 4),
            "delta_value": delta,
            "delta_clicks": clicks,
        })
    changes.sort(key=lambda c: (c["zone"], c["label"]))

    track_type = classify_track_type(base_sess.get("track_display_name") or base_sess.get("track_name"), priors.discipline)

    return {
        "car_path": req.car_path,
        "baseline_session_id": int(base_sess["id"]),
        "baseline_setup_name": base_sess.get("setup_name") or base_sess.get("file_name"),
        "track_name": base_sess.get("track_name"),
        "track_display_name": base_sess.get("track_display_name"),
        "track_type": track_type,
        "confidence_mode": "car_wide_twin" if twin["static_models"] else "physics_fallback",
        "training_runs": twin["session_count"],
        "training_tracks": twin["track_count"],
        "tech_compliance": {
            "is_legal": len(violations) == 0,
            "violations": violations,
            "predicted_outputs": pred_static,
        },
        "platform": {
            "cross_weight_base_pct": cw_b,
            "cross_weight_sim_pct": cw_s,
            "cross_weight_delta_pct": d_cw,
            "cross_weight_rmse_pct": static_rmse.get("cross_weight_pct"),
            "front_hs_base_mm": round(front_hs_b, 2),
            "front_hs_sim_mm": round(front_hs_s, 2),
            "rear_hs_base_mm": round(rear_hs_b, 2),
            "rear_hs_sim_mm": round(rear_hs_s, 2),
            "dynamic_rake_base_mm": dyn_rake_b,
            "dynamic_rake_sim_mm": dyn_rake_s,
            "dynamic_rake_delta_mm": d_dyn_rake,
            "splitter_min_base_mm": dyn_base["min_cfsr_mm"],
            "splitter_min_sim_mm": dyn_sim["min_cfsr_mm"],
        },
        "corners": corners_out,
        "balance": {
            "lltd_front_base_pct": lltd_b,
            "lltd_front_sim_pct": lltd_s,
            "lltd_delta_pct": round(d_lltd, 2),
            "baseline_mid_us_deg": base_mid_us,
            "entry_delta_us_deg": d_us_entry,
            "mid_delta_us_deg": d_us_mid,
            "exit_delta_us_deg": d_us_exit,
            "overall_feel": bal_label,
            "steering_load_delta_pct": steer_load_delta_pct,
        },
        "aero": {
            "aero_balance_base_pct": aero_bal_b,
            "aero_balance_sim_pct": aero_bal_s,
            "aero_balance_delta_pct": round(aero_bal_s - aero_bal_b, 2),
            "downforce_base_n": round(0.5 * weather.air_density_kg_m3 * (base_spd_mps ** 2) * cl_tot_b, 0),
            "downforce_sim_n": round(0.5 * weather.air_density_kg_m3 * (base_spd_mps ** 2) * cl_tot_s, 0),
            "downforce_delta_pct": round(100.0 * (cl_tot_s - cl_tot_b) / cl_tot_b, 2),
            "drag_delta_pct": round(100.0 * (cd_a_s - cd_a_b) / max(cd_a_b, 0.1), 2),
            "top_speed_base_kph": round(v_top_b * 3.6, 2),
            "top_speed_sim_kph": round(v_top_s * 3.6, 2),
            "top_speed_delta_kph": round((v_top_s - v_top_b) * 3.6, 2),
            "ld_ratio_base": round(cl_tot_b / max(cd_a_b, 0.1), 2),
            "ld_ratio_sim": round(cl_tot_s / max(cd_a_s, 0.1), 2),
        },
        "tire_omi": tire_omi,
        "changes": changes,
        "changed_count": len(changes),
    }


def build_ab_engineering_debrief(
    session_a_id: int,
    session_b_id: int,
    db_path: Any = None,
) -> dict[str, Any]:
    """Build a car-agnostic A vs B Setup Debrief comparing any two recorded runs."""
    resolved_db = get_db_path(db_path)
    sess_a = get_session(session_a_id, db_path=resolved_db)
    sess_b = get_session(session_b_id, db_path=resolved_db)
    if sess_a is None or sess_b is None:
        raise ValueError("One or both selected runs were not found in the database.")

    car_path = str(sess_a.get("car_path") or sess_b.get("car_path") or "")
    car_sessions = list_sessions_with_raw_setup(car_path, db_path=resolved_db) if car_path else [sess_a, sess_b]
    specs = _decorate_knob_specs(infer_knob_specs_from_sessions(car_sessions))

    raw_a = sess_a.get("raw_car_setup") or {}
    raw_b = sess_b.get("raw_car_setup") or {}
    knobs_a = extract_numeric_garage_knobs(raw_a)
    knobs_b = extract_numeric_garage_knobs(raw_b)

    all_keys = sorted(set(knobs_a.keys()) | set(knobs_b.keys()))
    diffs: list[dict[str, Any]] = []
    for k in all_keys:
        if k not in knobs_a or k not in knobs_b:
            continue
        rec_a = knobs_a[k]
        rec_b = knobs_b[k]
        va = float(rec_a["value"])
        vb = float(rec_b["value"])
        ua = str(rec_a.get("unit") or "")
        grp = str(rec_a.get("group") or "Other")
        lbl = str(rec_a.get("label") or k)
        delta = round(vb - va, 4)
        if abs(delta) < 1e-5:
            continue
        sp = specs.get(k) or {}
        step = float(sp.get("step") or 1.0)
        diffs.append({
            "key": k,
            "label": sp.get("label") or lbl,
            "group": sp.get("group") or grp,
            "zone": _knob_zone(k),
            "unit": sp.get("unit") or ua,
            "value_a": round(float(va), 4),
            "value_b": round(float(vb), 4),
            "delta": delta,
            "delta_clicks": round(delta / step, 1) if step > 1e-6 else None,
        })

    # Load best clean laps + full profiles for A & B
    def _load_best_lap(sess: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        laps = get_session_laps(int(sess["id"]), db_path=resolved_db)
        if not laps:
            return None, {}
        target_ln = sess.get("best_clean_lap_number")
        row = next((l for l in laps if target_ln is not None and l["lap_number"] == target_ln), None)
        if row is None:
            clean = [l for l in laps if l.get("is_clean")]
            row = min(clean or laps, key=lambda l: float(l.get("duration_sec") or l.get("lap_time_sec") or 9999.0))
        full = get_lap_with_profile(int(sess["id"]), int(row["lap_number"]), db_path=resolved_db)
        return row, (full or {}).get("binned_profile") or (full or {}).get("profile") or {}

    lap_a, prof_a = _load_best_lap(sess_a)
    lap_b, prof_b = _load_best_lap(sess_b)

    static_a = _extract_cross_weight_enhanced(raw_a)
    static_b = _extract_cross_weight_enhanced(raw_b)
    temps_a = _extract_session_tire_temps(raw_a)
    temps_b = _extract_session_tire_temps(raw_b)
    hist_a = (compute_lap_shock_histograms_from_profile(prof_a) or {}).get("corners") or {} if prof_a else {}
    hist_b = (compute_lap_shock_histograms_from_profile(prof_b) or {}).get("corners") or {} if prof_b else {}

    corner_scorecard: dict[str, dict[str, Any]] = {}
    for short, sec, label in _CORNERS:
        st_a = static_a.get(f"{short}_rh_mm")
        st_b = static_b.get(f"{short}_rh_mm")
        hs_a = (lap_a or {}).get(f"hs_avg_{short}_mm")
        hs_b = (lap_b or {}).get(f"hs_avg_{short}_mm")
        mn_a = (lap_a or {}).get(f"min_{short}_mm")
        mn_b = (lap_b or {}).get(f"min_{short}_mm")
        omi_a = temps_a.get(short)
        omi_b = temps_b.get(short)
        corner_scorecard[short] = {
            "corner": short,
            "label": label,
            "static_rh_a_mm": round(float(st_a), 2) if st_a is not None else None,
            "static_rh_b_mm": round(float(st_b), 2) if st_b is not None else None,
            "hs_avg_a_mm": round(float(hs_a), 2) if hs_a is not None else None,
            "hs_avg_b_mm": round(float(hs_b), 2) if hs_b is not None else None,
            "hs_avg_delta_mm": round(float(hs_b) - float(hs_a), 2) if (hs_a is not None and hs_b is not None) else None,
            "min_rh_a_mm": round(float(mn_a), 2) if mn_a is not None else None,
            "min_rh_b_mm": round(float(mn_b), 2) if mn_b is not None else None,
            "min_rh_delta_mm": round(float(mn_b) - float(mn_a), 2) if (mn_a is not None and mn_b is not None) else None,
            "camber_a_deg": (knobs_a.get(f"Chassis.{sec}.Camber") or {}).get("value"),
            "camber_b_deg": (knobs_b.get(f"Chassis.{sec}.Camber") or {}).get("value"),
            "omi_a_c": omi_a,
            "omi_b_c": omi_b,
            "shock_hi_a_pct": (hist_a.get(short) or {}).get("total_hi_pct"),
            "shock_hi_b_pct": (hist_b.get(short) or {}).get("total_hi_pct"),
        }

    # Corner-by-corner telemetry alignment by track %
    adapter = get_car_adapter(car_path)
    priors = adapter.priors
    corner_comparisons: list[dict[str, Any]] = []
    if len(prof_a.get("speed_mps") or []) >= 40 and len(prof_b.get("speed_mps") or []) >= 40:
        segments = _detect_lap_corner_segments(prof_a)
        pct_a = np.asarray(prof_a["lap_dist_pct"], dtype=float) * 100.0
        pct_b = np.asarray(prof_b["lap_dist_pct"], dtype=float) * 100.0
        spd_a = np.asarray(prof_a["speed_mps"], dtype=float) * 3.6
        spd_b = np.asarray(prof_b["speed_mps"], dtype=float) * 3.6
        ay_a = np.abs(np.asarray(prof_a["lat_accel_mps2"], dtype=float)) / 9.80665
        ay_b = np.abs(np.asarray(prof_b["lat_accel_mps2"], dtype=float)) / 9.80665
        us_a = compute_baseline_understeer_deg(prof_a, priors)
        us_b = compute_baseline_understeer_deg(prof_b, priors)

        for seg in segments:
            s_p = float(seg["start_pct"])
            e_p = float(seg["end_pct"])
            ma = (pct_a >= s_p) & (pct_a <= e_p)
            mb = (pct_b >= s_p) & (pct_b <= e_p)
            if int(np.sum(ma)) < 4 or int(np.sum(mb)) < 4:
                continue
            min_a_k = float(np.min(spd_a[ma]))
            min_b_k = float(np.min(spd_b[mb]))
            ex_a_k = float(spd_a[ma][-1])
            ex_b_k = float(spd_b[mb][-1])
            g_a = float(np.mean(ay_a[ma]))
            g_b = float(np.mean(ay_b[mb]))
            u_a = float(np.mean(us_a[ma]))
            u_b = float(np.mean(us_b[mb]))
            corner_comparisons.append({
                "short_label": seg["short_label"],
                "label": seg["label"],
                "start_pct": s_p,
                "end_pct": e_p,
                "min_speed_a_kph": round(min_a_k, 1),
                "min_speed_b_kph": round(min_b_k, 1),
                "min_speed_delta_kph": round(min_b_k - min_a_k, 1),
                "exit_speed_a_kph": round(ex_a_k, 1),
                "exit_speed_b_kph": round(ex_b_k, 1),
                "exit_speed_delta_kph": round(ex_b_k - ex_a_k, 1),
                "lat_g_a": round(g_a, 2),
                "lat_g_b": round(g_b, 2),
                "lat_g_delta": round(g_b - g_a, 2),
                "understeer_a_deg": round(u_a, 2),
                "understeer_b_deg": round(u_b, 2),
                "understeer_delta_deg": round(u_b - u_a, 2),
            })

    lt_a = (lap_a or {}).get("duration_sec") or (lap_a or {}).get("lap_time_sec") or sess_a.get("best_clean_lap_time_sec")
    lt_b = (lap_b or {}).get("duration_sec") or (lap_b or {}).get("lap_time_sec") or sess_b.get("best_clean_lap_time_sec")
    dt_lap = round(float(lt_b) - float(lt_a), 3) if (lt_a is not None and lt_b is not None) else None
    max_spd_a = (lap_a or {}).get("max_speed_mps")
    max_spd_b = (lap_b or {}).get("max_speed_mps")
    d_top_kph = round((float(max_spd_b) - float(max_spd_a)) * 3.6, 2) if (max_spd_a is not None and max_spd_b is not None) else None
    d_temp = (
        round(float(sess_b["track_temp_c"]) - float(sess_a["track_temp_c"]), 1)
        if (sess_a.get("track_temp_c") is not None and sess_b.get("track_temp_c") is not None)
        else None
    )

    what_improved: list[str] = []
    what_hurt: list[str] = []
    same_track = str(sess_a.get("track_name") or "") == str(sess_b.get("track_name") or "")
    if not same_track:
        what_hurt.append(f"Different tracks ({sess_a.get('track_display_name')} vs {sess_b.get('track_display_name')}): treat lap-time deltas as track-context only.")
    if dt_lap is not None and same_track:
        if dt_lap <= -0.02:
            what_improved.append(f"Setup B ran {abs(dt_lap):.3f}s faster on clean lap time.")
        elif dt_lap >= 0.02:
            what_hurt.append(f"Setup B ran {dt_lap:+.3f}s slower than Setup A.")
    if d_top_kph is not None and same_track:
        if d_top_kph >= 0.5:
            what_improved.append(f"Top straightaway speed increased +{d_top_kph:.1f} km/h.")
        elif d_top_kph <= -0.5:
            what_hurt.append(f"Top straightaway speed dropped {d_top_kph:.1f} km/h.")

    for cc in corner_comparisons:
        if cc["min_speed_delta_kph"] >= 1.2:
            what_improved.append(f"{cc['short_label']}: carried +{cc['min_speed_delta_kph']:.1f} km/h higher apex speed.")
        elif cc["min_speed_delta_kph"] <= -1.2:
            what_hurt.append(f"{cc['short_label']}: lost {cc['min_speed_delta_kph']:.1f} km/h at the apex.")
        if cc["understeer_delta_deg"] <= -0.25:
            what_improved.append(f"{cc['short_label']}: {abs(cc['understeer_delta_deg']):.2f}° less understeer (stronger turn-in).")
        elif cc["understeer_delta_deg"] >= 0.25:
            what_hurt.append(f"{cc['short_label']}: +{cc['understeer_delta_deg']:.2f}° more mid-corner push/understeer.")

    for short, sc in corner_scorecard.items():
        if sc["min_rh_b_mm"] is not None and sc["min_rh_b_mm"] < 6.0 and (sc["min_rh_a_mm"] or 99.0) >= 6.0:
            what_hurt.append(f"{sc['label']} minimum ground clearance dropped to {sc['min_rh_b_mm']:.1f} mm (bottoming risk).")

    if not what_improved:
        what_improved.append("Both setups show closely matched corner speeds — review O-M-I tire temps & shock travel for fine-tuning.")
    if not what_hurt:
        what_hurt.append("No major platform or corner-speed regressions detected in Setup B.")

    name_a = sess_a.get("setup_name") or sess_a.get("file_name")
    name_b = sess_b.get("setup_name") or sess_b.get("file_name")
    if same_track and dt_lap is not None:
        if dt_lap < -0.02:
            verdict = f"Setup B ({name_b}) gained {abs(dt_lap):.3f}s over Setup A ({name_a}) across {len(diffs)} setup difference(s)."
        elif dt_lap > 0.02:
            verdict = f"Setup A ({name_a}) stayed {abs(dt_lap):.3f}s quicker than Setup B ({name_b}) across {len(diffs)} setup difference(s)."
        else:
            verdict = f"Setup A and Setup B ran within {abs(dt_lap):.3f}s of each other across {len(diffs)} setup difference(s)."
    else:
        verdict = f"Compared {len(diffs)} garage setup differences between {name_a} and {name_b}."

    return {
        "car_path": car_path,
        "same_track": same_track,
        "session_a": {
            "id": int(sess_a["id"]),
            "file_name": sess_a.get("file_name"),
            "setup_name": name_a,
            "recorded_at": sess_a.get("recorded_at"),
            "track_name": sess_a.get("track_name"),
            "track_display_name": sess_a.get("track_display_name"),
            "track_temp_c": sess_a.get("track_temp_c"),
            "best_lap_number": (lap_a or {}).get("lap_number"),
            "best_lap_time_sec": round(float(lt_a), 3) if lt_a is not None else None,
            "max_speed_kph": round(float(max_spd_a) * 3.6, 2) if max_spd_a is not None else None,
            "cross_weight_pct": static_a.get("cross_weight_pct"),
            "bottoming_pct": (lap_a or {}).get("bottoming_pct"),
        },
        "session_b": {
            "id": int(sess_b["id"]),
            "file_name": sess_b.get("file_name"),
            "setup_name": name_b,
            "recorded_at": sess_b.get("recorded_at"),
            "track_name": sess_b.get("track_name"),
            "track_display_name": sess_b.get("track_display_name"),
            "track_temp_c": sess_b.get("track_temp_c"),
            "best_lap_number": (lap_b or {}).get("lap_number"),
            "best_lap_time_sec": round(float(lt_b), 3) if lt_b is not None else None,
            "max_speed_kph": round(float(max_spd_b) * 3.6, 2) if max_spd_b is not None else None,
            "cross_weight_pct": static_b.get("cross_weight_pct"),
            "bottoming_pct": (lap_b or {}).get("bottoming_pct"),
        },
        "summary": {
            "lap_time_delta_sec": dt_lap,
            "top_speed_delta_kph": d_top_kph,
            "track_temp_delta_c": d_temp,
            "diff_count": len(diffs),
            "verdict": verdict,
        },
        "setup_diffs": diffs,
        "corner_scorecard": corner_scorecard,
        "corner_comparisons": corner_comparisons,
        "what_improved": what_improved[:6],
        "what_hurt": what_hurt[:6],
        "base_knobs": {k: round(float(v["value"]), 4) for k, v in knobs_a.items()},
        "mod_knobs": {k: round(float(v["value"]), 4) for k, v in knobs_b.items()},
    }


_ERGONOMIC_MIX_SKIP = {"SteeringPinion", "FrontBrakeBias", "BrakePressureBias", "SteeringOffset"}
_SUBSYSTEM_BY_LEAF: dict[str, str] = {
    "ShockCollarOffset": "aero_platform",
    "RideHeight": "aero_platform",
    "RearWingAngle": "aero_platform",
    "WingAngle": "aero_platform",
    "BumpRubberGap": "aero_platform",
    "SpringRate": "mechanical_alignment",
    "Camber": "mechanical_alignment",
    "Caster": "mechanical_alignment",
    "ToeIn": "mechanical_alignment",
    "ArbArm": "mechanical_alignment",
    "ArbPreload": "mechanical_alignment",
    "Preload": "mechanical_alignment",
    "Attach": "mechanical_alignment",
    "DiffPreload": "mechanical_alignment",
    "LsCompression": "shocks",
    "HsCompression": "shocks",
    "HsCompSlope": "shocks",
    "LsRebound": "shocks",
    "HsRebound": "shocks",
    "HsRebSlope": "shocks",
    "ColdPressure": "tires",
}
_SUBSYSTEM_LABELS: dict[str, str] = {
    "aero_platform": "Aero & Ride-Height Package",
    "mechanical_alignment": "Springs, ARBs & Alignment",
    "shocks": "Shocks & Damping",
    "tires": "Tire Cold Pressures",
}


def _classify_subsystem(key: str, leaf: str) -> str | None:
    if leaf in _ERGONOMIC_MIX_SKIP:
        return None
    if leaf in _SUBSYSTEM_BY_LEAF:
        return _SUBSYSTEM_BY_LEAF[leaf]
    low = key.lower()
    if "tire" in low or "pressure" in low:
        return "tires"
    if any(t in low for t in ("lscomp", "hscomp", "lsreb", "hsreb", "slope")):
        return "shocks"
    if any(t in low for t in ("collar", "rideheight", "wing", "splitter", "bump")):
        return "aero_platform"
    if any(t in low for t in ("spring", "camber", "caster", "toe", "arb", "diff")):
        return "mechanical_alignment"
    return None


def synthesize_hybrid_engineering_plans(
    car_path: str,
    track_name: str,
    objective: str = "lap_time",
    db_path: Any = None,
) -> dict[str, Any]:
    """Identify what works best on different setups and synthesize verified cross-setup hybrids."""
    resolved_db = get_db_path(db_path)
    track_sessions = list_sessions_with_raw_setup(car_path, track_name=track_name, db_path=resolved_db)
    clean_runs = [
        s
        for s in track_sessions
        if s.get("best_clean_lap_time_sec") is not None and float(s["best_clean_lap_time_sec"]) > 0
    ]
    if not clean_runs:
        return {
            "car_path": car_path,
            "track_name": track_name,
            "run_count": len(track_sessions),
            "clean_run_count": 0,
            "pillars": [],
            "hybrids": [],
            "runs_catalog": [],
        }

    all_car_sessions = list_sessions_with_raw_setup(car_path, db_path=resolved_db)
    tech_rules = get_car_tech_rules(car_path, track_name=track_name, db_path=resolved_db)
    specs = _decorate_knob_specs(_apply_knob_tech_limits(infer_knob_specs_from_sessions(all_car_sessions or clean_runs), tech_rules))

    # Extract per-run knob maps, subsystem slices, and telemetry pillar metrics
    eval_runs: list[dict[str, Any]] = []
    for s in clean_runs:
        sid = int(s["id"])
        kv = _session_knob_values(s)
        sub_kv: dict[str, dict[str, float]] = {
            "aero_platform": {},
            "mechanical_alignment": {},
            "shocks": {},
            "tires": {},
        }
        for k, val in kv.items():
            leaf = (specs.get(k) or {}).get("leaf") or k.split(".")[-1]
            sub = _classify_subsystem(k, str(leaf))
            if sub:
                sub_kv[sub][k] = float(val)

        # Tire O-M-I spread metric
        temps = _extract_session_tire_temps(s.get("raw_car_setup"))
        omi_score = None
        if temps:
            spreads = []
            for omi in temps.values():
                spread = abs(omi[2] - omi[0])
                crown = abs(omi[1] - 0.5 * (omi[0] + omi[2]))
                spreads.append(spread + 0.8 * crown)
            omi_score = round(float(np.mean(spreads)), 2)

        # Shock high-speed control metric
        shock_hi_pct = None
        ln = s.get("best_clean_lap_number")
        if ln is not None:
            lap_full = get_lap_with_profile(sid, int(ln), db_path=resolved_db)
            prof = (lap_full or {}).get("binned_profile") or {}
            if prof:
                hist = (compute_lap_shock_histograms_from_profile(prof) or {}).get("corners") or {}
                hi_vals = [float(h["total_hi_pct"]) for h in hist.values() if "total_hi_pct" in h]
                if hi_vals:
                    shock_hi_pct = round(float(np.mean(hi_vals)), 2)

        eval_runs.append({
            "session": s,
            "session_id": sid,
            "setup_name": s.get("setup_name") or s.get("file_name") or f"Run {sid}",
            "lap_time_sec": round(float(s["best_clean_lap_time_sec"]), 4),
            "max_speed_kph": round(float(s["best_lap_max_speed_mps"]) * 3.6, 2) if s.get("best_lap_max_speed_mps") else None,
            "min_speed_kph": round(float(s["best_lap_min_speed_mps"]) * 3.6, 2) if s.get("best_lap_min_speed_mps") else None,
            "hs_avg_lf_mm": s.get("hs_avg_lf_mm"),
            "hs_avg_rf_mm": s.get("hs_avg_rf_mm"),
            "hs_avg_rr_mm": s.get("hs_avg_rr_mm"),
            "bottoming_pct": float(s.get("bottoming_pct") or 0.0),
            "shock_hi_pct": shock_hi_pct,
            "omi_score": omi_score,
            "kv": kv,
            "sub_kv": sub_kv,
        })

    # Core baseline: fastest lap (or highest top speed if objective == top_speed)
    if objective == "top_speed":
        base_rec = max(eval_runs, key=lambda r: float(r["max_speed_kph"] or 0.0))
    else:
        base_rec = min(eval_runs, key=lambda r: float(r["lap_time_sec"]))

    # Rank winners on each of the 4 Engineering Pillars
    pillars: list[dict[str, Any]] = []
    winner_by_sub: dict[str, dict[str, Any]] = {}

    # Pillar 1: Straightaway Speed & Aero Platform
    spd_runs = [r for r in eval_runs if r["max_speed_kph"] is not None]
    if spd_runs:
        w = max(spd_runs, key=lambda r: (float(r["max_speed_kph"]), -float(r["lap_time_sec"])))
        winner_by_sub["aero_platform"] = w
        proof = f"{w['max_speed_kph']:.1f} km/h peak speed"
        if w["hs_avg_lf_mm"] is not None and w["hs_avg_rf_mm"] is not None:
            proof += f" · HS Front {w['hs_avg_lf_mm']:.1f}/{w['hs_avg_rf_mm']:.1f} mm"
        pillars.append({
            "id": "straight_aero",
            "title": "Straightaway Speed & Aero Platform",
            "subsystem": "aero_platform",
            "subsystem_label": _SUBSYSTEM_LABELS["aero_platform"],
            "winner_session_id": w["session_id"],
            "winner_setup_name": w["setup_name"],
            "winner_lap_time_sec": w["lap_time_sec"],
            "proof": proof,
            "is_same_as_base": w["session_id"] == base_rec["session_id"],
        })

    # Pillar 2: Cornering Apex Grip & Mechanical Alignment
    min_spd_runs = [r for r in eval_runs if r["min_speed_kph"] is not None]
    if min_spd_runs:
        w = max(min_spd_runs, key=lambda r: (float(r["min_speed_kph"]), -float(r["lap_time_sec"])))
        winner_by_sub["mechanical_alignment"] = w
        pillars.append({
            "id": "corner_grip",
            "title": "Cornering Apex Speed & Mechanical Grip",
            "subsystem": "mechanical_alignment",
            "subsystem_label": _SUBSYSTEM_LABELS["mechanical_alignment"],
            "winner_session_id": w["session_id"],
            "winner_setup_name": w["setup_name"],
            "winner_lap_time_sec": w["lap_time_sec"],
            "proof": f"{w['min_speed_kph']:.1f} km/h minimum corner speed",
            "is_same_as_base": w["session_id"] == base_rec["session_id"],
        })

    # Pillar 3: Bump & Shock Control
    shk_runs = [r for r in eval_runs if r["shock_hi_pct"] is not None]
    if shk_runs:
        w = min(shk_runs, key=lambda r: (float(r["shock_hi_pct"]), float(r["bottoming_pct"]), float(r["lap_time_sec"])))
        winner_by_sub["shocks"] = w
        pillars.append({
            "id": "shock_control",
            "title": "Bump Control & Shock Platform",
            "subsystem": "shocks",
            "subsystem_label": _SUBSYSTEM_LABELS["shocks"],
            "winner_session_id": w["session_id"],
            "winner_setup_name": w["setup_name"],
            "winner_lap_time_sec": w["lap_time_sec"],
            "proof": f"{w['shock_hi_pct']:.1f}% high-speed shock activity · {w['bottoming_pct']:.1f}% bottoming",
            "is_same_as_base": w["session_id"] == base_rec["session_id"],
        })

    # Pillar 4: Tire Contact Patch & O-M-I Balance
    omi_runs = [r for r in eval_runs if r["omi_score"] is not None]
    if omi_runs:
        w = min(omi_runs, key=lambda r: (float(r["omi_score"]), float(r["lap_time_sec"])))
        winner_by_sub["tires"] = w
        pillars.append({
            "id": "tire_balance",
            "title": "Tire Contact Patch & O-M-I Spread",
            "subsystem": "tires",
            "subsystem_label": _SUBSYSTEM_LABELS["tires"],
            "winner_session_id": w["session_id"],
            "winner_setup_name": w["setup_name"],
            "winner_lap_time_sec": w["lap_time_sec"],
            "proof": f"{w['omi_score']:.1f}°C avg tire O-M-I spread",
            "is_same_as_base": w["session_id"] == base_rec["session_id"],
        })

    # Helper to verify a proposed hybrid isn't a clone of ANY recorded run
    all_keys_check = sorted(specs.keys())

    def _is_clone_of_any(kv_cand: dict[str, float]) -> bool:
        for r in eval_runs:
            r_kv = r["kv"]
            diff_cnt = 0
            for k in all_keys_check:
                if k in kv_cand and k in r_kv:
                    st = max(float(specs[k]["step"]), 1e-4)
                    if abs(kv_cand[k] - r_kv[k]) > 0.45 * st:
                        diff_cnt += 1
                        break
            if diff_cnt == 0:
                return True
        return False

    # Identify distinct runner-up setup package(s) that differ meaningfully from base_rec
    distinct_donors: list[dict[str, Any]] = []
    seen_setup_names: set[str] = {str(base_rec["setup_name"])}
    for r in sorted(eval_runs, key=lambda item: float(item["lap_time_sec"])):
        name = str(r["setup_name"])
        if r["session_id"] == base_rec["session_id"]:
            continue
        # Check how many non-ergonomic knobs differ from base_rec
        diff_n = sum(
            1
            for k, v in r["kv"].items()
            if k in base_rec["kv"]
            and _classify_subsystem(k, str((specs.get(k) or {}).get("leaf") or "")) is not None
            and abs(v - base_rec["kv"][k]) > 0.45 * max(float((specs.get(k) or {}).get("step") or 1.0), 1e-4)
        )
        if diff_n >= 2 and (name not in seen_setup_names or not distinct_donors):
            seen_setup_names.add(name)
            distinct_donors.append(r)

    # Candidate hybrid blueprints: combine Base + proven Donor Subsystems (never copying entire setup!)
    raw_recipes: list[tuple[str, str, dict[str, dict[str, Any]]]] = []

    # Recipe 1: Pillar-driven All-Star Hybrid (every subsystem where a non-base winner beat base)
    all_star_map: dict[str, dict[str, Any]] = {}
    for sub in ("aero_platform", "mechanical_alignment", "shocks", "tires"):
        w = winner_by_sub.get(sub)
        if w is not None and w["session_id"] != base_rec["session_id"]:
            all_star_map[sub] = w
    if all_star_map and len(all_star_map) < 4:
        raw_recipes.append((
            "Telemetry Pillar Hybrid",
            "Keeps your fastest baseline foundation and grafts the top-performing subsystems from other runs.",
            all_star_map,
        ))

    # Recipe 2 & 3: Targeted subsystem transplants from strongest distinct donor setup
    primary_donor = distinct_donors[0] if distinct_donors else None
    if primary_donor is not None:
        raw_recipes.append((
            f"Base Grip + {primary_donor['setup_name']} Aero & Tire",
            f"Keeps {base_rec['setup_name']}'s springs, alignment & dampers while testing {primary_donor['setup_name']}'s ride-height platform & pressures.",
            {"aero_platform": primary_donor, "tires": primary_donor},
        ))
        raw_recipes.append((
            f"Base Platform + {primary_donor['setup_name']} Mechanical & Shocks",
            f"Keeps {base_rec['setup_name']}'s aero platform & pressures while grafting {primary_donor['setup_name']}'s springs, ARBs, alignment & dampers.",
            {"mechanical_alignment": primary_donor, "shocks": primary_donor},
        ))
        raw_recipes.append((
            f"Base Setup + {primary_donor['setup_name']} Shocks Only",
            f"Single-subsystem experiment: test {primary_donor['setup_name']}'s shock package on {base_rec['setup_name']}'s chassis.",
            {"shocks": primary_donor},
        ))

    hybrids: list[dict[str, Any]] = []
    seen_sigs: set[tuple[tuple[str, float], ...]] = set()
    for title, rationale, sub_donors in raw_recipes:
        target_kv = dict(base_rec["kv"])
        donor_notes: list[str] = [f"Base Chassis: {base_rec['setup_name']}"]
        grafted_keys = 0
        for sub, donor in sub_donors.items():
            sub_changes = 0
            for k, v in donor["sub_kv"].get(sub, {}).items():
                if k in target_kv:
                    st = max(float((specs.get(k) or {}).get("step") or 1.0), 1e-4)
                    if abs(float(v) - float(target_kv[k])) > 0.45 * st:
                        target_kv[k] = float(v)
                        sub_changes += 1
            if sub_changes > 0:
                grafted_keys += sub_changes
                donor_notes.append(f"+ {_SUBSYSTEM_LABELS[sub]} ({sub_changes} knobs) from {donor['setup_name']}")

        if grafted_keys == 0 or _is_clone_of_any(target_kv):
            continue

        sig = tuple(sorted((k, round(v, 3)) for k, v in target_kv.items()))
        if sig in seen_sigs:
            continue
        seen_sigs.add(sig)

        sim = simulate_car_twin_setup(
            EngineeringSimulateRequest(
                car_path=car_path,
                baseline_session_id=base_rec["session_id"],
                target_knobs=target_kv,
            ),
            db_path=resolved_db,
        )
        retrim_note = None
        cw_d = abs(float(sim["platform"]["cross_weight_delta_pct"]))
        if not sim["tech_compliance"]["is_legal"]:
            retrim_note = "Combining these packages triggers a tech flag — trim 1/64\" perches in the 4-Corner Designer."
        elif cw_d >= 0.4:
            retrim_note = f"Mixing subsystems shifted Cross Weight by {sim['platform']['cross_weight_delta_pct']:+.2f}% — trim perches in 4-Corner Designer if needed."

        hybrids.append({
            "id": f"hybrid_{len(hybrids) + 1}",
            "title": title,
            "rationale": rationale,
            "base_session_id": base_rec["session_id"],
            "base_setup_name": base_rec["setup_name"],
            "donor_summary": donor_notes,
            "target_knobs": target_kv,
            "changes": sim["changes"],
            "changed_count": sim["changed_count"],
            "retrim_note": retrim_note,
            "twin_preview": {
                "is_legal": sim["tech_compliance"]["is_legal"],
                "violations": sim["tech_compliance"]["violations"],
                "cross_weight_sim_pct": sim["platform"]["cross_weight_sim_pct"],
                "cross_weight_delta_pct": sim["platform"]["cross_weight_delta_pct"],
                "dynamic_rake_sim_mm": sim["platform"]["dynamic_rake_sim_mm"],
                "top_speed_delta_kph": sim["aero"]["top_speed_delta_kph"],
                "overall_feel": sim["balance"]["overall_feel"],
                "lf_hs_mm": sim["corners"]["lf"]["hs_avg_rh_sim_mm"],
                "rf_hs_mm": sim["corners"]["rf"]["hs_avg_rh_sim_mm"],
                "rr_hs_mm": sim["corners"]["rr"]["hs_avg_rh_sim_mm"],
            },
        })
        if len(hybrids) >= 3:
            break

    runs_catalog = [
        {
            "session_id": r["session_id"],
            "setup_name": r["setup_name"],
            "lap_time_sec": r["lap_time_sec"],
            "max_speed_kph": r["max_speed_kph"],
            "min_speed_kph": r["min_speed_kph"],
            "shock_hi_pct": r["shock_hi_pct"],
            "omi_score": r["omi_score"],
            "base_knobs": r["kv"],
            "subsystems": r["sub_kv"],
        }
        for r in sorted(eval_runs, key=lambda x: float(x["lap_time_sec"]))
    ]

    return {
        "car_path": car_path,
        "track_name": track_name,
        "run_count": len(track_sessions),
        "clean_run_count": len(clean_runs),
        "base_session_id": base_rec["session_id"],
        "base_setup_name": base_rec["setup_name"],
        "pillars": pillars,
        "hybrids": hybrids,
        "runs_catalog": runs_catalog,
    }

