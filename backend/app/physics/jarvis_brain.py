"""Step 3 — Ask Jarvis Local Motorsport Engineering Brain: natural-language physics simulator & Setup Q&A."""

from __future__ import annotations

import math
import re
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.cars import (
    CanonicalGT3Setup,
    CarProfileAdapter,
    SetupParameterSpec,
    get_car_adapter,
    has_dedicated_adapter,
)
from app.db import (
    get_active_calibration,
    get_observed_setup_bounds,
    get_session_laps_with_profiles,
    list_sessions,
)
from app.physics.aero_forces import WeatherOverride, extract_weather_from_session
from app.physics.crew_chief import (
    CrewBriefRequest,
    _format_lap_short,
    _violates_avoid_rules,
    build_crew_chief_brief,
    parse_driver_prompt,
)
from app.physics.engineer import (
    RunMode,
    _apply_live_bias,
    _pick_representative_lap,
    _session_chronological_key,
    _step_round,
)
from app.physics.nextgen_chassis import (
    _FRONT_CAMBER_GAIN_DEG_PER_IN,
    _MM_PER_INCH,
    _REAR_CAMBER_GAIN_DEG_PER_IN,
    compute_nextgen_chassis_snapshot,
    fit_nextgen_collar_model_from_sessions,
    plan_collar_clicks_for_goal,
)
from app.physics.shock_analyzer import (
    analyze_shocks_with_guide,
    compute_lap_shock_histograms_from_profile,
)
from app.physics.simulator import apply_setup_changes, run_simulation

_N_MM_PER_LBS_IN = 5.71014716
_NM_PER_FT_LB = 1.35581795

JarvisIntent = Literal[
    "what_if_simulation",
    "goal_solver",
    "find_speed",
    "shock_query",
    "camber_spring_query",
    "height_query",
    "memory_history",
    "weather_query",
    "driver_feel",
]

_INTENT_LABELS: dict[JarvisIntent, str] = {
    "what_if_simulation": "Live Physics Simulation",
    "goal_solver": "Coupled Setup Solver",
    "find_speed": "Speed & Strategy Brief",
    "shock_query": "iRacing Shock Guide Audit",
    "camber_spring_query": "Springs & Camber Gain",
    "height_query": "Static vs. Dynamic Platform",
    "memory_history": "Earned Run Memory",
    "weather_query": "Weather & Air Density",
    "driver_feel": "Driver Balance Prescription",
}


class JarvisAskRequest(BaseModel):
    """Natural-language motorsport question routed to the local Tenths physics brain."""

    car_path: str
    track_name: str
    question: str
    run_mode: RunMode = "race"
    starting_strategy: Literal["fastest", "latest", "specific"] = "fastest"
    base_session_id: int | None = None
    weather_override: WeatherOverride | None = None


class JarvisMetricRow(BaseModel):
    """One calculated Before/After or live telemetry metric returned by Jarvis."""

    label: str
    before: str
    after: str | None = None
    delta: str | None = None
    note: str | None = None


class JarvisAnswerResponse(BaseModel):
    """Structured plain-English + live-physics answer from Jarvis."""

    question: str
    intent: JarvisIntent
    intent_label: str
    headline: str
    summary_bullets: list[str] = Field(default_factory=list)
    metrics: list[JarvisMetricRow] = Field(default_factory=list)
    memory_warnings: list[str] = Field(default_factory=list)
    garage_changes: list[dict[str, Any]] = Field(default_factory=list)
    clicks_summary: str | None = None
    target_values: dict[str, float] | None = None
    session_id: int
    lap_number: int
    track_type: str
    calibration_badge: str
    follow_up_prompts: list[str] = Field(default_factory=list)


_CLAUSE_SPLIT_RE = re.compile(r"(?:\s*[,;]\s*|\s+(?:and|&|plus)\s+(?=[^,;]*?\d))", re.IGNORECASE)
_CONDITIONAL_PREAMBLE_RE = re.compile(
    r"^.*?\b(?:what\s+if\s+(?:i|we)?|if\s+(?:i|we)\s*(?:go|try|run|use|change|adjust|add|put|take|drop|lower|raise|stiffen|soften|set|move)?|suppose\s+(?:i|we)|test)\b",
    re.IGNORECASE,
)
_NUM_UNIT_RE = re.compile(
    r"([+-]?\s*\d+(?:\.\d+)?)\s*(lbs/in|lb/in|lbs|lb|n/mm|clicks|click|pos|positions|position|deg|°|mm|in|\"|ft-lbs|ft-lb|nm|%)?",
    re.IGNORECASE,
)
_ABS_PREFIX_RE = re.compile(r"\b(?:set|at|to)\s*[+-]?\s*\d", re.IGNORECASE)
_NEG_WORDS_RE = re.compile(
    r"\b(?:lower|drop|soften|decrease|reduce|take\s+out|remove|back\s+\w*\s*out|back\s+off|minus|trim|ease|loosen|less)\b",
    re.IGNORECASE,
)
_POS_WORDS_RE = re.compile(
    r"\b(?:add|raise|increase|stiffen|tighten|more|plus|up|hike|forward)\b",
    re.IGNORECASE,
)


def _detect_corners(text: str) -> list[str]:
    low = f" {text.lower()} "
    corners: list[str] = []
    if re.search(r"\b(?:lf|left[\s-]*front)\b", low):
        corners.append("lf")
    if re.search(r"\b(?:rf|right[\s-]*front)\b", low):
        corners.append("rf")
    if re.search(r"\b(?:lr|left[\s-]*rear)\b", low):
        corners.append("lr")
    if re.search(r"\b(?:rr|right[\s-]*rear)\b", low):
        corners.append("rr")
    if corners:
        return corners
    if re.search(r"\bfront\b", low):
        return ["front"]
    if re.search(r"\brear\b", low):
        return ["rear"]
    return []


def _convert_amount(raw_val: float, raw_unit: str, part: str, specs: dict[str, SetupParameterSpec], key: str) -> float:
    u = (raw_unit or "").strip().lower()
    spec = specs.get(key)
    step = spec.step if spec else 1.0

    if part == "spring":
        if u in ("lbs", "lb", "lbs/in", "lb/in") or (not u and abs(raw_val) >= 40.0 and spec and spec.unit == "N/mm"):
            return raw_val / _N_MM_PER_LBS_IN
        if u in ("click", "clicks"):
            return raw_val * step
        return raw_val

    if part in ("collar", "ride_height", "bump_gap"):
        if u in ("in", '"'):
            return raw_val * _MM_PER_INCH
        if u in ("click", "clicks") or not u:
            return raw_val * (step if part != "collar" else 1.0)
        return raw_val

    if part == "diff":
        if u in ("ft-lbs", "ft-lb"):
            return raw_val * _NM_PER_FT_LB
        if u in ("click", "clicks"):
            return raw_val * step
        return raw_val

    if part in ("arb", "wing", "bias", "wedge") or part.startswith("shock_"):
        if u in ("click", "clicks", "pos", "position", "positions"):
            return raw_val * step
        return raw_val

    return raw_val


def _detect_part_in_clause(low: str) -> str | None:
    if any(t in low for t in ("collar", "perch", "collars", "perches")):
        return "collar"
    if "hs comp slope" in low or "comp slope" in low or ("compression" in low and "slope" in low):
        return "shock_hs_comp_slope"
    if "hs reb slope" in low or "reb slope" in low or "rebound slope" in low:
        return "shock_hs_reb_slope"
    if "ls comp" in low or "low speed comp" in low or "low-speed comp" in low:
        return "shock_ls_comp"
    if "hs comp" in low or "high speed comp" in low or "high-speed comp" in low:
        return "shock_hs_comp"
    if "ls reb" in low or "low speed reb" in low or "low-speed reb" in low or "rebound" in low or "reb" in low:
        if "hs" in low or "high speed" in low or "high-speed" in low:
            return "shock_hs_reb"
        return "shock_ls_reb"
    if "hs reb" in low:
        return "shock_hs_reb"
    if "slope" in low:
        return "shock_hs_comp_slope"
    if ("compression" in low or "bump" in low) and "gap" not in low and "rubber" not in low:
        return "shock_hs_comp" if ("hs" in low or "high" in low) else "shock_ls_comp"
    if any(t in low for t in ("spring", "springs")):
        return "spring"
    if any(t in low for t in ("ride height", "height", "rh", "nose", "splitter")):
        return "ride_height"
    if any(t in low for t in ("wedge", "cross weight", "crossweight", "cw")):
        return "wedge"
    if any(t in low for t in ("arb", "sway bar", "swaybar", "anti-roll", "bar")):
        return "arb"
    if "wing" in low:
        return "wing"
    if any(t in low for t in ("bump gap", "bump rubber", "bump stop")):
        return "bump_gap"
    if any(t in low for t in ("brake bias", "bias", "bb")):
        return "bias"
    if any(t in low for t in ("diff", "preload")):
        return "diff"
    return None


def _parse_what_if_clauses(
    question: str,
    adapter: CarProfileAdapter,
    base_setup: CanonicalGT3Setup,
    collar_jacobian: dict[str, list[float]] | None = None,
) -> dict[str, Any]:
    """Extract compound setup deltas/targets from natural driver text."""
    specs = {s.key: s for s in adapter.parameter_specs()}
    is_nextgen = adapter.priors.discipline == "nascar_nextgen"

    # Trim conversational preamble ("What happens to X if I go ...") when an explicit conditional marker exists
    m_pre = _CONDITIONAL_PREAMBLE_RE.search(question.strip())
    edit_region = question[m_pre.end() :].strip() if m_pre and len(question[m_pre.end() :].strip()) >= 3 else question

    clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(edit_region) if c.strip()]
    knob_targets: dict[str, float] = {}
    parsed_notes: list[str] = []

    for clause in clauses:
        low = clause.lower()
        num_match = _NUM_UNIT_RE.search(clause)
        if not num_match:
            continue
        part = _detect_part_in_clause(low)
        if part is None:
            continue

        num_str = num_match.group(1).replace(" ", "")
        raw_val = float(num_str)
        raw_unit = num_match.group(2) or ""
        has_explicit_sign = num_str.startswith(("+", "-"))
        is_abs = (not has_explicit_sign) and bool(_ABS_PREFIX_RE.search(low)) and not bool(_NEG_WORDS_RE.search(low) or _POS_WORDS_RE.search(low))

        if not has_explicit_sign and not is_abs:
            if _NEG_WORDS_RE.search(low):
                raw_val = -abs(raw_val)
            elif _POS_WORDS_RE.search(low):
                raw_val = abs(raw_val)

        corners = _detect_corners(low)

        # Resolve target canonical spec keys for this clause
        if part == "collar" and is_nextgen:
            if not corners:
                corners = ["lf", "rf"]
            expanded: list[str] = []
            for c in corners:
                if c == "front":
                    expanded.extend(["lf", "rf"])
                elif c == "rear":
                    expanded.extend(["lr", "rr"])
                else:
                    expanded.append(c)
            for c in dict.fromkeys(expanded):
                k = f"{c}_collar_mm"
                if k in specs and getattr(base_setup, k) is not None:
                    amt = _convert_amount(raw_val, raw_unit, part, specs, k)
                    cur = float(getattr(base_setup, k))
                    base_val = knob_targets.get(k, cur)
                    nxt = amt if is_abs else (base_val + amt)
                    knob_targets[k] = _step_round(nxt, specs[k].step, specs[k].min_val, specs[k].max_val)
            continue

        if part == "ride_height":
            if is_nextgen:
                # Translate Next Gen ride-height change request into real Shock Collar Offset moves!
                target_corners = corners or ["front"]
                amt_mm = _convert_amount(raw_val, raw_unit, part, specs, "lf_collar_mm")
                steps = max(1, int(round(abs(amt_mm) / 0.6))) if not raw_unit.lower().startswith("click") else max(1, int(round(abs(amt_mm))))
                is_front = any(c in ("lf", "rf", "front") for c in target_corners)
                lowering = raw_val < 0
                goal = ("lower_front" if lowering else "raise_front") if is_front else ("lower_rear" if lowering else "raise_rear")
                c_targets, _ = plan_collar_clicks_for_goal(base_setup, goal, magnitude=steps, jacobian=collar_jacobian)  # type: ignore[arg-type]
                for ck, cv in c_targets.items():
                    if ck in specs:
                        knob_targets[ck] = _step_round(cv, specs[ck].step, specs[ck].min_val, specs[ck].max_val)
                parsed_notes.append(
                    f"Translated ride-height request into real Next Gen Shock Collar clicks ({goal.replace('_', ' ')})."
                )
            else:
                target_keys = []
                if not corners or any(c in ("front", "lf", "rf") for c in corners):
                    target_keys.append("front_rh_mm")
                if any(c in ("rear", "lr", "rr") for c in corners):
                    target_keys.append("rear_rh_mm")
                for k in target_keys:
                    if k in specs:
                        amt = _convert_amount(raw_val, raw_unit, part, specs, k)
                        cur = float(getattr(base_setup, k))
                        nxt = amt if is_abs else (knob_targets.get(k, cur) + amt)
                        knob_targets[k] = _step_round(nxt, specs[k].step, specs[k].min_val, specs[k].max_val)
            continue

        if part == "wedge" and is_nextgen:
            lowering = raw_val < 0
            steps = max(1, int(round(abs(raw_val) / 0.8))) if abs(raw_val) < 5 else 1
            goal = "remove_wedge" if lowering else "add_wedge"
            c_targets, _ = plan_collar_clicks_for_goal(base_setup, goal, magnitude=steps, jacobian=collar_jacobian)  # type: ignore[arg-type]
            for ck, cv in c_targets.items():
                if ck in specs:
                    knob_targets[ck] = _step_round(cv, specs[ck].step, specs[ck].min_val, specs[ck].max_val)
            parsed_notes.append("Translated Cross Weight request into balanced front Shock Collar clicks.")
            continue

        if part == "spring":
            if is_nextgen:
                target_corners = corners or ["rf"]
                expanded = []
                for c in target_corners:
                    if c == "front":
                        expanded.extend(["lf", "rf"])
                    elif c == "rear":
                        expanded.extend(["lr", "rr"])
                    else:
                        expanded.append(c)
                for c in dict.fromkeys(expanded):
                    k = f"{c}_spring_n_mm"
                    if k in specs and getattr(base_setup, k) is not None:
                        amt = _convert_amount(raw_val, raw_unit, part, specs, k)
                        cur = float(getattr(base_setup, k))
                        nxt = amt if is_abs else (knob_targets.get(k, cur) + amt)
                        knob_targets[k] = _step_round(nxt, specs[k].step, specs[k].min_val, specs[k].max_val)
            else:
                k = "rear_spring_n_mm" if any(c in ("rear", "lr", "rr") for c in corners) else "front_spring_n_mm"
                if k in specs:
                    amt = _convert_amount(raw_val, raw_unit, part, specs, k)
                    cur = float(getattr(base_setup, k))
                    nxt = amt if is_abs else (knob_targets.get(k, cur) + amt)
                    knob_targets[k] = _step_round(nxt, specs[k].step, specs[k].min_val, specs[k].max_val)
            continue

        if part == "arb":
            keys = ["rear_arb_blades"] if any(c in ("rear", "lr", "rr") for c in corners) else ["front_arb_blades"]
            for k in keys:
                if k in specs:
                    amt = _convert_amount(raw_val, raw_unit, part, specs, k)
                    cur = float(getattr(base_setup, k))
                    nxt = amt if is_abs else (knob_targets.get(k, cur) + amt)
                    knob_targets[k] = _step_round(nxt, specs[k].step, specs[k].min_val, specs[k].max_val)
            continue

        if part == "wing" and "rear_wing_deg" in specs:
            amt = _convert_amount(raw_val, raw_unit, part, specs, "rear_wing_deg")
            cur = float(base_setup.rear_wing_deg)
            nxt = amt if is_abs else (knob_targets.get("rear_wing_deg", cur) + amt)
            knob_targets["rear_wing_deg"] = _step_round(nxt, specs["rear_wing_deg"].step, specs["rear_wing_deg"].min_val, specs["rear_wing_deg"].max_val)
            continue

        if part == "bump_gap":
            k = "rear_bump_gap_mm" if any(c in ("rear", "lr", "rr") for c in corners) else "front_bump_gap_mm"
            if k in specs:
                amt = _convert_amount(raw_val, raw_unit, part, specs, k)
                cur = float(getattr(base_setup, k))
                nxt = amt if is_abs else (knob_targets.get(k, cur) + amt)
                knob_targets[k] = _step_round(nxt, specs[k].step, specs[k].min_val, specs[k].max_val)
            continue

        if part == "bias" and "effective_brake_bias_pct" in specs:
            amt = _convert_amount(raw_val, raw_unit, part, specs, "effective_brake_bias_pct")
            cur = float(base_setup.effective_brake_bias_pct)
            nxt = amt if is_abs else (knob_targets.get("effective_brake_bias_pct", cur) + amt)
            knob_targets["effective_brake_bias_pct"] = _step_round(
                nxt, specs["effective_brake_bias_pct"].step, specs["effective_brake_bias_pct"].min_val, specs["effective_brake_bias_pct"].max_val
            )
            continue

        if part == "diff" and "diff_preload_nm" in specs:
            amt = _convert_amount(raw_val, raw_unit, part, specs, "diff_preload_nm")
            cur = float(base_setup.diff_preload_nm)
            nxt = amt if is_abs else (knob_targets.get("diff_preload_nm", cur) + amt)
            knob_targets["diff_preload_nm"] = _step_round(
                nxt, specs["diff_preload_nm"].step, specs["diff_preload_nm"].min_val, specs["diff_preload_nm"].max_val
            )
            continue

        if part.startswith("shock_") and is_nextgen:
            suffix = part.replace("shock_", "")
            target_corners = corners or ["rf"]
            expanded = []
            for c in target_corners:
                if c == "front":
                    expanded.extend(["lf", "rf"])
                elif c == "rear":
                    expanded.extend(["lr", "rr"])
                else:
                    expanded.append(c)
            for c in dict.fromkeys(expanded):
                k = f"{c}_{suffix}"
                if k in specs and getattr(base_setup, k) is not None:
                    amt = _convert_amount(raw_val, raw_unit, part, specs, k)
                    cur = float(getattr(base_setup, k))
                    nxt = amt if is_abs else (knob_targets.get(k, cur) + amt)
                    knob_targets[k] = _step_round(nxt, specs[k].step, specs[k].min_val, specs[k].max_val)

    return {"knob_targets": knob_targets, "notes": parsed_notes}


def parse_jarvis_question(
    question: str,
    adapter: CarProfileAdapter,
    base_setup: CanonicalGT3Setup,
    collar_jacobian: dict[str, list[float]] | None = None,
) -> dict[str, Any]:
    """Classify driver question intent and extract setup edits + focus corners/topics."""
    raw = (question or "").strip()
    low = raw.lower()
    focus_corners = [c for c in _detect_corners(low) if c in ("lf", "rf", "lr", "rr")]

    what_if = _parse_what_if_clauses(raw, adapter, base_setup, collar_jacobian=collar_jacobian)
    knob_targets = what_if["knob_targets"]
    if knob_targets:
        return {
            "intent": "what_if_simulation",
            "knob_targets": knob_targets,
            "notes": what_if["notes"],
            "focus_corners": focus_corners,
            "driver_feel": None,
        }

    # Goal solver (multi-corner coupled target without explicit numbers)
    if (
        any(t in low for t in ("without changing", "without moving", "keep wedge", "keep front", "keep rear", "take out wedge", "add wedge", "solve"))
        or (any(t in low for t in ("lower ", "raise ")) and any(t in low for t in ("wedge", "cross weight", "front", "rear", "collar", "perch", "height")))
    ):
        return {
            "intent": "goal_solver",
            "knob_targets": {},
            "notes": [],
            "focus_corners": focus_corners,
            "raw_low": low,
        }

    if any(t in low for t in ("how do i", "find speed", "find ", "tenth", "0.0", "faster", "more mph", "q speed", "gain time", "chasing")):
        if not any(t in low for t in ("why was", "last run", "slower")):
            return {"intent": "find_speed", "knob_targets": {}, "notes": [], "focus_corners": focus_corners}

    if any(t in low for t in ("shock", "damper", "histogram", "slope", "digressive", "linear", "rebound", "tie-down", "tiedown", "load variation")):
        return {"intent": "shock_query", "knob_targets": {}, "notes": [], "focus_corners": focus_corners}

    if any(t in low for t in ("camber", "spring height", "installed height", "spring compression", "wheel travel", "spring rate", "coil")):
        return {"intent": "camber_spring_query", "knob_targets": {}, "notes": [], "focus_corners": focus_corners}

    if any(t in low for t in ("static", "dynamic", "ride height", "clearance", "bottoming", "rub block", "splitter")):
        return {"intent": "height_query", "knob_targets": {}, "notes": [], "focus_corners": focus_corners}

    if any(t in low for t in ("last run", "why did", "slower", "worked", "hurt", "learned", "memory", "history", "limit")):
        return {"intent": "memory_history", "knob_targets": {}, "notes": [], "focus_corners": focus_corners}

    if any(t in low for t in ("weather", "wind", "tailwind", "headwind", "air density", "density", "temp")):
        return {"intent": "weather_query", "knob_targets": {}, "notes": [], "focus_corners": focus_corners}

    feel = parse_driver_prompt(raw)
    if feel.get("balance_goal") or feel.get("aero_goal") or feel.get("platform_issue") or feel.get("stint_issue"):
        return {"intent": "driver_feel", "knob_targets": {}, "notes": [], "focus_corners": focus_corners, "driver_feel": feel}

    return {"intent": "find_speed", "knob_targets": {}, "notes": [], "focus_corners": focus_corners}


def _estimate_sim_corner_cambers(
    *,
    base_setup: CanonicalGT3Setup,
    target_setup: CanonicalGT3Setup,
    sim_res: dict[str, Any],
    snapshot: dict[str, Any],
) -> list[dict[str, Any]]:
    """Compute Before -> After dynamic peak travel and camber gain for each corner."""
    aero_sum = sim_res.get("aero_summary") or {}
    corners_in = {c["corner"]: c for c in snapshot.get("corners", [])}
    out: list[dict[str, Any]] = []

    for c_key, label, rate in (
        ("lf", "Left Front", _FRONT_CAMBER_GAIN_DEG_PER_IN),
        ("rf", "Right Front", _FRONT_CAMBER_GAIN_DEG_PER_IN),
        ("lr", "Left Rear", _REAR_CAMBER_GAIN_DEG_PER_IN),
        ("rr", "Right Rear", _REAR_CAMBER_GAIN_DEG_PER_IN),
    ):
        snap_c = corners_in.get(c_key, {})
        base_static_rh = float(getattr(base_setup, f"{c_key}_rh_mm"))
        sim_static_rh = float(getattr(target_setup, f"{c_key}_rh_mm"))
        min_base = float(aero_sum.get(f"min_{c_key}_base_mm", snap_c.get("min_rh_mm") or 0.0))
        min_sim = float(aero_sum.get(f"min_{c_key}_sim_mm", min_base))
        hs_base = float(aero_sum.get(f"hs_avg_{c_key}_base_mm", snap_c.get("hs_avg_rh_mm") or 0.0))
        hs_sim = float(aero_sum.get(f"hs_avg_{c_key}_sim_mm", hs_base))

        base_travel = snap_c.get("peak_wheel_travel_mm")
        if base_travel is None:
            base_travel = max(0.0, base_static_rh - min_base)
        else:
            base_travel = float(base_travel)

        base_deflection = max(0.0, base_static_rh - min_base)
        sim_deflection = max(0.0, sim_static_rh - min_sim)
        sim_travel = max(0.0, base_travel + (sim_deflection - base_deflection))

        static_cam = snap_c.get("static_camber_deg")
        base_gain = (base_travel / _MM_PER_INCH) * rate
        sim_gain = (sim_travel / _MM_PER_INCH) * rate
        dyn_cam_base = (float(static_cam) + base_gain) if static_cam is not None else None
        dyn_cam_sim = (float(static_cam) + sim_gain) if static_cam is not None else None

        out.append(
            {
                "corner": c_key,
                "label": label,
                "static_rh_base_mm": round(base_static_rh, 2),
                "static_rh_sim_mm": round(sim_static_rh, 2),
                "hs_avg_base_mm": round(hs_base, 2),
                "hs_avg_sim_mm": round(hs_sim, 2),
                "min_base_mm": round(min_base, 2),
                "min_sim_mm": round(min_sim, 2),
                "static_camber_deg": static_cam,
                "dyn_camber_base_deg": round(dyn_cam_base, 2) if dyn_cam_base is not None else None,
                "dyn_camber_sim_deg": round(dyn_cam_sim, 2) if dyn_cam_sim is not None else None,
                "d_dyn_camber_deg": round(dyn_cam_sim - dyn_cam_base, 3)
                if (dyn_cam_base is not None and dyn_cam_sim is not None)
                else None,
            }
        )
    return out


def _collect_memory_warnings(
    target_setup: CanonicalGT3Setup,
    base_setup: CanonicalGT3Setup,
    changes: list[dict[str, Any]],
    earned_memory: dict[str, Any],
) -> list[str]:
    warnings: list[str] = []
    avoid_rules = earned_memory.get("avoid_rules") or {}
    avoid_dirs = earned_memory.get("avoid_directions") or {}

    for ch in changes:
        msg = _violates_avoid_rules(str(ch["key"]), float(ch["to_value"]), avoid_rules)
        if msg:
            warnings.append(msg)
        if str(ch["key"]) == "front_arb_blades" and base_setup.front_arb_attached is False:
            warnings.append("Note: Front ARB is currently Detached (Attach = 0) on this setup, so Front ARB clicks have no effect until attached.")
        if str(ch["key"]) == "rear_arb_blades" and base_setup.rear_arb_attached is False:
            warnings.append("Note: Rear ARB is currently Detached (Attach = 0) on this setup, so Rear ARB clicks have no effect until attached.")

    dmap = {str(ch["key"]): float(ch["delta_value"]) for ch in changes}
    if dmap.get("lf_collar_mm", 0.0) >= 1.0 and dmap.get("rf_collar_mm", 0.0) >= 1.0 and "lower_front" in avoid_dirs:
        warnings.append(f"History check — lowering the front previously lost pace: {avoid_dirs['lower_front']}")
    if dmap.get("lf_collar_mm", 0.0) <= -1.0 and dmap.get("rf_collar_mm", 0.0) <= -1.0 and "raise_front" in avoid_dirs:
        warnings.append(f"History check — raising the front previously lost pace: {avoid_dirs['raise_front']}")
    return list(dict.fromkeys(warnings))


def _resolve_goal_solver_targets(
    raw_low: str,
    adapter: CarProfileAdapter,
    base_setup: CanonicalGT3Setup,
    collar_jacobian: dict[str, list[float]] | None,
) -> tuple[dict[str, float], str]:
    specs = {s.key: s for s in adapter.parameter_specs()}
    if adapter.priors.discipline == "nascar_nextgen":
        if any(t in raw_low for t in ("take out wedge", "less wedge", "remove wedge", "loosen", "free up", "reduce wedge")):
            targs, pred = plan_collar_clicks_for_goal(base_setup, "remove_wedge", 1, jacobian=collar_jacobian)
            return targs, (
                f"Solved coupled collars to take wedge out (-1 mm LF, +1 mm RF) while holding front ride height nearly neutral "
                f"(Cross Weight {base_setup.cross_weight_pct or 52.0:.1f}% → {pred['cross_weight_pct']:.1f}%)."
            )
        if any(t in raw_low for t in ("add wedge", "more wedge", "tighten")):
            targs, pred = plan_collar_clicks_for_goal(base_setup, "add_wedge", 1, jacobian=collar_jacobian)
            return targs, (
                f"Solved coupled collars to add wedge (+1 mm LF, -1 mm RF) while holding front ride height nearly neutral "
                f"(Cross Weight {base_setup.cross_weight_pct or 52.0:.1f}% → {pred['cross_weight_pct']:.1f}%)."
            )
        if "rear" in raw_low and "lower" in raw_low:
            targs, pred = plan_collar_clicks_for_goal(base_setup, "lower_rear", 1, jacobian=collar_jacobian)
            return targs, (
                f"Solved matched rear perches (+1 mm LR, +1 mm RR) to lower rear height (RR → {pred['rr_rh_mm']:.1f} mm) "
                f"while keeping Cross Weight balanced ({pred['cross_weight_pct']:.1f}%)."
            )
        if "rear" in raw_low and "raise" in raw_low:
            targs, pred = plan_collar_clicks_for_goal(base_setup, "raise_rear", 1, jacobian=collar_jacobian)
            return targs, (
                f"Solved matched rear perches (-1 mm LR, -1 mm RR) to raise rear height (RR → {pred['rr_rh_mm']:.1f} mm) "
                f"while keeping Cross Weight balanced ({pred['cross_weight_pct']:.1f}%)."
            )
        if "front" in raw_low and "lower" in raw_low:
            targs, pred = plan_collar_clicks_for_goal(base_setup, "lower_front", 1, jacobian=collar_jacobian)
            return targs, (
                f"Solved matched front perches (+1 mm LF, +1 mm RF) to lower nose (LF → {pred['lf_rh_mm']:.1f} mm, RF → {pred['rf_rh_mm']:.1f} mm) "
                f"with minimal Cross Weight shift ({pred['cross_weight_pct']:.1f}%)."
            )
        targs, pred = plan_collar_clicks_for_goal(base_setup, "raise_front", 1, jacobian=collar_jacobian)
        return targs, (
            f"Solved matched front perches (-1 mm LF, -1 mm RF) to lift nose (LF → {pred['lf_rh_mm']:.1f} mm, RF → {pred['rf_rh_mm']:.1f} mm) "
            f"with minimal Cross Weight shift ({pred['cross_weight_pct']:.1f}%)."
        )

    # GT3 fallback solver
    if "rear" in raw_low and "lower" in raw_low and "rear_rh_mm" in specs:
        return {"rear_rh_mm": base_setup.rear_rh_mm - 1.0}, "Drop Rear Ride Height -1.0 mm to trim drag."
    if "front" in raw_low and "lower" in raw_low and "front_rh_mm" in specs:
        return {"front_rh_mm": base_setup.front_rh_mm - 1.0}, "Drop Front Ride Height -1.0 mm to increase rake and front bite."
    return {"front_rh_mm": base_setup.front_rh_mm + 1.0}, "Raise Front Ride Height +1.0 mm for extra splitter clearance."


def _run_sim_and_format_answer(
    *,
    question: str,
    intent: JarvisIntent,
    headline_override: str | None,
    knob_targets: dict[str, float],
    parse_notes: list[str],
    focus_corners: list[str],
    base_setup: CanonicalGT3Setup,
    adapter: CarProfileAdapter,
    rep_lap: dict[str, Any],
    snapshot: dict[str, Any],
    brief: dict[str, Any],
    cal_info: dict[str, Any],
    obs_bounds: dict[str, Any],
    base_weather: Any,
    weather_override: WeatherOverride | None,
    collar_jacobian: dict[str, list[float]] | None,
) -> JarvisAnswerResponse:
    target_setup = apply_setup_changes(
        base_setup=base_setup,
        adapter=adapter,
        target_values=knob_targets,
        collar_jacobian=collar_jacobian if adapter.priors.discipline == "nascar_nextgen" else None,
    )
    sim_res = run_simulation(
        profile=rep_lap["binned_profile"],
        base_setup=base_setup,
        target_setup=target_setup,
        adapter=adapter,
        calibration_info=cal_info,
        observed_bounds=obs_bounds,
        base_weather=base_weather,
        weather_override=weather_override,
    )

    sheet = sim_res.get("garage_change_sheet") or {}
    changes = sheet.get("changes") or []
    clicks_summary = " • ".join(str(c["instruction"]) for c in changes) if changes else None
    full_targets = {
        s.key: float(getattr(target_setup, s.key))
        for s in adapter.parameter_specs()
        if getattr(target_setup, s.key) is not None
    }

    camber_corners = _estimate_sim_corner_cambers(
        base_setup=base_setup,
        target_setup=target_setup,
        sim_res=sim_res,
        snapshot=snapshot,
    )
    changed_keys = {str(c["key"]) for c in changes}
    if not focus_corners:
        focus_corners = [c for c in ("lf", "rf", "lr", "rr") if any(k.startswith(f"{c}_") for k in changed_keys)]
    if not focus_corners:
        focus_corners = ["rf", "lf"]

    aero_sum = sim_res.get("aero_summary") or {}
    bal_phases = (sim_res.get("balance_summary") or {}).get("phases") or {}
    aero_forces = sim_res.get("aero_forces") or {}
    is_nextgen = adapter.priors.discipline == "nascar_nextgen"

    metrics: list[JarvisMetricRow] = []
    bullets: list[str] = list(parse_notes)

    for crow in camber_corners:
        if crow["corner"] not in focus_corners:
            continue
        lbl = crow["label"]
        metrics.append(
            JarvisMetricRow(
                label=f"{lbl} Static RH (Garage)",
                before=f"{crow['static_rh_base_mm']:.2f} mm",
                after=f"{crow['static_rh_sim_mm']:.2f} mm",
                delta=f"{crow['static_rh_sim_mm'] - crow['static_rh_base_mm']:+.2f} mm",
            )
        )
        metrics.append(
            JarvisMetricRow(
                label=f"{lbl} Dynamic HS Avg RH",
                before=f"{crow['hs_avg_base_mm']:.2f} mm",
                after=f"{crow['hs_avg_sim_mm']:.2f} mm",
                delta=f"{crow['hs_avg_sim_mm'] - crow['hs_avg_base_mm']:+.2f} mm",
                note=f"Min: {crow['min_base_mm']:.2f} → {crow['min_sim_mm']:.2f} mm",
            )
        )
        if crow["dyn_camber_base_deg"] is not None and crow["dyn_camber_sim_deg"] is not None:
            metrics.append(
                JarvisMetricRow(
                    label=f"{lbl} Est. Peak Dynamic Camber",
                    before=f"{crow['dyn_camber_base_deg']:+.2f}°",
                    after=f"{crow['dyn_camber_sim_deg']:+.2f}°",
                    delta=f"{crow['d_dyn_camber_deg']:+.2f}°",
                    note=f"Static {crow['static_camber_deg']:+.1f}°",
                )
            )

    if is_nextgen and base_setup.cross_weight_pct is not None and target_setup.cross_weight_pct is not None:
        d_cw = round(target_setup.cross_weight_pct - base_setup.cross_weight_pct, 2)
        metrics.append(
            JarvisMetricRow(
                label="Cross Weight (Wedge)",
                before=f"{base_setup.cross_weight_pct:.1f}%",
                after=f"{target_setup.cross_weight_pct:.1f}%",
                delta=f"{d_cw:+.2f}%",
            )
        )

    bot_b = float(aero_sum.get("bottoming_pct_base", 0.0))
    bot_s = float(aero_sum.get("bottoming_pct_sim", 0.0))
    metrics.append(
        JarvisMetricRow(
            label="Platform Bottoming %",
            before=f"{bot_b:.1f}%",
            after=f"{bot_s:.1f}%",
            delta=f"{bot_s - bot_b:+.1f}%",
        )
    )

    mid_p = bal_phases.get("mid") or {}
    if mid_p.get("sample_count", 0) > 0:
        d_us = float(mid_p.get("delta_us_deg", 0.0))
        metrics.append(
            JarvisMetricRow(
                label="Mid-Corner Balance Shift",
                before=f"{mid_p.get('baseline_us_deg', 0.0):+.2f}°",
                after=f"{mid_p.get('simulated_us_deg', 0.0):+.2f}°",
                delta=f"{d_us:+.3f}° ({mid_p.get('shift_label', 'Neutral')})",
            )
        )

    if aero_forces and (
        abs(float(aero_forces.get("delta_top_speed_kph", 0.0))) >= 0.05
        or abs(float(aero_forces.get("delta_df_total_n", 0.0))) >= 15.0
    ):
        metrics.append(
            JarvisMetricRow(
                label="Aero Speed & Drag Est.",
                before=f"Drag {float(aero_forces.get('drag_base_n', 0.0)):.0f} N · DF {float(aero_forces.get('df_total_base_n', 0.0)):.0f} N",
                after=f"Drag {float(aero_forces.get('drag_sim_n', 0.0)):.0f} N · DF {float(aero_forces.get('df_total_sim_n', 0.0)):.0f} N",
                delta=f"{float(aero_forces.get('delta_top_speed_kph', 0.0)):+.1f} km/h ({float(aero_forces.get('delta_drag_pct', 0.0)):+.1f}% drag)",
            )
        )

    if not changes:
        headline = headline_override or "Those targets already match your current baseline setup — no garage clicks changed."
    else:
        primary_c = next((c for c in camber_corners if c["corner"] in focus_corners), camber_corners[1])
        dyn_part = (
            f"{primary_c['label']} dynamic height moves {primary_c['hs_avg_base_mm']:.2f} → {primary_c['hs_avg_sim_mm']:.2f} mm "
            f"(min {primary_c['min_base_mm']:.2f} → {primary_c['min_sim_mm']:.2f} mm)"
        )
        cam_part = (
            f" and peak dynamic camber shifts {primary_c['dyn_camber_base_deg']:+.2f}° → {primary_c['dyn_camber_sim_deg']:+.2f}°"
            if primary_c["dyn_camber_base_deg"] is not None
            else ""
        )
        cw_part = (
            f"; Cross Weight shifts {base_setup.cross_weight_pct:.1f}% → {target_setup.cross_weight_pct:.1f}%"
            if (is_nextgen and base_setup.cross_weight_pct is not None and target_setup.cross_weight_pct is not None and abs(target_setup.cross_weight_pct - base_setup.cross_weight_pct) > 1e-4)
            else ""
        )
        headline = headline_override or f"Simulated result: {dyn_part}{cam_part}{cw_part}."

    if sim_res.get("overall_verdict"):
        bullets.append(str(sim_res["overall_verdict"]))
    for b in (sim_res.get("race_engineer_summary") or [])[1:4]:
        bullets.append(str(b))

    warnings = _collect_memory_warnings(target_setup, base_setup, changes, brief["earned_memory"])
    track_type = str((snapshot.get("track_profile") or {}).get("track_type") or "intermediate_oval")
    cal_badge = str((brief["earned_memory"].get("auto_calibration") or {}).get("badge") or "Physics Estimate")

    follow_ups = (
        [
            "How do I find 0.05s here?",
            "Read my shock histograms",
            "Why was my last run slower?",
        ]
        if is_nextgen
        else ["How do I find speed here?", "Compare static vs dynamic heights", "How does weather affect speed?"]
    )

    return JarvisAnswerResponse(
        question=question,
        intent=intent,
        intent_label=_INTENT_LABELS[intent],
        headline=headline,
        summary_bullets=bullets,
        metrics=metrics,
        memory_warnings=warnings,
        garage_changes=changes,
        clicks_summary=clicks_summary,
        target_values=full_targets if changes else None,
        session_id=int(brief["starting_session"]["session_id"]),
        lap_number=int(brief["starting_session"]["best_lap_number"]),
        track_type=track_type,
        calibration_badge=cal_badge,
        follow_up_prompts=follow_ups,
    )


def answer_jarvis_question(req: JarvisAskRequest, db_path: Any = None) -> JarvisAnswerResponse | None:
    """Answer any setup, what-if physics, shock, camber, or run-history question using live telemetry & models."""
    all_sessions = list_sessions(db_path=db_path)
    car_sessions = sorted(
        [s for s in all_sessions if str(s["car_path"]) == req.car_path],
        key=_session_chronological_key,
    )
    if not car_sessions:
        return None

    trk_sessions = [s for s in car_sessions if str(s["track_name"]) == req.track_name]
    pool = trk_sessions if trk_sessions else car_sessions
    if req.starting_strategy == "specific" and req.base_session_id is not None:
        chosen_sess = next((s for s in pool if int(s["id"]) == req.base_session_id), None) or pool[-1]
    elif req.starting_strategy == "latest":
        chosen_sess = pool[-1]
    else:
        clean_pool = [s for s in pool if s.get("best_clean_lap_time_sec") is not None]
        chosen_sess = min(clean_pool, key=lambda x: float(x["best_clean_lap_time_sec"])) if clean_pool else pool[-1]

    adapter = get_car_adapter(car_path=req.car_path, car_id=chosen_sess.get("car_id"))
    base_setup = CanonicalGT3Setup.model_validate(chosen_sess["canonical_setup"])
    sid = int(chosen_sess["id"])
    laps_with_prof = get_session_laps_with_profiles(sid, db_path=db_path)
    rep_lap = _pick_representative_lap(chosen_sess, laps_with_prof, None)
    base_setup = _apply_live_bias(base_setup, rep_lap)

    is_nextgen = adapter.priors.discipline == "nascar_nextgen"
    collar_model = fit_nextgen_collar_model_from_sessions(car_sessions) if is_nextgen else None
    collar_jac = collar_model["jacobian"] if collar_model else None

    parsed = parse_jarvis_question(req.question, adapter, base_setup, collar_jacobian=collar_jac)
    intent: JarvisIntent = parsed["intent"]

    brief = build_crew_chief_brief(
        CrewBriefRequest(
            car_path=req.car_path,
            track_name=req.track_name,
            run_mode=req.run_mode,
            starting_strategy=req.starting_strategy,
            base_session_id=req.base_session_id,
            weather_override=req.weather_override,
            driver_prompt=req.question if intent == "driver_feel" else None,
        ),
        db_path=db_path,
    )
    if brief is None:
        return None

    has_prof = bool(brief.get("has_physics_profile", has_dedicated_adapter(req.car_path)))
    snapshot = brief.get("chassis_snapshot") or compute_nextgen_chassis_snapshot(
        setup=base_setup,
        lap=rep_lap,
        profile=rep_lap.get("binned_profile"),
        priors=adapter.priors,
        track_length_km=chosen_sess.get("track_length_km"),
        sessions=car_sessions,
        shock_analysis=None,
    )
    tp = snapshot["track_profile"]
    track_type = str(tp.get("track_type") or "intermediate_oval")
    earned = brief["earned_memory"]
    cal_info = get_active_calibration(req.car_path, chosen_sess["track_name"], db_path=db_path)
    obs_bounds = get_observed_setup_bounds(req.car_path, db_path=db_path)
    base_weather = extract_weather_from_session(chosen_sess)
    cal_badge = str((earned.get("auto_calibration") or {}).get("badge") or "Physics Estimate")
    lap_num = int(brief["starting_session"]["best_lap_number"])

    if not has_prof:
        return JarvisAnswerResponse(
            question=req.question,
            intent="memory_history",
            intent_label=_INTENT_LABELS["memory_history"],
            headline=f"{chosen_sess['car_name']} telemetry is loaded, but dedicated physics simulation for this car class isn't wired yet.",
            summary_bullets=[
                f"Best clean lap on {chosen_sess['track_display_name']}: {_format_lap_short(chosen_sess.get('best_clean_lap_time_sec'))}.",
                "Use IBT Reader to inspect all 60Hz channels, lap deltas, and the full YAML setup sheet.",
            ],
            session_id=sid,
            lap_number=lap_num,
            track_type=track_type,
            calibration_badge=cal_badge,
        )

    # Branch 1: Explicit What-If Simulation
    if intent == "what_if_simulation":
        return _run_sim_and_format_answer(
            question=req.question,
            intent="what_if_simulation",
            headline_override=None,
            knob_targets=parsed["knob_targets"],
            parse_notes=parsed.get("notes", []),
            focus_corners=parsed.get("focus_corners", []),
            base_setup=base_setup,
            adapter=adapter,
            rep_lap=rep_lap,
            snapshot=snapshot,
            brief=brief,
            cal_info=cal_info,
            obs_bounds=obs_bounds,
            base_weather=base_weather,
            weather_override=req.weather_override,
            collar_jacobian=collar_jac,
        )

    # Branch 2: Coupled Goal Solver
    if intent == "goal_solver":
        targs, goal_headline = _resolve_goal_solver_targets(
            parsed.get("raw_low", req.question.lower()),
            adapter,
            base_setup,
            collar_jac,
        )
        return _run_sim_and_format_answer(
            question=req.question,
            intent="goal_solver",
            headline_override=goal_headline,
            knob_targets=targs,
            parse_notes=[],
            focus_corners=parsed.get("focus_corners", []),
            base_setup=base_setup,
            adapter=adapter,
            rep_lap=rep_lap,
            snapshot=snapshot,
            brief=brief,
            cal_info=cal_info,
            obs_bounds=obs_bounds,
            base_weather=base_weather,
            weather_override=req.weather_override,
            collar_jacobian=collar_jac,
        )

    # Branch 3: Driver Feel Prescription (simulate top driver_request proposal live!)
    if intent == "driver_feel" and brief.get("proposals"):
        top_p = brief["proposals"][0]
        return _run_sim_and_format_answer(
            question=req.question,
            intent="driver_feel",
            headline_override=f"{top_p['title']} — {top_p['why_proposing']}",
            knob_targets=top_p["target_values"],
            parse_notes=[],
            focus_corners=parsed.get("focus_corners", []),
            base_setup=base_setup,
            adapter=adapter,
            rep_lap=rep_lap,
            snapshot=snapshot,
            brief=brief,
            cal_info=cal_info,
            obs_bounds=obs_bounds,
            base_weather=base_weather,
            weather_override=req.weather_override,
            collar_jacobian=collar_jac,
        )

    # Branch 4: Find Speed / Strategy Brief (simulate #1 unblocked Crew Chief proposal!)
    if intent == "find_speed":
        proposals = brief.get("proposals") or []
        best_lap_str = _format_lap_short(brief["starting_session"].get("best_lap_time_sec"))
        if proposals:
            top_p = proposals[0]
            mode_lbl = "Qualifying (2-Lap Peak)" if req.run_mode == "qualifying" else "Race (Long-Run Pace)"
            bullets = [
                f"Track detected from telemetry: {tp['label']} ({tp['full_throttle_pct']:.0f}% full throttle, {tp['brake_pct']:.0f}% braking, {tp['mean_speed_mph']:.1f} mph avg).",
            ]
            if earned.get("proven_limits"):
                bullets.append(f"Blocked repeat from your history: {earned['proven_limits'][0]['summary']} ({earned['proven_limits'][0]['detail']}).")
            if earned.get("proven_wins"):
                bullets.append(f"Already proven faster here: {earned['proven_wins'][0]['summary']} ({earned['proven_wins'][0]['detail']}).")
            bullets.append(f"Why #1 move ({top_p['title']}): {top_p['why_proposing']}")
            if len(proposals) > 1:
                bullets.append(f"Follow-up option #2: {proposals[1]['title']} ({proposals[1]['clicks_summary']}).")
            bullets.append("Honest limit check: Tenths gives directional race-engineering clicks & predicted platform response—confirm exact lap-time delta on track.")

            ans = _run_sim_and_format_answer(
                question=req.question,
                intent="find_speed",
                headline_override=f"{mode_lbl} from {best_lap_str} ({tp['label']}): best next click test is {top_p['clicks_summary']}.",
                knob_targets=top_p["target_values"],
                parse_notes=bullets,
                focus_corners=parsed.get("focus_corners", []),
                base_setup=base_setup,
                adapter=adapter,
                rep_lap=rep_lap,
                snapshot=snapshot,
                brief=brief,
                cal_info=cal_info,
                obs_bounds=obs_bounds,
                base_weather=base_weather,
                weather_override=req.weather_override,
                collar_jacobian=collar_jac,
            )
            return ans

        return JarvisAnswerResponse(
            question=req.question,
            intent="find_speed",
            intent_label=_INTENT_LABELS["find_speed"],
            headline=str(brief["headline_brief"]),
            summary_bullets=[f"Track profile: {tp['label']} ({tp['full_throttle_pct']:.0f}% WOT)."],
            session_id=sid,
            lap_number=lap_num,
            track_type=track_type,
            calibration_badge=cal_badge,
        )

    # Branch 5: iRacing Shock Guide Query
    if intent == "shock_query":
        sa = snapshot.get("shock_analysis") or analyze_shocks_with_guide(
            compute_lap_shock_histograms_from_profile(rep_lap.get("binned_profile")),
            base_setup,
            track_type=track_type,
            run_mode=req.run_mode,
        )
        if not sa:
            return JarvisAnswerResponse(
                question=req.question,
                intent="shock_query",
                intent_label=_INTENT_LABELS["shock_query"],
                headline="Shock deflection/velocity channels were unavailable on this lap to build a histogram.",
                session_id=sid,
                lap_number=lap_num,
                track_type=track_type,
                calibration_badge=cal_badge,
            )

        recs = sa.get("top_recommendations") or []
        top_rec = recs[0] if recs else None
        metrics = []
        bullets = [
            f"Surface classification: {sa['surface_label']} ({sa['mean_hi_pct']:.1f}% time > 1.5 in/s high-speed threshold, source: {sa['source']}).",
        ]
        for cr in sa["corners"]:
            h = cr["histogram"]
            metrics.append(
                JarvisMetricRow(
                    label=f"{cr['label']} Shock",
                    before=f"Reb {h['lo_reb_pct']:.0f}% LO / {h['hi_reb_pct']:.0f}% HI | Bump {h['lo_bump_pct']:.0f}% LO / {h['hi_bump_pct']:.0f}% HI",
                    note=f"{cr['status'].replace('_', ' ').title()}",
                )
            )
            bullets.append(cr["finding"])

        if top_rec and top_rec.get("suggested_clicks") and is_nextgen:
            return _run_sim_and_format_answer(
                question=req.question,
                intent="shock_query",
                headline_override=f"{sa['surface_label']} ({sa['mean_hi_pct']:.1f}% HS): {top_rec['finding']}",
                knob_targets={k: float(v) for k, v in top_rec["suggested_clicks"].items()},
                parse_notes=bullets,
                focus_corners=[str(top_rec["corner"])],
                base_setup=base_setup,
                adapter=adapter,
                rep_lap=rep_lap,
                snapshot=snapshot,
                brief=brief,
                cal_info=cal_info,
                obs_bounds=obs_bounds,
                base_weather=base_weather,
                weather_override=req.weather_override,
                collar_jacobian=collar_jac,
            )

        return JarvisAnswerResponse(
            question=req.question,
            intent="shock_query",
            intent_label=_INTENT_LABELS["shock_query"],
            headline=f"{sa['surface_label']} ({sa['mean_hi_pct']:.1f}% avg > 1.5 in/s) — shocks look well balanced for {tp['label']}.",
            summary_bullets=bullets,
            metrics=metrics,
            session_id=sid,
            lap_number=lap_num,
            track_type=track_type,
            calibration_badge=cal_badge,
            follow_up_prompts=["What if +1 click LF HS Comp?", "How do springs & camber look?", "How do I find 0.05s here?"],
        )

    # Branch 6: Camber Gain & Spring Compression Query
    if intent == "camber_spring_query":
        metrics = []
        bullets = []
        for c in snapshot["corners"]:
            cam_txt = (
                f"{c['static_camber_deg']:+.1f}° → {c['est_dynamic_camber_deg']:+.2f}° ({c['camber_gain_at_peak_deg']:+.2f}° gain)"
                if (c.get("static_camber_deg") is not None and c.get("est_dynamic_camber_deg") is not None)
                else "—"
            )
            sp_txt = f"{c['spring_n_mm']:.0f} N/mm" if c.get("spring_n_mm") is not None else "—"
            comp_txt = f"{c['static_spring_comp_mm']:.1f} mm static comp" if c.get("static_spring_comp_mm") is not None else ""
            trv_txt = f"{c['peak_wheel_travel_mm']:.1f} mm peak travel" if c.get("peak_wheel_travel_mm") is not None else ""
            metrics.append(
                JarvisMetricRow(
                    label=c["label"],
                    before=f"Spring {sp_txt} ({comp_txt})" if comp_txt else sp_txt,
                    after=cam_txt,
                    note=trv_txt or None,
                )
            )
            if c.get("est_dynamic_camber_deg") is not None:
                bullets.append(
                    f"{c['label']}: {sp_txt} spring compresses {c['static_spring_comp_mm'] or 0.0:.1f} mm statically under corner weight, "
                    f"travels ~{c['peak_wheel_travel_mm'] or 0.0:.1f} mm at peak load, shifting camber {cam_txt}."
                )
        return JarvisAnswerResponse(
            question=req.question,
            intent="camber_spring_query",
            intent_label=_INTENT_LABELS["camber_spring_query"],
            headline=f"Spring compression & dynamic camber gain computed on {chosen_sess['track_display_name']}.",
            summary_bullets=bullets,
            metrics=metrics,
            session_id=sid,
            lap_number=lap_num,
            track_type=track_type,
            calibration_badge=cal_badge,
            follow_up_prompts=["What if +100 lbs RF spring and +2 clicks LF collar?", "Compare static vs dynamic ride heights", "Read my shock histograms"],
        )

    # Branch 7: Static vs Dynamic Height Query
    if intent == "height_query":
        sg = snapshot["static_garage"]
        metrics = []
        bullets = [
            "Static RH = garage tech heights controlled via Shock Collar Offsets; Dynamic RH = live on-track height under banking, aero downforce & weight transfer.",
        ]
        if is_nextgen:
            bullets.append("LR height already subtracts the missing -12.7 mm (-0.500 in) LR rub-block offset to match MoTeC / real-world measurements.")
        for c in snapshot["corners"]:
            est_tag = " (Est.)" if c.get("static_rh_is_estimated") else ""
            metrics.append(
                JarvisMetricRow(
                    label=f"{c['label']}{est_tag}",
                    before=f"Static {c['static_rh_mm']:.2f} mm" if c.get("static_rh_mm") is not None else "—",
                    after=f"HS Avg {c['hs_avg_rh_mm']:.2f} mm" if c.get("hs_avg_rh_mm") is not None else "—",
                    note=f"Min: {c['min_rh_mm']:.2f} mm" if c.get("min_rh_mm") is not None else None,
                )
            )
        if sg.get("cross_weight_pct") is not None:
            metrics.append(
                JarvisMetricRow(
                    label="Cross Weight (Wedge)",
                    before=f"{sg['cross_weight_pct']:.1f}%",
                    note=f"F ARB: {'Attached' if sg.get('front_arb_attached') is not False else 'Detached'} · R ARB: {'Attached' if sg.get('rear_arb_attached') is not False else 'Detached'}",
                )
            )
        return JarvisAnswerResponse(
            question=req.question,
            intent="height_query",
            intent_label=_INTENT_LABELS["height_query"],
            headline=f"Static (Garage) vs. Dynamic (Lap {lap_num} on-track) platform breakdown ready.",
            summary_bullets=bullets,
            metrics=metrics,
            session_id=sid,
            lap_number=lap_num,
            track_type=track_type,
            calibration_badge=cal_badge,
            follow_up_prompts=["Take out wedge without changing front height", "What if -1 click LF and RF collar?", "How do I find 0.05s here?"],
        )

    # Branch 8: Earned Run Memory / Why Slower Query
    if intent == "memory_history":
        ledger = earned.get("run_ledger") or []
        latest = ledger[0] if ledger else None
        wins = earned.get("proven_wins") or []
        limits = earned.get("proven_limits") or []
        bullets = []
        if latest:
            headline = f"Latest run ({latest['date_label']}): {_format_lap_short(latest.get('best_lap_time_sec'))} — {latest['lesson']}"
            if latest.get("changes_from_prev"):
                bullets.append(f"Changes tested vs prior run: {' • '.join(latest['changes_from_prev'])}.")
        else:
            headline = "No chronological comparisons logged on this track yet."
        for w in wins[:2]:
            bullets.append(f"Proven Win: {w['summary']} — {w['detail']}")
        for lim in limits[:2]:
            bullets.append(f"Crossed Limit (Blocked): {lim['summary']} — {lim['detail']}")

        metrics = [
            JarvisMetricRow(
                label=f"Run {r['date_label']} ({'Race' if r.get('run_bucket') == 'race' else 'Short/Q'})",
                before=_format_lap_short(r.get("best_lap_time_sec")),
                after=str(r["outcome"]).replace("_", " ").title(),
                note=r["lesson"],
            )
            for r in ledger[:5]
        ]
        return JarvisAnswerResponse(
            question=req.question,
            intent="memory_history",
            intent_label=_INTENT_LABELS["memory_history"],
            headline=headline,
            summary_bullets=bullets,
            metrics=metrics,
            session_id=sid,
            lap_number=lap_num,
            track_type=track_type,
            calibration_badge=cal_badge,
            follow_up_prompts=["How do I find 0.05s here?", "Read my shock histograms", "Compare static vs dynamic heights"],
        )

    # Branch 9: Weather & Air Density Query
    wi = brief.get("weather_impact") or {}
    sim_w = wi.get("sim_weather") or {}
    return JarvisAnswerResponse(
        question=req.question,
        intent="weather_query",
        intent_label=_INTENT_LABELS["weather_query"],
        headline=str(sim_w.get("wind_impact_summary") or "Weather and air-density aero evaluation ready."),
        summary_bullets=[
            f"Air density: {sim_w.get('air_density_kg_m3', 1.225):.3f} kg/m³ · Wind: {(sim_w.get('wind_vel_mps', 0.0) * 3.6):.1f} km/h.",
            f"Projected straightaway speed effect: {wi.get('delta_top_speed_kph', 0.0):+.1f} km/h ({wi.get('est_net_aero_dt_sec', 0.0):+.2f}s net aero delta).",
        ],
        metrics=[
            JarvisMetricRow(
                label="Aero Drag & Downforce @ Ref",
                before=f"Drag {float(wi.get('drag_base_n', 0.0)):.0f} N · DF {float(wi.get('df_total_base_n', 0.0)):.0f} N",
                after=f"Drag {float(wi.get('drag_sim_n', 0.0)):.0f} N · DF {float(wi.get('df_total_sim_n', 0.0)):.0f} N",
                delta=f"{float(wi.get('delta_top_speed_kph', 0.0)):+.1f} km/h ({float(wi.get('est_net_aero_dt_sec', 0.0)):+.2f}s est.)",
            ),
            JarvisMetricRow(
                label="Air Density & Drag Shift",
                before="0.0%",
                after=f"Drag {float(wi.get('delta_drag_pct', 0.0)):+.1f}%",
                note=f"Air {sim_w.get('air_density_kg_m3', 1.225):.3f} kg/m³",
            ),
        ],
        session_id=sid,
        lap_number=lap_num,
        track_type=track_type,
        calibration_badge=cal_badge,
        follow_up_prompts=["How do I find 0.05s here?", "Compare static vs dynamic heights"],
    )
