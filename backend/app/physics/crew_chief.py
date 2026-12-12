"""Option A Crew Chief Engine: Car/Track/Weather context, 100% earned memory (good & bad runs), local driver prompt, and proactive exploration."""

from __future__ import annotations

import math
import re
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, Field

from app.cars import CanonicalGT3Setup, CarProfileAdapter, get_car_adapter, has_dedicated_adapter
from app.db import (
    get_active_calibration,
    get_observed_setup_bounds,
    get_session,
    get_session_laps,
    get_session_laps_with_profiles,
    list_sessions,
    list_track_profiles,
)
from app.physics.aero_forces import (
    WeatherOverride,
    extract_weather_from_session,
)
from app.physics.engineer import (
    RunMode,
    StintAnalysis,
    _apply_live_bias,
    _build_corner_diagnostics_and_debrief,
    _build_stint_analysis,
    _pick_representative_lap,
    _session_chronological_key,
    _step_round,
    build_engineer_report,
)
from app.physics.nextgen_chassis import (
    classify_track_type,
    compute_nextgen_chassis_snapshot,
    fit_nextgen_collar_model_from_sessions,
    plan_collar_clicks_for_goal,
)
from app.physics.shock_analyzer import (
    analyze_shocks_with_guide,
    compute_lap_shock_histograms_from_profile,
)
from app.physics.simulator import apply_setup_changes, run_simulation

_DATE_LABEL_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})\s+(\d{2})-(\d{2})-(\d{2})")
_FUEL_S_PER_L = 0.0  # Fuel-burn lap-time adjustment disabled so grading uses raw stopwatch times


class CrewBriefRequest(BaseModel):
    """Driver context + optional weather forecast + optional prompt for the local Crew Chief."""

    car_path: str
    track_name: str
    run_mode: RunMode = "race"
    starting_strategy: Literal["fastest", "latest", "specific"] = "fastest"
    base_session_id: int | None = None
    weather_override: WeatherOverride | None = None
    driver_prompt: str | None = None


class EarnedSetupMove(BaseModel):
    """A real tested setup move from SQLite history classified as Proven Win, Fast Early / Fades Late, or Crossed Limit."""

    outcome: Literal["proven_win", "crossed_limit", "fast_early_fades_late"]
    summary: str
    detail: str
    from_session_id: int
    to_session_id: int
    run_bucket: Literal["qualifying", "race"] = "qualifying"
    pace_delta_sec: float | None = None
    is_hard_limit: bool = True
    changes: list[dict[str, Any]] = Field(default_factory=list)


class RunLedgerItem(BaseModel):
    """One chronological stint recorded in SQLite (good or bad)."""

    session_id: int
    date_label: str
    setup_name: str | None = None
    best_lap_time_sec: float | None = None
    clean_laps: int
    total_laps: int
    spin_laps: int
    run_bucket: Literal["qualifying", "race", "incident"] = "qualifying"
    track_temp_c: float | None = None
    max_speed_mph: float | None = None
    outcome: Literal[
        "baseline",
        "proven_win",
        "crossed_limit",
        "fast_early_fades_late",
        "different_conditions",
        "mixed",
    ]
    changes_from_prev: list[str] = Field(default_factory=list)
    lesson: str


class CrewProposal(BaseModel):
    """Proactive exploration, winning-direction push, leak fix, or prompt-driven setup experiment."""

    id: str
    priority: int
    kind: Literal["driver_request", "push_winner", "fix_leak", "explore_frontier", "teach_model"]
    goal_tag: Literal["Qualifying Peak", "Race Long-Run", "Both", "Calibrate Tenths"]
    title: str
    clicks_summary: str
    changes: list[dict[str, Any]]
    target_values: dict[str, float]
    why_proposing: str
    suggested_test_run: str
    boundary_warning: str
    telemetry_proof: list[str] = Field(default_factory=list)
    if_faster_next: str | None = None
    if_slower_pivot: str | None = None


class ChiefInsightItem(BaseModel):
    """Proactive, unprompted observation surfaced automatically by the Crew Chief."""

    category: Literal["hardware", "shocks", "platform", "memory", "weather"]
    severity: Literal["info", "opportunity", "watch"]
    title: str
    detail: str


class ChiefBriefing(BaseModel):
    """Executive situation synthesis & unprompted forward engineering notes."""

    situation_read: str
    pace_progression: str | None = None
    unprompted_insights: list[ChiefInsightItem] = Field(default_factory=list)


def _format_session_date_label(file_name: str, imported_at: str) -> str:
    m = _DATE_LABEL_RE.search(file_name or "")
    if m:
        return f"{m.group(2)}/{m.group(3)} {m.group(4)}:{m.group(5)}"
    return (imported_at or "")[:16].replace("T", " ")


def _format_lap_short(sec: float | None) -> str:
    if sec is None or sec <= 0 or not math.isfinite(sec):
        return "No clean lap"
    mins = int(sec // 60)
    rem = sec - mins * 60
    return f"{mins}:{rem:06.3f}" if mins > 0 else f"{rem:.3f}s"


def get_crew_context(db_path: Any = None) -> dict[str, Any]:
    """Return all driven Cars, Tracks, latest weather, and past setups without forcing raw .ibt filenames."""
    all_sessions = list_sessions(db_path=db_path)
    by_car: dict[str, list[dict[str, Any]]] = {}
    for s in all_sessions:
        by_car.setdefault(str(s["car_path"]), []).append(s)

    cars_out: list[dict[str, Any]] = []
    for car_path, car_sessions in by_car.items():
        car_sessions_sorted = sorted(car_sessions, key=_session_chronological_key)
        latest_car_sess = car_sessions_sorted[-1]
        has_prof = bool(latest_car_sess.get("has_physics_profile", has_dedicated_adapter(car_path)))
        global_cal = get_active_calibration(car_path, track_name=None, db_path=db_path)

        by_track: dict[str, list[dict[str, Any]]] = {}
        for s in car_sessions_sorted:
            by_track.setdefault(str(s["track_name"]), []).append(s)

        tracks_out: list[dict[str, Any]] = []
        for trk_name, trk_sessions in by_track.items():
            trk_ordered = sorted(trk_sessions, key=_session_chronological_key)
            latest_s = trk_ordered[-1]
            clean_candidates = [s for s in trk_ordered if s.get("best_clean_lap_time_sec") is not None]
            best_s = min(clean_candidates, key=lambda x: float(x["best_clean_lap_time_sec"])) if clean_candidates else latest_s

            trk_cal = get_active_calibration(car_path, track_name=trk_name, db_path=db_path)
            past_setups: list[dict[str, Any]] = []
            for s in reversed(trk_ordered):
                sid = int(s["id"])
                bt = s.get("best_clean_lap_time_sec")
                dt_lbl = _format_session_date_label(str(s["file_name"]), str(s.get("imported_at") or ""))
                outcome_tag = (
                    "fastest"
                    if sid == int(best_s["id"]) and bt is not None
                    else ("clean" if int(s.get("clean_lap_count") or 0) > 0 else "incident_or_slow")
                )
                prefix = "Fastest Proven" if outcome_tag == "fastest" else ("Latest" if sid == int(latest_s["id"]) else dt_lbl)
                lap_str = _format_lap_short(float(bt)) if bt is not None else "Incident / 0 clean laps"
                past_setups.append(
                    {
                        "session_id": sid,
                        "label": f"{prefix} — {lap_str}",
                        "date_label": dt_lbl,
                        "best_lap_time_sec": bt,
                        "clean_lap_count": int(s.get("clean_lap_count") or 0),
                        "total_lap_count": int(s.get("total_lap_count") or 0),
                        "setup_name": s.get("setup_name"),
                        "outcome_tag": outcome_tag,
                    }
                )

            w = extract_weather_from_session(latest_s)
            tracks_out.append(
                {
                    "track_name": trk_name,
                    "track_display_name": latest_s["track_display_name"],
                    "session_count": len(trk_ordered),
                    "best_session_id": int(best_s["id"]),
                    "best_lap_time_sec": best_s.get("best_clean_lap_time_sec"),
                    "latest_session_id": int(latest_s["id"]),
                    "latest_lap_time_sec": latest_s.get("best_clean_lap_time_sec"),
                    "calibration": trk_cal,
                    "latest_weather": {
                        "air_temp_c": w.air_temp_c,
                        "track_temp_c": w.track_temp_c,
                        "air_density_kg_m3": w.air_density_kg_m3,
                        "wind_vel_mps": w.wind_vel_mps,
                        "wind_dir_deg": round(math.degrees(w.wind_dir_rad) % 360.0, 1),
                    },
                    "past_setups": past_setups,
                }
            )

        tracks_out.sort(key=lambda t: (-t["latest_session_id"], t["track_display_name"]))
        cars_out.append(
            {
                "car_path": car_path,
                "car_name": latest_car_sess["car_name"],
                "has_physics_profile": has_prof,
                "session_count": len(car_sessions),
                "calibration": global_cal,
                "tracks": tracks_out,
            }
        )

    cars_out.sort(key=lambda c: -c["session_count"])
    return {
        "total_sessions": len(all_sessions),
        "cars": cars_out,
    }


def parse_driver_prompt(prompt_text: str | None) -> dict[str, Any]:
    """Local deterministic interpreter turning natural driver feedback into setup targets."""
    raw = (prompt_text or "").strip()
    low = raw.lower()
    if not low:
        return {"has_prompt": False, "raw": ""}

    balance_goal: Literal["more_stability", "more_rotation"] | None = None
    if any(tok in low for tok in ("loose", "oversteer", "snap", "tail", "spin", "free", "stepping out", "sliding")):
        balance_goal = "more_stability"
    elif any(tok in low for tok in ("tight", "push", "understeer", "plow", "wash", "won't turn", "not turning")):
        balance_goal = "more_rotation"

    phase: Literal["entry", "mid", "exit", "high_speed"] | None = None
    if any(tok in low for tok in ("entry", "brake", "braking", "turn-in", "turn in")):
        phase = "entry"
    elif any(tok in low for tok in ("exit", "throttle", "power", "off corner", "corner off")):
        phase = "exit"
    elif any(tok in low for tok in ("fast", "high speed", "high-speed", "banking", "sweeper", "kink")):
        phase = "high_speed"
    elif any(tok in low for tok in ("mid", "center", "apex")):
        phase = "mid"

    aero_goal: Literal["more_top_speed", "more_downforce"] | None = None
    if any(tok in low for tok in ("top speed", "straight", "drag", "mph", "trim", "tailwind", "q speed", "qualifying speed")):
        aero_goal = "more_top_speed"
    elif any(tok in low for tok in ("downforce", "more wing", "headwind", "high speed grip")):
        aero_goal = "more_downforce"

    platform_issue: Literal["curb_bounce", "bottoming"] | None = None
    if any(tok in low for tok in ("curb", "kerb", "bounce", "hop", "rough", "chicane")):
        platform_issue = "curb_bounce"
    elif any(tok in low for tok in ("bottom", "scrape", "splitter", "floor")):
        platform_issue = "bottoming"

    stint_issue: Literal["tire_fade"] | None = None
    if any(tok in low for tok in ("tire", "wear", "long run", "long-run", "fade", "overheat", "heat", "late")):
        stint_issue = "tire_fade"

    return {
        "has_prompt": True,
        "raw": raw,
        "balance_goal": balance_goal,
        "phase": phase,
        "aero_goal": aero_goal,
        "platform_issue": platform_issue,
        "stint_issue": stint_issue,
    }


def _violates_avoid_rules(
    key: str,
    target_val: float,
    avoid_rules: dict[str, list[dict[str, Any]]],
) -> str | None:
    for rule in avoid_rules.get(key, []):
        bound = float(rule["value"])
        if rule["direction"] == "le" and target_val <= bound + 1e-4:
            return str(rule["reason"])
        if rule["direction"] == "ge" and target_val >= bound - 1e-4:
            return str(rule["reason"])
    return None


def _soft_warning_for(
    key: str,
    target_val: float,
    soft_warnings: dict[str, list[dict[str, Any]]],
) -> str | None:
    for rule in soft_warnings.get(key, []):
        bound = float(rule["value"])
        if rule["direction"] == "le" and target_val <= bound + 1e-4:
            return str(rule["reason"])
        if rule["direction"] == "ge" and target_val >= bound - 1e-4:
            return str(rule["reason"])
    return None


def _compute_stint_stats(
    clean_laps: list[dict[str, Any]],
    rep_lap: dict[str, Any] | None,
) -> dict[str, Any]:
    """Summarize best lap, fuel-adjusted average stint pace, late fade, and consistency."""
    if not clean_laps:
        return {
            "best_lap": rep_lap,
            "best_dur_s": None,
            "best_fuel_l": None,
            "avg_fuel_l": None,
            "mean_dur_s": None,
            "fade_sec": None,
            "std_dur_s": 0.0,
            "bot_pct": float(rep_lap.get("bottoming_pct") or 0.0) if rep_lap else 0.0,
        }

    best_l = min(clean_laps, key=lambda item: float(item["duration_sec"]))
    durs = [float(item["duration_sec"]) for item in clean_laps]
    fuels = [float(item["fuel_avg_l"]) for item in clean_laps if item.get("fuel_avg_l") is not None]
    avg_fuel = float(np.mean(fuels)) if fuels else None

    fade_sec: float | None = None
    if len(clean_laps) >= 4:
        f0 = clean_laps[0].get("fuel_avg_l")
        adj_durs: list[float] = []
        for item in clean_laps:
            d = float(item["duration_sec"])
            fv = item.get("fuel_avg_l")
            if f0 is not None and fv is not None:
                adj_durs.append(d + (float(f0) - float(fv)) * _FUEL_S_PER_L)
            else:
                adj_durs.append(d)
        split = max(1, len(adj_durs) // 3)
        fade_sec = float(np.mean(adj_durs[-split:]) - np.mean(adj_durs[:split]))

    return {
        "best_lap": best_l,
        "best_dur_s": float(best_l["duration_sec"]),
        "best_fuel_l": float(best_l["fuel_avg_l"]) if best_l.get("fuel_avg_l") is not None else None,
        "avg_fuel_l": avg_fuel,
        "mean_dur_s": float(np.mean(durs)),
        "fade_sec": fade_sec,
        "std_dur_s": float(np.std(durs)) if len(durs) >= 2 else 0.0,
        "bot_pct": float(best_l.get("bottoming_pct") or 0.0),
    }


def _hill_climb_step(key: str, raw_delta: float, spec_step: float) -> float:
    """Pick a clean driver-sized step when continuing a winning setup direction."""
    mag = abs(raw_delta)
    if key == "cross_weight_pct":
        return max(spec_step, min(mag, 0.2))
    if key.endswith("_collar_mm"):
        return 1.0
    if "spring" in key:
        return max(spec_step, min(mag, 17.5))
    if key in ("front_rh_mm", "rear_rh_mm"):
        return max(spec_step, min(mag, 1.0))
    if key == "effective_brake_bias_pct":
        return max(spec_step, min(mag, 0.4))
    return max(spec_step, min(mag, spec_step))


def _infer_collar_directions(changes_dicts: list[dict[str, Any]]) -> list[str]:
    """Identify coarse axle directions ('lower_front', 'raise_front', etc.) from perch deltas."""
    dmap = {str(c["key"]): float(c["delta_value"]) for c in changes_dicts}
    dirs: list[str] = []
    d_lf, d_rf = dmap.get("lf_collar_mm", 0.0), dmap.get("rf_collar_mm", 0.0)
    d_lr, d_rr = dmap.get("lr_collar_mm", 0.0), dmap.get("rr_collar_mm", 0.0)
    d_frh, d_rrh = dmap.get("front_rh_mm", 0.0), dmap.get("rear_rh_mm", 0.0)
    if (d_lf >= 1.0 and d_rf >= 1.0) or d_frh <= -0.5:
        dirs.append("lower_front")
    elif (d_lf <= -1.0 and d_rf <= -1.0) or d_frh >= 0.5:
        dirs.append("raise_front")
    if (d_lr >= 1.0 and d_rr >= 1.0) or d_rrh <= -0.5:
        dirs.append("lower_rear")
    elif (d_lr <= -1.0 and d_rr <= -1.0) or d_rrh >= 0.5:
        dirs.append("raise_rear")
    return dirs


def _changes_direction(changes: dict[str, float], base_setup: CanonicalGT3Setup) -> set[str]:
    """Compute directional tokens implied by a proposed knob-target dict vs baseline."""
    dmap: dict[str, float] = {}
    for k, target_val in changes.items():
        cur_val = getattr(base_setup, k, None)
        if cur_val is not None:
            dmap[k] = float(target_val) - float(cur_val)
    dirs: set[str] = set()
    d_lf, d_rf = dmap.get("lf_collar_mm", 0.0), dmap.get("rf_collar_mm", 0.0)
    d_lr, d_rr = dmap.get("lr_collar_mm", 0.0), dmap.get("rr_collar_mm", 0.0)
    if (d_lf >= 1.0 and d_rf >= 1.0) or dmap.get("front_rh_mm", 0.0) <= -0.5:
        dirs.add("lower_front")
    elif (d_lf <= -1.0 and d_rf <= -1.0) or dmap.get("front_rh_mm", 0.0) >= 0.5:
        dirs.add("raise_front")
    if (d_lr >= 1.0 and d_rr >= 1.0) or dmap.get("rear_rh_mm", 0.0) <= -0.5:
        dirs.add("lower_rear")
    elif (d_lr <= -1.0 and d_rr <= -1.0) or dmap.get("rear_rh_mm", 0.0) >= 0.5:
        dirs.add("raise_rear")
    return dirs


def build_earned_memory(
    *,
    car_path: str,
    track_name: str,
    adapter: CarProfileAdapter,
    all_sessions: list[dict[str, Any]],
    run_mode: RunMode = "race",
    track_info: dict[str, Any] | None = None,
    db_path: Any = None,
) -> dict[str, Any]:
    """Derive 100% learned memory separated by Q vs Race & track temp, favoring stopwatch over physics flags."""
    car_sessions = [s for s in all_sessions if str(s["car_path"]) == car_path]
    trk_sessions = sorted(
        [s for s in car_sessions if str(s["track_name"]) == track_name],
        key=_session_chronological_key,
    )
    car_name = trk_sessions[-1]["car_name"] if trk_sessions else (car_sessions[-1]["car_name"] if car_sessions else adapter.display_name)
    has_prof = has_dedicated_adapter(car_path=car_path)

    if track_info is None and trk_sessions:
        clean_cands = [s for s in trk_sessions if s.get("best_clean_lap_time_sec") is not None]
        ref_sess = min(clean_cands, key=lambda x: float(x["best_clean_lap_time_sec"])) if clean_cands else trk_sessions[-1]
        ref_laps = get_session_laps_with_profiles(int(ref_sess["id"]), db_path=db_path)
        if ref_laps:
            ref_lap = _pick_representative_lap(ref_sess, ref_laps, None)
            track_info = classify_track_type(ref_lap.get("binned_profile"), track_length_km=ref_sess.get("track_length_km"))
    if track_info is None:
        track_info = classify_track_type(None, None)

    win_sec = float(track_info.get("win_sec", -0.025))
    hard_limit_sec = float(track_info.get("hard_limit_sec", 0.120))
    soft_warn_sec = float(track_info.get("soft_warn_sec", 0.030))
    is_ss = str(track_info.get("track_type")) == "superspeedway"

    proven_wins: list[EarnedSetupMove] = []
    proven_limits: list[EarnedSetupMove] = []
    hard_avoid_by_bucket: dict[str, dict[str, list[dict[str, Any]]]] = {"qualifying": {}, "race": {}}
    soft_warnings_by_bucket: dict[str, dict[str, list[dict[str, Any]]]] = {"qualifying": {}, "race": {}}
    avoid_directions_by_bucket: dict[str, dict[str, str]] = {"qualifying": {}, "race": {}}
    latest_miss_dirs_by_bucket: dict[str, dict[str, str]] = {"qualifying": {}, "race": {}}
    run_ledger: list[RunLedgerItem] = []

    prev_ctx_by_bucket: dict[str, dict[str, Any]] = {}
    last_ctx: dict[str, Any] | None = None

    for sess in trk_sessions:
        sid = int(sess["id"])
        laps = get_session_laps(sid, db_path=db_path)
        clean_laps = [l for l in laps if l["is_clean"]]
        spin_laps = [
            int(l["lap_number"])
            for l in laps
            if (not l["is_clean"])
            and int(l["pit_samples"]) == 0
            and float(l["duration_sec"]) >= 15.0
            and float(l["max_dist_pct"]) >= 0.10
            and float(l["min_speed_mps"]) < 8.0
        ]
        run_bucket: Literal["qualifying", "race", "incident"] = (
            "race" if len(clean_laps) >= 4 else ("qualifying" if len(clean_laps) >= 1 else "incident")
        )
        rep_lap = _pick_representative_lap(sess, laps, None) if laps else None
        setup = CanonicalGT3Setup.model_validate(sess["canonical_setup"])
        if rep_lap is not None:
            setup = _apply_live_bias(setup, rep_lap)

        stint_stats = _compute_stint_stats(clean_laps, rep_lap)
        date_lbl = _format_session_date_label(str(sess["file_name"]), str(sess.get("imported_at") or ""))
        best_bt = sess.get("best_clean_lap_time_sec")
        cur_temp = sess.get("track_temp_c")
        cur_max_mph = round(float(rep_lap["max_speed_mps"]) * 2.23693629, 2) if rep_lap and rep_lap.get("max_speed_mps") is not None else None

        prev_ctx = last_ctx if run_bucket == "incident" else prev_ctx_by_bucket.get(run_bucket)
        cur_ctx = {
            "session": sess,
            "setup": setup,
            "best_lap": rep_lap,
            "laps": laps,
            "spin_count": len(spin_laps),
            "bucket": run_bucket,
            "stats": stint_stats,
            "max_mph": cur_max_mph,
        }

        if prev_ctx is None or not has_prof:
            outcome: Literal[
                "baseline",
                "proven_win",
                "crossed_limit",
                "fast_early_fades_late",
                "different_conditions",
                "mixed",
            ] = "baseline"
            bucket_lbl = "Long-run Race" if run_bucket == "race" else ("Short/Q" if run_bucket == "qualifying" else "Incident")
            lesson = f"Initial {bucket_lbl} baseline run on record."
            if spin_laps and not clean_laps:
                outcome = "crossed_limit"
                lesson = f"Recorded {len(spin_laps)} spin/incident lap(s) with zero clean laps."
            run_ledger.append(
                RunLedgerItem(
                    session_id=sid,
                    date_label=date_lbl,
                    setup_name=sess.get("setup_name"),
                    best_lap_time_sec=best_bt,
                    clean_laps=len(clean_laps),
                    total_laps=len(laps),
                    spin_laps=len(spin_laps),
                    run_bucket=run_bucket,
                    track_temp_c=float(cur_temp) if cur_temp is not None else None,
                    max_speed_mph=cur_max_mph,
                    outcome=outcome,
                    changes_from_prev=[],
                    lesson=lesson,
                )
            )
            last_ctx = cur_ctx
            if run_bucket in ("qualifying", "race"):
                prev_ctx_by_bucket[run_bucket] = cur_ctx
            continue

        prev_sess = prev_ctx["session"]
        prev_setup = prev_ctx["setup"]
        prev_stats = prev_ctx["stats"]
        grade_bucket: Literal["qualifying", "race"] = (
            "race" if (run_bucket == "race" or (run_bucket == "incident" and prev_ctx["bucket"] == "race")) else "qualifying"
        )
        diffs = adapter.diff_setups(prev_setup, setup)
        changes_lbl = [
            f"{d.label}: {d.baseline_value:g} → {d.modified_value:g} {d.unit}"
            for d in diffs
        ]
        changes_dicts = [
            {
                "key": d.key,
                "label": d.label,
                "unit": d.unit,
                "from_value": d.baseline_value,
                "to_value": d.modified_value,
                "delta_value": d.delta_value,
            }
            for d in diffs
        ]
        move_dirs = _infer_collar_directions(changes_dicts)

        # Track-temp gate (~10°F / 5.5°C): don't grade unrelated weather conditions as Wins or Crossed Limits
        prev_temp = prev_sess.get("track_temp_c")
        if (
            run_bucket != "incident"
            and cur_temp is not None
            and prev_temp is not None
            and abs(float(cur_temp) - float(prev_temp)) > 5.5
        ):
            dt_temp = float(cur_temp) - float(prev_temp)
            run_ledger.append(
                RunLedgerItem(
                    session_id=sid,
                    date_label=date_lbl,
                    setup_name=sess.get("setup_name"),
                    best_lap_time_sec=best_bt,
                    clean_laps=len(clean_laps),
                    total_laps=len(laps),
                    spin_laps=len(spin_laps),
                    run_bucket=run_bucket,
                    track_temp_c=float(cur_temp),
                    max_speed_mph=cur_max_mph,
                    outcome="different_conditions",
                    changes_from_prev=changes_lbl,
                    lesson=f"Track temp shifted {dt_temp:+.1f}°C (>5.5°C window vs prior {run_bucket} run) — not graded.",
                )
            )
            last_ctx = cur_ctx
            prev_ctx_by_bucket[run_bucket] = cur_ctx
            continue

        # Compute apples-to-apples pace & peak mph deltas
        best_lap_dt: float | None = None
        if stint_stats["best_dur_s"] is not None and prev_stats["best_dur_s"] is not None:
            raw_b = float(stint_stats["best_dur_s"]) - float(prev_stats["best_dur_s"])
            if stint_stats["best_fuel_l"] is not None and prev_stats["best_fuel_l"] is not None:
                best_lap_dt = round(raw_b - (float(stint_stats["best_fuel_l"]) - float(prev_stats["best_fuel_l"])) * _FUEL_S_PER_L, 3)
            else:
                best_lap_dt = round(raw_b, 3)

        stint_avg_dt: float | None = None
        if stint_stats["mean_dur_s"] is not None and prev_stats["mean_dur_s"] is not None:
            raw_m = float(stint_stats["mean_dur_s"]) - float(prev_stats["mean_dur_s"])
            if stint_stats["avg_fuel_l"] is not None and prev_stats["avg_fuel_l"] is not None:
                stint_avg_dt = round(raw_m - (float(stint_stats["avg_fuel_l"]) - float(prev_stats["avg_fuel_l"])) * _FUEL_S_PER_L, 3)
            else:
                stint_avg_dt = round(raw_m, 3)

        mph_delta: float | None = None
        if cur_max_mph is not None and prev_ctx.get("max_mph") is not None:
            mph_delta = round(cur_max_mph - float(prev_ctx["max_mph"]), 2)
        mph_suffix = f" ({mph_delta:+.2f} mph)" if (is_ss and mph_delta is not None) else ""

        fade_delta: float | None = None
        if stint_stats["fade_sec"] is not None and prev_stats["fade_sec"] is not None:
            fade_delta = round(float(stint_stats["fade_sec"]) - float(prev_stats["fade_sec"]), 3)

        std_delta = round(float(stint_stats["std_dur_s"]) - float(prev_stats["std_dur_s"]), 3)
        cur_bot = float(stint_stats["bot_pct"])
        prev_bot = float(prev_stats["bot_pct"])
        spins_jumped = len(spin_laps) > int(prev_ctx["spin_count"])
        no_clean_laps = len(clean_laps) == 0 and len(laps) > 0

        hard_bad: list[str] = []
        soft_note: str | None = None
        good_msg: str | None = None
        pace_for_move: float | None = None
        move_outcome: Literal["proven_win", "crossed_limit", "fast_early_fades_late"] | None = None

        if spins_jumped or no_clean_laps:
            if spins_jumped:
                hard_bad.append(f"spins jumped ({prev_ctx['spin_count']} → {len(spin_laps)})")
            if no_clean_laps:
                hard_bad.append("0 clean laps completed (incidents/aborted)")
            move_outcome = "crossed_limit"
        elif grade_bucket == "qualifying":
            pace_for_move = best_lap_dt
            if best_lap_dt is not None:
                if best_lap_dt <= win_sec:
                    bot_ctx = f" (note: bottoming rose to {cur_bot:.1f}% — clock rewarded it)" if cur_bot > prev_bot + 0.5 else ""
                    good_msg = f"{abs(best_lap_dt):.3f}s faster Q lap{mph_suffix}{bot_ctx}"
                    move_outcome = "proven_win"
                elif best_lap_dt >= hard_limit_sec:
                    hard_bad.append(f"{best_lap_dt:+.3f}s slower Q lap{mph_suffix}")
                    move_outcome = "crossed_limit"
                elif best_lap_dt >= soft_warn_sec:
                    soft_note = f"slightly slower ({best_lap_dt:+.3f}s Q{mph_suffix}) — do not push same direction"
        else:
            pace_for_move = stint_avg_dt
            if best_lap_dt is not None and best_lap_dt <= win_sec and (
                (fade_delta is not None and fade_delta >= 0.12)
                or (stint_avg_dt is not None and stint_avg_dt >= 0.08)
            ):
                fade_txt = f"{fade_delta:+.2f}s extra late fade" if fade_delta is not None else f"{stint_avg_dt:+.3f}s avg stint"
                hard_bad.append(f"faster best lap ({best_lap_dt:+.3f}s) but faded late ({fade_txt})")
                move_outcome = "fast_early_fades_late"
            elif stint_avg_dt is not None and stint_avg_dt <= win_sec:
                bot_warn = ""
                if cur_bot > prev_bot + 1.0 and std_delta > 0.10:
                    bot_warn = f" (watch: heavy bottoming {cur_bot:.1f}% added ±{std_delta:.2f}s lap spread)"
                    for d in diffs:
                        direction = "le" if d.delta_value < 0 else "ge"
                        soft_warnings_by_bucket["race"].setdefault(d.key, []).append(
                            {
                                "direction": direction,
                                "value": float(d.modified_value),
                                "reason": f"{d.label} at {d.modified_value:g} {d.unit}: heavy bottoming hurt consistency",
                            }
                        )
                good_msg = f"{abs(stint_avg_dt):.3f}s faster avg Race stint{mph_suffix}{bot_warn}"
                move_outcome = "proven_win"
            elif (stint_avg_dt is not None and stint_avg_dt >= hard_limit_sec) or (fade_delta is not None and fade_delta >= 0.25):
                if stint_avg_dt is not None and stint_avg_dt >= hard_limit_sec:
                    hard_bad.append(f"{stint_avg_dt:+.3f}s slower avg Race pace{mph_suffix}")
                else:
                    hard_bad.append(f"+{fade_delta:.2f}s worse late-stint fade")
                move_outcome = "crossed_limit"
            elif stint_avg_dt is not None and stint_avg_dt >= soft_warn_sec:
                soft_note = f"slightly slower ({stint_avg_dt:+.3f}s avg stint{mph_suffix}) — soft warning, retest or pivot"

        if diffs and move_outcome in ("crossed_limit", "fast_early_fades_late"):
            outcome = move_outcome
            suffix_lbl = "faded late in Race stint" if move_outcome == "fast_early_fades_late" else "crossed a limit"
            summary_txt = f"{' • '.join(changes_lbl)} {suffix_lbl}"
            detail_txt = f"Result on track: {', '.join(hard_bad)}."
            proven_limits.append(
                EarnedSetupMove(
                    outcome=move_outcome,
                    summary=summary_txt,
                    detail=detail_txt,
                    from_session_id=int(prev_sess["id"]),
                    to_session_id=sid,
                    run_bucket=grade_bucket,
                    pace_delta_sec=pace_for_move,
                    is_hard_limit=True,
                    changes=changes_dicts,
                )
            )
            target_buckets = ("qualifying", "race") if (no_clean_laps or spins_jumped or is_ss) else (grade_bucket,)
            for tb in target_buckets:
                for d in diffs:
                    direction = "le" if d.delta_value < 0 else "ge"
                    hard_avoid_by_bucket[tb].setdefault(d.key, []).append(
                        {
                            "direction": direction,
                            "value": float(d.modified_value),
                            "reason": f"Tested {d.label} at {d.modified_value:g} {d.unit}: {detail_txt}",
                        }
                    )
                for md in move_dirs:
                    avoid_directions_by_bucket[tb][md] = f"{summary_txt} ({detail_txt})"
            lesson = f"{'Fast early, fades late' if move_outcome == 'fast_early_fades_late' else 'Crossed limit'}: {', '.join(hard_bad)}."
        elif diffs and move_outcome == "proven_win" and good_msg is not None:
            outcome = "proven_win"
            summary_txt = f"{' • '.join(changes_lbl)} worked"
            detail_txt = f"Measured gain: {good_msg}."
            proven_wins.append(
                EarnedSetupMove(
                    outcome="proven_win",
                    summary=summary_txt,
                    detail=detail_txt,
                    from_session_id=int(prev_sess["id"]),
                    to_session_id=sid,
                    run_bucket=grade_bucket,
                    pace_delta_sec=pace_for_move,
                    is_hard_limit=False,
                    changes=changes_dicts,
                )
            )
            # Clear prior latest_miss_dirs if this bucket later proved a win in another direction
            latest_miss_dirs_by_bucket[grade_bucket].clear()
            lesson = f"Worked: {good_msg}."
        elif diffs and soft_note is not None:
            outcome = "mixed"
            for d in diffs:
                direction = "le" if d.delta_value < 0 else "ge"
                soft_warnings_by_bucket[grade_bucket].setdefault(d.key, []).append(
                    {
                        "direction": direction,
                        "value": float(d.modified_value),
                        "reason": f"{d.label} at {d.modified_value:g} {d.unit}: {soft_note}",
                    }
                )
            for md in move_dirs:
                latest_miss_dirs_by_bucket[grade_bucket][md] = soft_note
            lesson = f"Tried {' • '.join(changes_lbl)} — {soft_note}."
        elif not diffs:
            outcome = "crossed_limit" if hard_bad else ("proven_win" if good_msg else "mixed")
            lesson = (
                f"Same V1 setup as prior {grade_bucket} run — {good_msg or ', '.join(hard_bad)}."
                if (good_msg or hard_bad)
                else f"Same setup — consistency check ({grade_bucket})."
            )
        else:
            outcome = "mixed"
            dt_lbl = f"{pace_for_move:+.3f}s" if pace_for_move is not None else "neutral"
            lesson = f"Tried {' • '.join(changes_lbl)} — neutral pace ({dt_lbl})."

        run_ledger.append(
            RunLedgerItem(
                session_id=sid,
                date_label=date_lbl,
                setup_name=sess.get("setup_name"),
                best_lap_time_sec=best_bt,
                clean_laps=len(clean_laps),
                total_laps=len(laps),
                spin_laps=len(spin_laps),
                run_bucket=run_bucket,
                track_temp_c=float(cur_temp) if cur_temp is not None else None,
                max_speed_mph=cur_max_mph,
                outcome=outcome,
                changes_from_prev=changes_lbl,
                lesson=lesson,
            )
        )
        last_ctx = cur_ctx
        if run_bucket in ("qualifying", "race"):
            prev_ctx_by_bucket[run_bucket] = cur_ctx

    active_avoid = hard_avoid_by_bucket.get(run_mode, {})
    active_soft = soft_warnings_by_bucket.get(run_mode, {})
    active_avoid_dirs = dict(avoid_directions_by_bucket.get(run_mode, {}))
    active_avoid_dirs.update(latest_miss_dirs_by_bucket.get(run_mode, {}))
    if is_ss:
        # Superspeedway directional misses cross-inform Q and Race runs
        other_b = "race" if run_mode == "qualifying" else "qualifying"
        for k_dir, v_msg in avoid_directions_by_bucket.get(other_b, {}).items():
            active_avoid_dirs.setdefault(k_dir, v_msg)

    mode_wins = [w for w in reversed(proven_wins) if w.run_bucket == run_mode]
    if not mode_wins:
        mode_wins = list(reversed(proven_wins))

    global_cal = get_active_calibration(car_path, track_name=None, db_path=db_path)
    track_cal = get_active_calibration(car_path, track_name=track_name, db_path=db_path)
    obs_bounds = get_observed_setup_bounds(car_path, db_path=db_path)

    other_tracks = [
        tp for tp in list_track_profiles(car_path=car_path, db_path=db_path)
        if str(tp["track_name"]) != track_name
    ]
    if not other_tracks:
        cross_track_status = (
            f"You have 1 track on record for {car_name} so far. "
            "Turn laps at a second track and Tenths will compare real telemetry fingerprints automatically."
        )
    else:
        cross_track_status = f"Comparing against {len(other_tracks)} real track(s) you've driven in {car_name}."

    return {
        "car_path": car_path,
        "car_name": car_name,
        "track_name": track_name,
        "total_runs_on_track": len(trk_sessions),
        "total_runs_in_car": len(car_sessions),
        "auto_calibration": track_cal if track_cal.get("status") != "uncalibrated" else global_cal,
        "car_global_calibration": global_cal,
        "observed_bounds": obs_bounds,
        "proven_wins": [w.model_dump() for w in reversed(proven_wins)],
        "proven_limits": [l.model_dump() for l in reversed(proven_limits)],
        "avoid_rules": active_avoid,
        "avoid_directions": active_avoid_dirs,
        "soft_warnings": active_soft,
        "winning_frontiers": [w.model_dump() for w in mode_wins],
        "run_ledger": [r.model_dump() for r in reversed(run_ledger)],
        "other_real_tracks": other_tracks,
        "cross_track_status": cross_track_status,
    }


def _enrich_proposals_with_forward_plan(
    proposals: list[CrewProposal],
    specs: dict[str, Any],
    base_setup: CanonicalGT3Setup,
    chosen_sess: dict[str, Any],
) -> None:
    """Attach concrete 2-step If Faster / If Slower branching to every Crew Chief proposal."""
    base_lap_str = _format_lap_short(chosen_sess.get("best_clean_lap_time_sec"))

    for idx, prop in enumerate(proposals):
        next_prop = proposals[idx + 1] if idx + 1 < len(proposals) else None
        primary = prop.changes[0] if prop.changes else None

        if primary is not None and str(primary.get("key")) in specs:
            k = str(primary["key"])
            spec = specs[k]
            label = str(primary.get("label") or spec.label)
            unit = str(primary.get("unit") or spec.unit)
            delta_val = float(primary.get("delta_value") or 0.0)
            to_val = float(primary.get("to_value") or getattr(base_setup, k) or 0.0)
            from_val = float(primary.get("from_value") or getattr(base_setup, k) or to_val)
            sign = 1.0 if delta_val >= 0.0 else -1.0
            step_mag = max(abs(delta_val), float(spec.step)) if spec.step > 0 else abs(delta_val)
            next_push_val = _step_round(to_val + sign * step_mag, spec.step, spec.min_val, spec.max_val)

            if abs(next_push_val - to_val) >= 1e-6:
                suffix = f" — then lock it in and move to #{next_prop.priority} ({next_prop.title})" if next_prop else ""
                prop.if_faster_next = (
                    f"Push 1 more step in this direction ({label} toward {next_push_val:g} {unit}) "
                    f"until lap time flattens or warning triggers{suffix}."
                )
            else:
                if next_prop:
                    prop.if_faster_next = (
                        f"Lock this at {to_val:g} {unit} as your new baseline and move straight to "
                        f"#{next_prop.priority}: {next_prop.title} ({next_prop.clicks_summary})."
                    )
                else:
                    prop.if_faster_next = (
                        f"Lock {to_val:g} {unit} as your new baseline and log 1 more clean run to confirm repeatability."
                    )

            opp_val = _step_round(from_val - sign * step_mag, spec.step, spec.min_val, spec.max_val)
            if next_prop:
                prop.if_slower_pivot = (
                    f"Revert to your {base_lap_str} baseline and pivot directly to "
                    f"#{next_prop.priority}: {next_prop.title} ({next_prop.clicks_summary})."
                )
            elif abs(opp_val - from_val) >= 1e-6:
                prop.if_slower_pivot = (
                    f"Revert to {base_lap_str} and test 1 step the opposite way on {label} "
                    f"({opp_val:g} {unit}) to map the other side of the window."
                )
            else:
                prop.if_slower_pivot = (
                    f"Revert to your {base_lap_str} baseline — Tenths will log this boundary in "
                    "Earned Memory and rule out this direction automatically."
                )
        else:
            if next_prop:
                prop.if_faster_next = (
                    f"Lock this in as your new baseline and step to #{next_prop.priority}: {next_prop.title}."
                )
                prop.if_slower_pivot = (
                    f"Revert to your {base_lap_str} baseline and pivot to #{next_prop.priority}: {next_prop.title}."
                )
            else:
                prop.if_faster_next = "Lock this setup as your new baseline and verify repeatability over a clean stint."
                prop.if_slower_pivot = f"Revert to your {base_lap_str} baseline; Tenths logs the limit automatically."


def _build_forward_chief_briefing(
    *,
    chosen_sess: dict[str, Any],
    track_sessions: list[dict[str, Any]],
    car_sessions: list[dict[str, Any]],
    track_info: dict[str, Any],
    is_nextgen: bool,
    is_new_track: bool,
    has_prof: bool,
    base_setup: CanonicalGT3Setup,
    specs: dict[str, Any],
    obs_bounds: dict[str, Any],
    chassis_snapshot: dict[str, Any] | None,
    earned: dict[str, Any],
    weather_aero: dict[str, Any] | None,
    proposals: list[CrewProposal],
) -> ChiefBriefing:
    """Synthesize overall track state, active hardware, and unprompted engineering blind spots."""
    wins_count = len(earned.get("proven_wins", []))
    limits_count = len(earned.get("proven_limits", []))

    clean_runs = [
        s for s in track_sessions
        if s.get("best_clean_lap_time_sec") is not None and float(s["best_clean_lap_time_sec"]) > 0
    ]
    pace_progression: str | None = None
    best_lap_sec = chosen_sess.get("best_clean_lap_time_sec")
    best_lap_str = _format_lap_short(best_lap_sec)

    if len(clean_runs) >= 2:
        first_t = float(clean_runs[0]["best_clean_lap_time_sec"])
        fastest_t = min(float(s["best_clean_lap_time_sec"]) for s in clean_runs)
        gain_sec = first_t - fastest_t
        if gain_sec > 0.001:
            pace_progression = (
                f"{_format_lap_short(first_t)} -> {_format_lap_short(fastest_t)} "
                f"(-{gain_sec:.3f}s over {len(clean_runs)} clean runs · {wins_count}W / {limits_count}L)"
            )
        else:
            pace_progression = (
                f"Best {_format_lap_short(fastest_t)} across {len(clean_runs)} clean runs "
                f"· {wins_count}W / {limits_count}L"
            )
    elif len(clean_runs) == 1:
        pace_progression = f"1 clean run on track ({_format_lap_short(clean_runs[0]['best_clean_lap_time_sec'])}) · {wins_count}W / {limits_count}L"

    # Build executive 2-3 sentence situation read
    track_label = str(track_info.get("label") or "Track")
    wot_pct = float(track_info.get("full_throttle_pct") or 0.0)
    if is_new_track:
        s1 = (
            f"Prepping for a new venue ({track_label}, ~{wot_pct:.0f}% WOT) from your closest "
            f"real baseline at {chosen_sess.get('track_display_name')} ({best_lap_str})."
        )
    elif len(clean_runs) >= 2:
        first_t = float(clean_runs[0]["best_clean_lap_time_sec"])
        fastest_t = min(float(s["best_clean_lap_time_sec"]) for s in clean_runs)
        gain_sec = first_t - fastest_t
        if gain_sec > 0.001:
            s1 = (
                f"{track_label} ({wot_pct:.0f}% WOT): you have already carved {gain_sec:.3f}s from your "
                f"{_format_lap_short(first_t)} opener down to {best_lap_str}."
            )
        else:
            s1 = f"{track_label} ({wot_pct:.0f}% WOT): baseline pace sits at {best_lap_str} across {len(clean_runs)} clean runs."
    else:
        s1 = f"{track_label} ({wot_pct:.0f}% WOT): starting from {best_lap_str}."

    static_garage = (chassis_snapshot or {}).get("static_garage") or {}
    if is_nextgen:
        arb_bits: list[str] = []
        if static_garage.get("front_arb_attached") is False:
            arb_bits.append("Front ARB detached")
        elif base_setup.front_arb_blades is not None:
            arb_bits.append(f"Front ARB P{int(round(base_setup.front_arb_blades))}")
        if static_garage.get("rear_arb_attached") is False:
            arb_bits.append("Rear ARB detached")
        elif base_setup.rear_arb_blades is not None:
            arb_bits.append(f"Rear ARB P{int(round(base_setup.rear_arb_blades))}")
        cw_val = static_garage.get("cross_weight_pct")
        cw_txt = f" · Cross Weight {float(cw_val):.1f}%" if cw_val is not None else ""
        hw_str = ", ".join(arb_bits) + cw_txt if arb_bits else f"Cross Weight {float(cw_val or 50.0):.1f}%"
        s2 = f"Hardware read: {hw_str} ({wins_count} proven win(s), {limits_count} limit(s) logged)."
    else:
        s2 = (
            f"Hardware read: Wing {base_setup.rear_wing_deg:g}°, Brake Bias {base_setup.effective_brake_bias_pct:.1f}% "
            f"({wins_count} proven win(s), {limits_count} limit(s) logged)."
        )

    if proposals:
        s3 = f"Next highest-leverage call: {proposals[0].title} ({proposals[0].clicks_summary})."
    elif not has_prof:
        s3 = "All laps and channels are loaded in IBT Reader; click-level physics coaching for this car class is queued next."
    else:
        s3 = "Baseline looks balanced — enter what the car is doing above to run targeted physics tests."

    insights: list[ChiefInsightItem] = []

    # 1. Shock Guide Alert
    shock_analysis = (chassis_snapshot or {}).get("shock_analysis") or {}
    top_recs = shock_analysis.get("top_recommendations") or []
    surf_lbl = str(shock_analysis.get("surface_label") or "")
    if top_recs:
        top_r = top_recs[0]
        is_tiedown = str(top_r.get("status") or "") == "aero_tiedown_intentional"
        insights.append(
            ChiefInsightItem(
                category="shocks",
                severity="info" if is_tiedown else "watch",
                title=f"Shock Guide: {top_r.get('label', 'Damper Check')}",
                detail=str(top_r.get("finding") or ""),
            )
        )
    elif surf_lbl:
        insights.append(
            ChiefInsightItem(
                category="shocks",
                severity="info",
                title=f"Shock Guide ({surf_lbl} surface)",
                detail="All 4 corners sit inside the iRacing Shock Guide LS/HS window with no standout imbalance.",
            )
        )

    # 2. Untested High-Leverage Knobs
    if has_prof:
        lever_keys = (
            ["rf_spring_n_mm", "rr_spring_n_mm", "rf_ls_reb", "lr_ls_comp", "rear_arb_blades"]
            if is_nextgen
            else ["rear_wing_deg", "front_arb_blades", "front_bump_gap_mm", "rear_spring_n_mm"]
        )
        untouched_labels: list[str] = []
        for lk in lever_keys:
            if lk not in specs or getattr(base_setup, lk, None) is None:
                continue
            b = obs_bounds.get(lk)
            if b is None or abs(float(b["max_observed"]) - float(b["min_observed"])) < specs[lk].step * 0.5:
                untouched_labels.append(specs[lk].label)
        if untouched_labels:
            shown = ", ".join(untouched_labels[:3])
            insights.append(
                ChiefInsightItem(
                    category="hardware",
                    severity="opportunity",
                    title="Untested Speed Levers",
                    detail=(
                        f"Across {len(car_sessions)} run(s) in this car, {shown} "
                        f"{'has' if len(untouched_labels[:3]) == 1 else 'have'} never been changed — high-value knobs to explore."
                    ),
                )
            )

    # 3. Platform Clearance & Dynamic Camber Margin
    corners = (chassis_snapshot or {}).get("corners") or []
    valid_min_rhs = [
        (str(c.get("label") or c.get("corner") or "").upper(), float(c["min_rh_mm"]))
        for c in corners
        if c.get("min_rh_mm") is not None
    ]
    rf_corner = next((c for c in corners if c.get("corner") == "rf"), None)
    if valid_min_rhs:
        tight_lbl, tight_mm = min(valid_min_rhs, key=lambda x: x[1])
        rf_cam = rf_corner.get("est_dynamic_camber_deg") if rf_corner else None
        rf_gain = rf_corner.get("camber_gain_at_peak_deg") if rf_corner else None
        cam_txt = (
            f" RF peaks near {float(rf_cam):+.2f}° dynamic camber ({float(rf_gain):+.2f}° gain)."
            if rf_cam is not None and rf_gain is not None
            else ""
        )
        thresh_mm = 9.0 if is_nextgen else 5.0
        rb_txt = " (LR rub-block -12.7 mm applied)" if is_nextgen else ""
        insights.append(
            ChiefInsightItem(
                category="platform",
                severity="watch" if tight_mm < thresh_mm else "info",
                title="Platform Clearance Tight" if tight_mm < thresh_mm else "Platform & Camber Window",
                detail=f"Tightest corner clearance on lap: {tight_lbl} hits {tight_mm:.1f} mm minimum{rb_txt}.{cam_txt}",
            )
        )

    # 4. Weather Shift / Earned Memory Guard
    if weather_aero and weather_aero.get("weather_overridden"):
        dv_kph = float(weather_aero.get("delta_top_speed_kph") or 0.0)
        df_base = float(weather_aero.get("df_total_base_n") or 0.0)
        df_delta = float(weather_aero.get("delta_df_total_n") or 0.0)
        df_pct = (df_delta / max(df_base, 1.0)) * 100.0 if df_base > 0 else 0.0
        if abs(dv_kph) >= 0.25 or abs(df_pct) >= 1.0:
            insights.append(
                ChiefInsightItem(
                    category="weather",
                    severity="watch",
                    title="Forecast Weather Shift",
                    detail=(
                        f"Your weather forecast shifts straight-line speed by {dv_kph:+.1f} km/h "
                        f"and total aero downforce by {df_pct:+.1f}% vs. your logged lap."
                    ),
                )
            )
    if len(insights) < 4 and (wins_count > 0 or limits_count > 0):
        insights.append(
            ChiefInsightItem(
                category="memory",
                severity="info",
                title="Earned Track Guardrails",
                detail=(
                    f"{wins_count} proven win(s) and {limits_count} crossed limit(s) on this track actively "
                    "steer today's proposals away from slower directions."
                ),
            )
        )

    return ChiefBriefing(
        situation_read=" ".join([s1, s2, s3]),
        pace_progression=pace_progression,
        unprompted_insights=insights[:4],
    )


def build_crew_chief_brief(req: CrewBriefRequest, db_path: Any = None) -> dict[str, Any] | None:
    """Think across all earned history, today's weather, and driver feedback to propose next experiments."""
    all_sessions = list_sessions(db_path=db_path)
    car_sessions = sorted(
        [s for s in all_sessions if str(s["car_path"]) == req.car_path],
        key=_session_chronological_key,
    )
    if not car_sessions:
        return None

    trk_sessions = [s for s in car_sessions if str(s["track_name"]) == req.track_name]
    is_new_track = len(trk_sessions) == 0

    # Resolve starting baseline session
    pool = trk_sessions if trk_sessions else car_sessions
    chosen_sess: dict[str, Any]
    if req.starting_strategy == "specific" and req.base_session_id is not None:
        match = next((s for s in pool if int(s["id"]) == req.base_session_id), None)
        chosen_sess = match or pool[-1]
    elif req.starting_strategy == "latest":
        chosen_sess = pool[-1]
    else:
        clean_pool = [s for s in pool if s.get("best_clean_lap_time_sec") is not None]
        chosen_sess = min(clean_pool, key=lambda x: float(x["best_clean_lap_time_sec"])) if clean_pool else pool[-1]

    sid = int(chosen_sess["id"])
    report = build_engineer_report(
        session_id=sid,
        run_mode=req.run_mode,
        db_path=db_path,
    )
    if report is None:
        return None

    adapter = get_car_adapter(car_path=req.car_path, car_id=chosen_sess.get("car_id"))
    has_prof = bool(chosen_sess.get("has_physics_profile", has_dedicated_adapter(req.car_path)))

    # Evaluate Today's Weather, Track Type, Shocks & Full Chassis Snapshot
    laps_with_prof = get_session_laps_with_profiles(sid, db_path=db_path)
    rep_lap = _pick_representative_lap(chosen_sess, laps_with_prof, None)
    base_setup = CanonicalGT3Setup.model_validate(chosen_sess["canonical_setup"])
    base_setup = _apply_live_bias(base_setup, rep_lap)
    base_weather = extract_weather_from_session(chosen_sess)
    cal_info = get_active_calibration(req.car_path, chosen_sess["track_name"], db_path=db_path)

    track_info = classify_track_type(rep_lap.get("binned_profile"), track_length_km=chosen_sess.get("track_length_km"))
    shock_hist = compute_lap_shock_histograms_from_profile(rep_lap.get("binned_profile"))
    shock_analysis = analyze_shocks_with_guide(
        shock_hist,
        base_setup,
        track_type=str(track_info["track_type"]),
        run_mode=req.run_mode,
    )
    chassis_snapshot = compute_nextgen_chassis_snapshot(
        setup=base_setup,
        lap=rep_lap,
        profile=rep_lap.get("binned_profile"),
        priors=adapter.priors,
        track_length_km=chosen_sess.get("track_length_km"),
        sessions=car_sessions,
        shock_analysis=shock_analysis,
    )

    earned = build_earned_memory(
        car_path=req.car_path,
        track_name=chosen_sess["track_name"] if is_new_track else req.track_name,
        adapter=adapter,
        all_sessions=all_sessions,
        run_mode=req.run_mode,
        track_info=track_info,
        db_path=db_path,
    )
    avoid_rules = earned["avoid_rules"]
    avoid_directions = earned.get("avoid_directions", {})
    soft_warnings = earned["soft_warnings"]
    obs_bounds = earned["observed_bounds"]

    weather_sim = run_simulation(
        profile=rep_lap["binned_profile"],
        base_setup=base_setup,
        target_setup=base_setup,
        adapter=adapter,
        calibration_info=cal_info,
        observed_bounds=obs_bounds,
        base_weather=base_weather,
        weather_override=req.weather_override,
    )
    weather_aero = weather_sim.get("aero_forces")

    proposals: list[CrewProposal] = []
    used_keys: set[str] = set()
    specs = {s.key: s for s in adapter.parameter_specs()}

    def _add_proposal(
        *,
        prop_id: str,
        kind: Literal["driver_request", "push_winner", "fix_leak", "explore_frontier", "teach_model"],
        goal_tag: Literal["Qualifying Peak", "Race Long-Run", "Both", "Calibrate Tenths"],
        title: str,
        knob_targets: dict[str, float],
        why_proposing: str,
        suggested_test_run: str,
        boundary_warning: str,
        proof: list[str],
        respect_avoid: bool = True,
    ) -> bool:
        if not has_prof:
            return False
        if respect_avoid:
            for d_tok in _changes_direction(knob_targets, base_setup):
                if d_tok in avoid_directions:
                    return False

        changes_list: list[dict[str, Any]] = []
        summary_bits: list[str] = []
        full_targets = {
            s.key: float(getattr(base_setup, s.key))
            for s in adapter.parameter_specs()
            if getattr(base_setup, s.key) is not None
        }

        for k, raw_to in knob_targets.items():
            if k not in specs:
                continue
            spec = specs[k]
            raw_cur = getattr(base_setup, k)
            if raw_cur is None:
                continue
            cur_val = float(raw_cur)
            snapped = _step_round(raw_to, spec.step, spec.min_val, spec.max_val)
            delta = round(snapped - cur_val, 3)
            if abs(delta) < 1e-6:
                continue
            if respect_avoid and _violates_avoid_rules(k, snapped, avoid_rules):
                return False
            clicks = round(delta / spec.step, 1)
            full_targets[k] = snapped
            used_keys.add(k)
            sign_d = "+" if delta > 0 else ""
            changes_list.append(
                {
                    "key": k,
                    "label": spec.label,
                    "unit": spec.unit,
                    "from_value": cur_val,
                    "to_value": snapped,
                    "delta_value": delta,
                    "delta_clicks": clicks,
                }
            )
            summary_bits.append(f"{spec.label}: {cur_val:g} → {snapped:g} {spec.unit} ({sign_d}{delta:g})")

        if not changes_list:
            return False

        proposals.append(
            CrewProposal(
                id=prop_id,
                priority=len(proposals) + 1,
                kind=kind,
                goal_tag=goal_tag,
                title=title,
                clicks_summary=" • ".join(summary_bits),
                changes=changes_list,
                target_values=full_targets,
                why_proposing=why_proposing,
                suggested_test_run=suggested_test_run,
                boundary_warning=boundary_warning,
                telemetry_proof=proof,
            )
        )
        return True

    # 1. Driver Prompt Response (highest priority when user describes feel or goal)
    parsed = parse_driver_prompt(req.driver_prompt)
    is_nextgen = adapter.priors.discipline == "nascar_nextgen"
    has_braking = float(track_info.get("brake_pct", 10.0)) >= 2.0
    front_arb_ok = base_setup.front_arb_attached is not False
    rear_arb_ok = base_setup.rear_arb_attached is not False
    if parsed["has_prompt"] and has_prof:
        prompt_knobs: dict[str, float] = {}
        why_bits: list[str] = []
        warn_bits: list[str] = []

        if parsed["balance_goal"] == "more_stability":
            if parsed["phase"] == "entry" and has_braking and "effective_brake_bias_pct" in specs:
                prompt_knobs["effective_brake_bias_pct"] = base_setup.effective_brake_bias_pct + 0.5
                why_bits.append("Moves braking stability forward (+0.5% brake bias) so the rear stays calm on turn-in.")
                warn_bits.append("Watch for longer braking distances or front lockups.")
            elif parsed["phase"] == "high_speed" and "rear_wing_deg" in specs:
                prompt_knobs["rear_wing_deg"] = base_setup.rear_wing_deg + 1.0
                why_bits.append("Adds +1° rear wing to plant the rear in fast bends and high-speed sweepers.")
                warn_bits.append("Costs slight straightaway mph.")
            elif is_nextgen and "lf_collar_mm" in specs and "rf_collar_mm" in specs:
                w_targets, w_pred = plan_collar_clicks_for_goal(base_setup, "add_wedge", 1)
                prompt_knobs.update(w_targets)
                why_bits.append(
                    f"Adjusts front collars (+1 mm LF / -1 mm RF) to add Cross Weight (pred {w_pred['cross_weight_pct']:.1f}%) for mid/exit stability."
                )
                if rear_arb_ok and "rear_arb_blades" in specs and base_setup.rear_arb_blades > specs["rear_arb_blades"].min_val:
                    prompt_knobs["rear_arb_blades"] = base_setup.rear_arb_blades - 1.0
                    why_bits.append("Drops Rear ARB 1 position so power-down traction settles without overloading RR.")
                warn_bits.append("Back up if the front starts pushing wide from center to exit.")
            elif rear_arb_ok and "rear_arb_blades" in specs:
                prompt_knobs["rear_arb_blades"] = base_setup.rear_arb_blades - 1.0
                why_bits.append("Softens Rear ARB -1 click to calm mid/exit oversteer and help rear traction.")
                warn_bits.append("Back up if the car starts pushing wide when you get back on throttle.")
        elif parsed["balance_goal"] == "more_rotation":
            if parsed["phase"] == "entry" and has_braking and "effective_brake_bias_pct" in specs:
                prompt_knobs["effective_brake_bias_pct"] = base_setup.effective_brake_bias_pct - 0.5
                why_bits.append("Nudges brake bias -0.5% rearward so the nose rotates cleaner under trail braking.")
                warn_bits.append("Click back forward immediately if the rear steps out on brake hit.")
            elif parsed["phase"] == "high_speed" and is_nextgen and "lf_collar_mm" in specs and "rf_collar_mm" in specs:
                f_targets, f_pred = plan_collar_clicks_for_goal(base_setup, "lower_front", 1)
                prompt_knobs.update(f_targets)
                why_bits.append(
                    f"Raises LF & RF collars +1 mm to lower nose (pred LF {f_pred['lf_rh_mm']:.1f} / RF {f_pred['rf_rh_mm']:.1f} mm) for stronger front aero bite."
                )
                warn_bits.append("Stop if front splitter scrubs or straightaway mph drops.")
            elif parsed["phase"] == "high_speed" and "front_rh_mm" in specs:
                prompt_knobs["front_rh_mm"] = base_setup.front_rh_mm - 1.0
                why_bits.append("Drops front ride height -1 mm to add aero rake and high-speed front bite.")
                warn_bits.append("Stop if the front splitter scrapes below critical clearance.")
            elif is_nextgen and "lf_collar_mm" in specs and "rf_collar_mm" in specs:
                w_targets, w_pred = plan_collar_clicks_for_goal(base_setup, "remove_wedge", 1)
                prompt_knobs.update(w_targets)
                why_bits.append(
                    f"Adjusts front collars (-1 mm LF / +1 mm RF) to take wedge out (pred Cross Weight {w_pred['cross_weight_pct']:.1f}%) so the nose wraps the apex cleanly."
                )
                warn_bits.append("Stop if the rear starts stepping out on throttle pickup off Turn 2/4.")
            elif front_arb_ok and "front_arb_blades" in specs:
                prompt_knobs["front_arb_blades"] = base_setup.front_arb_blades - 1.0
                why_bits.append("Softens Front ARB -1 click so the outside front tire bites harder from center to exit.")
                warn_bits.append("Stop if rear countersteer corrections climb on corner exit.")

        if parsed["aero_goal"] == "more_top_speed":
            if "rear_wing_deg" in specs:
                prompt_knobs["rear_wing_deg"] = base_setup.rear_wing_deg - 1.0
                why_bits.append("Trims rear wing -1° to cut aero drag for higher straight-line mph.")
                warn_bits.append("Stop if fast-sweeper rear stability starts feeling nervous.")
            elif is_nextgen and "lr_collar_mm" in specs and "rr_collar_mm" in specs:
                r_targets, r_pred = plan_collar_clicks_for_goal(base_setup, "lower_rear", 1)
                prompt_knobs.update(r_targets)
                why_bits.append(
                    f"Raises LR & RR collars +1 mm to tuck rear spoiler height (pred RR {r_pred['rr_rh_mm']:.1f} mm, CW {r_pred['cross_weight_pct']:.1f}%) and trim straightaway drag."
                )
                warn_bits.append("Watch rub-block-adjusted LR height so it stays off the asphalt in banking.")
            elif "rear_rh_mm" in specs:
                prompt_knobs["rear_rh_mm"] = base_setup.rear_rh_mm - 1.0
                why_bits.append("Drops rear ride height -1.0 mm to tuck the rear spoiler and cut aero drag for qualifying mph.")
                warn_bits.append("Watch rub-block-adjusted LR height so it stays off the asphalt in banking.")
        elif parsed["aero_goal"] == "more_downforce":
            if "rear_wing_deg" in specs:
                prompt_knobs["rear_wing_deg"] = base_setup.rear_wing_deg + 1.0
                why_bits.append("Adds +1° rear wing for extra high-speed grip (especially into a headwind or heavier car).")
                warn_bits.append("Check straightaway top speed loss.")
            elif is_nextgen and "lr_collar_mm" in specs and "rr_collar_mm" in specs:
                r_targets, r_pred = plan_collar_clicks_for_goal(base_setup, "raise_rear", 1)
                prompt_knobs.update(r_targets)
                why_bits.append(
                    f"Lowers LR & RR collars -1 mm to raise spoiler into cleaner air (pred RR {r_pred['rr_rh_mm']:.1f} mm) for extra rear stability."
                )
                warn_bits.append("Costs slight straightaway mph.")
            elif "rear_rh_mm" in specs:
                prompt_knobs["rear_rh_mm"] = base_setup.rear_rh_mm + 1.0
                why_bits.append("Raises rear height +1.0 mm to stand the spoiler up into cleaner air for extra rear downforce.")
                warn_bits.append("Costs slight straightaway mph.")

        if parsed["platform_issue"] == "curb_bounce":
            if "rear_bump_gap_mm" in specs:
                prompt_knobs["rear_bump_gap_mm"] = base_setup.rear_bump_gap_mm + 4.0
                why_bits.append("Opens Rear Bump Gap +4 mm so the rear stops slapping hard rubber over curbs.")
                warn_bits.append("Check minimum rear ride height on banking/straights afterward.")
            elif "rr_spring_n_mm" in specs and base_setup.rr_spring_n_mm is not None:
                prompt_knobs["rr_spring_n_mm"] = base_setup.rr_spring_n_mm - 17.5
                why_bits.append("Softens Right-Rear spring -17.5 N/mm (-100 lbs/in) so the rear absorbs rough bumps and seams calmly.")
                warn_bits.append("Check RR/LR rub-block minimum clearance in heavy banking.")
        elif parsed["platform_issue"] == "bottoming":
            if "front_bump_gap_mm" in specs:
                prompt_knobs["front_bump_gap_mm"] = base_setup.front_bump_gap_mm - 2.0
                why_bits.append("Tightens Front Bump Gap -2 mm to catch heavy braking dive before splitter bottoming.")
                warn_bits.append("Watch for slight entry push if too tight.")
            elif is_nextgen and "rf_spring_n_mm" in specs and base_setup.rf_spring_n_mm is not None and base_setup.rf_spring_n_mm + 17.5 <= specs["rf_spring_n_mm"].max_val:
                prompt_knobs["rf_spring_n_mm"] = base_setup.rf_spring_n_mm + 17.5
                why_bits.append("Stiffens Right-Front spring +17.5 N/mm (+100 lbs/in) to hold the splitter off the track in compression.")
                warn_bits.append("Watch for slight mid-corner push if front becomes too stiff.")
            elif is_nextgen and "lf_collar_mm" in specs and "rf_collar_mm" in specs:
                f_targets, f_pred = plan_collar_clicks_for_goal(base_setup, "raise_front", 1)
                prompt_knobs.update(f_targets)
                why_bits.append(
                    f"Backs LF & RF collars out -1 mm to raise nose clearance (pred LF {f_pred['lf_rh_mm']:.1f} / RF {f_pred['rf_rh_mm']:.1f} mm) out of heavy asphalt scrub."
                )
                warn_bits.append("Check straightaway mph vs cornering front bite.")

        if parsed["stint_issue"] == "tire_fade":
            if rear_arb_ok and "rear_arb_blades" in specs and "rear_arb_blades" not in prompt_knobs:
                prompt_knobs["rear_arb_blades"] = base_setup.rear_arb_blades - 1.0
            if has_braking and "effective_brake_bias_pct" in specs:
                prompt_knobs.setdefault("effective_brake_bias_pct", base_setup.effective_brake_bias_pct - 0.3)
            why_bits.append("Takes long-run slip off the rear tires while keeping short-run turn-in crisp.")
            warn_bits.append("Verify lap-2 pace doesn't tighten up too much.")

        if prompt_knobs:
            blocked_notes = [
                msg for k, v in prompt_knobs.items()
                if k in specs and (msg := _violates_avoid_rules(k, _step_round(v, specs[k].step, specs[k].min_val, specs[k].max_val), avoid_rules))
            ]
            for d_tok in _changes_direction(prompt_knobs, base_setup):
                if d_tok in avoid_directions:
                    blocked_notes.append(avoid_directions[d_tok])

            if blocked_notes:
                why_bits.append(f"Memory check: {blocked_notes[0]} — showing anyway because you asked directly.")

            _add_proposal(
                prop_id="driver_prompt_response",
                kind="driver_request",
                goal_tag="Qualifying Peak" if req.run_mode == "qualifying" else "Race Long-Run",
                title=f"For What You Felt: \"{parsed['raw'][:64]}\"",
                knob_targets=prompt_knobs,
                why_proposing=" ".join(why_bits),
                suggested_test_run="2-lap Qualifying read" if req.run_mode == "qualifying" else "5–6 lap stint check",
                boundary_warning=" ".join(warn_bits) or "Compare back-to-back in Crew Chief after your next run.",
                proof=[
                    f"Starting from {_format_lap_short(chosen_sess.get('best_clean_lap_time_sec'))} baseline setup.",
                ],
                respect_avoid=False,
            )

    # 2. Proposal #1 (when no prompt): Hill-Climb What's Working until the stopwatch stops improving!
    if has_prof:
        for win in earned.get("winning_frontiers", []):
            if any(p.kind == "push_winner" for p in proposals):
                break
            win_knobs: dict[str, float] = {}
            soft_notes: list[str] = []
            for ch in win.get("changes", []):
                k = str(ch["key"])
                if k not in specs or k in used_keys:
                    continue
                spec = specs[k]
                raw_cur = getattr(base_setup, k)
                if raw_cur is None:
                    continue
                cur_val = float(raw_cur)
                sign = 1.0 if float(ch["delta_value"]) > 0 else -1.0
                step_mag = _hill_climb_step(k, float(ch["delta_value"]), spec.step)
                cand_val = _step_round(cur_val + sign * step_mag, spec.step, spec.min_val, spec.max_val)
                if abs(cand_val - cur_val) < 1e-6:
                    continue
                if _violates_avoid_rules(k, cand_val, avoid_rules):
                    continue
                sw_msg = _soft_warning_for(k, cand_val, soft_warnings)
                if sw_msg:
                    soft_notes.append(sw_msg)
                win_knobs[k] = cand_val
            if win_knobs:
                gain_val = win.get("pace_delta_sec")
                gain_txt = f" gained {abs(float(gain_val)):.3f}s" if gain_val is not None else " improved pace"
                soft_suffix = f" Soft check: {soft_notes[0]}." if soft_notes else ""
                lbl_list = [specs[k].label for k in win_knobs]
                _add_proposal(
                    prop_id=f"push_winner_{'_'.join(win_knobs.keys())}",
                    kind="push_winner",
                    goal_tag="Qualifying Peak" if req.run_mode == "qualifying" else "Race Long-Run",
                    title=f"Keep Pushing What Worked: {' + '.join(lbl_list)}",
                    knob_targets=win_knobs,
                    why_proposing=(
                        f"Your previous move ({win['summary']}) {gain_txt} on the stopwatch. "
                        f"Push 1 more step in that same winning direction to see if more speed is hiding there.{soft_suffix}"
                    ),
                    suggested_test_run="2-lap Qualifying read" if req.run_mode == "qualifying" else "5–6 lap stint check",
                    boundary_warning="If this step loses time on the clock or causes spins/fade, back up one click and lock your current baseline as the peak.",
                    proof=[win["detail"]],
                )

    # 2B. Pivot Proposal when a recent setup direction went slower (e.g. lowering front collars lost speed at Daytona SS)
    if has_prof and is_nextgen and "lower_front" in avoid_directions:
        pivot_targets, pivot_pred = plan_collar_clicks_for_goal(base_setup, "raise_front", 1)
        if not any(k in used_keys for k in pivot_targets):
            _add_proposal(
                prop_id="pivot_raise_front_collars",
                kind="explore_frontier",
                goal_tag="Qualifying Peak" if req.run_mode == "qualifying" else "Both",
                title="Pivot Test: Lower LF/RF Collars -1 mm (Raise Front Out of Scrub)",
                knob_targets=pivot_targets,
                why_proposing=(
                    f"Lowering the front previously lost time ({avoid_directions['lower_front']}). "
                    f"Test the opposite direction (-1 mm LF & RF collars -> pred LF {pivot_pred['lf_rh_mm']:.1f} / RF {pivot_pred['rf_rh_mm']:.1f} mm, "
                    f"CW {pivot_pred['cross_weight_pct']:.1f}%) to check whether relieving nose asphalt drag gains mph."
                ),
                suggested_test_run="2 flying laps to compare straightaway mph & lap time",
                boundary_warning="If going higher also slows the car down, keep your current collar baseline as the sweet spot.",
                proof=[f"Earned memory blocked lowering front: {avoid_directions['lower_front']}."],
            )

    # 3. Telemetry Speed Leaks & Boundary Exploration from Find Speed (filtered by hard avoid_rules & avoid_directions!)
    for exp in report.experiments:
        if len(proposals) >= 3:
            break
        if any(ch["key"] in used_keys for ch in exp.changes):
            continue
        violated = any(
            _violates_avoid_rules(ch["key"], float(ch["to_value"]), avoid_rules)
            for ch in exp.changes
        )
        exp_tmap = {ch["key"]: float(ch["to_value"]) for ch in exp.changes}
        if not violated:
            violated = any(d in avoid_directions for d in _changes_direction(exp_tmap, base_setup))
        if violated:
            continue
        is_untested_env = exp.envelope_note is not None
        kind: Literal["driver_request", "push_winner", "fix_leak", "explore_frontier", "teach_model"] = (
            "fix_leak" if exp.kind == "fix_leak" else "explore_frontier"
        )
        why_txt = exp.why_faster + (f" {exp.envelope_note}" if is_untested_env else "")
        for ch in exp.changes:
            used_keys.add(ch["key"])
        proposals.append(
            CrewProposal(
                id=exp.id,
                priority=len(proposals) + 1,
                kind=kind,
                goal_tag=exp.goal_tag,
                title=exp.title,
                clicks_summary=exp.clicks_summary,
                changes=exp.changes,
                target_values=exp.target_values,
                why_proposing=why_txt,
                suggested_test_run=(
                    "2 flying laps to test peak speed"
                    if req.run_mode == "qualifying" or kind == "explore_frontier"
                    else "6+ green laps to verify pace & tire temp"
                ),
                boundary_warning=exp.boundary_warning,
                telemetry_proof=exp.telemetry_proof,
            )
        )

    # 4. Proactive "Help Tenths Learn" Request when a major knob has zero variation in SQLite history
    if has_prof and len(proposals) < 4:
        teach_candidates: list[tuple[str, float, str]] = []
        if is_nextgen:
            if "rf_ls_reb" in specs and base_setup.rf_ls_reb is not None:
                cur_reb = base_setup.rf_ls_reb
                teach_candidates.append(("rf_ls_reb", 1.0 if cur_reb < 10.0 else -1.0, "front shock aero tie-down & weight-transfer control"))
            if front_arb_ok and "front_arb_blades" in specs:
                teach_candidates.append(("front_arb_blades", -1.0 if base_setup.front_arb_blades > specs["front_arb_blades"].min_val else 1.0, "front roll-stiffness & corner turn-in response"))
            if "rf_spring_n_mm" in specs and base_setup.rf_spring_n_mm is not None:
                teach_candidates.append(("rf_spring_n_mm", 17.5 if base_setup.rf_spring_n_mm + 17.5 <= specs["rf_spring_n_mm"].max_val else -17.5, "right-front nose compression & aero platform"))
            if "rr_spring_n_mm" in specs and base_setup.rr_spring_n_mm is not None:
                teach_candidates.append(("rr_spring_n_mm", 17.5 if base_setup.rr_spring_n_mm + 17.5 <= specs["rr_spring_n_mm"].max_val else -17.5, "right-rear banking support & exit squat"))
        else:
            if "rear_wing_deg" in specs:
                teach_candidates.append(("rear_wing_deg", -1.0 if base_setup.rear_wing_deg > specs["rear_wing_deg"].min_val else 1.0, "aero drag & top-speed sensitivity"))
            if "front_arb_blades" in specs:
                teach_candidates.append(("front_arb_blades", -1.0 if base_setup.front_arb_blades > specs["front_arb_blades"].min_val else 1.0, "front roll-stiffness & corner turn-in response"))
            if "front_bump_gap_mm" in specs:
                teach_candidates.append(("front_bump_gap_mm", -1.0 if base_setup.front_bump_gap_mm > 4.0 else 2.0, "braking dive & splitter compression curve"))
            if "rear_spring_n_mm" in specs:
                teach_candidates.append(("rear_spring_n_mm", 5.0 if base_setup.rear_spring_n_mm + 5.0 <= specs["rear_spring_n_mm"].max_val else -5.0, "rear squat & high-speed aero platform"))
        for k, delta_step, what_it_teaches in teach_candidates:
            if k in used_keys or k not in specs:
                continue
            b = obs_bounds.get(k)
            if b is None or abs(float(b["max_observed"]) - float(b["min_observed"])) < specs[k].step * 0.5:
                spec = specs[k]
                raw_cur = getattr(base_setup, k)
                if raw_cur is None:
                    continue
                cur_val = float(raw_cur)
                target_val = cur_val + delta_step
                added = _add_proposal(
                    prop_id=f"teach_rsi_{k}",
                    kind="teach_model",
                    goal_tag="Calibrate Tenths",
                    title=f"Explore {spec.label} to Calibrate {what_it_teaches.title()}",
                    knob_targets={k: target_val},
                    why_proposing=(
                        f"Across all {len(car_sessions)} run(s) in this car, {spec.label} has stayed at {cur_val:g} {spec.unit}. "
                        f"Testing 1 step here teaches Tenths iRacing's real {what_it_teaches} automatically."
                    ),
                    suggested_test_run="Just 2 clean flying laps (then exit car so Tenths absorbs it)",
                    boundary_warning="Even if this test is 0.05s slower, Tenths permanently learns the true slope and locks it in memory.",
                    proof=[
                        f"Observed {spec.label} range so far: {cur_val:g}–{cur_val:g} {spec.unit}.",
                    ],
                )
                if added:
                    break

    _enrich_proposals_with_forward_plan(proposals, specs, base_setup, chosen_sess)
    chief_briefing = _build_forward_chief_briefing(
        chosen_sess=chosen_sess,
        track_sessions=trk_sessions,
        car_sessions=car_sessions,
        track_info=track_info,
        is_nextgen=is_nextgen,
        is_new_track=is_new_track,
        has_prof=has_prof,
        base_setup=base_setup,
        specs=specs,
        obs_bounds=obs_bounds,
        chassis_snapshot=chassis_snapshot,
        earned=earned,
        weather_aero=weather_aero,
        proposals=proposals,
    )

    # Build a crisp Crew Chief headline
    if not has_prof:
        headline = (
            f"Loaded {chosen_sess['car_name']} @ {chosen_sess['track_display_name']}. "
            "All runs are absorbed into IBT Reader automatically; dedicated physics coaching for this car class isn't wired yet."
        )
    elif proposals and proposals[0].kind == "driver_request":
        headline = f"Dialed in for your feedback: {proposals[0].clicks_summary}."
    elif proposals and proposals[0].kind == "push_winner":
        headline = f"That direction gained time — keep pushing: {proposals[0].clicks_summary}."
    elif is_new_track:
        headline = (
            f"New track prep using your closest real baseline ({chosen_sess['track_display_name']}, {_format_lap_short(chosen_sess.get('best_clean_lap_time_sec'))}) — "
            f"first run goal: {proposals[0].title if proposals else 'baseline shakedown'}."
        )
    elif proposals:
        headline = (
            f"Starting from {_format_lap_short(chosen_sess.get('best_clean_lap_time_sec'))} setup ({track_info['label']}) — "
            f"I want you to test: {proposals[0].clicks_summary}."
        )
    else:
        headline = f"Baseline {_format_lap_short(chosen_sess.get('best_clean_lap_time_sec'))} ready — enter what you feel below to iterate."

    return {
        "car_path": req.car_path,
        "car_name": chosen_sess["car_name"],
        "track_name": req.track_name,
        "track_display_name": chosen_sess["track_display_name"] if not is_new_track else req.track_name,
        "is_new_track": is_new_track,
        "has_physics_profile": has_prof,
        "run_mode": req.run_mode,
        "starting_session": {
            "session_id": sid,
            "date_label": _format_session_date_label(str(chosen_sess["file_name"]), str(chosen_sess.get("imported_at") or "")),
            "setup_name": chosen_sess.get("setup_name"),
            "best_lap_number": rep_lap["lap_number"],
            "best_lap_time_sec": chosen_sess.get("best_clean_lap_time_sec"),
            "fuel_avg_l": rep_lap.get("fuel_avg_l"),
            "track_temp_c": chosen_sess.get("track_temp_c"),
        },
        "headline_brief": headline,
        "chief_briefing": chief_briefing.model_dump(),
        "proposals": [p.model_dump() for p in proposals],
        "weather_impact": weather_aero,
        "stint_analysis": report.stint_analysis.model_dump(),
        "chassis_snapshot": chassis_snapshot,
        "earned_memory": earned,
        "baseline_setup": base_setup.model_dump(),
        "parameter_specs": [s.model_dump() for s in adapter.parameter_specs()],
    }
