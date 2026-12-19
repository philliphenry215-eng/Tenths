"""Module C: Two-Tier RSI Empirical Calibration Engine with Ridge regularization & anti-degradation checks."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import AliasChoices, BaseModel, Field
from scipy.optimize import least_squares

from app.cars import CanonicalGT3Setup, CarProfileAdapter, get_car_adapter
from app.db import (
    get_active_calibration,
    get_lap_with_profile,
    get_session,
    get_session_laps,
    list_sessions,
    log_prediction_audit,
    save_calibration_profile,
)
from app.physics.aero_platform import (
    MULTIPLIER_MAX,
    MULTIPLIER_MIN,
    CalibrationMultipliers,
    simulate_aero_platform,
)
from app.physics.mechanical_balance import (
    compute_front_lltd,
    segment_corner_phases,
    simulate_mechanical_balance,
)

_MULT_ORDER: tuple[str, ...] = (
    "aero_df_scale",
    "pitch_scale",
    "bump_stop_scale",
    "roll_lltd_scale",
    "aero_balance_scale",
    "brake_bias_scale",
    "diff_preload_scale",
)


class CalibrationPairSpec(BaseModel):
    """Explicit A/B session & lap pair for RSI calibration."""

    base_session_id: int = Field(validation_alias=AliasChoices("base_session_id", "base_id"))
    mod_session_id: int = Field(validation_alias=AliasChoices("mod_session_id", "mod_id"))
    base_lap: int | None = None
    mod_lap: int | None = None


class CalibrationResult(BaseModel):
    """Result & validation metrics from a Two-Tier RSI calibration run."""

    car_path: str
    track_name: str | None
    accepted: bool
    rejection_reason: str | None = None
    pair_count: int
    rh_rmse_before_mm: float
    rh_rmse_after_mm: float
    us_rmse_before_deg: float
    us_rmse_after_deg: float
    before_multipliers: dict[str, float]
    learned_multipliers: dict[str, float]
    saved_profiles: list[dict[str, Any]]
    summary: str


@dataclass
class _PreparedPair:
    base_session_id: int
    mod_session_id: int
    track_name: str
    adapter: CarProfileAdapter
    base_setup: CanonicalGT3Setup
    mod_setup: CanonicalGT3Setup
    base_profile: dict[str, list[float]]
    mod_profile: dict[str, list[float]]
    valid_mask: np.ndarray
    actual_rh: dict[str, np.ndarray]
    actual_phase_dus: dict[str, float]


def _pick_fuel_matched_pair(
    base_laps: list[dict[str, Any]],
    mod_laps: list[dict[str, Any]],
) -> tuple[int, int] | None:
    b_clean = [l for l in base_laps if l["is_clean"]]
    m_clean = [l for l in mod_laps if l["is_clean"]]
    if not b_clean or not m_clean:
        return None
    best: tuple[int, int] | None = None
    best_score = float("inf")
    for bl in b_clean:
        for ml in m_clean:
            bf = bl.get("fuel_avg_l")
            mf = ml.get("fuel_avg_l")
            fdiff = abs(bf - mf) if (bf is not None and mf is not None) else 0.0
            score = fdiff + 0.01 * ml["duration_sec"]
            if score < best_score:
                best_score = score
                best = (int(bl["lap_number"]), int(ml["lap_number"]))
    return best


def _apply_live_bias(setup: CanonicalGT3Setup, lap: dict[str, Any]) -> CanonicalGT3Setup:
    s = setup.model_copy(deep=True)
    live_bias = lap.get("live_brake_bias_pct")
    if live_bias is not None and live_bias > 0:
        s.effective_brake_bias_pct = round(float(live_bias), 2)
        s.brake_bias_source = "live_telemetry"
        s.brake_bias_override_delta_pct = round(s.effective_brake_bias_pct - s.yaml_brake_bias_pct, 2)
    return s


def discover_eligible_pairs(
    car_path: str,
    track_name: str | None = None,
    db_path: str | Path | None = None,
) -> list[CalibrationPairSpec]:
    """Automatically find clean A/B session pairs in SQLite with setup diffs and similar temps."""
    sessions = [s for s in list_sessions(db_path=db_path) if s["car_path"] == car_path]
    if track_name:
        sessions = [s for s in sessions if s["track_name"] == track_name]
    sessions.sort(key=lambda s: s["id"])

    adapter = get_car_adapter(car_path=car_path)
    pairs: list[CalibrationPairSpec] = []

    laps_by_sid: dict[int, list[dict[str, Any]]] = {}
    canon_by_sid: dict[int, CanonicalGT3Setup] = {}
    for s in sessions:
        sid = int(s["id"])
        laps_by_sid[sid] = get_session_laps(sid, db_path=db_path)
        canon_by_sid[sid] = CanonicalGT3Setup.model_validate(s["canonical_setup"])

    for i in range(len(sessions)):
        s_a = sessions[i]
        sid_a = int(s_a["id"])
        laps_a = laps_by_sid[sid_a]
        base_a = canon_by_sid[sid_a]
        laps_a_by_num = {l["lap_number"]: l for l in laps_a}
        ta = s_a.get("track_temp_c")
        for j in range(i + 1, len(sessions)):
            s_b = sessions[j]
            if s_a["track_name"] != s_b["track_name"]:
                continue
            tb = s_b.get("track_temp_c")
            if ta is not None and tb is not None and abs(float(ta) - float(tb)) > 8.0:
                continue

            sid_b = int(s_b["id"])
            laps_b = laps_by_sid[sid_b]
            matched = _pick_fuel_matched_pair(laps_a, laps_b)
            if matched is None:
                continue

            lap_a = laps_a_by_num[matched[0]]
            lap_b = next(l for l in laps_b if l["lap_number"] == matched[1])
            setup_a = _apply_live_bias(base_a, lap_a)
            setup_b = _apply_live_bias(canon_by_sid[sid_b], lap_b)
            if not adapter.diff_setups(setup_a, setup_b):
                continue

            pairs.append(
                CalibrationPairSpec(
                    base_session_id=sid_a,
                    mod_session_id=sid_b,
                    base_lap=matched[0],
                    mod_lap=matched[1],
                )
            )
    return pairs


def _prepare_pair(spec: CalibrationPairSpec, db_path: str | Path | None) -> _PreparedPair | str:
    s_base = get_session(spec.base_session_id, db_path=db_path)
    s_mod = get_session(spec.mod_session_id, db_path=db_path)
    if s_base is None or s_mod is None:
        return "One or both sessions do not exist."
    if s_base["car_path"] != s_mod["car_path"]:
        return "Sessions use different cars."
    if s_base["track_name"] != s_mod["track_name"]:
        return "Sessions are on different tracks."

    ta, tb = s_base.get("track_temp_c"), s_mod.get("track_temp_c")
    if ta is not None and tb is not None and abs(float(ta) - float(tb)) > 8.0:
        return f"Track temp difference too large ({abs(float(ta) - float(tb)):.1f}°C > 8°C)."

    laps_base = get_session_laps(s_base["id"], db_path=db_path)
    laps_mod = get_session_laps(s_mod["id"], db_path=db_path)

    if spec.base_lap is None or spec.mod_lap is None:
        matched = _pick_fuel_matched_pair(laps_base, laps_mod)
        if matched is None:
            return "No clean flying laps available in both sessions."
        b_num, m_num = matched
    else:
        b_num, m_num = spec.base_lap, spec.mod_lap

    lap_base = get_lap_with_profile(s_base["id"], b_num, db_path=db_path)
    lap_mod = get_lap_with_profile(s_mod["id"], m_num, db_path=db_path)
    if lap_base is None or lap_mod is None:
        return "Requested lap profile not found."
    if not lap_base["is_clean"] or not lap_mod["is_clean"]:
        return "Selected laps must be clean flying laps."

    adapter = get_car_adapter(car_path=s_base["car_path"], car_id=s_base.get("car_id"))
    base_setup = _apply_live_bias(CanonicalGT3Setup.model_validate(s_base["canonical_setup"]), lap_base)
    mod_setup = _apply_live_bias(CanonicalGT3Setup.model_validate(s_mod["canonical_setup"]), lap_mod)

    if not adapter.diff_setups(base_setup, mod_setup):
        return "No V1 setup differences detected between sessions."

    bp = lap_base["binned_profile"]
    mp = lap_mod["binned_profile"]
    b_spd = np.asarray(bp["speed_mps"], dtype=np.float64)
    m_spd = np.asarray(mp["speed_mps"], dtype=np.float64)
    valid_mask = (b_spd > 15.0) & (m_spd > 15.0) & (np.abs(m_spd - b_spd) < 5.0)
    if int(np.sum(valid_mask)) < 100:
        return "Too few speed-matched track samples (<100 bins) for apples-to-apples calibration."

    actual_rh = {
        "lf": np.asarray(mp["lf_rh_mm"], dtype=np.float64),
        "rf": np.asarray(mp["rf_rh_mm"], dtype=np.float64),
        "lr": np.asarray(mp["lr_rh_mm"], dtype=np.float64),
        "rr": np.asarray(mp["rr_rh_mm"], dtype=np.float64),
        "cfsr": np.asarray(mp.get("cfsr_rh_mm", mp["lf_rh_mm"]), dtype=np.float64),
    }

    # Measure actual phase understeer delta on comparable turning samples
    b_phases = segment_corner_phases(bp)
    m_phases = segment_corner_phases(mp)
    b_bal = simulate_mechanical_balance(
        bp,
        base_setup,
        base_setup,
        simulate_aero_platform(bp, base_setup, base_setup, adapter.priors, CalibrationMultipliers(), 0.5, 0.5),
        adapter.priors,
        CalibrationMultipliers(),
    )
    m_bal = simulate_mechanical_balance(
        mp,
        mod_setup,
        mod_setup,
        simulate_aero_platform(mp, mod_setup, mod_setup, adapter.priors, CalibrationMultipliers(), 0.5, 0.5),
        adapter.priors,
        CalibrationMultipliers(),
    )
    us_b = np.asarray(b_bal.us_base_deg, dtype=np.float64)
    us_m = np.asarray(m_bal.us_base_deg, dtype=np.float64)

    actual_phase_dus: dict[str, float] = {}
    for phase_key in ("entry", "mid", "exit"):
        pm = b_phases[phase_key] & m_phases[phase_key] & valid_mask
        if int(np.sum(pm)) >= 5:
            actual_phase_dus[phase_key] = float(np.mean(us_m[pm]) - np.mean(us_b[pm]))

    return _PreparedPair(
        base_session_id=s_base["id"],
        mod_session_id=s_mod["id"],
        track_name=s_base["track_name"],
        adapter=adapter,
        base_setup=base_setup,
        mod_setup=mod_setup,
        base_profile=bp,
        mod_profile=mp,
        valid_mask=valid_mask,
        actual_rh=actual_rh,
        actual_phase_dus=actual_phase_dus,
    )


def _multipliers_to_vec(mult: CalibrationMultipliers) -> np.ndarray:
    return np.asarray([getattr(mult, k) for k in _MULT_ORDER], dtype=np.float64)


def _vec_to_multipliers(vec: np.ndarray) -> CalibrationMultipliers:
    return CalibrationMultipliers.from_dict_clamped(
        {k: float(v) for k, v in zip(_MULT_ORDER, vec)}
    )


def _evaluate_pair_errors(
    pair: _PreparedPair,
    mult: CalibrationMultipliers,
) -> tuple[np.ndarray, np.ndarray, bool]:
    """Return (rh_residuals_mm, us_phase_residuals_deg, sign_inverted_flag)."""
    lltd_b = compute_front_lltd(pair.base_setup, pair.adapter.priors)
    lltd_m = compute_front_lltd(pair.mod_setup, pair.adapter.priors)

    aero = simulate_aero_platform(
        profile=pair.base_profile,
        base_setup=pair.base_setup,
        target_setup=pair.mod_setup,
        priors=pair.adapter.priors,
        multipliers=mult,
        lltd_base=lltd_b,
        lltd_target=lltd_m,
    )
    bal = simulate_mechanical_balance(
        profile=pair.base_profile,
        base_setup=pair.base_setup,
        target_setup=pair.mod_setup,
        aero_result=aero,
        priors=pair.adapter.priors,
        multipliers=mult,
    )

    m = pair.valid_mask
    rh_errs: list[np.ndarray] = []
    pred_deltas: list[np.ndarray] = []
    actual_deltas: list[np.ndarray] = []

    for c_key, sim_attr, base_attr in (
        ("lf", "lf_rh_sim_mm", "lf_rh_base_mm"),
        ("rf", "rf_rh_sim_mm", "rf_rh_base_mm"),
        ("lr", "lr_rh_sim_mm", "lr_rh_base_mm"),
        ("rr", "rr_rh_sim_mm", "rr_rh_base_mm"),
        ("cfsr", "cfsr_rh_sim_mm", "cfsr_rh_base_mm"),
    ):
        sim_arr = np.asarray(getattr(aero, sim_attr), dtype=np.float64)[m]
        base_arr = np.asarray(getattr(aero, base_attr), dtype=np.float64)[m]
        act_arr = pair.actual_rh[c_key][m]
        rh_errs.append(sim_arr - act_arr)
        pred_deltas.append(sim_arr - base_arr)
        actual_deltas.append(act_arr - base_arr)

    rh_res = np.concatenate(rh_errs)
    p_vec = np.concatenate(pred_deltas)
    a_vec = np.concatenate(actual_deltas)

    # Check if predicted direction strongly opposes actual direction across meaningful RH shifts
    sign_inverted = False
    p_rms = float(np.sqrt(np.mean(p_vec ** 2)))
    a_norm = float(np.linalg.norm(a_vec))
    p_norm = float(np.linalg.norm(p_vec))
    if p_rms > 0.30 and p_norm > 1e-6 and a_norm > 1e-6:
        cosine_sim = float(np.dot(p_vec, a_vec) / (p_norm * a_norm))
        if cosine_sim < -0.25:
            sign_inverted = True

    us_errs: list[float] = []
    for phase_key, act_dus in pair.actual_phase_dus.items():
        pred_dus = float(bal.phases[phase_key].delta_us_deg)
        us_errs.append(pred_dus - act_dus)

    return rh_res, np.asarray(us_errs, dtype=np.float64), sign_inverted


def run_rsi_calibration(
    car_path: str,
    track_name: str | None = None,
    pairs: list[CalibrationPairSpec] | None = None,
    db_path: str | Path | None = None,
    ridge_lambda: float = 0.35,
) -> CalibrationResult:
    """Fit bounded Car-Global and Car+Track multipliers using multi-lap A/B pairs + anti-degradation checks."""
    pair_specs = pairs if pairs is not None else discover_eligible_pairs(car_path, track_name=track_name, db_path=db_path)
    if not pair_specs:
        return CalibrationResult(
            car_path=car_path,
            track_name=track_name,
            accepted=False,
            rejection_reason="No eligible A/B session pairs with setup differences found in SQLite.",
            pair_count=0,
            rh_rmse_before_mm=0.0,
            rh_rmse_after_mm=0.0,
            us_rmse_before_deg=0.0,
            us_rmse_after_deg=0.0,
            before_multipliers=CalibrationMultipliers().model_dump(),
            learned_multipliers=CalibrationMultipliers().model_dump(),
            saved_profiles=[],
            summary="Need at least 2 clean sessions with a setup change on the same car and track to calibrate.",
        )

    prepared: list[_PreparedPair] = []
    prep_errors: list[str] = []
    for spec in pair_specs:
        res = _prepare_pair(spec, db_path=db_path)
        if isinstance(res, str):
            prep_errors.append(res)
        else:
            prepared.append(res)

    if not prepared:
        reason = "; ".join(prep_errors) or "No pairs passed cleanliness & speed-matching filters."
        return CalibrationResult(
            car_path=car_path,
            track_name=track_name,
            accepted=False,
            rejection_reason=reason,
            pair_count=0,
            rh_rmse_before_mm=0.0,
            rh_rmse_after_mm=0.0,
            us_rmse_before_deg=0.0,
            us_rmse_after_deg=0.0,
            before_multipliers=CalibrationMultipliers().model_dump(),
            learned_multipliers=CalibrationMultipliers().model_dump(),
            saved_profiles=[],
            summary=f"Calibration skipped: {reason}",
        )

    tracks_in_pairs = {p.track_name for p in prepared}
    resolved_track = track_name or (next(iter(tracks_in_pairs)) if len(tracks_in_pairs) == 1 else None)

    active_cal = get_active_calibration(car_path, track_name=resolved_track, db_path=db_path)
    base_mult = CalibrationMultipliers.from_dict_clamped(active_cal.get("multipliers"))
    x0 = _multipliers_to_vec(base_mult)

    def eval_all(vec: np.ndarray) -> tuple[float, float, float, bool]:
        mult = _vec_to_multipliers(vec)
        rh_all: list[np.ndarray] = []
        us_all: list[np.ndarray] = []
        any_inverted = False
        for p in prepared:
            rh_r, us_r, inv = _evaluate_pair_errors(p, mult)
            rh_all.append(rh_r)
            if us_r.size > 0:
                us_all.append(us_r)
            if inv:
                any_inverted = True
        rh_cat = np.concatenate(rh_all)
        rh_rmse = float(np.sqrt(np.mean(rh_cat ** 2)))
        if us_all:
            us_cat = np.concatenate(us_all)
            us_rmse = float(np.sqrt(np.mean(us_cat ** 2)))
        else:
            us_rmse = 0.0
        reg_cost = float(ridge_lambda * np.sum((vec - 1.0) ** 2))
        obj = rh_rmse ** 2 + (4.0 * us_rmse) ** 2 + reg_cost
        return rh_rmse, us_rmse, obj, any_inverted

    rh_before, us_before, obj_before, base_inverted = eval_all(x0)

    if base_inverted:
        reason = "Actual ride-height delta strongly contradicts physics sign (check if baseline/modified files were swapped or lap had damage)."
        for p in prepared:
            log_prediction_audit(
                car_path=car_path,
                track_name=p.track_name,
                base_session_id=p.base_session_id,
                target_session_id=p.mod_session_id,
                calibration_version=int(active_cal.get("version") or 0),
                pred_rh_rmse_before_mm=round(rh_before, 4),
                pred_rh_rmse_after_mm=round(rh_before, 4),
                accepted=False,
                rejection_reason=reason,
                db_path=db_path,
            )
        return CalibrationResult(
            car_path=car_path,
            track_name=resolved_track,
            accepted=False,
            rejection_reason=reason,
            pair_count=len(prepared),
            rh_rmse_before_mm=round(rh_before, 4),
            rh_rmse_after_mm=round(rh_before, 4),
            us_rmse_before_deg=round(us_before, 4),
            us_rmse_after_deg=round(us_before, 4),
            before_multipliers=base_mult.model_dump(),
            learned_multipliers=base_mult.model_dump(),
            saved_profiles=[],
            summary=f"Calibration rejected by anti-degradation guardrail: {reason}",
        )

    def residuals_fn(vec: np.ndarray) -> np.ndarray:
        mult = _vec_to_multipliers(vec)
        chunks: list[np.ndarray] = []
        n_p = max(len(prepared), 1)
        for p in prepared:
            rh_r, us_r, _ = _evaluate_pair_errors(p, mult)
            # Normalize per pair & sample count so residuals match eval_all's exact objective
            chunks.append(rh_r / math.sqrt(n_p * max(len(rh_r), 1)))
            if us_r.size > 0:
                chunks.append((us_r * 4.0) / math.sqrt(n_p * len(us_r)))
        reg = math.sqrt(ridge_lambda) * (vec - 1.0)
        chunks.append(reg)
        return np.concatenate(chunks)

    opt = least_squares(
        residuals_fn,
        x0=x0,
        bounds=(MULTIPLIER_MIN, MULTIPLIER_MAX),
        diff_step=1e-4,
        max_nfev=60,
        ftol=1e-4,
        xtol=1e-4,
    )
    learned_mult = CalibrationMultipliers.from_dict_clamped(
        {k: round(float(v), 4) for k, v in zip(_MULT_ORDER, opt.x)}
    )
    rh_after, us_after, obj_after, _ = eval_all(_multipliers_to_vec(learned_mult))

    # Anti-degradation acceptance rule
    accepted = (obj_after < obj_before - 1e-6) and (rh_after <= rh_before + 0.05)
    rejection_reason = None
    saved_profiles: list[dict[str, Any]] = []

    if not accepted:
        rejection_reason = (
            f"Candidate fit did not strictly improve accuracy "
            f"(RH RMSE {rh_before:.3f} -> {rh_after:.3f} mm, Balance RMSE {us_before:.3f} -> {us_after:.3f} deg)."
        )
        for p in prepared:
            log_prediction_audit(
                car_path=car_path,
                track_name=p.track_name,
                base_session_id=p.base_session_id,
                target_session_id=p.mod_session_id,
                calibration_version=int(active_cal.get("version") or 0),
                pred_rh_rmse_before_mm=round(rh_before, 4),
                pred_rh_rmse_after_mm=round(rh_after, 4),
                accepted=False,
                rejection_reason=rejection_reason,
                db_path=db_path,
            )
        return CalibrationResult(
            car_path=car_path,
            track_name=resolved_track,
            accepted=False,
            rejection_reason=rejection_reason,
            pair_count=len(prepared),
            rh_rmse_before_mm=round(rh_before, 4),
            rh_rmse_after_mm=round(rh_after, 4),
            us_rmse_before_deg=round(us_before, 4),
            us_rmse_after_deg=round(us_after, 4),
            before_multipliers=base_mult.model_dump(),
            learned_multipliers=base_mult.model_dump(),
            saved_profiles=[],
            summary=f"Kept existing calibration: {rejection_reason}",
        )

    # Save Tier 1 (Car-Global) and, when all pairs share one track, Tier 2 (Car+Track)
    saved_global = save_calibration_profile(
        car_path=car_path,
        track_name=None,
        multipliers=learned_mult.model_dump(),
        sample_pair_count=len(prepared),
        ride_height_rmse_mm=round(rh_after, 4),
        balance_rmse_deg=round(us_after, 4),
        notes=f"RSI Car-Global fit across {len(prepared)} pair(s)",
        db_path=db_path,
    )
    saved_profiles.append(saved_global)

    if len(tracks_in_pairs) == 1:
        single_track = next(iter(tracks_in_pairs))
        saved_track = save_calibration_profile(
            car_path=car_path,
            track_name=single_track,
            multipliers=learned_mult.model_dump(),
            sample_pair_count=len(prepared),
            ride_height_rmse_mm=round(rh_after, 4),
            balance_rmse_deg=round(us_after, 4),
            notes=f"RSI Car+Track fit for {single_track}",
            db_path=db_path,
        )
        saved_profiles.append(saved_track)

    cal_ver = int(saved_profiles[-1]["version"])
    for p in prepared:
        log_prediction_audit(
            car_path=car_path,
            track_name=p.track_name,
            base_session_id=p.base_session_id,
            target_session_id=p.mod_session_id,
            calibration_version=cal_ver,
            pred_rh_rmse_before_mm=round(rh_before, 4),
            pred_rh_rmse_after_mm=round(rh_after, 4),
            accepted=True,
            rejection_reason=None,
            db_path=db_path,
        )

    return CalibrationResult(
        car_path=car_path,
        track_name=resolved_track,
        accepted=True,
        rejection_reason=None,
        pair_count=len(prepared),
        rh_rmse_before_mm=round(rh_before, 4),
        rh_rmse_after_mm=round(rh_after, 4),
        us_rmse_before_deg=round(us_before, 4),
        us_rmse_after_deg=round(us_after, 4),
        before_multipliers=base_mult.model_dump(),
        learned_multipliers=learned_mult.model_dump(),
        saved_profiles=saved_profiles,
        summary=(
            f"RSI Calibration accepted ({len(prepared)} pair(s)): "
            f"Ride height RMSE improved {rh_before:.3f} -> {rh_after:.3f} mm; "
            f"Balance RMSE {us_before:.3f} -> {us_after:.3f} deg."
        ),
    )
