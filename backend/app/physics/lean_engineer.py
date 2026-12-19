"""Option A Lean Engineer engine: deduplicated setups, spin detection, v2 shocks, multi-phase balance, Q/Long-Run, cross-track playbook, practice vs race."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from app.cars import CanonicalGT3Setup, get_car_adapter
from app.db import (
    get_car_tech_rules,
    get_db_path,
    get_engineer_stint_prefs,
    get_lap_with_profile,
    get_session,
    get_session_laps,
    get_session_laps_with_profiles,
    list_sessions_with_raw_setup,
)
from app.physics.car_twin import (
    EngineeringSimulateRequest,
    _decorate_knob_specs,
    _extract_cross_weight_enhanced,
    simulate_car_twin_setup,
)
from app.physics.doe_optimizer import (
    DoeAnalyzeRequest,
    _apply_knob_tech_limits,
    _session_knob_values,
    analyze_doe_track,
    infer_knob_specs_from_sessions,
)
from app.physics.engineer import (
    _compute_countersteer_mask,
    _compute_steer_activity_deg_s,
    compute_track_fingerprint,
)
from app.physics.mechanical_balance import (
    compute_baseline_understeer_deg,
    segment_corner_phases,
)
from app.physics.nextgen_chassis import classify_track_type
from app.physics.shock_analyzer import (
    analyze_shocks_with_guide,
    compute_lap_shock_histograms_from_profile,
)

_MPS_TO_MPH = 2.23693629
_MM_PER_INCH = 25.4
_NEXTGEN_PERCH_STEP_MM = 0.3969  # 1/64 inch (~0.016")

_SUGGESTION_KEY_PATTERNS: dict[str, tuple[tuple[str, ...], str]] = {
    "ls_reb": (("lsrbd", "lsreb", "lsrebound", "lowspeedreb"), "ls_reb"),
    "ls_comp": (("lscomp", "lowspeedcomp"), "ls_comp"),
    "hs_reb": (("hsrbd", "hsreb", "hsrebound", "highspeedreb"), "hs_reb"),
    "hs_comp": (("hscomp", "highspeedcomp"), "hs_comp"),
    "hs_comp_slope": (("hscompdmpslope", "hscompslope"), "hs_comp_slope"),
    "hs_reb_slope": (("hsrbddmpslope", "hsrebslope"), "hs_reb_slope"),
}

_CORNER_TOKENS: dict[str, tuple[str, ...]] = {
    "lf": ("leftfront", ".lf", "_lf"),
    "rf": ("rightfront", ".rf", "_rf"),
    "lr": ("leftrear", ".lr", "_lr"),
    "rr": ("rightrear", ".rr", "_rr"),
}


def _setup_signature(kv: dict[str, float]) -> tuple[tuple[str, float], ...]:
    """Canonical hashable garage fingerprint ignoring volatile fuel/temp/wear fields."""
    return tuple(sorted((k, round(float(v), 3)) for k, v in kv.items()))


def _is_spin_or_aborted_run(sess: dict[str, Any], laps: list[dict[str, Any]]) -> bool:
    """Detect short spin/crash/aborted outings (e.g. spun lap 2-3 with 1 clean lap) without losing real runs."""
    clean_count = int(sess.get("clean_lap_count") or 0)
    total_count = int(sess.get("total_lap_count") or len(laps))
    if clean_count == 0:
        return True
    if clean_count < 2 and total_count <= 4:
        return True
    bad_reasons = sum(
        1
        for lap in laps
        if not lap.get("is_clean")
        and any(
            tok in str(lap.get("exclusion_reason") or "").lower()
            for tok in ("incomplete", "off_track", "pit", "spin", "incident")
        )
    )
    if clean_count <= 2 and total_count <= 4 and bad_reasons >= 2:
        return True
    return False


def _diagnose_spin_abort(sess: dict[str, Any], laps: list[dict[str, Any]], db_path: Any) -> dict[str, Any]:
    """Inspect the aborted/final lap before a spin/reset to explain where & how the car stepped out."""
    sid = int(sess["id"])
    clean_laps = int(sess.get("clean_lap_count") or 0)
    total_laps = int(sess.get("total_lap_count") or len(laps))
    target_lap = next(
        (
            lap
            for lap in reversed(laps)
            if not lap.get("is_clean")
            and int(lap.get("lap_number") or 0) >= 1
            and "pit_out" not in str(lap.get("exclusion_reason") or "").lower()
        ),
        laps[-1] if laps else None,
    )
    if target_lap is None:
        return {
            "session_id": sid,
            "file_name": sess.get("file_name"),
            "setup_name": sess.get("setup_name") or sess.get("file_name"),
            "clean_laps": clean_laps,
            "total_laps": total_laps,
            "abort_lap": None,
            "reason": "Session ended early with no clean stints completed.",
        }

    lnum = int(target_lap["lap_number"])
    lap_full = get_lap_with_profile(sid, lnum, db_path=db_path)
    prof = (lap_full or {}).get("binned_profile") or {}
    pct = np.asarray(prof.get("lap_dist_pct") or [], dtype=np.float64) * 100.0
    spd = np.asarray(prof.get("speed_mps") or [], dtype=np.float64)
    steer = np.asarray(prof.get("steer_rad") or [], dtype=np.float64)
    yaw = np.asarray(prof.get("yaw_rate_rad_s") or [], dtype=np.float64)
    ay = np.asarray(prof.get("lat_accel_mps2") or [], dtype=np.float64)
    thr = np.asarray(prof.get("throttle") or [], dtype=np.float64)
    brk = np.asarray(prof.get("brake") or [], dtype=np.float64)

    diag = f"Run stopped early on Lap {lnum} ({clean_laps}/{total_laps} clean laps)"
    if pct.size >= 10 and spd.size == pct.size and steer.size == pct.size and yaw.size == pct.size:
        turning = (spd > 12.0) & (np.abs(ay) > 2.5)
        cs = turning & ((steer * yaw) < -0.025)
        if np.any(cs):
            idx = int(np.where(cs)[0][-1])
        elif np.any(turning):
            idx = int(np.where(turning)[0][-1])
        else:
            idx = int(pct.size - 1)
        dist_pct = float(pct[idx])
        is_exit = bool(thr.size > idx and thr[idx] >= 0.45)
        is_entry = bool(brk.size > idx and brk[idx] > 0.05)
        phase_txt = "corner exit / throttle pickup" if is_exit else ("corner entry / braking" if is_entry else "mid-corner")
        cs_note = "snap countersteer detected" if np.any(cs) else "sudden abort in corner"
        diag = f"Aborted on Lap {lnum} near {dist_pct:.0f}% lap distance ({phase_txt} — {cs_note})."

    return {
        "session_id": sid,
        "file_name": sess.get("file_name"),
        "setup_name": sess.get("setup_name") or sess.get("file_name"),
        "clean_laps": clean_laps,
        "total_laps": total_laps,
        "abort_lap": lnum,
        "reason": diag,
    }


def _extract_turn_min_speeds(profile: dict[str, Any]) -> list[float]:
    """Extract minimum speed (mph) inside each distinct turning complex on a lap."""
    ay = np.asarray(profile.get("lat_accel_mps2") or [], dtype=np.float64)
    yr = np.asarray(profile.get("yaw_rate_rad_s") or [], dtype=np.float64)
    st = np.asarray(profile.get("steer_rad") or [], dtype=np.float64)
    spd = np.asarray(profile.get("speed_mps") or [], dtype=np.float64)
    if ay.size < 20 or yr.size != ay.size or st.size != ay.size:
        return []
    mask = (np.abs(st) > 0.14) & (np.abs(yr) > 0.08) & (np.abs(ay) > 3.5)
    idx = np.where(mask)[0]
    if idx.size == 0:
        return []
    segments: list[tuple[int, int]] = []
    start = int(idx[0])
    prev = int(idx[0])
    for raw_i in idx[1:]:
        cur = int(raw_i)
        if cur - prev <= 18:
            prev = cur
        else:
            if prev - start >= 6:
                segments.append((start, prev))
            start = cur
            prev = cur
    if prev - start >= 6:
        segments.append((start, prev))
    if not segments and idx.size >= 10:
        segments.append((int(idx[0]), int(idx[-1])))
    if spd.size != ay.size:
        return [0.0 for _ in segments]
    out: list[float] = []
    for s_i, e_i in segments:
        seg_spd = spd[s_i : e_i + 1] * _MPS_TO_MPH
        valid = seg_spd[seg_spd > 8.0]
        out.append(float(np.min(valid)) if valid.size > 0 else 0.0)
    return out


def _count_lap_turns(profile: dict[str, Any]) -> int:
    """Count distinct turning complexes on a single lap profile."""
    return len(_extract_turn_min_speeds(profile))


def _classify_playbook_track_class(
    sig: dict[str, Any],
    track_name: str = "",
    car_path: str = "",
) -> tuple[str, str]:
    """Hard-gate track classes so 2.5-mile tracks never cross into short-oval playbooks."""
    cp = (car_path or "").lower()
    tn = (track_name or "").lower()
    if any(tok in cp or tok in tn for tok in ("dirt", "latemodel", "sprint", "midget", "umpmod")):
        return "dirt_oval", "Dirt Oval"
    if float(sig.get("left_turn_share", 1.0)) < 0.85:
        return "road_course", "Road Course"
    tlen = float(sig.get("track_length_km") or 0.0)
    wot = float(sig.get("full_throttle_pct") or 0.0)
    brk = float(sig.get("heavy_braking_pct") or 0.0)
    sp_drop = float(sig.get("speed_drop_pct") or 0.0)
    if (tlen >= 3.5 and wot >= 94.0 and brk <= 1.0) or (tlen <= 0.0 and wot >= 97.0 and sp_drop <= 3.0):
        return "superspeedway", "Superspeedway"
    if tlen >= 3.0:
        return "big_speedway", "Big / 2+ Mile Speedway"
    if 0.0 < tlen <= 1.85:
        return "short_oval", "Short / 1-Mile Oval"
    return "intermediate_oval", "1.5-Mile Intermediate"


def _build_track_signature(
    sess: dict[str, Any],
    profile: dict[str, Any],
    car_path: str = "",
) -> dict[str, Any]:
    """Compute cross-track telemetry signature: class, length, symmetry, speeds, gear & surface roughness."""
    fp = compute_track_fingerprint(profile, track_length_km=sess.get("track_length_km"))
    spd_mps = np.asarray(profile.get("speed_mps") or [], dtype=np.float64)
    valid_spd = spd_mps[spd_mps > 5.0] * _MPS_TO_MPH
    min_mph = round(float(np.min(valid_spd)), 1) if valid_spd.size > 0 else 0.0
    max_mph = round(float(np.max(valid_spd)), 1) if valid_spd.size > 0 else 0.0
    speed_drop_pct = round(((max_mph - min_mph) / max(max_mph, 1.0)) * 100.0, 1)

    turn_mins = _extract_turn_min_speeds(profile)
    turn_count = len(turn_mins)
    if len(turn_mins) >= 2:
        sym = max(0.0, min(100.0, 100.0 - (max(turn_mins) - min(turn_mins)) * 2.0))
        corner_symmetry_pct = round(sym, 1)
    else:
        corner_symmetry_pct = 100.0

    yr = np.asarray(profile.get("yaw_rate_rad_s") or [], dtype=np.float64)
    yr_turn = np.abs(yr) > 0.05
    left_turn_share = round(float(np.mean(yr[yr_turn] > 0.0)), 3) if np.any(yr_turn) else 1.0

    thr = np.asarray(profile.get("throttle") or [], dtype=np.float64)
    off_throttle_pct = round(float(np.mean(thr < 0.25) * 100.0), 1) if thr.size > 0 else 0.0

    sh = compute_lap_shock_histograms_from_profile(profile)
    if sh and isinstance(sh.get("corners"), dict) and sh["corners"]:
        surface_roughness_pct = round(
            float(np.mean([float(c.get("total_hi_pct") or 0.0) for c in sh["corners"].values()])),
            1,
        )
    else:
        surface_roughness_pct = round(min(60.0, float(fp.get("curb_bump_severity") or 0.0) * 1.4), 1)

    gear_arr = np.asarray(profile.get("gear") or [], dtype=np.float64)
    if gear_arr.size >= 10 and np.any(gear_arr > 0):
        pos_gears = gear_arr[gear_arr > 0]
        max_gear = int(round(float(np.max(pos_gears))))
        min_gear = int(round(float(np.min(pos_gears))))
        gear_char = f"Gears {min_gear}–{max_gear} ({max_gear}th top)"
    else:
        span = max(0.0, max_mph - min_mph)
        if span <= 35.0 and min_mph >= 135.0:
            gear_char = "Top gear all lap (aero momentum)"
        elif span <= 55.0:
            gear_char = "1–2 gear shifts (momentum / short chute)"
        else:
            gear_char = "Wide gear spread (heavy braking -> traction)"

    sig: dict[str, Any] = {
        **fp,
        "turn_count": turn_count,
        "min_speed_mph": min_mph,
        "max_speed_mph": max_mph,
        "speed_drop_pct": speed_drop_pct,
        "off_throttle_pct": off_throttle_pct,
        "corner_symmetry_pct": corner_symmetry_pct,
        "surface_roughness_pct": surface_roughness_pct,
        "left_turn_share": left_turn_share,
        "gear_character": gear_char,
    }
    t_cls, t_cls_label = _classify_playbook_track_class(
        sig,
        track_name=str(sess.get("track_name") or ""),
        car_path=car_path or str(sess.get("car_path") or ""),
    )
    sig["track_class"] = t_cls
    sig["track_class_label"] = t_cls_label
    return sig


def _score_cross_track_similarity(
    sig_a: dict[str, Any],
    sig_b: dict[str, Any],
) -> tuple[float, bool, list[str]]:
    """Hard-gate by track class first, then score % match across length, speed drop, symmetry, and bumps."""
    cls_a = str(sig_a.get("track_class") or "intermediate_oval")
    cls_b = str(sig_b.get("track_class") or "intermediate_oval")
    same_class = cls_a == cls_b
    len_scale = 0.75 if cls_a in ("short_oval", "intermediate_oval", "dirt_oval") else 1.5

    checks = (
        ("track_length_km", len_scale, 2.0),
        ("min_speed_mph", 35.0, 1.6),
        ("max_speed_mph", 35.0, 1.2),
        ("speed_drop_pct", 20.0, 1.5),
        ("full_throttle_pct", 30.0, 1.4),
        ("heavy_braking_pct", 16.0, 1.4),
        ("off_throttle_pct", 22.0, 1.1),
        ("corner_symmetry_pct", 35.0, 1.0),
        ("surface_roughness_pct", 22.0, 1.1),
        ("turn_count", 3.0, 0.9),
    )
    w_sq = 0.0
    w_sum = 0.0
    for key, scale, wt in checks:
        d = min(1.6, abs(float(sig_a.get(key, 0.0)) - float(sig_b.get(key, 0.0))) / scale)
        w_sq += wt * (d ** 2)
        w_sum += wt
    rms = math.sqrt(w_sq / max(w_sum, 1e-6))
    raw_sim = max(10.0, min(99.0, 100.0 * math.exp(-0.95 * rms)))

    reasons: list[str] = []
    if not same_class:
        capped = round(min(45.0, raw_sim * 0.65), 1)
        reasons.append(f"Different class ({sig_b.get('track_class_label')})")
        return capped, False, reasons

    sim = round(raw_sim, 1)
    if abs(float(sig_a.get("track_length_km", 0.0)) - float(sig_b.get("track_length_km", 0.0))) <= 0.45:
        reasons.append(f"Similar length ({float(sig_b.get('track_length_km') or 0.0):.2f} km)")
    if abs(float(sig_a.get("min_speed_mph", 0.0)) - float(sig_b.get("min_speed_mph", 0.0))) <= 18.0:
        reasons.append(f"Similar {sig_b.get('min_speed_mph'):.0f} mph apex")
    if abs(float(sig_a.get("speed_drop_pct", 0.0)) - float(sig_b.get("speed_drop_pct", 0.0))) <= 12.0:
        reasons.append(f"{sig_b.get('speed_drop_pct'):.0f}% speed drop")
    if abs(float(sig_a.get("surface_roughness_pct", 0.0)) - float(sig_b.get("surface_roughness_pct", 0.0))) <= 12.0:
        reasons.append(f"{sig_b.get('surface_roughness_pct'):.0f}% HS bump character")
    if not reasons:
        reasons.append(f"Same class ({sig_b.get('track_class_label')})")
    return sim, True, reasons[:3]


def _extract_philosophy_snapshot(
    sess: dict[str, Any],
    lap_row: dict[str, Any] | None,
    kv: dict[str, float],
) -> dict[str, Any]:
    """Summarize setup philosophy (weights, springs, ARBs, dynamic RH/rake, LS shocks) for comparison."""
    static = _extract_cross_weight_enhanced(sess.get("raw_car_setup"))

    def _avg_keys(*pats: str) -> float | None:
        vals = [float(kv[k]) for k in kv if any(p.lower() in k.lower() for p in pats)]
        return round(float(np.mean(vals)), 1) if vals else None

    hs_lf = (lap_row or {}).get("hs_avg_lf_mm", sess.get("hs_avg_lf_mm"))
    hs_rf = (lap_row or {}).get("hs_avg_rf_mm", sess.get("hs_avg_rf_mm"))
    hs_lr = (lap_row or {}).get("hs_avg_lr_mm", sess.get("hs_avg_lr_mm"))
    hs_rr = (lap_row or {}).get("hs_avg_rr_mm", sess.get("hs_avg_rr_mm"))
    hs_f = round(0.5 * (float(hs_lf) + float(hs_rf)), 1) if hs_lf is not None and hs_rf is not None else None
    hs_r = round(0.5 * (float(hs_lr) + float(hs_rr)), 1) if hs_lr is not None and hs_rr is not None else None
    hs_rake = round(hs_r - hs_f, 1) if hs_f is not None and hs_r is not None else None

    return {
        "setup_name": sess.get("setup_name") or sess.get("file_name"),
        "cross_weight_pct": round(float(static["cross_weight_pct"]), 2) if "cross_weight_pct" in static else None,
        "front_spring_avg_n_mm": _avg_keys("LeftFront.SpringRate", "RightFront.SpringRate", "lf_spring", "rf_spring"),
        "rear_spring_avg_n_mm": _avg_keys("LeftRear.SpringRate", "RightRear.SpringRate", "lr_spring", "rr_spring"),
        "front_arb_arm": _avg_keys("FrontArb.ArbArm", "Front.ArbArm"),
        "rear_arb_arm": _avg_keys("Rear.ArbArm", "RearArb.ArbArm"),
        "hs_front_rh_mm": hs_f,
        "hs_rear_rh_mm": hs_r,
        "hs_rake_mm": hs_rake,
        "front_ls_reb_avg": _avg_keys("LeftFront.LsRebound", "RightFront.LsRebound", "LeftFront.LsRbdDamping", "RightFront.LsRbdDamping"),
        "front_ls_comp_avg": _avg_keys("LeftFront.LsCompression", "RightFront.LsCompression", "LeftFront.LsCompDamping", "RightFront.LsCompDamping"),
        "rear_ls_reb_avg": _avg_keys("LeftRear.LsRebound", "RightRear.LsRebound", "LeftRear.LsRbdDamping", "RightRear.LsRbdDamping"),
        "rear_ls_comp_avg": _avg_keys("LeftRear.LsCompression", "RightRear.LsCompression", "LeftRear.LsCompDamping", "RightRear.LsCompDamping"),
    }


def _build_sister_seed_move(
    *,
    car_path: str,
    baseline_session_id: int,
    base_kv: dict[str, float],
    sis_kv: dict[str, float],
    knob_specs: dict[str, dict[str, Any]],
    db_path: Any,
    sim_ctx: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, float], dict[str, Any]]:
    """Build a bounded, Tech-Rule-clamped 1-step directional seed toward a strong sister track's best balance."""
    priority_knobs = (
        "Chassis.FrontArb.ArbArm",
        "Chassis.Rear.ArbArm",
        "Chassis.RightFront.SpringRate",
        "Chassis.RightRear.SpringRate",
        "Chassis.LeftFront.LsRebound",
        "Chassis.RightFront.LsRebound",
    )
    seed_deltas: dict[str, float] = {}
    for k in priority_knobs:
        if k not in base_kv or k not in sis_kv or k not in knob_specs:
            continue
        diff = float(sis_kv[k]) - float(base_kv[k])
        step = float(knob_specs[k].get("step") or 1.0)
        if abs(diff) < step * 0.5:
            continue
        nudge = step if diff > 0 else -step
        if _can_step(k, nudge, base_kv, knob_specs):
            seed_deltas[k] = nudge
        if len(seed_deltas) >= 3:
            break
    if not seed_deltas:
        return [], dict(base_kv), {}
    return _simulate_candidate_move(
        car_path=car_path,
        baseline_session_id=baseline_session_id,
        base_kv=base_kv,
        knob_specs=knob_specs,
        candidate_deltas=seed_deltas,
        db_path=db_path,
        sim_ctx=sim_ctx,
    )


def _resolve_knob_key(knob_keys: set[str], corner: str, role: str) -> str | None:
    """Find exact garage knob key for a corner + role across Next Gen, GT3, or dirt cars."""
    c_tokens = _CORNER_TOKENS.get(corner, (corner,))
    r_tokens, _ = _SUGGESTION_KEY_PATTERNS.get(role, ((role,), role))
    for k in sorted(knob_keys):
        kl = k.lower()
        if any(ct in kl for ct in c_tokens) and any(rt in kl for rt in r_tokens):
            return k
    return None


def _pick_best_knob(knob_keys: set[str], *candidates: str) -> str | None:
    """Find first matching knob key by case-insensitive substring match."""
    for pat in candidates:
        pl = pat.lower()
        for k in sorted(knob_keys):
            if pl in k.lower():
                return k
    return None


def _rh_knob_sign(key: str | None) -> float:
    """Return +1 when increasing knob raises RH, or -1 for ShockCollarOffset/SpringPerchOffset where + drops RH."""
    kl = (key or "").lower()
    if "shockcollaroffset" in kl or "springperchoffset" in kl:
        return -1.0
    return 1.0


def _snap_knob(val: float, spec: dict[str, Any], base_val: float | None = None) -> float:
    lo = float(spec["min_bound"]) if spec.get("min_bound") is not None else float(spec.get("min_val", val))
    hi = float(spec["max_bound"]) if spec.get("max_bound") is not None else float(spec.get("max_val", val))
    if lo > hi:
        lo, hi = hi, lo
    step = float(spec.get("step") or 1.0)
    if step <= 1e-6:
        step = 1.0
    if base_val is not None:
        snapped = base_val + round((val - base_val) / step) * step
    else:
        snapped = round(val / step) * step
    return round(max(lo, min(hi, snapped)), 4)


def _can_step(
    key: str | None,
    delta: float,
    base_kv: dict[str, float],
    knob_specs: dict[str, dict[str, Any]],
) -> bool:
    if not key or key not in base_kv or key not in knob_specs:
        return False
    base_val = float(base_kv[key])
    snapped = _snap_knob(base_val + float(delta), knob_specs[key], base_val=base_val)
    return abs(snapped - base_val) >= 1e-4


def _compute_lap_balance_metrics(
    profile: dict[str, Any],
    priors: Any,
    duration_sec: float,
) -> dict[str, float]:
    """Extract Entry/Mid/Exit understeer, exit countersteer %, and peak/min speeds from 1,000-pt lap."""
    phases = segment_corner_phases(profile)
    us = compute_baseline_understeer_deg(profile, priors, phases["turning"])
    cs_mask = _compute_countersteer_mask(profile)
    steer_deg = np.abs(np.degrees(np.asarray(profile["steer_rad"], dtype=np.float64)))
    spd_mph = np.asarray(profile["speed_mps"], dtype=np.float64) * _MPS_TO_MPH
    valid_spd = spd_mph[spd_mph > 5.0]

    def _mean_masked(arr: np.ndarray, mask: np.ndarray) -> float:
        return round(float(np.mean(arr[mask])), 3) if np.any(mask) else 0.0

    exit_mask = phases["exit"]
    exit_cs = round(float(np.mean(cs_mask[exit_mask]) * 100.0), 1) if np.any(exit_mask) else 0.0
    any_cs = round(float(np.mean(cs_mask[phases["turning"]]) * 100.0), 1) if np.any(phases["turning"]) else 0.0
    return {
        "entry_us_deg": _mean_masked(us, phases["entry"]),
        "mid_us_deg": _mean_masked(us, phases["mid"]),
        "exit_us_deg": _mean_masked(us, exit_mask),
        "mid_steer_deg": round(float(np.mean(steer_deg[phases["mid"]])), 1) if np.any(phases["mid"]) else 0.0,
        "exit_countersteer_pct": exit_cs,
        "turning_countersteer_pct": any_cs,
        "max_speed_mph": round(float(np.max(valid_spd)), 1) if valid_spd.size else 0.0,
        "min_speed_mph": round(float(np.min(valid_spd)), 1) if valid_spd.size else 0.0,
        "steer_activity_deg_s": round(float(np.mean(_compute_steer_activity_deg_s(profile, duration_sec))), 1),
    }


def _build_stint_analysis_and_projection(
    clean_laps: list[dict[str, Any]],
    priors: Any,
    target_laps: int,
    active_mode: str,
) -> dict[str, Any]:
    """Measure early-vs-late balance shift + project lap pace over user's configured Q or Long-Run laps."""
    if not clean_laps:
        return {
            "observed_clean_laps": 0,
            "target_laps": target_laps,
            "mode": active_mode,
            "fade_sec": 0.0,
            "fade_sec_per_lap": 0.0,
            "early_avg_sec": None,
            "late_avg_sec": None,
            "projected_end_lap_sec": None,
            "projected_fade_sec": None,
            "balance_shift_label": "No clean stint data yet",
            "summary": "Need at least 2 clean laps in a stint to track tire fade.",
            "early_metrics": {},
            "late_metrics": {},
        }

    ordered = sorted(clean_laps, key=lambda l: int(l["lap_number"]))
    durations = [float(l["duration_sec"]) for l in ordered]
    lap_nums = [int(l["lap_number"]) for l in ordered]

    # Skip warm-up lap 1 if we have >= 5 clean laps so green-flag out-lap doesn't skew slope
    stint_slice = ordered[1:] if len(ordered) >= 5 else ordered
    n = len(stint_slice)
    early_group = stint_slice[: min(3, n)]
    late_group = stint_slice[-min(3, n) :]

    early_avg = float(np.mean([float(l["duration_sec"]) for l in early_group]))
    late_avg = float(np.mean([float(l["duration_sec"]) for l in late_group]))
    fade_sec = round(late_avg - early_avg, 3)

    slope_per_lap = 0.0
    if len(stint_slice) >= 3:
        x = np.asarray([float(l["lap_number"]) for l in stint_slice], dtype=np.float64)
        y = np.asarray([float(l["duration_sec"]) for l in stint_slice], dtype=np.float64)
        # Robust median-anchored slope capped so one traffic lap can't explode 70-lap math
        denom = float(np.sum((x - np.mean(x)) ** 2))
        if denom > 1e-6:
            slope_per_lap = float(np.sum((x - np.mean(x)) * (y - np.mean(y))) / denom)
            slope_per_lap = max(-0.08, min(0.18, slope_per_lap))

    early_metrics = _compute_lap_balance_metrics(
        early_group[0]["binned_profile"],
        priors,
        float(early_group[0]["duration_sec"]),
    )
    late_metrics = _compute_lap_balance_metrics(
        late_group[-1]["binned_profile"],
        priors,
        float(late_group[-1]["duration_sec"]),
    )

    # Measure progression in clean stint laps (immune to high iRacing session lap numbers like 33..62)
    early_center_lap = 1.0 + 0.5 * max(0, len(early_group) - 1)
    extra_laps = max(0.0, float(target_laps) - early_center_lap)
    if active_mode == "qualifying":
        projected_sec = round(min(durations[: min(3, len(durations))]), 3)
        proj_fade = round(slope_per_lap * max(0.0, target_laps - 1), 3)
    else:
        obs_span = max(1.0, float(len(ordered) - len(early_group)))
        obs_slope = (late_avg - early_avg) / obs_span
        eff_slope = min(0.18, max(slope_per_lap, obs_slope)) if fade_sec > 0.0 else slope_per_lap
        if extra_laps <= obs_span:
            eff_laps = extra_laps
            proj_fade = round(max(0.0, eff_slope) * eff_laps, 3)
        else:
            eff_laps = obs_span + math.sqrt(extra_laps - obs_span) * math.sqrt(obs_span) * 0.65
            base_fade = max(max(0.0, fade_sec), max(0.0, eff_slope) * obs_span)
            proj_fade = round(base_fade + max(0.0, eff_slope) * (eff_laps - obs_span), 3)
        projected_sec = round(early_avg + proj_fade, 3)

    d_mid = late_metrics["mid_us_deg"] - early_metrics["mid_us_deg"]
    d_cs = late_metrics["exit_countersteer_pct"] - early_metrics["exit_countersteer_pct"]
    d_exit = late_metrics["exit_us_deg"] - early_metrics["exit_us_deg"]
    if len(stint_slice) < 3:
        shift_label = "Short outing (<3 laps)"
        summary = f"Only {len(ordered)} clean laps recorded; run {min(8, target_laps)}+ laps to measure tire fade."
    elif d_cs >= 4.0 or d_exit <= -0.20:
        shift_label = "Loosens Off Late in Stint"
        if d_cs >= 4.0:
            shift_clause = (
                f"exit countersteer rises {early_metrics['exit_countersteer_pct']:.0f}% -> "
                f"{late_metrics['exit_countersteer_pct']:.0f}%"
            )
        else:
            shift_clause = (
                f"exit balance loosens {d_exit:+.2f}° "
                f"({early_metrics['exit_us_deg']:+.2f}° -> {late_metrics['exit_us_deg']:+.2f}°)"
            )
        summary = (
            f"Pace fades {fade_sec:+.3f}s over {len(ordered)} laps and {shift_clause} "
            f"(projected +{proj_fade:.2f}s by Lap {target_laps})."
        )
    elif d_mid >= 0.18:
        shift_label = "Tightens Center Late in Stint"
        summary = (
            f"Mid-corner push builds +{d_mid:.2f}° over {len(ordered)} laps "
            f"({fade_sec:+.3f}s drop; projected {projected_sec:.3f}s at Lap {target_laps})."
        )
    else:
        shift_label = "Balanced Stint Fade"
        summary = (
            f"Observed {len(ordered)} clean laps ({early_avg:.3f}s -> {late_avg:.3f}s, "
            f"{slope_per_lap:+.4f}s/lap); projected {projected_sec:.3f}s at Lap {target_laps}."
        )

    return {
        "observed_clean_laps": len(ordered),
        "target_laps": target_laps,
        "mode": active_mode,
        "fade_sec": fade_sec,
        "fade_sec_per_lap": round(slope_per_lap, 4),
        "early_avg_sec": round(early_avg, 3),
        "late_avg_sec": round(late_avg, 3),
        "projected_end_lap_sec": projected_sec,
        "projected_fade_sec": proj_fade,
        "balance_shift_label": shift_label,
        "summary": summary,
        "early_metrics": early_metrics,
        "late_metrics": late_metrics,
    }


def _simulate_candidate_move(
    *,
    car_path: str,
    baseline_session_id: int,
    base_kv: dict[str, float],
    knob_specs: dict[str, dict[str, Any]],
    candidate_deltas: dict[str, float],
    db_path: Any,
    sim_ctx: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, float], dict[str, Any]]:
    """Snap candidate changes to valid garage increments, build target_knobs map, and verify with Car Twin."""
    target_kv = dict(base_kv)
    changes: list[dict[str, Any]] = []
    for k, delta in candidate_deltas.items():
        if k not in base_kv:
            continue
        spec = knob_specs.get(k) or {}
        base_val = float(base_kv[k])
        new_val = _snap_knob(base_val + float(delta), spec, base_val=base_val)
        if abs(new_val - base_val) < 1e-4:
            continue
        target_kv[k] = new_val
        unit = str(spec.get("unit") or "")
        changes.append(
            {
                "key": k,
                "label": str(spec.get("label") or k.split(".")[-1]),
                "unit": unit,
                "from_val": round(base_val, 4),
                "to_val": round(new_val, 4),
                "delta": round(new_val - base_val, 4),
            }
        )

    if not changes:
        return [], target_kv, {}

    ctx = sim_ctx or {}
    sim = simulate_car_twin_setup(
        EngineeringSimulateRequest(
            car_path=car_path,
            baseline_session_id=baseline_session_id,
            target_knobs=target_kv,
        ),
        db_path=db_path,
        preloaded_sessions=ctx.get("sessions"),
        preloaded_twin=ctx.get("twin"),
        preloaded_tech_rules=ctx.get("tech_rules"),
        preloaded_laps=ctx.get("laps"),
        preloaded_lap_full=ctx.get("lap_full"),
    )
    aero = sim.get("aero") or {}
    bal = sim.get("balance") or {}
    plat = sim.get("platform") or {}
    comp = sim.get("tech_compliance") or {}
    top_kph = aero.get("top_speed_delta_kph")
    conf_mode = str(sim.get("confidence_mode") or "")
    verdict = {
        "est_lap_delta_sec": None,
        "est_top_speed_delta_mph": round(float(top_kph) * 0.621371, 2) if top_kph is not None else None,
        "balance_shift": bal.get("overall_feel"),
        "mid_delta_us_deg": bal.get("mid_delta_us_deg"),
        "exit_delta_us_deg": bal.get("exit_delta_us_deg"),
        "cross_weight_delta_pct": plat.get("cross_weight_delta_pct"),
        "dynamic_rake_delta_mm": plat.get("dynamic_rake_delta_mm"),
        "confidence": "Car-Wide Twin" if conf_mode == "car_wide_twin" else "Physics Estimate",
        "tech_pass": bool(comp.get("is_legal", True)),
        "violations": list(comp.get("violations") or []),
    }
    return changes, target_kv, verdict


def build_lean_engineer_brief(
    car_path: str,
    track_name: str,
    baseline_session_id: int | None = None,
    mode_override: str | None = None,
    db_path: Any = None,
) -> dict[str, Any] | None:
    """Build the uncluttered Option A Lean Engineer briefing for one car + track."""
    resolved_db = get_db_path(db_path)
    all_car_sessions = list_sessions_with_raw_setup(car_path, db_path=resolved_db)
    if not all_car_sessions:
        return None

    track_sessions = [s for s in all_car_sessions if str(s.get("track_name") or "") == str(track_name)]
    if not track_sessions:
        return None

    adapter = get_car_adapter(car_path)
    priors = adapter.priors
    tech_rules = get_car_tech_rules(car_path, track_name=track_name, db_path=resolved_db)
    raw_specs = infer_knob_specs_from_sessions(all_car_sessions)
    knob_specs = _decorate_knob_specs(_apply_knob_tech_limits(raw_specs, tech_rules))

    stint_prefs = get_engineer_stint_prefs(car_path, track_name=track_name, db_path=resolved_db)
    active_mode = (
        "qualifying"
        if str(mode_override or stint_prefs["mode"]) == "qualifying"
        else "long_run"
    )
    target_laps = int(stint_prefs["qual_laps"]) if active_mode == "qualifying" else int(stint_prefs["long_run_laps"])

    # Group track runs into unique setups & classify spin/abort noise
    sig_groups: dict[tuple[tuple[str, float], ...], dict[str, Any]] = {}
    spin_abort_runs: list[dict[str, Any]] = []
    spin_session_ids: list[int] = []
    valid_clean_runs: list[dict[str, Any]] = []

    for sess in track_sessions:
        sid = int(sess["id"])
        laps = get_session_laps(sid, db_path=resolved_db)
        is_spin = _is_spin_or_aborted_run(sess, laps)
        kv = _session_knob_values(sess)
        sig = _setup_signature(kv)

        if is_spin:
            spin_session_ids.append(sid)
            spin_abort_runs.append(_diagnose_spin_abort(sess, laps, resolved_db))
        else:
            valid_clean_runs.append(sess)

        grp = sig_groups.get(sig)
        best_t = sess.get("best_clean_lap_time_sec")
        if grp is None:
            sig_groups[sig] = {
                "signature": sig,
                "setup_name": sess.get("setup_name") or sess.get("file_name"),
                "session_ids": [sid],
                "kv": kv,
                "best_session_id": sid,
                "best_lap_sec": float(best_t) if best_t is not None else 9999.0,
                "clean_laps_total": int(sess.get("clean_lap_count") or 0),
                "has_spin_aborts": is_spin,
                "session_contexts": [str(sess.get("session_context") or "solo_practice")],
            }
        else:
            grp["session_ids"].append(sid)
            grp["clean_laps_total"] += int(sess.get("clean_lap_count") or 0)
            if is_spin:
                grp["has_spin_aborts"] = True
            grp["session_contexts"].append(str(sess.get("session_context") or "solo_practice"))
            if not is_spin and best_t is not None and float(best_t) < grp["best_lap_sec"]:
                grp["best_lap_sec"] = float(best_t)
                grp["best_session_id"] = sid
                grp["setup_name"] = sess.get("setup_name") or grp["setup_name"]

    # Choose baseline session: explicit param, or fastest clean run with >=2 clean laps
    baseline_sess = None
    if baseline_session_id is not None:
        baseline_sess = next((s for s in track_sessions if int(s["id"]) == int(baseline_session_id)), None)
    if baseline_sess is None:
        pool = valid_clean_runs or track_sessions
        baseline_sess = min(
            pool,
            key=lambda s: float(s["best_clean_lap_time_sec"]) if s.get("best_clean_lap_time_sec") is not None else 9999.0,
        )

    base_sid = int(baseline_sess["id"])
    base_kv = _session_knob_values(baseline_sess)
    knob_keys = set(base_kv.keys()) | set(knob_specs.keys())

    # Format unique setups ranked fastest-first
    sorted_groups = sorted(sig_groups.values(), key=lambda g: g["best_lap_sec"])
    best_overall_kv = sorted_groups[0]["kv"] if sorted_groups else base_kv
    unique_setups_out: list[dict[str, Any]] = []
    for idx, grp in enumerate(sorted_groups, start=1):
        diffs = [
            k.split(".")[-1]
            for k, val in grp["kv"].items()
            if abs(float(val) - float(best_overall_kv.get(k, val))) > 1e-3
        ]
        unique_setups_out.append(
            {
                "index": idx,
                "setup_name": grp["setup_name"],
                "best_session_id": grp["best_session_id"],
                "best_lap_sec": round(grp["best_lap_sec"], 3) if grp["best_lap_sec"] < 9000.0 else None,
                "run_count": len(grp["session_ids"]),
                "session_ids": grp["session_ids"],
                "clean_laps_total": grp["clean_laps_total"],
                "has_spin_aborts": grp["has_spin_aborts"],
                "diff_count_vs_best": len(diffs),
                "diff_knobs_sample": diffs[:5],
            }
        )

    unique_count = len(unique_setups_out)
    run_audit = {
        "total_runs": len(track_sessions),
        "unique_setup_count": unique_count,
        "duplicate_run_count": max(0, len(track_sessions) - unique_count),
        "valid_clean_run_count": len(valid_clean_runs),
        "spin_abort_count": len(spin_abort_runs),
        "spin_abort_runs": spin_abort_runs,
    }

    # Inspect baseline session laps & best clean lap telemetry
    base_laps_full = get_session_laps_with_profiles(base_sid, db_path=resolved_db)
    clean_full = [l for l in base_laps_full if l.get("is_clean") and l.get("binned_profile")]
    if not clean_full:
        clean_full = [l for l in base_laps_full if l.get("binned_profile")]
    best_lap = (
        min(clean_full, key=lambda l: float(l["duration_sec"]))
        if clean_full
        else None
    )
    best_profile = (best_lap or {}).get("binned_profile") or {}
    best_dur = float((best_lap or {}).get("duration_sec") or 0.0)

    # Preload Car-Wide Digital Twin + baseline lap context once for all candidate move simulations
    from app.physics.car_twin import fit_car_digital_twin

    preloaded_twin = fit_car_digital_twin(
        car_path, all_sessions=all_car_sessions, db_path=resolved_db
    )
    sim_ctx: dict[str, Any] = {
        "sessions": all_car_sessions,
        "twin": preloaded_twin,
        "tech_rules": tech_rules,
        "laps": base_laps_full,
        "lap_full": best_lap,
    }

    # Longest stint on baseline setup signature (or longest track clean run)
    stint_source_laps = clean_full
    if len(stint_source_laps) < 4 and valid_clean_runs:
        longest_sess = max(valid_clean_runs, key=lambda s: int(s.get("clean_lap_count") or 0))
        if int(longest_sess["id"]) != base_sid:
            alt_full = get_session_laps_with_profiles(int(longest_sess["id"]), db_path=resolved_db)
            alt_clean = [l for l in alt_full if l.get("is_clean") and l.get("binned_profile")]
            if len(alt_clean) > len(stint_source_laps):
                stint_source_laps = alt_clean

    stint_summary = _build_stint_analysis_and_projection(
        stint_source_laps, priors=priors, target_laps=target_laps, active_mode=active_mode
    )

    # Multi-phase handling chain & Shock Audit (v2 sign-normalized!)
    balance_metrics = (
        _compute_lap_balance_metrics(best_profile, priors, best_dur)
        if best_profile and best_profile.get("speed_mps")
        else {}
    )
    mid_us = float(balance_metrics.get("mid_us_deg", 0.0))
    entry_us = float(balance_metrics.get("entry_us_deg", 0.0))
    exit_us = float(balance_metrics.get("exit_us_deg", 0.0))
    exit_cs = float(balance_metrics.get("exit_countersteer_pct", 0.0))

    handling_chain: dict[str, Any] = {
        "pattern": "balanced",
        "headline": "Balanced corner rotation from entry to exit.",
        "detail": "No severe mid-corner push or exit snap detected on the best clean lap.",
        "entry_us_deg": entry_us,
        "mid_us_deg": mid_us,
        "exit_us_deg": exit_us,
        "exit_countersteer_pct": exit_cs,
        "mid_steer_deg": float(balance_metrics.get("mid_steer_deg", 0.0)),
    }
    if mid_us >= 0.35 and (exit_cs >= 8.0 or exit_us <= -0.15 or (mid_us - exit_us) >= 0.55):
        if exit_cs >= 5.0 or exit_us <= -0.15:
            exit_clause = (
                f"where the rear snaps loose ({exit_cs:.0f}% exit countersteer, {exit_us:+.2f}° exit understeer)"
            )
        else:
            exit_clause = (
                f"which unloads the rear on throttle pickup (balance swings {exit_us - mid_us:+.2f}° freer "
                f"from mid {mid_us:+.2f}° to exit {exit_us:+.2f}°)"
            )
        handling_chain.update(
            {
                "pattern": "tight_center_loose_off",
                "headline": "Tight Center -> Too Much Wheel -> Loose Off",
                "detail": (
                    f"Car pushes mid-corner ({mid_us:+.2f}° understeer, {handling_chain['mid_steer_deg']:.0f}° avg wheel), "
                    f"forcing extra steering into throttle pickup {exit_clause}. Free up mid-corner rotation first—don't just tighten exit blindly."
                ),
            }
        )
    elif exit_cs >= 10.0 or exit_us <= -0.25:
        handling_chain.update(
            {
                "pattern": "loose_exit",
                "headline": "Loose Off / Throttle-Pickup Snap",
                "detail": f"Exit balance runs {exit_us:+.2f}° with {exit_cs:.0f}% countersteer on throttle pickup.",
            }
        )
    elif entry_us >= 0.45:
        handling_chain.update(
            {
                "pattern": "tight_entry",
                "headline": "Tight In / Entry Push",
                "detail": f"Car resists turn-in under braking/lift ({entry_us:+.2f}° entry understeer).",
            }
        )
    elif mid_us >= 0.40:
        handling_chain.update(
            {
                "pattern": "tight_center",
                "headline": "Tight Center / Mid-Corner Push",
                "detail": f"Car pushes through the center of the corner ({mid_us:+.2f}° mid understeer).",
            }
        )

    track_type = str(
        classify_track_type(
            best_profile,
            float(baseline_sess.get("track_length_km") or 0.0) or None,
        ).get("track_type")
        or "intermediate_oval"
    )
    run_mode_shock = "qualifying" if active_mode == "qualifying" else "race"
    raw_hist = compute_lap_shock_histograms_from_profile(best_profile)
    full_base_sess = get_session(base_sid, db_path=resolved_db) or baseline_sess
    canonical_setup = None
    try:
        canonical_setup = CanonicalGT3Setup.model_validate(full_base_sess.get("canonical_setup") or {})
    except Exception:
        canonical_setup = None

    shock_analysis = analyze_shocks_with_guide(
        raw_hist,
        canonical_setup,
        track_type=track_type,
        run_mode=run_mode_shock,
        raw_car_setup=baseline_sess.get("raw_car_setup"),
    )

    skewed_corners: list[dict[str, Any]] = []
    shock_knob_deltas: dict[str, float] = {}
    if shock_analysis and shock_analysis.get("corners"):
        for rep in shock_analysis["corners"]:
            sc = rep.get("suggested_clicks") or {}
            if not sc:
                continue
            skewed_corners.append(
                {
                    "corner": rep["corner"],
                    "label": rep["label"],
                    "status": rep["status"],
                    "finding": rep["finding"],
                    "histogram": rep.get("histogram"),
                    "suggested_clicks": sc,
                }
            )
            for s_key, target_click in sc.items():
                parts = s_key.split("_", 1)
                if len(parts) != 2:
                    continue
                c_short, role = parts
                mapped_key = _resolve_knob_key(knob_keys, c_short, role)
                if mapped_key and mapped_key in base_kv:
                    shock_knob_deltas[mapped_key] = float(target_click) - float(base_kv[mapped_key])

    # Aero & Dynamic Targets
    hs_lf = best_lap.get("hs_avg_lf_mm") if best_lap else None
    hs_rf = best_lap.get("hs_avg_rf_mm") if best_lap else None
    hs_lr = best_lap.get("hs_avg_lr_mm") if best_lap else None
    hs_rr = best_lap.get("hs_avg_rr_mm") if best_lap else None
    hs_f = round(0.5 * (float(hs_lf) + float(hs_rf)), 2) if hs_lf is not None and hs_rf is not None else None
    hs_r = round(0.5 * (float(hs_lr) + float(hs_rr)), 2) if hs_lr is not None and hs_rr is not None else None
    hs_rake = round(hs_r - hs_f, 2) if hs_f is not None and hs_r is not None else None
    bottoming_pct = round(float((best_lap or {}).get("bottoming_pct") or 0.0), 2)
    min_f_rh = min(
        [float(v) for v in ((best_lap or {}).get("min_lf_mm"), (best_lap or {}).get("min_rf_mm")) if v is not None],
        default=None,
    )

    uses_collar = any("shockcollar" in k.lower() or "perch" in k.lower() for k in knob_keys)
    aero_verdict = "Platform attitude is stable without excessive floor contact."
    if bottoming_pct >= 2.5 or (min_f_rh is not None and min_f_rh <= 0.8):
        if uses_collar:
            aero_verdict = (
                f"Front platform is touching the track ({bottoming_pct:.1f}% bottoming, min front {min_f_rh:.1f} mm). "
                "Decrease front Shock Collar Offset (lower perch number) 1–2 clicks to raise the nose off the track."
            )
        else:
            aero_verdict = (
                f"Front platform is touching the track ({bottoming_pct:.1f}% bottoming, min front {min_f_rh:.1f} mm). "
                "Raise front ride height / add bump stop gap slightly so splitter doesn't stall mid-corner."
            )
    elif hs_f is not None and hs_f >= 22.0:
        if uses_collar:
            aero_verdict = (
                f"Dynamic front ride height averages {hs_f:.1f} mm at speed ({hs_rake:+.1f} mm rake). "
                "Increasing front Shock Collar Offset (+1–2 clicks) drops dynamic front height toward 16–20 mm for more front aero & less drag."
            )
        else:
            aero_verdict = (
                f"Dynamic front ride height averages {hs_f:.1f} mm at speed ({hs_rake:+.1f} mm rake). "
                "Lowering front ride height 1–2 clicks toward 16–20 mm adds front downforce & cuts drag."
            )

    cur_sig = (
        _build_track_signature(baseline_sess, best_profile, car_path=car_path)
        if best_profile and best_profile.get("speed_mps")
        else {
            "track_length_km": baseline_sess.get("track_length_km") or 0.0,
            "turn_count": 0,
            "track_class": "intermediate_oval",
            "track_class_label": "1.5-Mile Intermediate",
            "corner_symmetry_pct": 100.0,
            "speed_drop_pct": 0.0,
            "surface_roughness_pct": 0.0,
        }
    )

    aero_targets = {
        "hs_front_rh_mm": hs_f,
        "hs_rear_rh_mm": hs_r,
        "hs_rake_mm": hs_rake,
        "min_front_rh_mm": round(min_f_rh, 2) if min_f_rh is not None else None,
        "bottoming_pct": bottoming_pct,
        "max_speed_mph": cur_sig.get("max_speed_mph"),
        "min_speed_mph": cur_sig.get("min_speed_mph"),
        "gear_character": cur_sig.get("gear_character"),
        "verdict": aero_verdict,
    }

    # Build 1-3 Twin-Verified Next Move Cards
    recommended_moves: list[dict[str, Any]] = []

    if shock_knob_deltas:
        changes, t_kv, verdict = _simulate_candidate_move(
            car_path=car_path,
            baseline_session_id=base_sid,
            base_kv=base_kv,
            knob_specs=knob_specs,
            candidate_deltas=shock_knob_deltas,
            db_path=resolved_db,
            sim_ctx=sim_ctx,
        )
        if changes:
            why_parts = [f"{sc['label']}: {sc['finding']}" for sc in skewed_corners[:2]]
            recommended_moves.append(
                {
                    "id": "move_shocks_v2",
                    "priority": "Priority #1",
                    "category": "Shocks",
                    "title": "Re-Balance Skewed Shock Histograms",
                    "why": " ".join(why_parts),
                    "expected_feel": "Stops corner pack-down over bumps & stabilizes tire load across turn-in/mid.",
                    "changes": changes,
                    "target_knobs": t_kv,
                    "twin_verdict": verdict,
                }
            )

    # Move 2: Handling Chain + Q/Long-Run balance move
    mech_deltas: dict[str, float] = {}
    mech_title = "Tune Mechanical Balance"
    mech_why = handling_chain["detail"]
    mech_feel = "Cleaner rotation with less steering wheel scrub."
    if handling_chain["pattern"] in ("tight_center_loose_off", "tight_center"):
        mech_title = "Free Mid-Corner Rotation (Reduce Wheel & Save Exit)" if handling_chain["pattern"] == "tight_center_loose_off" else "Reduce Mid-Corner Push"
        k_rf_spr = _pick_best_knob(knob_keys, "RightFront.SpringRate", "rf_spring")
        k_lf_spr = _pick_best_knob(knob_keys, "LeftFront.SpringRate", "lf_spring")
        k_r_arb = _pick_best_knob(knob_keys, "Rear.ArbArm", "RearArb.ArbArm", "RearAntiRollBar")
        k_f_arb = _pick_best_knob(knob_keys, "FrontArb.ArbArm", "Front.ArbArm", "FrontAntiRollBar")
        k_cw = _pick_best_knob(knob_keys, "CrossWeight", "RightFront.ShockCollarOffset")
        k_rr_spr = _pick_best_knob(knob_keys, "RightRear.SpringRate", "rr_spring")
        rf_step = float((knob_specs.get(k_rf_spr or "") or {}).get("step") or 25.0)
        lf_step = float((knob_specs.get(k_lf_spr or "") or {}).get("step") or 25.0)
        if _can_step(k_rf_spr, -rf_step, base_kv, knob_specs):
            mech_deltas[k_rf_spr] = -rf_step
        elif _can_step(k_lf_spr, -lf_step, base_kv, knob_specs):
            mech_deltas[k_lf_spr] = -lf_step

        rr_step = float((knob_specs.get(k_rr_spr or "") or {}).get("step") or 25.0)
        r_arb_step = float((knob_specs.get(k_r_arb or "") or {}).get("step") or 1.0)
        f_arb_step = float((knob_specs.get(k_f_arb or "") or {}).get("step") or 1.0)
        cw_step = float((knob_specs.get(k_cw or "") or {}).get("step") or _NEXTGEN_PERCH_STEP_MM)
        if handling_chain["pattern"] == "tight_center" and _can_step(k_rr_spr, rr_step, base_kv, knob_specs):
            mech_deltas[k_rr_spr] = rr_step
        elif _can_step(k_r_arb, r_arb_step, base_kv, knob_specs):
            mech_deltas[k_r_arb] = r_arb_step
        elif _can_step(k_f_arb, -f_arb_step, base_kv, knob_specs):
            mech_deltas[k_f_arb] = -f_arb_step
        elif _can_step(k_rr_spr, rr_step, base_kv, knob_specs):
            mech_deltas[k_rr_spr] = rr_step
        elif k_cw and "ShockCollar" in k_cw:
            cw_drop = -cw_step * _rh_knob_sign(k_cw)
            if _can_step(k_cw, cw_drop, base_kv, knob_specs):
                mech_deltas[k_cw] = cw_drop
        mech_feel = "Front bites apex with ~2-4° less wheel, so throttle pickup stays calmer."
    elif handling_chain["pattern"] == "loose_exit":
        mech_title = "Calm Exit Snap on Throttle Pickup"
        k_rr_spr = _pick_best_knob(knob_keys, "RightRear.SpringRate", "rr_spring")
        k_r_arb = _pick_best_knob(knob_keys, "Rear.ArbArm", "RearArb.ArbArm", "RearAntiRollBar")
        k_tb = _pick_best_knob(knob_keys, "TrackBarHeight", "TrackBar")
        k_f_arb = _pick_best_knob(knob_keys, "FrontArb.ArbArm", "Front.ArbArm", "FrontAntiRollBar")
        rr_step = float((knob_specs.get(k_rr_spr or "") or {}).get("step") or 25.0)
        tb_step = float((knob_specs.get(k_tb or "") or {}).get("step") or 1.5875)
        r_arb_step = float((knob_specs.get(k_r_arb or "") or {}).get("step") or 1.0)
        f_arb_step = float((knob_specs.get(k_f_arb or "") or {}).get("step") or 1.0)
        if _can_step(k_rr_spr, -rr_step, base_kv, knob_specs):
            mech_deltas[k_rr_spr] = -rr_step
        if _can_step(k_tb, -tb_step, base_kv, knob_specs):
            mech_deltas[k_tb] = -tb_step
        elif _can_step(k_r_arb, -r_arb_step, base_kv, knob_specs):
            mech_deltas[k_r_arb] = -r_arb_step
        elif _can_step(k_f_arb, f_arb_step, base_kv, knob_specs):
            mech_deltas[k_f_arb] = f_arb_step
        mech_feel = "More forward bite on throttle without sudden rear rotation."
    elif handling_chain["pattern"] == "tight_entry":
        mech_title = "Sharpen Corner Entry Rotation"
        k_bias = _pick_best_knob(knob_keys, "BrakeBias", "BrakePressureBias")
        k_rf_col = _pick_best_knob(knob_keys, "RightFront.ShockCollarOffset", "LeftFront.ShockCollarOffset")
        bias_step = float((knob_specs.get(k_bias or "") or {}).get("step") or 0.5)
        col_step = float((knob_specs.get(k_rf_col or "") or {}).get("step") or _NEXTGEN_PERCH_STEP_MM)
        rf_drop = -col_step * _rh_knob_sign(k_rf_col)
        if _can_step(k_bias, -bias_step, base_kv, knob_specs):
            mech_deltas[k_bias] = -bias_step
        if _can_step(k_rf_col, rf_drop, base_kv, knob_specs):
            mech_deltas[k_rf_col] = rf_drop
        mech_feel = "Rear rotates cleaner during trail braking into the corner."

    if mech_deltas:
        changes, t_kv, verdict = _simulate_candidate_move(
            car_path=car_path,
            baseline_session_id=base_sid,
            base_kv=base_kv,
            knob_specs=knob_specs,
            candidate_deltas=mech_deltas,
            db_path=resolved_db,
            sim_ctx=sim_ctx,
        )
        if changes:
            recommended_moves.append(
                {
                    "id": "move_handling_chain",
                    "priority": "Priority #2" if recommended_moves else "Priority #1",
                    "category": "Balance & Stint",
                    "title": mech_title,
                    "why": mech_why,
                    "expected_feel": mech_feel,
                    "changes": changes,
                    "target_knobs": t_kv,
                    "twin_verdict": verdict,
                }
            )

    # Move 3: Aero Platform / Q vs Long-Run Trim
    aero_deltas: dict[str, float] = {}
    k_lf_col = _pick_best_knob(knob_keys, "LeftFront.ShockCollarOffset", "LeftFront.SpringPerchOffset", "LeftFront.RideHeight")
    k_rf_col = _pick_best_knob(knob_keys, "RightFront.ShockCollarOffset", "RightFront.SpringPerchOffset", "RightFront.RideHeight")
    k_wing = _pick_best_knob(knob_keys, "WingSetting", "RearWing")
    aero_title = "Qualifying Trim: Lower Nose for Front Aero" if active_mode == "qualifying" else "Stabilize Aero Platform"
    if bottoming_pct >= 2.5 or (min_f_rh is not None and min_f_rh <= 0.8):
        aero_title = "Lift Front Platform Off Floor"
        step_mm = float((knob_specs.get(k_lf_col or "") or {}).get("step") or _NEXTGEN_PERCH_STEP_MM)
        lift_lf = step_mm * 2.0 * _rh_knob_sign(k_lf_col)
        lift_rf = step_mm * 2.0 * _rh_knob_sign(k_rf_col)
        if _can_step(k_lf_col, lift_lf, base_kv, knob_specs):
            aero_deltas[k_lf_col] = lift_lf
        if _can_step(k_rf_col, lift_rf, base_kv, knob_specs):
            aero_deltas[k_rf_col] = lift_rf
    elif hs_f is not None and hs_f >= 18.0:
        step_mm = float((knob_specs.get(k_lf_col or "") or {}).get("step") or _NEXTGEN_PERCH_STEP_MM)
        mult = 2.0 if active_mode == "qualifying" else 1.0
        drop_lf = -step_mm * mult * _rh_knob_sign(k_lf_col)
        drop_rf = -step_mm * mult * _rh_knob_sign(k_rf_col)
        if _can_step(k_lf_col, drop_lf, base_kv, knob_specs):
            aero_deltas[k_lf_col] = drop_lf
        if _can_step(k_rf_col, drop_rf, base_kv, knob_specs):
            aero_deltas[k_rf_col] = drop_rf
    elif k_wing and active_mode == "qualifying":
        w_step = -float((knob_specs.get(k_wing) or {}).get("step") or 1.0)
        if _can_step(k_wing, w_step, base_kv, knob_specs):
            aero_deltas[k_wing] = w_step

    if aero_deltas:
        changes, t_kv, verdict = _simulate_candidate_move(
            car_path=car_path,
            baseline_session_id=base_sid,
            base_kv=base_kv,
            knob_specs=knob_specs,
            candidate_deltas=aero_deltas,
            db_path=resolved_db,
            sim_ctx=sim_ctx,
        )
        if changes:
            recommended_moves.append(
                {
                    "id": "move_aero_platform",
                    "priority": f"Priority #{len(recommended_moves) + 1}",
                    "category": "Aero Platform",
                    "title": aero_title,
                    "why": aero_verdict,
                    "expected_feel": "Cleaner front aero seal & steadier dynamic rake at peak speed.",
                    "changes": changes,
                    "target_knobs": t_kv,
                    "twin_verdict": verdict,
                }
            )

    # Cross-Track Playbook: strictly same-car, hard class-gated (>= 65% sister threshold)
    cur_philosophy = _extract_philosophy_snapshot(baseline_sess, best_lap, base_kv)
    other_by_track: dict[str, list[dict[str, Any]]] = {}
    for s in all_car_sessions:
        tn = str(s.get("track_name") or "")
        if tn == str(track_name):
            continue
        other_by_track.setdefault(tn, []).append(s)

    cross_track_matches: list[dict[str, Any]] = []
    cross_track_others: list[dict[str, Any]] = []
    for o_trk, o_runs in other_by_track.items():
        clean_o = [r for r in o_runs if int(r.get("clean_lap_count") or 0) >= 1 and r.get("best_clean_lap_time_sec") is not None]
        if not clean_o:
            continue
        fastest_o = min(clean_o, key=lambda r: float(r["best_clean_lap_time_sec"]))
        o_lap = get_lap_with_profile(int(fastest_o["id"]), int(fastest_o["best_clean_lap_number"]), db_path=resolved_db)
        o_prof = (o_lap or {}).get("binned_profile") or {}
        if not o_prof or not o_prof.get("speed_mps"):
            continue
        o_sig = _build_track_signature(fastest_o, o_prof, car_path=car_path)
        sim_pct, same_class, reasons = _score_cross_track_similarity(cur_sig, o_sig)

        o_unique: dict[tuple[tuple[str, float], ...], dict[str, Any]] = {}
        for r in clean_o:
            r_kv = _session_knob_values(r)
            o_unique.setdefault(_setup_signature(r_kv), {"sess": r, "kv": r_kv})
        takeaways: list[str] = []
        if len(o_unique) >= 2:
            ranked_u = sorted(o_unique.values(), key=lambda x: float(x["sess"]["best_clean_lap_time_sec"]))
            win_kv, lose_kv = ranked_u[0]["kv"], ranked_u[-1]["kv"]
            diffs = [
                (k.split(".")[-1], round(win_kv[k] - lose_kv.get(k, win_kv[k]), 3))
                for k in win_kv
                if k in lose_kv and abs(win_kv[k] - lose_kv[k]) > 1e-3
            ]
            if diffs:
                top_diffs = ", ".join(f"{name} ({d:+.3g})" for name, d in diffs[:3])
                gain_s = float(ranked_u[-1]["sess"]["best_clean_lap_time_sec"]) - float(ranked_u[0]["sess"]["best_clean_lap_time_sec"])
                takeaways.append(f"Fastest setup saved {gain_s:.3f}s/lap via {top_diffs}.")
        if not takeaways:
            takeaways.append(
                f"Best clean run: {fastest_o.get('setup_name') or fastest_o.get('file_name')} "
                f"({float(fastest_o['best_clean_lap_time_sec']):.3f}s)."
            )

        is_strong_match = same_class and sim_pct >= 65.0
        sis_philosophy = None
        seed_changes: list[dict[str, Any]] = []
        seed_target_knobs: dict[str, float] = {}
        seed_verdict: dict[str, Any] = {}
        if is_strong_match:
            sis_kv = _session_knob_values(fastest_o)
            sis_philosophy = _extract_philosophy_snapshot(fastest_o, o_lap, sis_kv)
            seed_changes, seed_target_knobs, seed_verdict = _build_sister_seed_move(
                car_path=car_path,
                baseline_session_id=base_sid,
                base_kv=base_kv,
                sis_kv=sis_kv,
                knob_specs=knob_specs,
                db_path=resolved_db,
                sim_ctx=sim_ctx,
            )

        row_item = {
            "track_name": o_trk,
            "track_display_name": fastest_o.get("track_display_name") or o_trk,
            "track_class": o_sig["track_class"],
            "track_class_label": o_sig["track_class_label"],
            "same_class": same_class,
            "similarity_pct": sim_pct,
            "track_length_km": round(float(o_sig.get("track_length_km") or 0.0), 2),
            "turn_count": o_sig["turn_count"],
            "corner_symmetry_pct": o_sig["corner_symmetry_pct"],
            "min_speed_mph": o_sig["min_speed_mph"],
            "max_speed_mph": o_sig["max_speed_mph"],
            "speed_drop_pct": o_sig["speed_drop_pct"],
            "surface_roughness_pct": o_sig["surface_roughness_pct"],
            "gear_character": o_sig["gear_character"],
            "full_throttle_pct": o_sig["full_throttle_pct"],
            "heavy_braking_pct": o_sig["heavy_braking_pct"],
            "unique_setups": len(o_unique),
            "match_reasons": reasons,
            "proven_takeaways": takeaways,
            "philosophy_compare": (
                {"current": cur_philosophy, "sister": sis_philosophy}
                if sis_philosophy is not None
                else None
            ),
            "seed_changes": seed_changes,
            "seed_target_knobs": seed_target_knobs,
            "seed_verdict": seed_verdict,
        }
        if is_strong_match:
            cross_track_matches.append(row_item)
        else:
            cross_track_others.append(row_item)

    cross_track_matches.sort(key=lambda m: -m["similarity_pct"])
    cross_track_others.sort(key=lambda m: (0 if m["same_class"] else 1, -m["similarity_pct"]))

    sparse_notice: str | None = None
    if len(cross_track_matches) < 2:
        cls_lbl = cur_sig.get("track_class_label") or "this class"
        car_label = str(baseline_sess.get("car_name") or adapter.display_name)
        if len(cross_track_matches) == 0:
            sparse_notice = (
                f"0 strong sister tracks (≥ 65%) found in {cls_lbl} for {car_label}. "
                f"Drive another {cls_lbl} track to unlock same-class cross-track setup transfers."
            )
        else:
            sparse_notice = (
                f"Only 1 strong sister track (≥ 65%) found in {cls_lbl} for {car_label}. "
                f"Drive more {cls_lbl} tracks to expand your playbook."
            )

    eff_rules = (tech_rules or {}).get("effective") or {}
    knob_lim_cnt = len(eff_rules.get("knob_limits") or {})
    out_lim_cnt = len(eff_rules.get("output_limits") or {})
    tech_rules_summary = {
        "active_knob_limit_count": knob_lim_cnt,
        "active_output_limit_count": out_lim_cnt,
        "total_active_count": knob_lim_cnt + out_lim_cnt,
        "has_track_override": bool((tech_rules or {}).get("track_override")),
    }

    # Practice vs Race Ecosystem comparison
    by_ctx: dict[str, list[dict[str, Any]]] = {"solo_practice": [], "qualifying": [], "race": []}
    for s in valid_clean_runs or track_sessions:
        ctx = str(s.get("session_context") or "solo_practice")
        by_ctx.setdefault(ctx, []).append(s)

    def _ctx_best(ctx_list: list[dict[str, Any]]) -> dict[str, Any] | None:
        valid = [r for r in ctx_list if r.get("best_clean_lap_time_sec") is not None]
        if not valid:
            return None
        b = min(valid, key=lambda r: float(r["best_clean_lap_time_sec"]))
        max_mph = round(float(b["best_lap_max_speed_mps"]) * _MPS_TO_MPH, 1) if b.get("best_lap_max_speed_mps") else None
        min_mph = round(float(b["best_lap_min_speed_mps"]) * _MPS_TO_MPH, 1) if b.get("best_lap_min_speed_mps") else None
        return {
            "session_id": int(b["id"]),
            "setup_name": b.get("setup_name") or b.get("file_name"),
            "best_lap_sec": round(float(b["best_clean_lap_time_sec"]), 3),
            "max_speed_mph": max_mph,
            "min_speed_mph": min_mph,
            "hs_front_rh_mm": round(0.5 * (float(b["hs_avg_lf_mm"]) + float(b["hs_avg_rf_mm"])), 2)
            if b.get("hs_avg_lf_mm") is not None and b.get("hs_avg_rf_mm") is not None
            else None,
            "hs_rear_rh_mm": round(0.5 * (float(b["hs_avg_lr_mm"]) + float(b["hs_avg_rr_mm"])), 2)
            if b.get("hs_avg_lr_mm") is not None and b.get("hs_avg_rr_mm") is not None
            else None,
            "run_count": len(ctx_list),
        }

    prac_best = _ctx_best(by_ctx["solo_practice"])
    qual_best = _ctx_best(by_ctx["qualifying"])
    race_best = _ctx_best(by_ctx["race"])
    prac_vs_race_verdict = None
    if prac_best and race_best:
        dt_lap = round(race_best["best_lap_sec"] - prac_best["best_lap_sec"], 3)
        dt_top = (
            round((race_best["max_speed_mph"] or 0.0) - (prac_best["max_speed_mph"] or 0.0), 1)
            if race_best["max_speed_mph"] and prac_best["max_speed_mph"]
            else None
        )
        prac_vs_race_verdict = (
            f"Race pace is {dt_lap:+.3f}s vs Solo Practice"
            + (f" ({dt_top:+.1f} mph top speed in pack/draft)." if dt_top is not None else ".")
        )

    practice_vs_race = {
        "has_comparison": bool(prac_best and race_best),
        "solo_practice": prac_best,
        "qualifying": qual_best,
        "race": race_best,
        "verdict": prac_vs_race_verdict,
    }

    # Smart Diagnostic DOE / Test Plan
    seeded_factor_keys: list[str] = []
    for mv in recommended_moves:
        for ch in mv["changes"]:
            if ch["key"] not in seeded_factor_keys:
                seeded_factor_keys.append(ch["key"])
    for k in sorted(knob_keys):
        if len(seeded_factor_keys) >= 4:
            break
        if any(tok in k.lower() for tok in ("lsrbd", "springrate", "shockcollar", "arb")) and k not in seeded_factor_keys:
            seeded_factor_keys.append(k)

    guided_runs: list[dict[str, Any]] = []
    for m_idx, mv in enumerate(recommended_moves[:3], start=1):
        guided_runs.append(
            {
                "run_number": m_idx,
                "label": f"Test {m_idx}: {mv['title']}",
                "focus": mv["category"],
                "changes": mv["changes"],
                "est_lap_delta_sec": mv["twin_verdict"].get("est_lap_delta_sec"),
                "tech_pass": mv["twin_verdict"].get("tech_pass", True),
            }
        )
    if len(recommended_moves) >= 2:
        combo_deltas: dict[str, float] = {}
        for mv in recommended_moves[:2]:
            for ch in mv["changes"]:
                combo_deltas[ch["key"]] = combo_deltas.get(ch["key"], 0.0) + float(ch["delta"])
        combo_changes, _combo_kv, combo_verdict = _simulate_candidate_move(
            car_path=car_path,
            baseline_session_id=base_sid,
            base_kv=base_kv,
            knob_specs=knob_specs,
            candidate_deltas=combo_deltas,
            db_path=resolved_db,
            sim_ctx=sim_ctx,
        )
        if combo_changes:
            guided_runs.append(
                {
                    "run_number": len(guided_runs) + 1,
                    "label": f"Test {len(guided_runs) + 1}: Combined Top 2 Fixes (Long-Run Check)",
                    "focus": "Combined Verification",
                    "changes": combo_changes,
                    "est_lap_delta_sec": combo_verdict.get("est_lap_delta_sec"),
                    "tech_pass": combo_verdict.get("tech_pass", True),
                }
            )

    surrogate_analysis = None
    if unique_count >= 4:
        try:
            surrogate_analysis = analyze_doe_track(
                DoeAnalyzeRequest(
                    car_path=car_path,
                    track_name=track_name,
                    objective="lap_time",
                    exclude_session_ids=spin_session_ids,
                ),
                db_path=resolved_db,
            )
        except Exception:
            surrogate_analysis = None

    test_plan_headline = (
        f"Surrogate curve-fit unlocked across {unique_count} unique setups ({len(spin_abort_runs)} spin/abort runs excluded)."
        if unique_count >= 4
        else (
            f"Only {unique_count} unique setup{'s' if unique_count != 1 else ''} tested "
            f"({run_audit['duplicate_run_count']} duplicate & {len(spin_abort_runs)} spin/aborted runs excluded from DOE fit). "
            "Follow this 4-run Problem-Driven Test Plan before trusting AI curve fitting."
        )
    )

    test_plan = {
        "mode": "surrogate_active" if unique_count >= 4 else "diagnostic_seeded",
        "headline": test_plan_headline,
        "seeded_factors": [
            {
                "key": k,
                "label": str((knob_specs.get(k) or {}).get("label") or k.split(".")[-1]),
                "unit": str((knob_specs.get(k) or {}).get("unit") or ""),
                "baseline_val": round(float(base_kv[k]), 4) if k in base_kv else None,
            }
            for k in seeded_factor_keys[:4]
        ],
        "guided_runs": guided_runs,
        "surrogate_analysis": surrogate_analysis,
    }

    return {
        "car_path": car_path,
        "car_name": baseline_sess.get("car_name") or adapter.car_name,
        "track_name": track_name,
        "track_display_name": baseline_sess.get("track_display_name") or track_name,
        "baseline_session": {
            "id": base_sid,
            "file_name": baseline_sess.get("file_name"),
            "setup_name": baseline_sess.get("setup_name") or baseline_sess.get("file_name"),
            "session_context": str(baseline_sess.get("session_context") or "solo_practice"),
            "best_lap_sec": round(float(best_dur), 3) if best_dur > 0 else baseline_sess.get("best_clean_lap_time_sec"),
            "clean_lap_count": int(baseline_sess.get("clean_lap_count") or 0),
            "total_lap_count": int(baseline_sess.get("total_lap_count") or 0),
        },
        "stint_prefs": {
            **stint_prefs,
            "active_mode": active_mode,
            "target_laps": target_laps,
        },
        "run_audit": run_audit,
        "unique_setups": unique_setups_out,
        "telemetry_findings": {
            "shock_priority": {
                "surface_label": (shock_analysis or {}).get("surface_label"),
                "mean_hi_pct": (shock_analysis or {}).get("mean_hi_pct"),
                "skewed_count": len(skewed_corners),
                "skewed_corners": skewed_corners,
                "corners": (shock_analysis or {}).get("corners") or [],
            },
            "handling_chain": handling_chain,
            "stint_projection": stint_summary,
            "aero_targets": aero_targets,
        },
        "recommended_moves": recommended_moves[:3],
        "tech_rules_summary": tech_rules_summary,
        "cross_track_playbook": {
            "current_track_signature": cur_sig,
            "min_match_threshold_pct": 65.0,
            "sparse_notice": sparse_notice,
            "matches": cross_track_matches[:4],
            "other_tracks": cross_track_others,
        },
        "practice_vs_race": practice_vs_race,
        "test_plan": test_plan,
    }
