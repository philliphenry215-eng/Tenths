"""DOE Lab: Design of Experiments screening matrices & Gaussian Process surrogate optimizer."""

from __future__ import annotations

import math
import re
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, Field
from scipy.linalg import inv as scipy_inv, solve
from scipy.stats import norm

from app.db.database import (
    create_doe_study,
    get_car_tech_rules,
    get_doe_study,
    list_doe_studies,
    list_sessions_with_raw_setup,
    update_doe_study_matrix,
)

DoeObjective = Literal["lap_time", "top_speed"]

_NUM_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")
_SKIP_LEAF_KEYS = {
    "UpdateCount",
    "LastHotPressure",
    "LastTempsOMI",
    "LastTempsIMO",
    "TreadRemaining",
    "CornerWeight",
    "CrossWeight",
    "NoseWeight",
    "LinkSlack",
    "SteeringOffset",
    "FrontMc",
    "RearMc",
}
_ERGONOMIC_SKIP_AUTO = {"SteeringPinion", "FrontBrakeBias", "BrakePressureBias", "SteeringOffset"}

_SECTION_PREFIX = {
    "LeftFront": "LF",
    "RightFront": "RF",
    "LeftRear": "LR",
    "RightRear": "RR",
    "Front": "Front",
    "Rear": "Rear",
    "FrontArb": "Front ARB",
    "RearArb": "Rear ARB",
}

_LEAF_LABEL = {
    "ColdPressure": "Cold Pressure",
    "ShockCollarOffset": "Shock Collar",
    "SpringRate": "Spring",
    "RideHeight": "Ride Height",
    "Camber": "Camber",
    "Caster": "Caster",
    "ToeIn": "Toe In",
    "LsCompression": "LS Comp",
    "HsCompression": "HS Comp",
    "HsCompSlope": "HS Comp Slope",
    "LsRebound": "LS Rebound",
    "HsRebound": "HS Rebound",
    "HsRebSlope": "HS Reb Slope",
    "ArbArm": "ARB Position",
    "Preload": "Preload",
    "ArbPreload": "ARB Preload",
    "DiffPreload": "Diff Preload",
    "Attach": "Attached",
    "Diameter": "Diameter",
    "FrontBrakeBias": "Brake Bias",
    "BrakePressureBias": "Brake Bias",
    "FinalDriveRatio": "Gear Ratio",
    "SteeringPinion": "Steering Ratio",
    "WingAngle": "Wing Angle",
    "RearWingAngle": "Rear Wing",
    "BumpRubberGap": "Bump Gap",
}

# Standard Plackett-Burman / Hadamard seed row for L12 (11 factors, 12 runs)
_PB12_SEED = [1, 1, -1, 1, 1, 1, -1, -1, -1, 1, -1]


class DoeAnalyzeRequest(BaseModel):
    """Parameters for fitting a GP surrogate + evaluating setup space on a car/track."""

    car_path: str
    track_name: str
    objective: DoeObjective = "lap_time"
    temp_tolerance_c: float | None = 5.5
    exclude_session_ids: list[int] = Field(default_factory=list)
    selected_knob_keys: list[str] | None = None
    ignore_incidental_drift: bool = True
    allow_extrapolation_steps: int = Field(default=1, ge=0, le=3)


class DoeFactorInput(BaseModel):
    """One factor (knob) + optional custom Low/High test levels for an orthogonal DOE matrix."""

    key: str
    low_value: float | None = None
    high_value: float | None = None


class DoeMatrixRequest(BaseModel):
    """Parameters for generating and saving a standard orthogonal DOE screening matrix."""

    car_path: str
    track_name: str
    name: str | None = None
    objective: DoeObjective = "lap_time"
    factors: list[DoeFactorInput] = Field(min_length=2, max_length=11)
    save_study: bool = True
    auto_repair_tech: bool = True


def _parse_numeric_and_unit(leaf: str, val: Any) -> tuple[float, str] | None:
    """Parse numeric value + canonical SI unit from an iRacing CarSetup leaf."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        fval = float(val)
        if not math.isfinite(fval):
            return None
        if leaf == "Attach":
            return (fval, "flag")
        return (fval, "ratio" if "Ratio" in leaf else "")

    s = str(val).strip()
    if not s:
        return None
    m = _NUM_RE.search(s)
    if not m:
        return None
    num = float(m.group(0))
    if not math.isfinite(num):
        return None

    low = s.lower()
    if s.startswith("P") and "arb" in leaf.lower():
        return (num, "pos")
    if "psi" in low:
        return (round(num / 0.14503774, 2), "kPa")
    if "kpa" in low:
        return (num, "kPa")
    if "lbs/in" in low or "lb/in" in low:
        return (round(num / 5.71014716, 2), "N/mm")
    if "n/mm" in low:
        return (num, "N/mm")
    if "ft-lb" in low or "ft·lb" in low:
        return (round(num / 0.73756215, 2), "Nm")
    if "nm" in low:
        return (num, "Nm")
    if "mm/rev" in low:
        return (num, "mm")
    if "cm" in low:
        return (round(num * 10.0, 2), "mm")
    if "mm" in low:
        return (num, "mm")
    if "deg" in low or "°" in low:
        return (num, "deg")
    if "click" in low:
        return (num, "clicks")
    if "%" in low:
        return (num, "%")
    if leaf == "Attach":
        return (num, "flag")
    return (num, "")


def _classify_knob_meta(dotted_key: str, leaf: str, unit: str) -> tuple[str, str, int]:
    """Return (label, group, default_priority_score) for any CarSetup leaf."""
    parts = dotted_key.split(".")
    sec = parts[-2] if len(parts) >= 2 else ""
    sec_lbl = _SECTION_PREFIX.get(sec, sec)
    leaf_lbl = _LEAF_LABEL.get(leaf, re.sub(r"([a-z])([A-Z])", r"\1 \2", leaf))
    label = f"{sec_lbl} {leaf_lbl}".strip() if sec_lbl and not leaf_lbl.startswith(sec_lbl) else leaf_lbl

    if parts[0] == "Tires" or leaf == "ColdPressure":
        return label, "Tires", 88
    if leaf in ("Camber", "Caster", "ToeIn"):
        prio = 85 if leaf == "ToeIn" else (80 if sec == "RightFront" else 68)
        return label, "Alignment", prio
    if leaf in ("ShockCollarOffset", "RideHeight", "SpringRate", "BumpRubberGap"):
        prio = 82 if leaf == "ShockCollarOffset" else 74
        return label, "Collars & Springs", prio
    if leaf in ("LsCompression", "HsCompression", "HsCompSlope", "LsRebound", "HsRebound", "HsRebSlope"):
        prio = 76 if leaf in ("LsCompression", "LsRebound") else 62
        return label, "Shocks", prio
    if "Arb" in sec or "Arb" in leaf or "Diff" in leaf or leaf == "Attach":
        prio = 65 if leaf in ("ArbArm", "ArbPreload", "DiffPreload") else 45
        return label, "ARBs & Diff", prio
    if "Wing" in leaf or "Brake" in leaf:
        return label, "Aero & Brakes", 78
    return label, "Other", 40


def extract_numeric_garage_knobs(raw_setup: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Flatten every tunable numeric garage setting from raw iRacing CarSetup YAML."""
    if not isinstance(raw_setup, dict) or not raw_setup:
        return {}

    has_collars = False
    chassis = raw_setup.get("Chassis")
    if isinstance(chassis, dict):
        for sec_val in chassis.values():
            if isinstance(sec_val, dict) and "ShockCollarOffset" in sec_val:
                has_collars = True
                break

    out: dict[str, dict[str, Any]] = {}

    def _walk(node: dict[str, Any], prefix: str) -> None:
        for k, v in node.items():
            if k in _SKIP_LEAF_KEYS:
                continue
            if has_collars and k == "RideHeight":
                continue
            dotted = f"{prefix}.{k}" if prefix else k
            if isinstance(v, dict):
                _walk(v, dotted)
            else:
                parsed = _parse_numeric_and_unit(k, v)
                if parsed is None:
                    continue
                val, unit = parsed
                label, group, prio = _classify_knob_meta(dotted, k, unit)
                out[dotted] = {
                    "key": dotted,
                    "leaf": k,
                    "value": float(val),
                    "unit": unit,
                    "label": label,
                    "group": group,
                    "priority_score": prio,
                }

    _walk(raw_setup, "")
    return out


def _default_step_and_bounds(leaf: str, unit: str, obs_vals: list[float]) -> tuple[float, float, float]:
    """Sensible physical click step & bounds per iRacing unit/leaf when history is narrow."""
    v_min = min(obs_vals) if obs_vals else 0.0
    v_max = max(obs_vals) if obs_vals else 0.0

    if leaf == "Attach" or unit == "flag":
        return 1.0, 0.0, 1.0
    if leaf == "ArbArm" or unit == "pos":
        return 1.0, 1.0, max(5.0, v_max)
    if unit == "kPa":
        return 3.447, min(100.0, v_min), max(415.0, v_max)
    if unit == "clicks":
        return 1.0, min(1.0, v_min), max(16.0, v_max)
    if leaf == "ShockCollarOffset":
        # NASCAR Next Gen perches step in 1/64" (0.015625" = 0.396875 mm, shown as ~0.016")
        return 0.3969, min(40.0, v_min - 15.0), max(190.0, v_max + 15.0)
    if leaf == "RideHeight":
        return 1.0, min(10.0, v_min - 10.0), max(120.0, v_max + 10.0)
    if leaf == "SpringRate" or unit == "N/mm":
        step = 8.75 if v_max > 150.0 else 5.0
        return step, max(20.0, min(v_min - 4 * step, 80.0)), max(1100.0, v_max + 4 * step)
    if leaf == "Camber":
        return 0.1, min(-7.5, v_min - 1.0), max(7.5, v_max + 1.0)
    if leaf == "Caster":
        return 0.2, min(0.0, v_min - 2.0), max(18.0, v_max + 2.0)
    if leaf == "ToeIn":
        return 1.0 if abs(v_max - v_min) >= 1.0 or all(abs(x - round(x)) < 1e-4 for x in obs_vals) else 0.2, -12.0, 12.0
    if leaf == "DiffPreload":
        return 5.0, max(0.0, min(0.0, v_min)), max(150.0, v_max)
    if unit == "Nm":
        return 5.0, min(-80.0, v_min - 20.0), max(200.0, v_max + 20.0)
    if unit == "%":
        return 0.2, min(35.0, v_min - 5.0), max(75.0, v_max + 5.0)
    if leaf in ("WingAngle", "RearWingAngle"):
        return 1.0, min(0.0, v_min), max(16.0, v_max)
    if leaf == "FinalDriveRatio":
        return 0.05, min(2.0, v_min - 0.5), max(6.0, v_max + 0.5)

    step = 0.5 if any(abs(x - round(x)) > 1e-4 for x in obs_vals) else 1.0
    span = max(abs(v_max - v_min), 4.0 * step)
    return step, v_min - span, v_max + span


def infer_knob_specs_from_sessions(all_car_sessions: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Build full knob catalog metadata + observed step/bounds across all sessions of a car."""
    by_key_vals: dict[str, list[float]] = {}
    meta_by_key: dict[str, dict[str, Any]] = {}

    for sess in all_car_sessions:
        knobs = extract_numeric_garage_knobs(sess.get("raw_car_setup"))
        # Respect live brake bias override if logged on best clean lap
        live_bb = sess.get("best_lap_live_bias_pct")
        if live_bb is not None and "Chassis.Front.FrontBrakeBias" in knobs:
            knobs["Chassis.Front.FrontBrakeBias"]["value"] = float(live_bb)
        for k, info in knobs.items():
            by_key_vals.setdefault(k, []).append(float(info["value"]))
            meta_by_key[k] = info

    has_collars = any(k.endswith(".ShockCollarOffset") for k in by_key_vals)

    specs: dict[str, dict[str, Any]] = {}
    for k, vals in by_key_vals.items():
        info = meta_by_key[k]
        uniq = sorted({round(v, 4) for v in vals})
        def_step, min_b, max_b = _default_step_and_bounds(info["leaf"], info["unit"], vals)
        if has_collars and info["unit"] == "clicks" and max(vals) <= 10.0:
            max_b = 10.0
        inferred_step = def_step
        if len(uniq) >= 2:
            diffs = [round(uniq[i + 1] - uniq[i], 4) for i in range(len(uniq) - 1) if uniq[i + 1] - uniq[i] >= 0.04]
            if diffs:
                cand_step = min(diffs)
                inferred_step = cand_step if (def_step * 0.4 <= cand_step <= def_step * 2.5) else def_step
        if has_collars and info["leaf"] == "SpringRate":
            max_b = max(805.0, float(max(vals)))
            inferred_step = max(float(inferred_step), 8.75)
        if has_collars and info["leaf"] == "ArbArm":
            min_b = 1.0
            max_b = max(5.0, float(max(vals)))
        if has_collars and info["leaf"] == "Diameter":
            min_b = min(35.0, float(min(vals)))
            max_b = max(51.0, float(max(vals)))
        if has_collars and info["leaf"] == "Camber":
            is_rear = "rear" in k.lower()
            min_b = min(-4.0 if is_rear else -6.0, float(min(vals)))
            max_b = max(4.0 if is_rear else 6.0, float(max(vals)))
        if has_collars and info["leaf"] == "FrontBrakeBias":
            min_b = min(34.0, float(min(vals)))
            max_b = max(65.0, float(max(vals)))
        if info["leaf"] == "ShockCollarOffset":
            inferred_step = 0.3969

        specs[k] = {
            "key": k,
            "leaf": info["leaf"],
            "label": info["label"],
            "unit": info["unit"],
            "group": info["group"],
            "priority_score": info["priority_score"],
            "step": round(float(inferred_step), 4),
            "min_bound": round(float(min_b), 4),
            "max_bound": round(float(max_b), 4),
            "car_min_observed": round(float(min(vals)), 4),
            "car_max_observed": round(float(max(vals)), 4),
            "car_unique_count": len(uniq),
        }
    return specs


def _apply_knob_tech_limits(
    specs: dict[str, dict[str, Any]],
    tech_rules: dict[str, Any] | None,
) -> dict[str, dict[str, Any]]:
    """Clamp knob min_bound/max_bound to user-saved Tech Limits when configured."""
    eff_knobs = ((tech_rules or {}).get("effective") or {}).get("knob_limits") or {}
    if not eff_knobs:
        return specs
    out = {k: dict(v) for k, v in specs.items()}
    for k, rng in eff_knobs.items():
        if k not in out or not isinstance(rng, dict):
            continue
        if rng.get("min") is not None:
            out[k]["min_bound"] = round(float(rng["min"]), 4)
        if rng.get("max") is not None:
            out[k]["max_bound"] = round(float(rng["max"]), 4)
        if out[k]["min_bound"] > out[k]["max_bound"]:
            lo_b, hi_b = out[k]["max_bound"], out[k]["min_bound"]
            out[k]["min_bound"], out[k]["max_bound"] = lo_b, hi_b
    return out


_OUTPUT_LABELS = {
    "lf_rh_mm": "LF Static RH",
    "rf_rh_mm": "RF Static RH",
    "lr_rh_mm": "LR Static RH",
    "rr_rh_mm": "RR Static RH",
    "cross_weight_pct": "Cross Weight",
}

_STATIC_OUTPUT_PATHS: dict[str, tuple[str, ...]] = {
    "lf_rh_mm": ("Chassis", "LeftFront", "RideHeight"),
    "rf_rh_mm": ("Chassis", "RightFront", "RideHeight"),
    "lr_rh_mm": ("Chassis", "LeftRear", "RideHeight"),
    "rr_rh_mm": ("Chassis", "RightRear", "RideHeight"),
    "cross_weight_pct": ("Chassis", "Front", "CrossWeight"),
}

_COLLAR_SPRING_KEYS = (
    "Chassis.LeftFront.ShockCollarOffset",
    "Chassis.RightFront.ShockCollarOffset",
    "Chassis.LeftRear.ShockCollarOffset",
    "Chassis.RightRear.ShockCollarOffset",
    "Chassis.LeftFront.SpringRate",
    "Chassis.RightFront.SpringRate",
    "Chassis.LeftRear.SpringRate",
    "Chassis.RightRear.SpringRate",
)


def _extract_static_outputs(raw_setup: dict[str, Any] | None) -> dict[str, float]:
    """Read static Ride Heights & Cross Weight from raw iRacing CarSetup YAML."""
    out: dict[str, float] = {}
    if not isinstance(raw_setup, dict):
        return out
    for metric, path in _STATIC_OUTPUT_PATHS.items():
        cur: Any = raw_setup
        for seg in path:
            cur = cur.get(seg) if isinstance(cur, dict) else None
        parsed = _parse_numeric_and_unit(path[-1], cur)
        if parsed is not None:
            out[metric] = round(float(parsed[0]), 3)
    return out


def _collar_spring_features(kv: dict[str, float]) -> np.ndarray | None:
    vals = []
    for k in _COLLAR_SPRING_KEYS:
        if k not in kv:
            return None
        v = float(kv[k])
        if "SpringRate" in k:
            if v <= 10.0:
                return None
            vals.append(1000.0 / v)
        else:
            vals.append(v)
    return np.array(vals, dtype=float)


def fit_static_output_model(all_car_sessions: list[dict[str, Any]]) -> dict[str, Any]:
    """Build observed static envelope + empirical Collar/Spring -> Ride Height & CW predictor."""
    envelope: dict[str, dict[str, Any]] = {}
    feat_rows: list[np.ndarray] = []
    out_rows: list[dict[str, float]] = []

    for sess in all_car_sessions:
        raw = sess.get("raw_car_setup")
        st = _extract_static_outputs(raw)
        for m, val in st.items():
            rec = envelope.setdefault(m, {"min": val, "max": val, "count": 0})
            rec["min"] = round(min(rec["min"], val), 3)
            rec["max"] = round(max(rec["max"], val), 3)
            rec["count"] += 1
        kv = _session_knob_values(sess)
        fv = _collar_spring_features(kv)
        if fv is not None and st:
            feat_rows.append(fv)
            out_rows.append(st)

    models: dict[str, np.ndarray] = {}
    if len(feat_rows) >= 10:
        X = np.array(feat_rows, dtype=float)
        for m in _STATIC_OUTPUT_PATHS:
            pairs = [(X[i], out_rows[i][m]) for i in range(len(out_rows)) if m in out_rows[i]]
            if len(pairs) < 10:
                continue
            Xm = np.column_stack([np.ones(len(pairs)), np.array([p[0] for p in pairs])])
            ym = np.array([p[1] for p in pairs], dtype=float)
            reg = np.diag([0.0] + [1e-4] * 8)
            try:
                w = solve(Xm.T @ Xm + reg, Xm.T @ ym)
                models[m] = np.asarray(w[1:], dtype=float)
            except Exception:
                pass

    gp_bundle: dict[str, Any] = {}
    if len(all_car_sessions) >= 8:
        try:
            from app.physics.car_twin import fit_static_gp_bundle

            gp_bundle = fit_static_gp_bundle(all_car_sessions)
        except Exception:
            gp_bundle = {}

    return {
        "envelope": envelope,
        "slopes": models,
        "gp_bundle": gp_bundle,
    }


def predict_static_outputs(
    target_kv: dict[str, float],
    base_kv: dict[str, float],
    base_static: dict[str, float],
    static_model: dict[str, Any],
) -> dict[str, float]:
    """Predict static LF/RF/LR/RR Ride Heights & Cross Weight from setup delta."""
    gp_bundle = static_model.get("gp_bundle") or {}
    if gp_bundle and gp_bundle.get("models"):
        try:
            from app.physics.car_twin import predict_twin_static_bundle

            pred, _ = predict_twin_static_bundle(gp_bundle, target_kv, base_kv, base_static)
            return pred
        except Exception:
            pass

    out = dict(base_static)
    # Direct RH knobs (e.g., GT3 cars without ShockCollarOffset)
    for k, m in [
        ("Chassis.LeftFront.RideHeight", "lf_rh_mm"),
        ("Chassis.RightFront.RideHeight", "rf_rh_mm"),
        ("Chassis.LeftRear.RideHeight", "lr_rh_mm"),
        ("Chassis.RightRear.RideHeight", "rr_rh_mm"),
    ]:
        if k in target_kv:
            out[m] = round(float(target_kv[k]), 2)

    slopes: dict[str, np.ndarray] = static_model.get("slopes") or {}
    if slopes:
        f_base = _collar_spring_features(base_kv)
        f_targ = _collar_spring_features(target_kv)
        if f_base is not None and f_targ is not None:
            df = f_targ - f_base
            for m, w_vec in slopes.items():
                if m in base_static:
                    out[m] = round(float(base_static[m] + float(df @ w_vec)), 2)
    return out


def evaluate_tech_compliance(
    *,
    target_kv: dict[str, float],
    base_kv: dict[str, float],
    base_static: dict[str, float],
    static_model: dict[str, Any],
    tech_rules: dict[str, Any] | None,
    specs: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Check whether a setup passes all saved per-knob and coupled static ride-height tech rules."""
    pred_out = predict_static_outputs(target_kv, base_kv, base_static, static_model)
    eff = (tech_rules or {}).get("effective") or {}
    knob_lims = eff.get("knob_limits") or {}
    out_lims = eff.get("output_limits") or {}
    violations: list[str] = []

    for k, rng in knob_lims.items():
        if k not in target_kv or not isinstance(rng, dict):
            continue
        val = float(target_kv[k])
        lbl = (specs.get(k) or {}).get("label", k)
        unit = (specs.get(k) or {}).get("unit", "")
        if rng.get("min") is not None and val < float(rng["min"]) - 1e-4:
            violations.append(f"{lbl} {val:g} < min {float(rng['min']):g} {unit}".strip())
        if rng.get("max") is not None and val > float(rng["max"]) + 1e-4:
            violations.append(f"{lbl} {val:g} > max {float(rng['max']):g} {unit}".strip())

    for m, rng in out_lims.items():
        if m not in pred_out or not isinstance(rng, dict):
            continue
        val = float(pred_out[m])
        lbl = _OUTPUT_LABELS.get(m, m)
        unit = "%" if "pct" in m else "mm"
        if rng.get("min") is not None and val < float(rng["min"]) - 1e-3:
            violations.append(f"Est. {lbl} {val:.2f} < min {float(rng['min']):g} {unit}")
        if rng.get("max") is not None and val > float(rng["max"]) + 1e-3:
            violations.append(f"Est. {lbl} {val:.2f} > max {float(rng['max']):g} {unit}")

    return {
        "is_legal": len(violations) == 0,
        "violations": violations,
        "predicted_outputs": pred_out,
    }


def _violation_score(
    pred_out: dict[str, float],
    target_kv: dict[str, float],
    tech_rules: dict[str, Any] | None,
) -> float:
    eff = (tech_rules or {}).get("effective") or {}
    score = 0.0
    for k, rng in (eff.get("knob_limits") or {}).items():
        if k not in target_kv or not isinstance(rng, dict):
            continue
        v = float(target_kv[k])
        if rng.get("min") is not None and v < float(rng["min"]):
            score += float(rng["min"]) - v
        if rng.get("max") is not None and v > float(rng["max"]):
            score += v - float(rng["max"])
    for m, rng in (eff.get("output_limits") or {}).items():
        if m not in pred_out or not isinstance(rng, dict):
            continue
        v = float(pred_out[m])
        if rng.get("min") is not None and v < float(rng["min"]):
            score += (float(rng["min"]) - v) * 2.0
        if rng.get("max") is not None and v > float(rng["max"]):
            score += (v - float(rng["max"])) * 2.0
    return score


def _auto_repair_targets_for_tech(
    *,
    factor_keys: list[str],
    target_kv: dict[str, float],
    base_kv: dict[str, float],
    base_static: dict[str, float],
    static_model: dict[str, Any],
    tech_rules: dict[str, Any] | None,
    specs: dict[str, dict[str, Any]],
) -> tuple[dict[str, float], dict[str, Any], list[str]]:
    """Nudge offending factor knobs toward baseline step-by-step until tech-legal (up to 16 moves)."""
    cur_kv = dict(target_kv)
    comp = evaluate_tech_compliance(
        target_kv=cur_kv,
        base_kv=base_kv,
        base_static=base_static,
        static_model=static_model,
        tech_rules=tech_rules,
        specs=specs,
    )
    if comp["is_legal"]:
        return cur_kv, comp, []

    notes: list[str] = []
    # Clamp individual knob limits first
    eff_knobs = ((tech_rules or {}).get("effective") or {}).get("knob_limits") or {}
    for fk in factor_keys:
        rng = eff_knobs.get(fk)
        if not isinstance(rng, dict):
            continue
        sp = specs.get(fk) or {}
        st = float(sp.get("step") or 1.0)
        lo_b = float(sp.get("min_bound") or -1e9)
        hi_b = float(sp.get("max_bound") or 1e9)
        v = float(cur_kv[fk])
        if rng.get("min") is not None and v < float(rng["min"]):
            cur_kv[fk] = _snap_val(float(rng["min"]), float(base_kv[fk]), st, lo_b, hi_b)
        if rng.get("max") is not None and v > float(rng["max"]):
            cur_kv[fk] = _snap_val(float(rng["max"]), float(base_kv[fk]), st, lo_b, hi_b)

    comp = evaluate_tech_compliance(
        target_kv=cur_kv,
        base_kv=base_kv,
        base_static=base_static,
        static_model=static_model,
        tech_rules=tech_rules,
        specs=specs,
    )
    if comp["is_legal"]:
        return cur_kv, comp, ["Clamped knob values inside saved Tech Limits."]

    # Iterative repair for coupled static ride heights / cross weight
    adjusted_keys: set[str] = set()
    for _step in range(32):
        cur_score = _violation_score(comp["predicted_outputs"], cur_kv, tech_rules)
        if comp["is_legal"] or cur_score <= 1e-6:
            break
        best_move: tuple[str, float, float, dict[str, Any]] | None = None
        for fk in factor_keys:
            sp = specs.get(fk)
            if not sp:
                continue
            st = float(sp["step"])
            lo_b = float(sp["min_bound"])
            hi_b = float(sp["max_bound"])
            cur_v = float(cur_kv[fk])
            for direction in (-1.0, 1.0):
                cand_v = _snap_val(cur_v + direction * st, float(base_kv[fk]), st, lo_b, hi_b)
                if abs(cand_v - cur_v) < 1e-5:
                    continue
                trial = dict(cur_kv)
                trial[fk] = cand_v
                t_comp = evaluate_tech_compliance(
                    target_kv=trial,
                    base_kv=base_kv,
                    base_static=base_static,
                    static_model=static_model,
                    tech_rules=tech_rules,
                    specs=specs,
                )
                sc = _violation_score(t_comp["predicted_outputs"], trial, tech_rules)
                if best_move is None or sc < best_move[2] - 1e-6:
                    best_move = (fk, cand_v, sc, t_comp)
        if best_move is None or best_move[2] >= cur_score - 1e-6:
            break
        fk, nv, _, comp = best_move
        cur_kv[fk] = nv
        adjusted_keys.add((specs.get(fk) or {}).get("label", fk))

    if adjusted_keys:
        notes.append(f"Auto-adjusted {', '.join(sorted(adjusted_keys))} to satisfy static tech limits.")
    return cur_kv, comp, notes


def _session_knob_values(sess: dict[str, Any]) -> dict[str, float]:
    """Return {dotted_key: float_value} for one session including live brake bias override."""
    knobs = extract_numeric_garage_knobs(sess.get("raw_car_setup"))
    out = {k: float(v["value"]) for k, v in knobs.items()}
    live_bb = sess.get("best_lap_live_bias_pct")
    if live_bb is not None and "Chassis.Front.FrontBrakeBias" in out:
        out["Chassis.Front.FrontBrakeBias"] = float(live_bb)
    return out


def _snap_val(val: float, base: float, step: float, lo: float, hi: float) -> float:
    if step <= 1e-6:
        return round(max(lo, min(hi, val)), 3)
    steps = round((val - base) / step)
    snapped = base + steps * step
    clamped = max(lo, min(hi, snapped))
    return round(clamped, 3)


def _trend_features(Z: np.ndarray, mode: str) -> np.ndarray:
    """Build Ridge mean-function basis matrix for Universal Kriging."""
    if mode == "const":
        return np.ones((Z.shape[0], 1), dtype=float)
    if mode == "linear":
        return np.column_stack([np.ones(Z.shape[0], dtype=float), Z])
    return np.column_stack([np.ones(Z.shape[0], dtype=float), Z, (Z - 0.5) ** 2])


def _fit_ridge_trend(P: np.ndarray, y_vec: np.ndarray, lam_t: float) -> np.ndarray:
    if P.shape[1] == 1:
        return np.array([float(np.mean(y_vec))], dtype=float)
    reg = np.diag([0.0] + [lam_t] * (P.shape[1] - 1))
    return solve(P.T @ P + reg, P.T @ y_vec)


def _fit_gp_and_loo(
    Xn: np.ndarray,
    y_opt: np.ndarray,
) -> tuple[str, float, float, float, float, np.ndarray, float, float]:
    """Select Universal Kriging (trend mode + RBF lengthscale + nugget) via Leave-One-Out CV."""
    n, d = Xn.shape
    d2_full = np.sum((Xn[:, None, :] - Xn[None, :, :]) ** 2, axis=-1)
    y_var = max(float(np.var(y_opt)), 1e-6)
    mu0 = float(np.mean(y_opt))

    modes = ["const", "linear"]
    if n >= 2 * d + 2:
        modes.append("quad")

    best_mode = "const"
    best_lam = 0.15
    best_ell = 1.5
    best_sn2 = 0.05
    best_rmse = float("inf")
    best_preds = np.full(n, mu0, dtype=float)

    for mode in modes:
        P_all = _trend_features(Xn, mode)
        lam_choices = (0.0,) if mode == "const" else (0.01, 0.25)
        for lam_t in lam_choices:
            for ell in (0.75, 1.25, 2.0, 3.0):
                K_base = np.exp(-0.5 * d2_full / (ell ** 2))
                for sn2 in (0.005, 0.03, 0.15):
                    if n > 25:
                        try:
                            w_all = _fit_ridge_trend(P_all, y_opt, lam_t)
                            r_all = y_opt - P_all @ w_all
                            K_full = K_base + sn2 * np.eye(n)
                            K_inv = scipy_inv(K_full + 1e-6 * np.eye(n), check_finite=False)
                            alpha_all = K_inv @ r_all
                            loo = y_opt - alpha_all / np.maximum(np.diag(K_inv), 1e-8)
                            ok = True
                        except Exception:
                            ok = False
                    else:
                        loo = np.empty(n, dtype=float)
                        ok = True
                        for i in range(n):
                            mask = np.arange(n) != i
                            P_tr = P_all[mask]
                            P_te = P_all[i : i + 1]
                            y_tr = y_opt[mask]
                            try:
                                w = _fit_ridge_trend(P_tr, y_tr, lam_t)
                                r_tr = y_tr - P_tr @ w
                                K_tr = K_base[np.ix_(mask, mask)] + sn2 * np.eye(n - 1)
                                alpha = solve(K_tr, r_tr, assume_a="pos")
                            except Exception:
                                try:
                                    w = _fit_ridge_trend(P_tr, y_tr, max(lam_t, 0.1))
                                    r_tr = y_tr - P_tr @ w
                                    K_tr = K_base[np.ix_(mask, mask)] + max(sn2, 0.01) * np.eye(n - 1)
                                    alpha = solve(K_tr + 1e-3 * np.eye(n - 1), r_tr)
                                except Exception:
                                    ok = False
                                    break
                            k_star = K_base[i, mask]
                            loo[i] = float((P_te @ w)[0] + k_star @ alpha)
                    if not ok:
                        continue
                    rmse = float(np.sqrt(np.mean((y_opt - loo) ** 2)))
                    if rmse < best_rmse:
                        best_rmse = rmse
                        best_mode = mode
                        best_lam = lam_t
                        best_ell = ell
                        best_sn2 = sn2
                        best_preds = loo

    P_full = _trend_features(Xn, best_mode)
    w_full = _fit_ridge_trend(P_full, y_opt, best_lam)
    r_full = y_opt - P_full @ w_full
    sigma2 = max(float(np.var(r_full)), float(best_rmse ** 2) * 0.5, min(y_var, 1e-6), 1e-6)

    ss_tot = float(np.sum((y_opt - mu0) ** 2))
    ss_res = float(np.sum((y_opt - best_preds) ** 2))
    loo_r2 = 1.0 - (ss_res / ss_tot) if ss_tot > 1e-9 else 0.0

    return best_mode, best_lam, best_ell, best_sn2, sigma2, best_preds, float(best_rmse), float(loo_r2)


def _gp_predict_batch(
    C_n: np.ndarray,
    Xn: np.ndarray,
    y_opt: np.ndarray,
    trend_mode: str,
    lam_t: float,
    ell: float,
    sn2: float,
    sigma2: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Vectorized Universal Kriging posterior mean and std for candidate rows C_n."""
    n = len(y_opt)
    P_tr = _trend_features(Xn, trend_mode)
    P_c = _trend_features(C_n, trend_mode)
    w = _fit_ridge_trend(P_tr, y_opt, lam_t)
    r_tr = y_opt - P_tr @ w

    d2_tr = np.sum((Xn[:, None, :] - Xn[None, :, :]) ** 2, axis=-1)
    K = np.exp(-0.5 * d2_tr / (ell ** 2)) + sn2 * np.eye(n)
    try:
        K_inv = scipy_inv(K + 1e-6 * np.eye(n), check_finite=False)
    except Exception:
        K_inv = np.linalg.pinv(K)

    alpha = K_inv @ r_tr
    d2_c = np.sum((C_n[:, None, :] - Xn[None, :, :]) ** 2, axis=-1)
    k_c = np.exp(-0.5 * d2_c / (ell ** 2))
    mu = (P_c @ w) + (k_c @ alpha)

    k_quad = np.einsum("ij,jk,ik->i", k_c, K_inv, k_c)
    var_norm = np.clip(1.0 + sn2 - k_quad, 1e-4, 2.0)
    std = np.sqrt(var_norm * sigma2)
    return mu, std


def match_study_runs_to_sessions(
    study: dict[str, Any],
    track_sessions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Attach live .ibt completion & measured performance to every row in a saved DOE study."""
    factors = study.get("factors", [])
    matrix = study.get("matrix", [])
    best_base_val = None
    base_sid = study.get("base_session_id")
    obj = study.get("objective", "lap_time")

    sess_knobs: list[tuple[dict[str, Any], dict[str, float]]] = []
    for s in track_sessions:
        if not s.get("best_clean_lap_time_sec"):
            continue
        kv = _session_knob_values(s)
        sess_knobs.append((s, kv))
        if base_sid is not None and int(s["id"]) == int(base_sid):
            best_base_val = (
                float(s["best_clean_lap_time_sec"])
                if obj == "lap_time"
                else float(s.get("best_lap_max_speed_mps") or 0.0) * 3.6
            )

    if best_base_val is None and sess_knobs:
        if obj == "lap_time":
            best_base_val = min(float(s["best_clean_lap_time_sec"]) for s, _ in sess_knobs)
        else:
            best_base_val = max(float(s.get("best_lap_max_speed_mps") or 0.0) * 3.6 for s, _ in sess_knobs)

    enriched_rows: list[dict[str, Any]] = []
    completed_count = 0

    for row in matrix:
        row_copy = dict(row)
        if row_copy.get("status") == "failed_tech":
            row_copy["matched_session_id"] = None
            row_copy["matched_file_name"] = None
            row_copy["matched_metric"] = None
            row_copy["matched_delta"] = None
            enriched_rows.append(row_copy)
            continue
        targets = row.get("target_values", {})
        best_match: dict[str, Any] | None = None
        for s, kv in sess_knobs:
            matched_all = True
            for fac in factors:
                fk = str(fac["key"])
                step = float(fac.get("step") or 1.0)
                low_v = fac.get("low_value")
                high_v = fac.get("high_value")
                span = abs(float(high_v) - float(low_v)) if (low_v is not None and high_v is not None) else 0.0
                tol = max(0.75 * step, 0.22 * span, 0.05)
                if span > 1e-6:
                    tol = min(tol, 0.45 * span)
                if fk not in targets or fk not in kv:
                    matched_all = False
                    break
                if abs(float(kv[fk]) - float(targets[fk])) > tol:
                    matched_all = False
                    break
            if not matched_all:
                continue
            if best_match is None:
                best_match = s
            else:
                if obj == "lap_time":
                    if float(s["best_clean_lap_time_sec"]) < float(best_match["best_clean_lap_time_sec"]):
                        best_match = s
                else:
                    if float(s.get("best_lap_max_speed_mps") or 0.0) > float(best_match.get("best_lap_max_speed_mps") or 0.0):
                        best_match = s

        row_copy = dict(row)
        if best_match is not None:
            completed_count += 1
            metric_val = (
                float(best_match["best_clean_lap_time_sec"])
                if obj == "lap_time"
                else float(best_match.get("best_lap_max_speed_mps") or 0.0) * 3.6
            )
            delta_val = (metric_val - best_base_val) if best_base_val is not None else None
            row_copy["status"] = "completed"
            row_copy["matched_session_id"] = int(best_match["id"])
            row_copy["matched_file_name"] = best_match.get("file_name")
            row_copy["matched_metric"] = round(metric_val, 4)
            row_copy["matched_delta"] = round(delta_val, 4) if delta_val is not None else None
        else:
            row_copy["status"] = "pending"
            row_copy["matched_session_id"] = None
            row_copy["matched_file_name"] = None
            row_copy["matched_metric"] = None
            row_copy["matched_delta"] = None
        enriched_rows.append(row_copy)

    out = dict(study)
    out["matrix"] = enriched_rows
    out["completed_count"] = completed_count
    out["total_runs"] = len(enriched_rows)
    return out


def analyze_doe_track(req: DoeAnalyzeRequest, db_path: Any = None) -> dict[str, Any] | None:
    """Fit a multi-knob GP + Ridge surrogate to real track sessions and formulate best setups."""
    all_car_sessions = list_sessions_with_raw_setup(req.car_path, track_name=None, db_path=db_path)
    if not all_car_sessions:
        return None

    track_sessions = [s for s in all_car_sessions if str(s["track_name"]) == req.track_name]
    if not track_sessions:
        return None

    tech_rules = get_car_tech_rules(req.car_path, track_name=req.track_name, db_path=db_path)
    specs = _apply_knob_tech_limits(infer_knob_specs_from_sessions(all_car_sessions), tech_rules)
    static_model = fit_static_output_model(all_car_sessions)
    clean_track = [s for s in track_sessions if s.get("best_clean_lap_time_sec") and float(s["best_clean_lap_time_sec"]) > 0]
    if not clean_track:
        return None

    if req.objective == "lap_time":
        best_sess = min(clean_track, key=lambda s: float(s["best_clean_lap_time_sec"]))
    else:
        best_sess = max(clean_track, key=lambda s: float(s.get("best_lap_max_speed_mps") or 0.0))

    ref_temp = best_sess.get("track_temp_c")
    excluded_set = set(int(x) for x in req.exclude_session_ids)

    included_sessions: list[dict[str, Any]] = []
    run_table: list[dict[str, Any]] = []
    for s in track_sessions:
        sid = int(s["id"])
        bt = s.get("best_clean_lap_time_sec")
        spd_mps = s.get("best_lap_max_speed_mps")
        max_kph = round(float(spd_mps) * 3.6, 2) if spd_mps is not None else None
        excl_reason: str | None = None
        if not bt or float(bt) <= 0:
            excl_reason = "No clean lap"
        elif req.objective == "top_speed" and (spd_mps is None or float(spd_mps) <= 0):
            excl_reason = "Missing speed channel"
        elif sid in excluded_set:
            excl_reason = "Manually excluded"
        elif (
            req.temp_tolerance_c is not None
            and ref_temp is not None
            and s.get("track_temp_c") is not None
            and abs(float(s["track_temp_c"]) - float(ref_temp)) > float(req.temp_tolerance_c)
        ):
            excl_reason = f"Track temp {float(s['track_temp_c']) - float(ref_temp):+.1f}°C outside window"

        is_inc = excl_reason is None
        if is_inc:
            included_sessions.append(s)

        run_table.append(
            {
                "session_id": sid,
                "file_name": s.get("file_name"),
                "setup_name": s.get("setup_name"),
                "recorded_at": s.get("recorded_at"),
                "lap_time_sec": round(float(bt), 4) if bt else None,
                "max_speed_kph": max_kph,
                "track_temp_c": round(float(s["track_temp_c"]), 1) if s.get("track_temp_c") is not None else None,
                "included": is_inc,
                "exclusion_reason": excl_reason,
                "predicted_metric": None,
                "residual": None,
            }
        )

    # Extract baseline values from best included run (or overall best)
    base_sess = (
        min(included_sessions, key=lambda s: float(s["best_clean_lap_time_sec"]))
        if included_sessions and req.objective == "lap_time"
        else (
            max(included_sessions, key=lambda s: float(s.get("best_lap_max_speed_mps") or 0.0))
            if included_sessions
            else best_sess
        )
    )
    base_kv = _session_knob_values(base_sess)
    base_static = _extract_static_outputs(base_sess.get("raw_car_setup"))
    inc_kvs = [_session_knob_values(s) for s in included_sessions]

    # Build complete knob catalog on this track
    knob_catalog: list[dict[str, Any]] = []
    varying_keys: list[str] = []
    for k, sp in specs.items():
        if k not in base_kv:
            continue
        vals = [kv[k] for kv in inc_kvs if k in kv]
        if not vals:
            vals = [base_kv[k]]
        obs_min = float(min(vals))
        obs_max = float(max(vals))
        uniq_cnt = len({round(v, 4) for v in vals})
        span = obs_max - obs_min
        tested = uniq_cnt > 1 and span > 1e-6

        incidental_drift = (
            req.ignore_incidental_drift
            and sp["leaf"] in ("Camber", "Caster")
            and span <= 0.16
        )
        ergonomic_skip = not req.selected_knob_keys and sp["leaf"] in _ERGONOMIC_SKIP_AUTO
        if tested and not incidental_drift and not ergonomic_skip:
            varying_keys.append(k)

        knob_catalog.append(
            {
                "key": k,
                "leaf": sp["leaf"],
                "label": sp["label"],
                "unit": sp["unit"],
                "group": sp["group"],
                "step": sp["step"],
                "base_value": round(float(base_kv[k]), 4),
                "min_observed": round(obs_min, 4),
                "max_observed": round(obs_max, 4),
                "min_bound": sp["min_bound"],
                "max_bound": sp["max_bound"],
                "unique_count": uniq_cnt,
                "tested": tested and not incidental_drift,
                "incidental_only": incidental_drift,
                "priority_score": sp["priority_score"],
            }
        )

    knob_catalog.sort(key=lambda item: (0 if item["tested"] else 1, -item["priority_score"], item["label"]))

    # Determine active modeling keys
    if req.selected_knob_keys:
        active_keys = [k for k in req.selected_knob_keys if k in varying_keys]
    else:
        active_keys = list(varying_keys)

    # Top untested high-leverage knobs for 1-click Orthogonal Screening
    untested_candidates = [
        item for item in knob_catalog
        if not item["tested"] and item["unit"] != "flag" and item["leaf"] not in ("Caster", "Diameter", "SteeringPinion")
    ]
    untested_candidates.sort(key=lambda x: (-x["priority_score"], x["label"]))
    auto_pick_untested_keys = [item["key"] for item in untested_candidates[:5]]

    # Match any saved DOE studies on this car/track
    raw_studies = list_doe_studies(car_path=req.car_path, track_name=req.track_name, db_path=db_path)
    saved_studies = [match_study_runs_to_sessions(st, track_sessions) for st in raw_studies]

    n_inc = len(included_sessions)
    n_dim = len(active_keys)
    metric_unit = "s" if req.objective == "lap_time" else "km/h"
    best_metric_val = (
        float(base_sess["best_clean_lap_time_sec"])
        if req.objective == "lap_time"
        else float(base_sess.get("best_lap_max_speed_mps") or 0.0) * 3.6
    )

    if n_inc < 3 or n_dim == 0:
        return {
            "car_path": req.car_path,
            "car_name": base_sess["car_name"],
            "track_name": req.track_name,
            "track_display_name": base_sess["track_display_name"],
            "objective": req.objective,
            "metric_unit": metric_unit,
            "base_session_id": int(base_sess["id"]),
            "base_metric": round(best_metric_val, 4),
            "included_run_count": n_inc,
            "active_knob_count": n_dim,
            "active_knob_keys": active_keys,
            "confidence_tier": "insufficient_data",
            "confidence_summary": (
                f"Only {n_inc} clean run(s) and {n_dim} varied knob(s) available. "
                "Generate and log at least 4 orthogonal runs below to fit a predictive surrogate."
            ),
            "loo_rmse": None,
            "loo_r2": None,
            "knob_effects": [],
            "formulated_setups": [],
            "next_adaptive_runs": [],
            "knob_catalog": knob_catalog,
            "auto_pick_untested_keys": auto_pick_untested_keys,
            "run_table": run_table,
            "saved_studies": saved_studies,
            "tech_rules": tech_rules,
            "observed_output_envelope": static_model["envelope"],
            "base_static_outputs": base_static,
        }

    # Build design matrix X (n_inc x n_dim) & response vector y (in display units: sec or km/h)
    X = np.array([[kv.get(k, base_kv[k]) for k in active_keys] for kv in inc_kvs], dtype=float)
    y = np.array(
        [
            float(s["best_clean_lap_time_sec"])
            if req.objective == "lap_time"
            else float(s.get("best_lap_max_speed_mps") or 0.0) * 3.6
            for s in included_sessions
        ],
        dtype=float,
    )
    minimize = req.objective == "lap_time"
    y_opt = y if minimize else -y

    obs_min_v = X.min(axis=0)
    obs_max_v = X.max(axis=0)
    span_v = np.where(obs_max_v - obs_min_v > 1e-9, obs_max_v - obs_min_v, 1.0)
    Xn = (X - obs_min_v) / span_v

    # 1. Ridge main-effects (always on signed natural metric y so negative=faster for lap_time, positive=faster for speed)
    lam_ridge = 0.35
    X_aug = np.column_stack([np.ones(n_inc), Xn])
    reg = np.diag([0.0] + [lam_ridge] * n_dim)
    w_ridge = solve(X_aug.T @ X_aug + reg, X_aug.T @ y)
    coefs = w_ridge[1:]
    abs_sum = float(np.sum(np.abs(coefs))) or 1.0

    knob_effects: list[dict[str, Any]] = []
    for idx, k in enumerate(active_keys):
        sp = specs[k]
        c_span = float(coefs[idx])
        s_range = float(span_v[idx])
        per_step = c_span * (float(sp["step"]) / s_range) if s_range > 1e-9 else c_span
        faster_higher = (c_span > 0) if not minimize else (c_span < 0)
        knob_effects.append(
            {
                "key": k,
                "label": sp["label"],
                "unit": sp["unit"],
                "group": sp["group"],
                "step": sp["step"],
                "min_observed": round(float(obs_min_v[idx]), 4),
                "max_observed": round(float(obs_max_v[idx]), 4),
                "span_effect": round(c_span, 4),
                "effect_per_step": round(per_step, 4),
                "impact_pct": round(abs(c_span) / abs_sum * 100.0, 1),
                "direction_label": "Higher is faster" if faster_higher else "Lower is faster",
                "favorable_effect": round(-c_span if minimize else c_span, 4),
            }
        )
    knob_effects.sort(key=lambda e: abs(e["span_effect"]), reverse=True)

    # 2. Universal RSM + Gaussian Process Surrogate + Leave-One-Out Cross-Validation
    trend_mode, lam_t, ell, sn2, sigma2, loo_opt, loo_rmse, loo_r2 = _fit_gp_and_loo(Xn, y_opt)
    loo_display = loo_opt if minimize else -loo_opt

    run_by_id = {int(s["id"]): idx for idx, s in enumerate(included_sessions)}
    for row in run_table:
        idx = run_by_id.get(int(row["session_id"]))
        if idx is not None:
            actual = float(y[idx])
            pred = float(loo_display[idx])
            row["predicted_metric"] = round(pred, 4)
            row["residual"] = round(actual - pred, 4)

    if n_inc >= max(6, n_dim + 3) and loo_r2 >= 0.65:
        conf_tier = "high"
        conf_summary = (
            f"High model confidence ({n_inc} runs, {n_dim} varied knobs, LOO R²={loo_r2:.2f}, error ±{loo_rmse:.3f} {metric_unit}). "
            "Predictions reliably reflect iRacing's measured response."
        )
    elif loo_r2 >= 0.25 and n_inc >= max(5, n_dim):
        conf_tier = "moderate"
        conf_summary = (
            f"Moderate model confidence ({n_inc} runs, {n_dim} varied knobs, LOO R²={loo_r2:.2f}, error ±{loo_rmse:.3f} {metric_unit}). "
            "Treat predicted combinations as strong directional candidates and confirm on track."
        )
    else:
        conf_tier = "underdetermined"
        conf_summary = (
            f"Underdetermined right now ({n_inc} runs across {n_dim} varied knobs, LOO R²={loo_r2:.2f}, error ±{loo_rmse:.3f} {metric_unit}). "
            "More knobs moved together than clean runs logged — run an Orthogonal DOE Matrix below (and map untested levers) to lock in a true optimum."
        )

    # 3. Discrete 8,000-Candidate Multi-Knob Search + Coordinate Refinement
    rng = np.random.default_rng(42)
    extra = int(req.allow_extrapolation_steps)
    steps_arr = np.array([float(specs[k]["step"]) for k in active_keys], dtype=float)
    lo_b = np.array([float(specs[k]["min_bound"]) for k in active_keys], dtype=float)
    hi_b = np.array([float(specs[k]["max_bound"]) for k in active_keys], dtype=float)
    base_vec = np.array([float(base_kv[k]) for k in active_keys], dtype=float)

    search_lo = np.maximum(lo_b, obs_min_v - extra * steps_arr)
    search_hi = np.minimum(hi_b, obs_max_v + extra * steps_arr)

    # When >10 knobs vary across different setup packages, focus search on the top 8 engineering levers
    # while holding remaining knobs fixed at baseline so DOE never acts as a wholesale setup copier.
    eff_by_key = {e["key"]: e for e in knob_effects}
    if not req.selected_knob_keys and n_dim > 10:
        ranked_indices = sorted(
            range(n_dim),
            key=lambda j: abs(float(eff_by_key[active_keys[j]]["span_effect"]))
            * (1.25 if specs[active_keys[j]]["group"] in ("Collars & Springs", "Alignment", "Tires", "ARBs & Diff", "Aero & Brakes") else 0.85),
            reverse=True,
        )
        focused_idx = sorted(ranked_indices[:8])
    else:
        focused_idx = list(range(n_dim))
    focused_mask = np.zeros(n_dim, dtype=bool)
    focused_mask[focused_idx] = True

    # Sample inside exact observed box + slightly extended + local perturbations (focused columns only)
    n_box = 4200
    n_ext = 3200
    n_loc = 600
    c_box = obs_min_v + rng.random((n_box, n_dim)) * np.maximum(obs_max_v - obs_min_v, 0.0)
    c_ext = search_lo + rng.random((n_ext, n_dim)) * np.maximum(search_hi - search_lo, 0.0)
    loc_idx = rng.integers(0, n_inc, size=n_loc)
    loc_jitter = rng.integers(-2, 3, size=(n_loc, n_dim)) * steps_arr
    c_loc = np.clip(X[loc_idx] + loc_jitter, search_lo, search_hi)
    C_raw = np.vstack([c_box, c_ext, c_loc])
    if not np.all(focused_mask):
        C_raw[:, ~focused_mask] = base_vec[~focused_mask]

    # Snap every column to exact legal steps
    C_snap = np.empty_like(C_raw)
    for j in range(n_dim):
        if not focused_mask[j]:
            C_snap[:, j] = round(float(base_vec[j]), 4)
            continue
        st = max(steps_arr[j], 1e-6)
        b0 = base_vec[j]
        n_steps = np.round((C_raw[:, j] - b0) / st)
        C_snap[:, j] = np.clip(b0 + n_steps * st, lo_b[j], hi_b[j])
        C_snap[:, j] = np.round(C_snap[:, j], 3)

    # Deduplicate candidate vectors cleanly
    _, uniq_idx = np.unique(np.round(C_snap, 3), axis=0, return_index=True)
    C_cand = C_snap[np.sort(uniq_idx)]
    C_n = (C_cand - obs_min_v) / span_v

    mu_opt, std_pred = _gp_predict_batch(C_n, Xn, y_opt, trend_mode, lam_t, ell, sn2, sigma2)

    # Coordinate refinement on top 10 GP mean candidates (focused engineering levers only)
    best_seeds = np.argsort(mu_opt)[: min(10, len(mu_opt))]
    refined: list[np.ndarray] = []
    for s_idx in best_seeds:
        cur = C_cand[s_idx].copy()
        for _pass in range(2):
            improved_pass = False
            for j in focused_idx:
                st = max(steps_arr[j], 1e-6)
                trials = []
                for mult in (-2, -1, 1, 2):
                    nv = round(max(search_lo[j], min(search_hi[j], cur[j] + mult * st)), 3)
                    if abs(nv - cur[j]) > 1e-5:
                        vec = cur.copy()
                        vec[j] = nv
                        trials.append(vec)
                if not trials:
                    continue
                t_arr = np.array(trials)
                t_mu, _ = _gp_predict_batch((t_arr - obs_min_v) / span_v, Xn, y_opt, trend_mode, lam_t, ell, sn2, sigma2)
                cur_mu, _ = _gp_predict_batch(((cur[None, :] - obs_min_v) / span_v), Xn, y_opt, trend_mode, lam_t, ell, sn2, sigma2)
                b_i = int(np.argmin(t_mu))
                if t_mu[b_i] + 1e-6 < cur_mu[0]:
                    cur = t_arr[b_i].copy()
                    improved_pass = True
            if not improved_pass:
                break
        refined.append(cur)

    if refined:
        C_cand = np.vstack([C_cand, np.array(refined)])
        _, uniq_idx2 = np.unique(np.round(C_cand, 3), axis=0, return_index=True)
        C_cand = C_cand[np.sort(uniq_idx2)]
        C_n = (C_cand - obs_min_v) / span_v
        mu_opt, std_pred = _gp_predict_batch(C_n, Xn, y_opt, trend_mode, lam_t, ell, sn2, sigma2)

    y_best_opt = float(np.min(y_opt))
    imp = y_best_opt - mu_opt
    z_val = imp / np.maximum(std_pred, 1e-6)
    ei_vals = imp * norm.cdf(z_val) + std_pred * norm.pdf(z_val)

    def _build_candidate_dict(
        vec: np.ndarray,
        mu_o: float,
        std_v: float,
        ei_v: float,
        rank_num: int,
        require_novel: bool = True,
    ) -> dict[str, Any] | None:
        diffs_per_run = np.sum(np.abs(X - vec[None, :]) > (0.5 * steps_arr[None, :]), axis=1)
        nearest_idx = int(np.argmin(diffs_per_run))
        knobs_diff = int(diffs_per_run[nearest_idx])
        min_novel = 2 if len(focused_idx) >= 3 else 1
        if require_novel and knobs_diff < min_novel:
            return None
        nearest_sess = included_sessions[nearest_idx]
        nearest_name = nearest_sess.get("setup_name") or nearest_sess.get("file_name")

        changes: list[dict[str, Any]] = []
        target_map = dict(base_kv)
        extrapolated = False
        for j, k in enumerate(active_keys):
            sp = specs[k]
            to_v = round(float(vec[j]), 4)
            from_v = round(float(base_kv[k]), 4)
            if to_v < obs_min_v[j] - 1e-4 or to_v > obs_max_v[j] + 1e-4:
                extrapolated = True
            target_map[k] = to_v
            delta_v = round(to_v - from_v, 4)
            if abs(delta_v) > 1e-4:
                changes.append(
                    {
                        "key": k,
                        "label": sp["label"],
                        "unit": sp["unit"],
                        "step": sp["step"],
                        "from_value": from_v,
                        "to_value": to_v,
                        "delta_value": delta_v,
                    }
                )
        if not changes:
            return None
        comp = evaluate_tech_compliance(
            target_kv=target_map,
            base_kv=base_kv,
            base_static=base_static,
            static_model=static_model,
            tech_rules=tech_rules,
            specs=specs,
        )
        if tech_rules.get("has_rules") and not comp["is_legal"]:
            return None
        pred_disp = float(mu_o if minimize else -mu_o)
        delta_disp = float(pred_disp - best_metric_val)
        return {
            "rank": rank_num,
            "predicted_metric": round(pred_disp, 4),
            "predicted_delta": round(delta_disp, 4),
            "uncertainty_std": round(float(std_v), 4),
            "expected_improvement": round(float(ei_v), 5),
            "is_extrapolated": extrapolated,
            "tech_legal": comp["is_legal"],
            "tech_violations": comp["violations"],
            "predicted_outputs": comp["predicted_outputs"],
            "nearest_run_name": nearest_name,
            "knobs_different_from_nearest": knobs_diff,
            "changes": changes,
            "target_values": target_map,
        }

    # Pick Top 3 distinct Formulated Best-Case Setups (novel combinations, never clones)
    formulated_setups: list[dict[str, Any]] = []
    seen_keys: set[tuple[float, ...]] = set()
    sorted_opt = np.argsort(mu_opt)
    for req_novel in (True, False):
        if len(formulated_setups) >= 3:
            break
        for idx in sorted_opt:
            vec = C_cand[idx]
            sig = tuple(round(float(v), 3) for v in vec)
            if sig in seen_keys:
                continue
            if any(np.linalg.norm((vec - np.array([p["target_values"][k] for k in active_keys])) / span_v) < 0.22 for p in formulated_setups):
                continue
            item = _build_candidate_dict(
                vec,
                float(mu_opt[idx]),
                float(std_pred[idx]),
                float(ei_vals[idx]),
                len(formulated_setups) + 1,
                require_novel=req_novel,
            )
            if item is None:
                continue
            seen_keys.add(sig)
            formulated_setups.append(item)
            if len(formulated_setups) >= 3:
                break

    # Pick Top 3 Adaptive EI runs (distinct from tested X and formulated #1 if possible)
    next_adaptive_runs: list[dict[str, Any]] = []
    seen_ei: set[tuple[float, ...]] = set()
    for idx in np.argsort(-ei_vals):
        vec = C_cand[idx]
        min_dist_to_x = float(np.min(np.linalg.norm((Xn - C_n[idx]), axis=1)))
        if min_dist_to_x < 0.20:
            continue
        sig = tuple(round(float(v), 3) for v in vec)
        if sig in seen_ei:
            continue
        if any(np.linalg.norm((vec - np.array([p["target_values"][k] for k in active_keys])) / span_v) < 0.25 for p in next_adaptive_runs):
            continue
        item = _build_candidate_dict(vec, float(mu_opt[idx]), float(std_pred[idx]), float(ei_vals[idx]), len(next_adaptive_runs) + 1)
        if item is None:
            continue
        seen_ei.add(sig)
        next_adaptive_runs.append(item)
        if len(next_adaptive_runs) >= 3:
            break

    return {
        "car_path": req.car_path,
        "car_name": base_sess["car_name"],
        "track_name": req.track_name,
        "track_display_name": base_sess["track_display_name"],
        "objective": req.objective,
        "metric_unit": metric_unit,
        "base_session_id": int(base_sess["id"]),
        "base_metric": round(best_metric_val, 4),
        "included_run_count": n_inc,
        "active_knob_count": n_dim,
        "active_knob_keys": active_keys,
        "confidence_tier": conf_tier,
        "confidence_summary": conf_summary,
        "loo_rmse": round(float(loo_rmse), 4),
        "loo_r2": round(float(loo_r2), 3),
        "knob_effects": knob_effects,
        "formulated_setups": formulated_setups,
        "next_adaptive_runs": next_adaptive_runs,
        "knob_catalog": knob_catalog,
        "auto_pick_untested_keys": auto_pick_untested_keys,
        "run_table": run_table,
        "saved_studies": saved_studies,
        "tech_rules": tech_rules,
        "observed_output_envelope": static_model["envelope"],
        "base_static_outputs": base_static,
    }


def _orthogonal_signs(n_factors: int) -> np.ndarray:
    """Return an orthogonal (+/-1) design matrix for 2..11 factors."""
    if n_factors <= 3:
        # L4 fractional factorial (4 runs)
        mat = np.array(
            [
                [-1, -1, 1],
                [1, -1, -1],
                [-1, 1, -1],
                [1, 1, 1],
            ],
            dtype=int,
        )
        return mat[:, :n_factors]
    if n_factors <= 7:
        # L8 full/fractional factorial 2^(7-4) (8 runs)
        rows = []
        for a in (-1, 1):
            for b in (-1, 1):
                for c in (-1, 1):
                    rows.append([a, b, c, a * b, a * c, b * c, a * b * c])
        return np.array(rows, dtype=int)[:, :n_factors]

    # L12 Plackett-Burman (12 runs, up to 11 factors)
    rows_pb: list[list[int]] = []
    seed = list(_PB12_SEED)
    for shift in range(11):
        rotated = seed[-shift:] + seed[:-shift] if shift > 0 else list(seed)
        rows_pb.append(rotated)
    rows_pb.append([-1] * 11)
    return np.array(rows_pb, dtype=int)[:, :n_factors]


def generate_doe_matrix(req: DoeMatrixRequest, db_path: Any = None) -> dict[str, Any] | None:
    """Build (and optionally save) an orthogonal DOE screening matrix for the chosen garage knobs."""
    all_car_sessions = list_sessions_with_raw_setup(req.car_path, track_name=None, db_path=db_path)
    if not all_car_sessions:
        return None
    track_sessions = [s for s in all_car_sessions if str(s["track_name"]) == req.track_name]
    pool = [s for s in track_sessions if s.get("best_clean_lap_time_sec")] or track_sessions or all_car_sessions
    base_sess = min(pool, key=lambda s: float(s.get("best_clean_lap_time_sec") or 9999.0))
    base_kv = _session_knob_values(base_sess)
    base_static = _extract_static_outputs(base_sess.get("raw_car_setup"))
    tech_rules = get_car_tech_rules(req.car_path, track_name=req.track_name, db_path=db_path)
    specs = _apply_knob_tech_limits(infer_knob_specs_from_sessions(all_car_sessions), tech_rules)
    static_model = fit_static_output_model(all_car_sessions)

    factors_meta: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for f in req.factors:
        if f.key in seen_keys or f.key not in specs or f.key not in base_kv:
            continue
        seen_keys.add(f.key)
        sp = specs[f.key]
        base_val = float(base_kv[f.key])
        st = float(sp["step"])
        lo_b = float(sp["min_bound"])
        hi_b = float(sp["max_bound"])

        if f.low_value is not None and f.high_value is not None:
            low_v = _snap_val(min(f.low_value, f.high_value), base_val, st, lo_b, hi_b)
            high_v = _snap_val(max(f.low_value, f.high_value), base_val, st, lo_b, hi_b)
        else:
            delta = 2.0 * st if st < 5.0 or sp["unit"] in ("clicks", "mm", "deg") else st
            low_v = _snap_val(base_val - delta, base_val, st, lo_b, hi_b)
            high_v = _snap_val(base_val + delta, base_val, st, lo_b, hi_b)
            if abs(high_v - low_v) < 1e-5:
                # Base sat against one end of clamp; step inside legal range
                low_v = base_val
                high_v = _snap_val(base_val + (delta if base_val + delta <= hi_b else -delta), base_val, st, lo_b, hi_b)
                if low_v > high_v:
                    low_v, high_v = high_v, low_v

        factors_meta.append(
            {
                "key": f.key,
                "label": sp["label"],
                "unit": sp["unit"],
                "step": st,
                "base_value": round(base_val, 4),
                "low_value": round(low_v, 4),
                "high_value": round(high_v, 4),
            }
        )

    if len(factors_meta) < 2:
        raise ValueError("Need at least 2 valid garage knobs present in the baseline setup.")

    factor_keys = [fac["key"] for fac in factors_meta]
    signs = _orthogonal_signs(len(factors_meta))
    matrix_rows: list[dict[str, Any]] = []
    for run_idx in range(signs.shape[0]):
        full_trial = dict(base_kv)
        factor_levels: dict[str, str] = {}
        for col_idx, fac in enumerate(factors_meta):
            is_high = int(signs[run_idx, col_idx]) > 0
            val = float(fac["high_value"] if is_high else fac["low_value"])
            fk = fac["key"]
            full_trial[fk] = val
            factor_levels[fk] = "HIGH" if is_high else "LOW"

        tech_notes: list[str] = []
        if req.auto_repair_tech and tech_rules.get("has_rules"):
            repaired_kv, comp, tech_notes = _auto_repair_targets_for_tech(
                factor_keys=factor_keys,
                target_kv=full_trial,
                base_kv=base_kv,
                base_static=base_static,
                static_model=static_model,
                tech_rules=tech_rules,
                specs=specs,
            )
            full_trial = repaired_kv
        else:
            comp = evaluate_tech_compliance(
                target_kv=full_trial,
                base_kv=base_kv,
                base_static=base_static,
                static_model=static_model,
                tech_rules=tech_rules,
                specs=specs,
            )

        target_vals = {fk: round(float(full_trial[fk]), 4) for fk in factor_keys}
        changes: list[dict[str, Any]] = []
        for fac in factors_meta:
            fk = fac["key"]
            val = target_vals[fk]
            delta = round(val - float(fac["base_value"]), 4)
            if abs(delta) > 1e-4:
                changes.append(
                    {
                        "key": fk,
                        "label": fac["label"],
                        "unit": fac["unit"],
                        "step": fac["step"],
                        "from_value": fac["base_value"],
                        "to_value": val,
                        "delta_value": delta,
                    }
                )

        if not comp["is_legal"]:
            tech_status = "risk"
            tech_notes = list(comp["violations"])
        elif tech_notes:
            tech_status = "repaired"
        else:
            tech_status = "legal"

        matrix_rows.append(
            {
                "run_number": run_idx + 1,
                "levels": factor_levels,
                "target_values": target_vals,
                "changes_from_base": changes,
                "tech_status": tech_status,
                "tech_notes": tech_notes,
                "predicted_outputs": comp["predicted_outputs"],
            }
        )

    study_name = (req.name or "").strip() or (
        f"{base_sess['track_display_name']} · {len(factors_meta)}-Knob Screening ({len(matrix_rows)} runs)"
    )

    if req.save_study:
        saved = create_doe_study(
            name=study_name,
            car_path=req.car_path,
            track_name=req.track_name,
            objective=req.objective,
            base_session_id=int(base_sess["id"]),
            factors=factors_meta,
            matrix=matrix_rows,
            db_path=db_path,
        )
    else:
        saved = {
            "id": 0,
            "name": study_name,
            "car_path": req.car_path,
            "track_name": req.track_name,
            "objective": req.objective,
            "base_session_id": int(base_sess["id"]),
            "factors": factors_meta,
            "matrix": matrix_rows,
            "created_at": "",
            "updated_at": "",
        }
    return match_study_runs_to_sessions(saved, track_sessions)


def mark_doe_row_failed_tech(
    study_id: int,
    run_number: int,
    reason: str | None = None,
    db_path: Any = None,
) -> dict[str, Any] | None:
    """Flag a DOE row as failed iRacing tech and append a moderated tech-safe replacement row."""
    study = get_doe_study(study_id, db_path=db_path)
    if study is None:
        return None

    matrix = [dict(r) for r in study.get("matrix", [])]
    target_row = next((r for r in matrix if int(r.get("run_number", 0)) == int(run_number)), None)
    if target_row is None:
        raise ValueError(f"Run #{run_number} not found in DOE study {study_id}.")

    all_car_sessions = list_sessions_with_raw_setup(study["car_path"], track_name=None, db_path=db_path)
    track_sessions = [s for s in all_car_sessions if str(s["track_name"]) == study["track_name"]]
    pool = [s for s in track_sessions if s.get("best_clean_lap_time_sec")] or track_sessions or all_car_sessions
    if not pool:
        raise ValueError("No baseline session available to build replacement run.")
    base_sess = min(pool, key=lambda s: float(s.get("best_clean_lap_time_sec") or 9999.0))
    base_kv = _session_knob_values(base_sess)
    base_static = _extract_static_outputs(base_sess.get("raw_car_setup"))
    tech_rules = get_car_tech_rules(study["car_path"], track_name=study["track_name"], db_path=db_path)
    specs = _apply_knob_tech_limits(infer_knob_specs_from_sessions(all_car_sessions), tech_rules)
    static_model = fit_static_output_model(all_car_sessions)

    target_row["status"] = "failed_tech"
    target_row["failed_tech_reason"] = (reason or "").strip() or "Failed iRacing tech inspection"

    # Build moderated replacement nudged 60% of the way from baseline (or 40% back toward baseline)
    factors = study.get("factors", [])
    factor_keys = [str(f["key"]) for f in factors if str(f["key"]) in base_kv]
    trial_kv = dict(base_kv)
    old_targets = target_row.get("target_values", {})
    for fac in factors:
        fk = str(fac["key"])
        if fk not in base_kv or fk not in specs:
            continue
        sp = specs[fk]
        b0 = float(fac.get("base_value") or base_kv[fk])
        old_v = float(old_targets.get(fk, b0))
        blended = b0 + 0.6 * (old_v - b0)
        trial_kv[fk] = _snap_val(blended, b0, float(sp["step"]), float(sp["min_bound"]), float(sp["max_bound"]))

    repaired_kv, comp, notes = _auto_repair_targets_for_tech(
        factor_keys=factor_keys,
        target_kv=trial_kv,
        base_kv=base_kv,
        base_static=base_static,
        static_model=static_model,
        tech_rules=tech_rules,
        specs=specs,
    )
    new_run_num = max([int(r.get("run_number", 0)) for r in matrix] or [0]) + 1
    new_targets = {fk: round(float(repaired_kv[fk]), 4) for fk in factor_keys}
    new_changes: list[dict[str, Any]] = []
    for fac in factors:
        fk = str(fac["key"])
        if fk not in new_targets:
            continue
        b0 = float(fac.get("base_value") or base_kv.get(fk, new_targets[fk]))
        val = new_targets[fk]
        delta = round(val - b0, 4)
        if abs(delta) > 1e-4:
            new_changes.append(
                {
                    "key": fk,
                    "label": fac["label"],
                    "unit": fac["unit"],
                    "step": fac["step"],
                    "from_value": round(b0, 4),
                    "to_value": val,
                    "delta_value": delta,
                }
            )

    matrix.append(
        {
            "run_number": new_run_num,
            "levels": dict(target_row.get("levels") or {}),
            "target_values": new_targets,
            "changes_from_base": new_changes,
            "tech_status": "repaired" if comp["is_legal"] else "risk",
            "tech_notes": notes or [f"Replacement for Run #{run_number} (moderated 40% toward baseline)."],
            "predicted_outputs": comp["predicted_outputs"],
            "is_replacement_for": int(run_number),
        }
    )

    updated = update_doe_study_matrix(study_id, matrix, db_path=db_path)
    if updated is None:
        return None
    return match_study_runs_to_sessions(updated, track_sessions)
