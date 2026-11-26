"""Phase 4 Race Engineer: Telemetry health scorecard, Setup-vs-Driver debrief, click advisor, and cross-track memory."""

from __future__ import annotations

import math
import re
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, Field

from app.cars import CanonicalGT3Setup, CarPhysicalPriors, CarProfileAdapter, get_car_adapter
from app.db import (
    get_active_calibration,
    get_lap_with_profile,
    get_observed_setup_bounds,
    get_session,
    get_session_laps,
    get_session_laps_with_profiles,
    list_sessions,
    list_track_profiles,
    upsert_track_profile,
)
from app.physics.corners import CornerImpactItem
from app.physics.mechanical_balance import compute_baseline_understeer_deg, segment_corner_phases
from app.physics.simulator import run_simulation

_FILENAME_TS_RE = re.compile(r"(\d{4}-\d{2}-\d{2})\s+(\d{2}-\d{2}-\d{2})")
_FLOAT_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")

CheckStatus = Literal["optimized", "watch", "action"]
RunMode = Literal["qualifying", "race"]


class StintLapPoint(BaseModel):
    """Per-lap stint pace and balance tracking point across clean flying laps."""

    stint_lap_index: int
    lap_number: int
    duration_sec: float
    fuel_avg_l: float | None = None
    fuel_adjusted_sec: float
    mean_us_deg: float
    countersteer_bins: int
    steer_activity_deg_s: float


class StintAnalysis(BaseModel):
    """Short-run vs. long-run pace drop-off and balance drift analysis."""

    clean_lap_count: int
    run_classification: Literal["short_run", "medium_stint", "long_stint"]
    pace_trend_label: str
    pace_delta_early_vs_late_sec: float | None = None
    balance_drift_label: str
    balance_drift_us_deg: float | None = None
    countersteer_drift_bins: float | None = None
    short_vs_long_summary: str
    tire_snapshot_summary: str
    laps: list[StintLapPoint] = Field(default_factory=list)


class SpeedExperiment(BaseModel):
    """Boundary-pushing or leak-fixing next setup experiment for the driver."""

    id: str
    priority: int
    kind: Literal["fix_leak", "push_boundary"]
    goal_tag: Literal["Qualifying Peak", "Race Long-Run", "Both"]
    title: str
    clicks_summary: str
    changes: list[dict[str, Any]]
    target_values: dict[str, float]
    why_faster: str
    boundary_warning: str
    telemetry_proof: list[str]
    envelope_note: str | None = None


class HealthCheckItem(BaseModel):
    """Single telemetry health audit card comparing actual lap behavior to target envelope."""

    key: str
    title: str
    status: CheckStatus
    headline: str
    metric_value: str
    target_range: str
    explanation: str
    evidence: list[str] = Field(default_factory=list)
    affected_corners: list[str] = Field(default_factory=list)


class SetupRecommendation(BaseModel):
    """Actionable setup click recommendation backed by telemetry evidence."""

    id: str
    priority: int
    title: str
    clicks_summary: str
    changes: list[dict[str, Any]]
    target_values: dict[str, float]
    why_plain_english: str
    telemetry_proof: list[str]
    expected_tradeoff: str


class CornerDiagnosticItem(BaseModel):
    """Corner-level telemetry audit plus optional comparison deltas vs a previous run."""

    corner_number: int
    label: str
    short_label: str
    direction: Literal["Left", "Right", "Chicane"]
    speed_class: Literal["Slow", "Medium", "Fast"]
    start_pct: float
    end_pct: float
    min_speed_kph: float
    base_us_deg: float
    rear_bump_stop_pct: float
    min_splitter_mm: float
    countersteer_bins: int
    steer_activity_deg_s: float
    dt_delta_sec: float | None = None
    min_speed_delta_kph: float | None = None
    exit_speed_delta_kph: float | None = None
    us_delta_deg: float | None = None
    countersteer_delta: int | None = None
    rear_bs_delta_pct: float | None = None
    steer_activity_delta: float | None = None
    braking_start_delta_pct: float | None = None
    abs_delta_pct: float | None = None


class SessionDebrief(BaseModel):
    """Setup-vs-Driver A/B breakdown comparing the active session to a prior run."""

    compare_session_id: int
    compare_file_name: str
    compare_lap_number: int
    active_lap_time_sec: float
    compare_lap_time_sec: float
    lap_time_delta_sec: float
    fuel_delta_l: float | None = None
    fuel_adjusted_delta_sec: float | None = None
    track_temp_delta_c: float | None = None
    v1_setup_changes: list[dict[str, Any]]
    v2_context_changes: list[dict[str, Any]]
    setup_vs_driver_verdict: str
    what_improved: list[str]
    side_effects: list[str]
    corner_comparisons: list[CornerDiagnosticItem]


class TrackFingerprintSummary(BaseModel):
    """Telemetry demand profile classifying a track's speed, braking, and bump character."""

    track_name: str
    track_display_name: str
    track_length_km: float | None = None
    track_archetype: str
    metrics: dict[str, float]


class TrackMatchItem(BaseModel):
    """Saved car+track baseline ranked by similarity to the active circuit."""

    track_name: str
    track_display_name: str
    track_archetype: str
    similarity_pct: float
    best_lap_time_sec: float | None = None
    session_count: int
    transfers_well: list[str]
    re_tune_on_arrival: list[str]
    best_setup_snapshot: dict[str, Any]


class TargetArchetypeOption(BaseModel):
    """Built-in track style template showing what setup knowledge transfers next week."""

    id: str
    label: str
    description: str
    similarity_to_current_pct: float
    transfers_directly: list[str]
    re_tune_on_arrival: list[str]


class TrackTransferMemory(BaseModel):
    """Cross-session Car-Global RSI memory and Cross-Track Transfer planner."""

    car_path: str
    car_name: str
    current_fingerprint: TrackFingerprintSummary
    car_global_calibration: dict[str, Any]
    learned_global_lessons: list[str]
    observed_bounds: dict[str, Any]
    saved_track_matches: list[TrackMatchItem]
    selected_target_archetype: str
    target_archetype_options: list[TargetArchetypeOption]


class EngineerReportResponse(BaseModel):
    """Full Find Speed coaching payload (Qualifying vs Race experiments, stint analysis, debrief, and track memory)."""

    run_mode: RunMode = "race"
    has_physics_profile: bool = True
    session: dict[str, Any]
    selected_lap: dict[str, Any]
    spin_incident_laps: list[int]
    headline_verdict: str
    calibration: dict[str, Any]
    stint_analysis: StintAnalysis
    experiments: list[SpeedExperiment] = Field(default_factory=list)
    health_checks: list[HealthCheckItem]
    recommendations: list[SetupRecommendation]
    combined_target_values: dict[str, float]
    debrief: SessionDebrief | None = None
    available_compare_sessions: list[dict[str, Any]]
    corners: list[CornerDiagnosticItem]
    transfer_memory: TrackTransferMemory


_TARGET_ARCHETYPES: tuple[dict[str, Any], ...] = (
    {
        "id": "high_speed_oval",
        "label": "High-Speed Oval / 1.5-Mile Tri-Oval (e.g. Kansas / Kentucky)",
        "description": "Sustained high lateral G on banking with minimal heavy braking; aero platform & right-side tire load rule the lap.",
        "reference_metrics": {
            "max_speed_kph": 285.0,
            "mean_speed_kph": 255.0,
            "full_throttle_pct": 85.0,
            "heavy_braking_pct": 0.5,
            "high_speed_corner_pct": 55.0,
            "slow_corner_pct": 0.0,
            "curb_bump_severity": 10.0,
        },
        "transfers_directly": [
            "How your vehicle responds per click (Car-Global RSI multipliers for pitch, bump-stop stiffness, and aero shift).",
            "Keeping right-rear / banking platform off the floor without slapping bump stops abruptly mid-corner.",
            "Using front-vs-rear spring split to hold nose attitude stable on long high-G throttle runs.",
        ],
        "re_tune_on_arrival": [
            "Left-vs-right cross-weight, asymmetric spring/camber splits, and right-side bump gaps for banking progression (e.g., Kansas progressive vs Kentucky flat-ish T1-2).",
            "Remove road-course brake bias & slow-hairpin ARB compromises.",
            "Re-check right-front / right-rear hot tire temp spread after a 10-lap green run.",
        ],
    },
    {
        "id": "high_speed_roval",
        "label": "High-Speed Roval / Banking (e.g. Daytona / Charlotte Roval)",
        "description": "280+ km/h banked straights paired with hard threshold braking zones and curb-heavy chicanes.",
        "reference_metrics": {
            "max_speed_kph": 281.0,
            "mean_speed_kph": 212.0,
            "full_throttle_pct": 81.0,
            "heavy_braking_pct": 10.0,
            "high_speed_corner_pct": 35.0,
            "slow_corner_pct": 10.0,
            "curb_bump_severity": 25.0,
        },
        "transfers_directly": [
            "Full aerodynamic platform targets (wing angle, banking floor margin, and front braking splitter clearance).",
            "Rear bump-gap window (enough support for banking, enough free travel for chicane curbs).",
            "Spring balance that kills throttle nose-lift while letting slow infield turns rotate cleanly.",
        ],
        "re_tune_on_arrival": [
            "Adjust front bump gap 1–2 mm for the hardest braking zone bump profile at the new track.",
            "Fine-tune ARBs 1 click either way for infield-to-chicane priority.",
        ],
    },
    {
        "id": "fast_road",
        "label": "Fast Flowing Road Course (e.g. Watkins Glen / Road America)",
        "description": "High-speed sweepers, moderate braking zones, and sustained aero load without steep oval banking.",
        "reference_metrics": {
            "max_speed_kph": 265.0,
            "mean_speed_kph": 182.0,
            "full_throttle_pct": 66.0,
            "heavy_braking_pct": 12.0,
            "high_speed_corner_pct": 24.0,
            "slow_corner_pct": 14.0,
            "curb_bump_severity": 22.0,
        },
        "transfers_directly": [
            "Your calibrated pitch/roll sensitivities (Car-Global RSI) and preferred front/rear spring balance.",
            "Entry stability target (zero braking countersteer snaps) and exit anti-squat control.",
        ],
        "re_tune_on_arrival": [
            "Expect less banking compression—often +1–2° wing and slightly softer bump gaps work better without banking bottoming.",
            "Focus on high-speed aero balance rather than extreme top-speed trim.",
        ],
    },
    {
        "id": "technical_road",
        "label": "Technical / Heavy-Braking Circuit (e.g. Sebring / Long Beach)",
        "description": "Heavy braking zones, slow hairpins, and rough bumps/curbs where mechanical grip beats top speed.",
        "reference_metrics": {
            "max_speed_kph": 242.0,
            "mean_speed_kph": 142.0,
            "full_throttle_pct": 48.0,
            "heavy_braking_pct": 20.0,
            "high_speed_corner_pct": 10.0,
            "slow_corner_pct": 28.0,
            "curb_bump_severity": 32.0,
        },
        "transfers_directly": [
            "Mechanical balance habits: front/rear spring split for rotation, ARB balance, and brake bias confidence.",
            "Bumpy chicane curb rules (avoid over-tight rear bump gaps that skip over kerbs).",
        ],
        "re_tune_on_arrival": [
            "Move up in rear wing angle (+2 to +4°) — top speed matters far less than cornering & braking grip.",
            "Open bump gaps and soften springs slightly if bumps/kerbs overwhelm the tire contact patch.",
        ],
    },
)


def _session_chronological_key(session: dict[str, Any]) -> tuple[str, str, int]:
    """Order sessions chronologically even if user imported older .ibt files later."""
    match = _FILENAME_TS_RE.search(str(session.get("file_name") or ""))
    if match:
        return (f"{match.group(1)} {match.group(2)}", str(session.get("imported_at") or ""), int(session["id"]))
    return ("", str(session.get("imported_at") or ""), int(session["id"]))


def _pick_representative_lap(session: dict[str, Any], laps: list[dict[str, Any]], lap_number: int | None) -> dict[str, Any]:
    if lap_number is not None:
        for lap in laps:
            if lap["lap_number"] == lap_number:
                return lap
    best_num = session.get("best_clean_lap_number")
    if best_num is not None:
        for lap in laps:
            if lap["lap_number"] == best_num:
                return lap
    clean = [l for l in laps if l["is_clean"]]
    return clean[0] if clean else laps[0]


def _pick_fuel_matched_clean_lap(active_lap: dict[str, Any], candidate_laps: list[dict[str, Any]]) -> dict[str, Any]:
    clean = [l for l in candidate_laps if l["is_clean"]] or candidate_laps
    min_dur = min(float(l["duration_sec"]) for l in clean)
    representative = [l for l in clean if float(l["duration_sec"]) <= min_dur + 0.75] or clean
    target_fuel = active_lap.get("fuel_avg_l")
    best_lap = representative[0]
    best_score = float("inf")
    for lap in representative:
        f_val = lap.get("fuel_avg_l")
        f_diff = abs(f_val - target_fuel) if (f_val is not None and target_fuel is not None) else 0.0
        score = f_diff + 0.05 * float(lap["duration_sec"])
        if score < best_score:
            best_score = score
            best_lap = lap
    return best_lap


def _apply_live_bias(setup: CanonicalGT3Setup, lap: dict[str, Any]) -> CanonicalGT3Setup:
    updated = setup.model_copy(deep=True)
    live_bias = lap.get("live_brake_bias_pct")
    if live_bias is not None and live_bias > 0:
        updated.effective_brake_bias_pct = round(float(live_bias), 2)
        updated.brake_bias_source = "live_telemetry"
        updated.brake_bias_override_delta_pct = round(updated.effective_brake_bias_pct - updated.yaml_brake_bias_pct, 2)
    return updated


def _get_shock_comp_mm(
    profile: dict[str, list[float]],
    setup: CanonicalGT3Setup,
    priors: CarPhysicalPriors,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, bool]:
    """Return dynamic shock compression in mm (direct channel when stored, else ride-height fallback)."""
    direct_keys = ("lf_shock_comp_mm", "rf_shock_comp_mm", "lr_shock_comp_mm", "rr_shock_comp_mm")
    if all(k in profile for k in direct_keys):
        return (
            np.asarray(profile["lf_shock_comp_mm"], dtype=np.float64),
            np.asarray(profile["rf_shock_comp_mm"], dtype=np.float64),
            np.asarray(profile["lr_shock_comp_mm"], dtype=np.float64),
            np.asarray(profile["rr_shock_comp_mm"], dtype=np.float64),
            True,
        )
    lf_rh = np.asarray(profile["lf_rh_mm"], dtype=np.float64)
    rf_rh = np.asarray(profile["rf_rh_mm"], dtype=np.float64)
    lr_rh = np.asarray(profile["lr_rh_mm"], dtype=np.float64)
    rr_rh = np.asarray(profile["rr_rh_mm"], dtype=np.float64)
    return (
        np.maximum(0.0, (setup.lf_rh_mm - lf_rh) * priors.front_motion_ratio),
        np.maximum(0.0, (setup.rf_rh_mm - rf_rh) * priors.front_motion_ratio),
        np.maximum(0.0, (setup.lr_rh_mm - lr_rh) * priors.rear_motion_ratio),
        np.maximum(0.0, (setup.rr_rh_mm - rr_rh) * priors.rear_motion_ratio),
        False,
    )


def _get_elapsed_sec(profile: dict[str, list[float]], duration_sec: float) -> np.ndarray:
    """Return bin-by-bin cumulative elapsed lap time in seconds (exact when stored, else speed integral)."""
    if "elapsed_sec" in profile and len(profile["elapsed_sec"]) == len(profile["speed_mps"]):
        return np.asarray(profile["elapsed_sec"], dtype=np.float64)
    spd = np.maximum(np.asarray(profile["speed_mps"], dtype=np.float64), 3.0)
    raw_dt = 1.0 / spd
    cum = np.concatenate([[0.0], np.cumsum(raw_dt[:-1])])
    total = float(cum[-1]) if cum.size > 0 else 1.0
    if total > 0:
        cum *= float(duration_sec) / total
    return cum


def _compute_countersteer_mask(profile: dict[str, list[float]]) -> np.ndarray:
    spd = np.asarray(profile["speed_mps"], dtype=np.float64)
    yr = np.asarray(profile["yaw_rate_rad_s"], dtype=np.float64)
    st = np.asarray(profile["steer_rad"], dtype=np.float64)
    return (spd > 15.0) & (np.abs(yr) > 0.08) & (np.abs(st) > 0.03) & (np.sign(st) != np.sign(yr))


def _compute_steer_activity_deg_s(profile: dict[str, list[float]], duration_sec: float) -> np.ndarray:
    st_deg = np.degrees(np.asarray(profile["steer_rad"], dtype=np.float64))
    elapsed = _get_elapsed_sec(profile, duration_sec)
    dt = np.gradient(elapsed)
    dt_safe = np.where(np.abs(dt) > 1e-4, dt, max(duration_sec / max(len(st_deg), 1), 1e-3))
    dst = np.gradient(st_deg)
    return np.abs(dst / dt_safe)


def _parse_float_list(raw: Any) -> list[float]:
    if not raw:
        return []
    return [float(x) for x in _FLOAT_RE.findall(str(raw))]


def _parse_tire_snapshot(raw_car_setup: dict[str, Any]) -> dict[str, Any]:
    ta = raw_car_setup.get("TiresAero") or {}
    corners = ("LeftFront", "RightFront", "LeftRear", "RightRear")
    temps_by_corner: dict[str, float] = {}
    tread_min_by_corner: dict[str, float] = {}
    pressures_by_corner: dict[str, float] = {}
    for c in corners:
        block = ta.get(c) or {}
        if not isinstance(block, dict):
            continue
        t_vals = _parse_float_list(block.get("LastTempsOMI") or block.get("LastTempsIMO"))
        if t_vals:
            temps_by_corner[c] = round(float(np.mean(t_vals)), 1)
        tr_vals = _parse_float_list(block.get("TreadRemaining"))
        if tr_vals:
            tread_min_by_corner[c] = round(float(min(tr_vals)), 1)
        p_vals = _parse_float_list(block.get("LastHotPressure"))
        if p_vals:
            pressures_by_corner[c] = round(float(p_vals[0]), 1)
    return {
        "temps": temps_by_corner,
        "tread_min": tread_min_by_corner,
        "pressures": pressures_by_corner,
    }


def compute_track_fingerprint(profile: dict[str, list[float]], track_length_km: float | None = None) -> dict[str, float]:
    """Compute telemetry track demand vector (speeds, throttle/braking shares, cornering, bumps)."""
    spd_mps = np.asarray(profile["speed_mps"], dtype=np.float64)
    spd_kph = spd_mps * 3.6
    thr = np.asarray(profile["throttle"], dtype=np.float64)
    brk = np.asarray(profile["brake"], dtype=np.float64)
    ay = np.asarray(profile["lat_accel_mps2"], dtype=np.float64)
    f_rh = 0.5 * (np.asarray(profile["lf_rh_mm"], dtype=np.float64) + np.asarray(profile["rf_rh_mm"], dtype=np.float64))
    r_rh = 0.5 * (np.asarray(profile["lr_rh_mm"], dtype=np.float64) + np.asarray(profile["rr_rh_mm"], dtype=np.float64))

    bump_diff = np.abs(np.diff(f_rh)) + np.abs(np.diff(r_rh)) if f_rh.size > 2 else np.array([0.0])

    return {
        "max_speed_kph": round(float(np.max(spd_kph)), 1) if spd_kph.size else 0.0,
        "mean_speed_kph": round(float(np.mean(spd_kph)), 1) if spd_kph.size else 0.0,
        "full_throttle_pct": round(float(np.mean(thr > 0.90) * 100.0), 1) if thr.size else 0.0,
        "heavy_braking_pct": round(float(np.mean(brk > 0.25) * 100.0), 1) if brk.size else 0.0,
        "high_speed_corner_pct": round(float(np.mean((spd_mps > 50.0) & (np.abs(ay) > 6.0)) * 100.0), 1) if spd_mps.size else 0.0,
        "slow_corner_pct": round(float(np.mean((spd_mps < 36.0) & (np.abs(ay) > 5.0)) * 100.0), 1) if spd_mps.size else 0.0,
        "peak_lat_g": round(float(np.max(np.abs(ay)) / 9.80665), 2) if ay.size else 0.0,
        "curb_bump_severity": round(float(np.percentile(bump_diff, 98)), 1),
        "track_length_km": round(float(track_length_km), 3) if track_length_km is not None else 0.0,
    }


def classify_track_archetype(metrics: dict[str, float]) -> str:
    """Classify a track from its telemetry demand vector into a transferable racing archetype."""
    if metrics.get("heavy_braking_pct", 0.0) < 2.5 and metrics.get("full_throttle_pct", 0.0) >= 65.0:
        return "High-Speed Oval / Tri-Oval"
    if metrics.get("max_speed_kph", 0.0) >= 265.0 and metrics.get("high_speed_corner_pct", 0.0) >= 12.0 and metrics.get("heavy_braking_pct", 0.0) >= 4.0:
        return "High-Speed Roval / Banking"
    if metrics.get("mean_speed_kph", 0.0) >= 165.0:
        return "Fast Flowing Road Course"
    return "Technical / Heavy-Braking Circuit"


def _compute_fingerprint_similarity(m1: dict[str, float], m2: dict[str, float]) -> float:
    """Compute bounded 0–100% track similarity from normalized demand differences."""
    scales = (
        ("max_speed_kph", 80.0, 1.0),
        ("mean_speed_kph", 110.0, 1.4),
        ("full_throttle_pct", 45.0, 1.1),
        ("heavy_braking_pct", 22.0, 1.5),
        ("high_speed_corner_pct", 45.0, 1.2),
        ("slow_corner_pct", 30.0, 1.1),
        ("curb_bump_severity", 30.0, 0.8),
    )
    weighted_sq = 0.0
    total_w = 0.0
    for key, scale, weight in scales:
        v1 = float(m1.get(key, 0.0))
        v2 = float(m2.get(key, 0.0))
        diff = min(1.5, abs(v1 - v2) / scale)
        weighted_sq += weight * (diff ** 2)
        total_w += weight
    rms = math.sqrt(weighted_sq / max(total_w, 1e-6))
    return round(max(5.0, min(99.0, 100.0 * math.exp(-1.45 * rms))), 1)


def refresh_track_profile_for_session(session_id: int, db_path: Any = None) -> dict[str, Any] | None:
    """Compute or update persistent Track Fingerprint + best setup snapshot for session's car+track."""
    sess = get_session(session_id, db_path=db_path)
    if sess is None:
        return None
    car_path = sess["car_path"]
    track_name = sess["track_name"]

    same_track_sessions = [
        s for s in list_sessions(db_path=db_path)
        if s["car_path"] == car_path and s["track_name"] == track_name
    ]
    if not same_track_sessions:
        return None

    def _best_sort_key(s: dict[str, Any]) -> tuple[int, float, int]:
        bt = s.get("best_clean_lap_time_sec")
        return (0 if bt is not None else 1, float(bt) if bt is not None else 9999.0, -int(s["id"]))

    best_sess = min(same_track_sessions, key=_best_sort_key)
    laps = get_session_laps(best_sess["id"], db_path=db_path)
    if not laps:
        return None
    rep_lap = _pick_representative_lap(best_sess, laps, None)
    lap_with_prof = get_lap_with_profile(best_sess["id"], rep_lap["lap_number"], db_path=db_path)
    if lap_with_prof is None:
        return None

    metrics = compute_track_fingerprint(lap_with_prof["binned_profile"], best_sess.get("track_length_km"))
    archetype = classify_track_archetype(metrics)

    best_setup = CanonicalGT3Setup.model_validate(best_sess["canonical_setup"])
    best_setup = _apply_live_bias(best_setup, rep_lap)
    snapshot = {
        "setup_name": best_setup.setup_name,
        "rear_wing_deg": best_setup.rear_wing_deg,
        "front_rh_mm": best_setup.front_rh_mm,
        "rear_rh_mm": best_setup.rear_rh_mm,
        "front_spring_n_mm": best_setup.front_spring_n_mm,
        "rear_spring_n_mm": best_setup.rear_spring_n_mm,
        "front_bump_gap_mm": best_setup.front_bump_gap_mm,
        "rear_bump_gap_mm": best_setup.rear_bump_gap_mm,
        "front_arb_blades": best_setup.front_arb_blades,
        "rear_arb_blades": best_setup.rear_arb_blades,
        "effective_brake_bias_pct": best_setup.effective_brake_bias_pct,
        "diff_preload_nm": best_setup.diff_preload_nm,
    }

    return upsert_track_profile(
        car_path=car_path,
        track_name=track_name,
        track_display_name=best_sess["track_display_name"],
        track_length_km=best_sess.get("track_length_km"),
        track_archetype=archetype,
        best_session_id=int(best_sess["id"]),
        best_lap_time_sec=best_sess.get("best_clean_lap_time_sec"),
        session_count=len(same_track_sessions),
        fingerprint=metrics,
        best_setup=snapshot,
        db_path=db_path,
    )


def _sync_missing_track_profiles(car_path: str, db_path: Any = None) -> list[dict[str, Any]]:
    existing = {tp["track_name"]: tp for tp in list_track_profiles(car_path=car_path, db_path=db_path)}
    car_sessions = [s for s in list_sessions(db_path=db_path) if s["car_path"] == car_path]
    track_counts: dict[str, int] = {}
    first_session_by_track: dict[str, int] = {}
    for s in car_sessions:
        tn = s["track_name"]
        track_counts[tn] = track_counts.get(tn, 0) + 1
        first_session_by_track.setdefault(tn, int(s["id"]))
    for tn, same_count in track_counts.items():
        if tn not in existing or int(existing[tn].get("session_count", 0)) != same_count:
            refresh_track_profile_for_session(first_session_by_track[tn], db_path=db_path)
    return list_track_profiles(car_path=car_path, db_path=db_path)


def _step_round(val: float, spec_step: float, lo: float, hi: float) -> float:
    clamped = max(lo, min(hi, val))
    snapped = round(clamped / spec_step) * spec_step
    return round(max(lo, min(hi, snapped)), 3)


def _build_health_checks(
    *,
    session: dict[str, Any],
    selected_lap: dict[str, Any],
    all_laps_with_prof: list[dict[str, Any]],
    setup: CanonicalGT3Setup,
    adapter: CarProfileAdapter,
    corners: list[CornerDiagnosticItem],
    profile: dict[str, list[float]],
    spin_laps: list[int],
) -> tuple[list[HealthCheckItem], dict[str, Any]]:
    priors = adapter.priors
    spd = np.asarray(profile["speed_mps"], dtype=np.float64)
    thr = np.asarray(profile["throttle"], dtype=np.float64)
    ax = np.asarray(profile["long_accel_mps2"], dtype=np.float64)

    lf_rh = np.asarray(profile["lf_rh_mm"], dtype=np.float64)
    rf_rh = np.asarray(profile["rf_rh_mm"], dtype=np.float64)
    lr_rh = np.asarray(profile["lr_rh_mm"], dtype=np.float64)
    rr_rh = np.asarray(profile["rr_rh_mm"], dtype=np.float64)
    cf_rh = np.asarray(profile["cfsr_rh_mm"], dtype=np.float64)
    front_rh = 0.5 * (lf_rh + rf_rh)
    rear_rh = 0.5 * (lr_rh + rr_rh)
    rake = rear_rh - front_rh

    lf_comp, rf_comp, lr_comp, rr_comp, has_direct_shock = _get_shock_comp_mm(profile, setup, priors)
    rear_bs_mask = (lr_comp >= setup.rear_bump_gap_mm) | (rr_comp >= setup.rear_bump_gap_mm)
    front_bs_mask = (lf_comp >= setup.front_bump_gap_mm) | (rf_comp >= setup.front_bump_gap_mm)
    full_rear_bs_pct = round(float(np.mean(rear_bs_mask) * 100.0), 1)
    full_front_bs_pct = round(float(np.mean(front_bs_mask) * 100.0), 1)

    checks: list[HealthCheckItem] = []

    # 1. High-Speed / Banking Floor Clearance
    hs_mask = spd >= 65.0
    if int(np.sum(hs_mask)) < 20 and spd.size > 0:
        hs_mask = spd >= float(np.percentile(spd, 80))
    hs_min_rr = float(np.min(rr_rh[hs_mask])) if np.any(hs_mask) else float(np.min(rr_rh))
    hs_min_lr = float(np.min(lr_rh[hs_mask])) if np.any(hs_mask) else float(np.min(lr_rh))
    hs_bottom_pct = float(np.mean(np.minimum(lr_rh[hs_mask], rr_rh[hs_mask]) <= 0.0) * 100.0) if np.any(hs_mask) else 0.0
    hs_rake = float(np.mean(rake[hs_mask])) if np.any(hs_mask) else float(np.mean(rake))
    raw_bot_pct = float(selected_lap.get("bottoming_pct") or 0.0)
    raw_min_rr = float(selected_lap["min_rr_mm"]) if selected_lap.get("min_rr_mm") is not None else hs_min_rr
    effective_hs_min_rr = min(hs_min_rr, raw_min_rr) if hs_min_rr < 2.0 else hs_min_rr

    if hs_bottom_pct > 0.05 or effective_hs_min_rr <= 0.5 or (raw_bot_pct > 0.05 and hs_min_rr < 2.5):
        c1_status: CheckStatus = "action"
        c1_head = "Rear floor is kissing or scraping the track at high speed"
    elif hs_min_rr < 2.0:
        c1_status = "watch"
        c1_head = "High-speed rear clearance is tight—keep an eye on fuel/bump sensitivity"
    else:
        c1_status = "optimized"
        c1_head = "High-speed / banking floor has clean clearance—leave rear support alone"

    checks.append(
        HealthCheckItem(
            key="banking_floor",
            title="High-Speed / Banking Floor Clearance",
            status=c1_status,
            headline=c1_head,
            metric_value=f"Min RR +{hs_min_rr:.1f} mm • HS Bottoming {max(hs_bottom_pct, 0.0):.2f}%",
            target_range="Min RR >= +2.0 mm, 0.0% HS bottoming",
            explanation=(
                "High-speed downforce and banking compression pull the rear toward the asphalt. "
                "When the floor hits 0 mm, airflow stalls and makes the rear unpredictable."
            ),
            evidence=[
                f"High-speed (>234 km/h) minimum ride height: RR {hs_min_rr:.2f} mm, LR {hs_min_lr:.2f} mm.",
                f"High-speed aero rake averages {hs_rake:+.2f} mm (rear minus front).",
                f"Full-lap raw 60Hz bottoming: {raw_bot_pct:.2f}% (min RR anywhere on lap: {raw_min_rr:.2f} mm).",
            ],
        )
    )

    # 2. Front Splitter Margin (active lap + all clean flying laps in session)
    moving = spd > 15.0
    active_min_split = float(np.min(cf_rh[moving])) if np.any(moving) else float(np.min(cf_rh))
    clean_min_split = active_min_split
    worst_clean_lap_num = int(selected_lap["lap_number"])
    worst_clean_pct = float(np.argmin(np.where(moving, cf_rh, 999.0)) / 10.0) if np.any(moving) else 0.0

    for lrow in all_laps_with_prof:
        if not lrow["is_clean"]:
            continue
        raw_cf = lrow.get("min_cfsr_mm")
        prof = lrow["binned_profile"]
        l_spd = np.asarray(prof["speed_mps"], dtype=np.float64)
        l_cf = np.asarray(prof["cfsr_rh_mm"], dtype=np.float64)
        l_mov = l_spd > 15.0
        l_bin_min = float(np.min(l_cf[l_mov])) if np.any(l_mov) else active_min_split
        # Avoid counting 1-lap anomalous curb strikes only when min_cfsr < -5 mm with big duration loss
        cand = l_bin_min
        if raw_cf is not None and float(raw_cf) > -5.0:
            cand = min(cand, float(raw_cf))
        if cand < clean_min_split:
            clean_min_split = cand
            worst_clean_lap_num = int(lrow["lap_number"])
            worst_clean_pct = float(np.argmin(np.where(l_mov, l_cf, 999.0)) / 10.0) if np.any(l_mov) else 0.0

    splitter_corners = [c.short_label for c in corners if c.min_splitter_mm < 3.0]
    if clean_min_split < 1.5:
        c2_status: CheckStatus = "action"
        c2_head = "Front splitter is grazing the asphalt under heavy braking/apex load"
    elif clean_min_split < 3.0:
        c2_status = "watch"
        c2_head = "Front splitter margin is getting tight (<3 mm)"
    else:
        c2_status = "optimized"
        c2_head = "Front splitter stays safely clear under braking"

    checks.append(
        HealthCheckItem(
            key="splitter_margin",
            title="Braking & Apex Front Splitter Margin",
            status=c2_status,
            headline=c2_head,
            metric_value=f"Min Splitter {clean_min_split:.2f} mm (Lap {worst_clean_lap_num})",
            target_range="Min CFSR >= +2.5 mm across all clean flying laps",
            explanation=(
                "Soft front springs plus a wide Front Bump Rubber Gap let the nose dive deep on the brakes. "
                "Below ~2 mm, the front splitter risks bottoming and stalling front downforce mid-turn-in."
            ),
            evidence=[
                f"Active Lap {selected_lap['lap_number']} min binned splitter height: {active_min_split:.2f} mm.",
                f"Tightest clean flying lap in session: Lap {worst_clean_lap_num} hit {clean_min_split:.2f} mm near {worst_clean_pct:.0f}% lap dist.",
                f"Current front setup: {setup.front_spring_n_mm:.0f} N/mm springs with {setup.front_bump_gap_mm:.0f} mm bump rubber gap.",
            ],
            affected_corners=splitter_corners,
        )
    )

    # 3. Rear Bump-Stop Usage & Curb Compliance
    non_bank_corners = [c for c in corners if c.speed_class in ("Slow", "Medium") or c.min_speed_kph < 175.0]
    worst_corner_bs = max(non_bank_corners, key=lambda c: c.rear_bump_stop_pct) if non_bank_corners else None
    max_corner_bs = worst_corner_bs.rear_bump_stop_pct if worst_corner_bs else full_rear_bs_pct
    heavy_bs_corners = [c.short_label for c in non_bank_corners if c.rear_bump_stop_pct >= 12.0]

    if max_corner_bs >= 22.0 or full_rear_bs_pct >= 42.0:
        c3_status: CheckStatus = "action"
        c3_head = "Rear is slamming onto the bump stops in corners/chicanes"
    elif max_corner_bs >= 12.0 or full_rear_bs_pct >= 36.0:
        c3_status = "watch"
        c3_head = "Moderate rear bump-stop contact over corner/curb compressions"
    else:
        c3_status = "optimized"
        c3_head = "Rear suspension stays off the bump stops through chicanes & curbs"

    bs_source_note = "direct 60Hz shock deflection" if has_direct_shock else "ride-height compression estimate"
    checks.append(
        HealthCheckItem(
            key="bump_stop_compliance",
            title="Bump-Stop Usage & Curb Compliance",
            status=c3_status,
            headline=c3_head,
            metric_value=f"Corner Peak Rear BS {max_corner_bs:.1f}% • Full Lap {full_rear_bs_pct:.1f}%",
            target_range="Slow/Medium corners < 12% rear bump-stop contact",
            explanation=(
                "Too small a Rear Bump Rubber Gap forces the rear axle onto rock-hard rubber stops over curbs "
                "and chicanes, making the back end hop and forcing extra steering corrections."
            ),
            evidence=[
                f"Rear Bump Rubber Gap = {setup.rear_bump_gap_mm:.0f} mm (measured via {bs_source_note}).",
                (
                    f"Highest non-banking rear bump-stop usage: {worst_corner_bs.label} ({worst_corner_bs.rear_bump_stop_pct:.1f}%)."
                    if worst_corner_bs
                    else f"Full-lap rear bump-stop duty cycle: {full_rear_bs_pct:.1f}%."
                ),
                f"Full-lap duty cycle: Front {full_front_bs_pct:.1f}% | Rear {full_rear_bs_pct:.1f}%.",
            ],
            affected_corners=heavy_bs_corners,
        )
    )

    # 4. Corner-Exit Pitch (Rear Squat & Front Lift Under Throttle)
    exit_mask = (thr > 0.85) & (ax > 1.8) & (spd >= 22.0) & (spd <= 56.0)
    if np.any(exit_mask):
        exit_rake = float(np.mean(rake[exit_mask]))
        exit_front = float(np.mean(front_rh[exit_mask]))
        exit_rear = float(np.mean(rear_rh[exit_mask]))
        rear_squat = float(setup.rear_rh_mm - exit_rear)
    else:
        exit_rake = float(np.mean(rake))
        exit_front = float(np.mean(front_rh))
        exit_rear = float(np.mean(rear_rh))
        rear_squat = 0.0

    if exit_rake < -9.5 and rear_squat > 12.2:
        c4_status: CheckStatus = "watch" if exit_rake >= -11.0 else "action"
        c4_head = "Rear squats under throttle, letting the nose lift on corner exits"
    else:
        c4_status = "optimized"
        c4_head = "Exit pitch & front aero stay planted when getting back on throttle"

    checks.append(
        HealthCheckItem(
            key="exit_pitch",
            title="Corner-Exit Pitch (Squat vs. Nose Lift)",
            status=c4_status,
            headline=c4_head,
            metric_value=f"Exit Rake {exit_rake:+.1f} mm • Squat {rear_squat:.1f} mm",
            target_range="Exit rake >= -9.5 mm under full throttle",
            explanation=(
                "Soft rear springs squat under power, tipping the nose upward (more negative rake), bleeding off "
                "front downforce and pushing wide at corner exit."
            ),
            evidence=[
                f"Full-throttle acceleration (80–200 km/h): avg Front {exit_front:.1f} mm, Rear {exit_rear:.1f} mm.",
                f"Dynamic exit rake: {exit_rake:+.2f} mm (Rear springs {setup.rear_spring_n_mm:.0f} N/mm).",
            ],
        )
    )

    # 5. Slow / Medium Corner Mechanical Balance
    slow_med = [c for c in corners if c.min_speed_kph < 175.0]
    mean_us = float(np.mean([c.base_us_deg for c in slow_med])) if slow_med else 0.0
    push_corners = [c.short_label for c in slow_med if c.base_us_deg >= 0.18]
    loose_corners = [c.short_label for c in slow_med if c.base_us_deg <= -0.10]

    if mean_us >= 0.20:
        c5_status: CheckStatus = "action"
        c5_head = "Front end is pushing (understeer) through slow/medium turns"
    elif mean_us <= -0.10:
        c5_status = "action"
        c5_head = "Car is over-rotating toward oversteer in slow/medium corners"
    elif mean_us > 0.15 or mean_us < -0.06:
        c5_status = "watch"
        c5_head = "Corner balance is slightly off neutral in slower bends"
    else:
        c5_status = "optimized"
        c5_head = "Slow/medium corner balance is right in the neutral rotation window"

    checks.append(
        HealthCheckItem(
            key="corner_balance",
            title="Slow/Medium Corner Balance (Push vs. Rotation)",
            status=c5_status,
            headline=c5_head,
            metric_value=f"Avg Understeer {mean_us:+.2f}°",
            target_range="-0.06° to +0.15° (dead neutral)",
            explanation=(
                "Positive understeer angle means extra wheel lock is needed compared to what the chassis turns; "
                "negative means the rear is rotating ahead of the front."
            ),
            evidence=[
                f"Mean kinematic understeer across {len(slow_med)} slow/medium corners: {mean_us:+.3f}°.",
                f"Active mechanical hardware: Springs F/R {setup.front_spring_n_mm:.0f}/{setup.rear_spring_n_mm:.0f} N/mm, ARBs {setup.front_arb_blades:.0f}/{setup.rear_arb_blades:.0f}.",
            ],
            affected_corners=push_corners + loose_corners,
        )
    )

    # 6. Rear Stability, Countersteer & Spin Risk
    cs_mask = _compute_countersteer_mask(profile)
    active_cs_bins = int(np.sum(cs_mask))
    max_clean_cs_bins = active_cs_bins
    worst_cs_lap = int(selected_lap["lap_number"])
    for lrow in all_laps_with_prof:
        if not lrow["is_clean"]:
            continue
        c_cnt = int(np.sum(_compute_countersteer_mask(lrow["binned_profile"])))
        if c_cnt > max_clean_cs_bins:
            max_clean_cs_bins = c_cnt
            worst_cs_lap = int(lrow["lap_number"])

    cs_corners = [c.short_label for c in corners if c.countersteer_bins >= 2]
    if len(spin_laps) >= 1 or active_cs_bins >= 10 or max_clean_cs_bins >= 7:
        c6_status: CheckStatus = "action"
        c6_head = "Tail-happy on edge—countersteer saves and spin risk detected"
    elif active_cs_bins >= 5 or max_clean_cs_bins >= 5:
        c6_status = "watch"
        c6_head = "Mild rear slip corrections appearing—watch rear stability over a stint"
    else:
        c6_status = "optimized"
        c6_head = "Rear axle stays planted with minimal countersteer needed"

    checks.append(
        HealthCheckItem(
            key="rear_stability",
            title="Rear Stability, Countersteer & Spin Risk",
            status=c6_status,
            headline=c6_head,
            metric_value=f"{len(spin_laps)} spin/abort lap(s) • {max_clean_cs_bins} peak CS bins",
            target_range="0 spin laps and < 5 countersteer bins per clean lap",
            explanation=(
                "Counts steering-against-yaw corrections on flying laps plus off-track/spin incidents in the stint. "
                "Too much rear spring/ARB/rotation bias makes the car snap even if a single hero lap looks fast."
            ),
            evidence=[
                f"Active Lap {selected_lap['lap_number']}: {active_cs_bins} countersteer bins (~{active_cs_bins * selected_lap['duration_sec'] / 1000.0:.2f}s of opposite lock).",
                f"Highest countersteer on a clean lap: Lap {worst_cs_lap} with {max_clean_cs_bins} bins.",
                (
                    f"Session spin / aborted incident laps detected: Laps {', '.join(str(x) for x in spin_laps)}."
                    if spin_laps
                    else "Zero full spins or mid-lap aborts in this recording."
                ),
            ],
            affected_corners=cs_corners,
        )
    )

    # 7. Tire Temps & Tread Balance (Pit-Stop / Last Snapshot)
    raw_setup = session.get("raw_car_setup") or {}
    tires = _parse_tire_snapshot(raw_setup)
    temps = tires["temps"]
    tread = tires["tread_min"]
    max_temp = max(temps.values()) if temps else 0.0

    if max_temp < 50.0:
        c7_status: CheckStatus = "watch"
        c7_head = "Cold starting tire snapshot—run a pit cycle to capture hot temps & wear"
        c7_metric = f"Cold Snapshot ({max_temp:.0f}°C)" if temps else "Unavailable"
        c7_ev = ["iRacing saves hot LastTemps/TreadRemaining into the .ibt header when you pit or return to garage."]
    else:
        rf_t = temps.get("RightFront", 0.0)
        rr_t = temps.get("RightRear", 0.0)
        lf_t = temps.get("LeftFront", 0.0)
        lr_t = temps.get("LeftRear", 0.0)
        rf_w = tread.get("RightFront", 100.0)
        rr_w = tread.get("RightRear", 100.0)
        lf_w = tread.get("LeftFront", 100.0)
        lr_w = tread.get("LeftRear", 100.0)
        rear_vs_front_wear = min(lf_w, rf_w) - min(lr_w, rr_w)
        rr_heat_near_rf = rr_t - rf_t  # positive or near zero means RR working as hard/harder than loaded front!
        rear_minus_front_t = (0.5 * (lr_t + rr_t)) - (0.5 * (lf_t + rf_t))

        if rear_vs_front_wear >= 4.0 or rear_minus_front_t >= 5.0:
            c7_status = "action"
            c7_head = "Rear tires are overheating/wearing noticeably faster than fronts"
        elif rear_vs_front_wear >= 2.5 or rr_heat_near_rf >= -2.0:
            c7_status = "watch"
            c7_head = "Right-rear tire is running hot / wearing faster than front"
        else:
            c7_status = "optimized"
            c7_head = "Front and rear tire heat & tread wear look balanced"
        c7_metric = f"RF/RR {rf_t:.0f}°C/{rr_t:.0f}°C • Min Tread {min(lf_w, rf_w):.0f}%F / {min(lr_w, rr_w):.0f}%R"
        c7_ev = [
            f"Avg temps: LF {lf_t:.1f}°C, RF {rf_t:.1f}°C, LR {lr_t:.1f}°C, RR {rr_t:.1f}°C.",
            f"Lowest tread remaining: LF {lf_w:.0f}%, RF {rf_w:.0f}%, LR {lr_w:.0f}%, RR {rr_w:.0f}%.",
        ]

    checks.append(
        HealthCheckItem(
            key="tire_balance",
            title="Tire Heat & Tread Balance (Snapshot)",
            status=c7_status,
            headline=c7_head,
            metric_value=c7_metric,
            target_range="Rear wear within 2% of front; RR cooler than RF",
            explanation="Excessive rear slip heats the outside rear tire and eats tread first, costing late-stint grip.",
            evidence=c7_ev,
        )
    )

    diag_flags = {
        "hs_min_rr": hs_min_rr,
        "hs_bottom_pct": hs_bottom_pct,
        "clean_min_split": clean_min_split,
        "max_corner_bs": max_corner_bs,
        "full_rear_bs_pct": full_rear_bs_pct,
        "exit_rake": exit_rake,
        "rear_squat": rear_squat,
        "mean_us": mean_us,
        "active_cs_bins": active_cs_bins,
        "max_clean_cs_bins": max_clean_cs_bins,
        "spin_lap_count": len(spin_laps),
        "has_direct_shock": has_direct_shock,
        "tires": tires,
    }
    return checks, diag_flags


def _build_recommendations(
    *,
    setup: CanonicalGT3Setup,
    adapter: CarProfileAdapter,
    checks: list[HealthCheckItem],
    flags: dict[str, Any],
) -> tuple[list[SetupRecommendation], dict[str, float]]:
    specs = {s.key: s for s in adapter.parameter_specs()}
    by_key = {c.key: c for c in checks}
    recs: list[SetupRecommendation] = []
    combined_overrides: dict[str, float] = {}

    def _make_rec(
        rec_id: str,
        priority: int,
        title: str,
        knob_targets: dict[str, float],
        why: str,
        proof: list[str],
        tradeoff: str,
    ) -> SetupRecommendation | None:
        changes_list: list[dict[str, Any]] = []
        summary_bits: list[str] = []
        full_targets = {s.key: float(getattr(setup, s.key)) for s in adapter.parameter_specs()}

        for k, raw_to in knob_targets.items():
            if k not in specs:
                continue
            spec = specs[k]
            cur_val = float(getattr(setup, k))
            snapped = _step_round(raw_to, spec.step, spec.min_val, spec.max_val)
            delta = round(snapped - cur_val, 3)
            if abs(delta) < 1e-6:
                continue
            clicks = round(delta / spec.step, 1)
            full_targets[k] = snapped
            combined_overrides[k] = snapped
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
            return None
        return SetupRecommendation(
            id=rec_id,
            priority=priority,
            title=title,
            clicks_summary=" • ".join(summary_bits),
            changes=changes_list,
            target_values=full_targets,
            why_plain_english=why,
            telemetry_proof=proof,
            expected_tradeoff=tradeoff,
        )

    prio = 1

    # Priority 1A: High-Speed / Banking Bottoming (when not already fighting over-tight bump stops)
    if by_key["banking_floor"].status == "action" and by_key["bump_stop_compliance"].status != "action":
        new_gap = setup.rear_bump_gap_mm - 5.0 if setup.rear_bump_gap_mm >= 24.0 else setup.rear_bump_gap_mm - 3.0
        rec = _make_rec(
            "cure_banking_bottoming",
            prio,
            "Support the Rear Floor on High-Speed Banking",
            {"rear_bump_gap_mm": new_gap},
            "Tighten Rear Bump Rubber Gap so high-speed downforce catches the rear slightly earlier before RR hits 0 mm.",
            by_key["banking_floor"].evidence[:2],
            "Going too tight (below ~19 mm) will cause bouncing over chicane curbs.",
        )
        if rec:
            recs.append(rec)
            prio += 1

    # Priority 1B: Over-tight Rear Bump Stops slamming on curbs/chicanes
    if by_key["bump_stop_compliance"].status == "action":
        # Open partway back toward 19-20 mm so curbs clear while keeping banking off 0 mm
        delta_open = 5.0 if setup.rear_bump_gap_mm <= 16.0 else 4.0
        rec = _make_rec(
            "open_rear_bump_gap",
            prio,
            "Free Up Rear Bump Travel Over Chicanes & Curbs",
            {"rear_bump_gap_mm": setup.rear_bump_gap_mm + delta_open},
            "Your rear bump rubbers are engaging too aggressively inside corners/curbs. Opening the gap lets the rear absorb kerbs calmly.",
            by_key["bump_stop_compliance"].evidence[:2],
            "Watches banking floor margin (+5 mm opens clearance back down slightly, so monitor RR min height).",
        )
        if rec:
            recs.append(rec)
            prio += 1

    # Priority 2: Front Splitter Clearance Under Heavy Braking
    if by_key["splitter_margin"].status in ("action", "watch"):
        if setup.front_bump_gap_mm >= 6.0:
            step_tight = 2.0 if by_key["splitter_margin"].status == "action" else 1.0
            rec = _make_rec(
                "protect_front_splitter",
                prio,
                "Protect the Front Splitter Under Heavy Braking",
                {"front_bump_gap_mm": setup.front_bump_gap_mm - step_tight},
                "Closing Front Bump Rubber Gap catches heavy braking nose-dive a bit earlier without taking away your soft front springs in slow corners.",
                by_key["splitter_margin"].evidence[:2],
                "Adds slight entry stability and prevents aero stall below 2 mm.",
            )
        else:
            rec = _make_rec(
                "protect_front_splitter_rh",
                prio,
                "Add Braking Splitter Clearance",
                {"front_rh_mm": setup.front_rh_mm + 1.0},
                "Front bump gap is already tight (<=5 mm), so +1 mm static front height preserves nose clearance.",
                by_key["splitter_margin"].evidence[:2],
                "Slightly shifts static aero balance rearward.",
            )
        if rec:
            recs.append(rec)
            prio += 1

    # Priority 3: Rear Stability / Countersteer / Spins
    if by_key["rear_stability"].status == "action":
        target_map: dict[str, float] = {}
        if setup.rear_arb_blades > specs["rear_arb_blades"].min_val:
            target_map["rear_arb_blades"] = setup.rear_arb_blades - 1.0
        elif setup.effective_brake_bias_pct + 0.5 <= specs["effective_brake_bias_pct"].max_val:
            target_map["effective_brake_bias_pct"] = setup.effective_brake_bias_pct + 0.5
        rec = _make_rec(
            "calm_rear_snap",
            prio,
            "Calm the Tail & Cut Spin Risk Without Losing Exit Pitch",
            target_map,
            (
                "Keep your pitch/horseshoe spring improvements intact and soften Rear ARB 1 click to stop abrupt rear snaps, "
                "lower countersteer saves, and cool the right-rear tire."
            ),
            by_key["rear_stability"].evidence[:3],
            "Slightly less oversteer snap on entry/exit; keeps mid-corner mechanical grip high.",
        )
        if rec:
            recs.append(rec)
            prio += 1

    # Priority 4: Slow/Medium Corner Push OR Corner-Exit Squat (when tail is calm)
    if by_key["corner_balance"].status == "action" and by_key["rear_stability"].status != "action":
        if flags["mean_us"] >= 0.20 and setup.front_arb_blades > specs["front_arb_blades"].min_val:
            rec = _make_rec(
                "cure_slow_push",
                prio,
                "Unlock Front Grip in Slow/Medium Turns",
                {"front_arb_blades": setup.front_arb_blades - 1.0},
                "Softening Front ARB 1 click lets the outside front tire bite better at apex without lowering your braking ride heights.",
                by_key["corner_balance"].evidence[:2],
                "Shifts mid/exit balance gently toward rotation (oversteer).",
            )
            if rec:
                recs.append(rec)
                prio += 1
        elif flags["mean_us"] <= -0.10 and setup.front_arb_blades < specs["front_arb_blades"].max_val:
            rec = _make_rec(
                "calm_over_rotation",
                prio,
                "Stabilize Over-Rotation With Front ARB",
                {"front_arb_blades": setup.front_arb_blades + 1.0},
                "Stepping Front ARB +1 click calms nervous turn-in without hurting braking compliance.",
                by_key["corner_balance"].evidence[:2],
                "Slightly steadier front turn-in response.",
            )
            if rec:
                recs.append(rec)
                prio += 1

    if by_key["exit_pitch"].status in ("watch", "action") and setup.rear_spring_n_mm < 190.0:
        rec = _make_rec(
            "control_exit_squat",
            prio,
            "Stop Rear Squat & Nose-Lift on Corner Exit",
            {"rear_spring_n_mm": setup.rear_spring_n_mm + 15.0},
            "Stiffening the rear springs holds the rear platform up under full throttle, keeping the front nose down cleanly.",
            by_key["exit_pitch"].evidence,
            "Increases rear stiffness slightly on exits—watch rear ARB/rotation balance.",
        )
        if rec:
            recs.append(rec)
            prio += 1

    combined_full = {s.key: float(getattr(setup, s.key)) for s in adapter.parameter_specs()}
    combined_full.update(combined_overrides)
    return recs, combined_full


def _build_stint_analysis(
    *,
    all_laps_with_prof: list[dict[str, Any]],
    priors: CarPhysicalPriors,
    tires: dict[str, Any],
    run_mode: RunMode,
) -> StintAnalysis:
    """Measure lap-by-lap fuel-adjusted pace drop-off and balance drift across clean flying laps."""
    clean_laps = [l for l in all_laps_with_prof if l["is_clean"]]
    points: list[StintLapPoint] = []
    base_fuel = clean_laps[0].get("fuel_avg_l") if clean_laps else None

    for idx_c, lap in enumerate(clean_laps, start=1):
        prof = lap["binned_profile"]
        dur = float(lap["duration_sec"])
        f_val = lap.get("fuel_avg_l")
        if base_fuel is not None and f_val is not None:
            fuel_adj = round(dur + (float(base_fuel) - float(f_val)) * 0.025, 4)
        else:
            fuel_adj = round(dur, 4)

        turn_mask = segment_corner_phases(prof)["turning"]
        us_arr = compute_baseline_understeer_deg(prof, priors, turn_mask)
        spd = np.asarray(prof["speed_mps"], dtype=np.float64)
        active_slow_med = turn_mask & (spd < 48.6)
        mean_us = float(np.mean(us_arr[active_slow_med])) if np.any(active_slow_med) else (float(np.mean(us_arr[turn_mask])) if np.any(turn_mask) else 0.0)
        cs_cnt = int(np.sum(_compute_countersteer_mask(prof)))
        s_act = float(np.mean(_compute_steer_activity_deg_s(prof, dur)[turn_mask])) if np.any(turn_mask) else 0.0

        points.append(
            StintLapPoint(
                stint_lap_index=idx_c,
                lap_number=int(lap["lap_number"]),
                duration_sec=round(dur, 4),
                fuel_avg_l=f_val,
                fuel_adjusted_sec=fuel_adj,
                mean_us_deg=round(mean_us, 3),
                countersteer_bins=cs_cnt,
                steer_activity_deg_s=round(s_act, 1),
            )
        )

    temps = tires.get("temps") or {}
    tread = tires.get("tread_min") or {}
    max_t = max(temps.values()) if temps else 0.0
    if max_t >= 50.0:
        rf_t = temps.get("RightFront", 0.0)
        rr_t = temps.get("RightRear", 0.0)
        f_tr = min(tread.get("LeftFront", 100.0), tread.get("RightFront", 100.0))
        r_tr = min(tread.get("LeftRear", 100.0), tread.get("RightRear", 100.0))
        tire_summary = f"Pit Snapshot: RF/RR {rf_t:.0f}°C/{rr_t:.0f}°C • Tread {f_tr:.0f}%F / {r_tr:.0f}%R"
    else:
        tire_summary = "Cold starting snapshot — pit in after a run so iRacing logs hot tire temps & wear."

    n_clean = len(points)
    if n_clean <= 2:
        run_class: Literal["short_run", "medium_stint", "long_stint"] = "short_run"
        pace_label = "Short 2-Lap Qualifying Read" if n_clean == 2 else ("Single Flying Lap" if n_clean == 1 else "No Clean Flying Laps")
        bal_label = "Need 3+ clean laps to measure stint balance drift"
        if run_mode == "qualifying":
            summary = (
                f"{n_clean} clean flying lap(s) — ideal window for Qualifying peak pace. "
                "Push aero trim, platform, and turn-in rotation to the limit."
            )
        else:
            summary = (
                f"{n_clean} clean flying lap(s) recorded — shows your short-run speed, "
                "but run 6+ consecutive green laps to measure true long-run tire fade."
            )
        return StintAnalysis(
            clean_lap_count=n_clean,
            run_classification=run_class,
            pace_trend_label=pace_label,
            balance_drift_label=bal_label,
            short_vs_long_summary=summary,
            tire_snapshot_summary=tire_summary,
            laps=points,
        )

    run_class = "long_stint" if n_clean >= 6 else "medium_stint"
    split = max(1, n_clean // 3)
    early = points[:split]
    late = points[-split:]
    pace_delta = round(float(np.mean([p.fuel_adjusted_sec for p in late]) - np.mean([p.fuel_adjusted_sec for p in early])), 3)
    us_drift = round(float(np.mean([p.mean_us_deg for p in late]) - np.mean([p.mean_us_deg for p in early])), 3)
    cs_drift = round(float(np.mean([p.countersteer_bins for p in late]) - np.mean([p.countersteer_bins for p in early])), 1)

    if pace_delta <= -0.10:
        pace_label = f"Improving into stint ({pace_delta:+.2f}s fuel-adj)"
    elif pace_delta < 0.15:
        pace_label = f"Holding strong pace ({pace_delta:+.2f}s fuel-adj)"
    else:
        pace_label = f"Fading late in stint ({pace_delta:+.2f}s fuel-adj)"

    if us_drift >= 0.06:
        bal_label = f"Building push late ({us_drift:+.2f}° understeer — fronts working hardest)"
    elif cs_drift >= 2.0 or us_drift <= -0.06:
        bal_label = f"Getting looser late ({cs_drift:+.1f} countersteer bins — rears heating up)"
    else:
        bal_label = "Balance staying steady from early to late laps"

    if run_mode == "qualifying":
        best_pt = min(points, key=lambda p: p.duration_sec)
        summary = (
            f"Best flyer was Lap {best_pt.lap_number} (stint lap #{best_pt.stint_lap_index}). "
            "Qualifying mode focuses on peak 2-lap grip and straight-line speed rather than late-stint wear."
        )
    else:
        if pace_delta >= 0.15:
            summary = (
                f"Fuel-adjusted pace faded {pace_delta:+.2f}s over {n_clean} clean laps ({bal_label.lower()}). "
                "Protect the overworked axle so lap-15 pace holds up without giving up short-run turn-in."
            )
        else:
            summary = (
                f"Solid {n_clean}-lap run holding {pace_delta:+.2f}s fuel-adjusted pace. "
                "You have stability margin to push for extra short-run speed while watching late-stint tire heat."
            )

    return StintAnalysis(
        clean_lap_count=n_clean,
        run_classification=run_class,
        pace_trend_label=pace_label,
        pace_delta_early_vs_late_sec=pace_delta,
        balance_drift_label=bal_label,
        balance_drift_us_deg=us_drift,
        countersteer_drift_bins=cs_drift,
        short_vs_long_summary=summary,
        tire_snapshot_summary=tire_summary,
        laps=points,
    )


def _envelope_hint_for_changes(
    changes: list[dict[str, Any]],
    observed_bounds: dict[str, dict[str, Any]],
) -> str | None:
    """Tell the driver whether an experiment pushes into untested territory vs. previously tried range."""
    for ch in changes:
        k = ch["key"]
        to_val = float(ch["to_value"])
        b = observed_bounds.get(k)
        if not b:
            continue
        min_obs = float(b["min_observed"])
        max_obs = float(b["max_observed"])
        unit = ch["unit"]
        if to_val < min_obs - 1e-4:
            return f"New boundary: you haven't tested {ch['label']} below {min_obs:g} {unit} yet."
        if to_val > max_obs + 1e-4:
            return f"New boundary: you haven't tested {ch['label']} above {max_obs:g} {unit} yet."
    return None


def _build_speed_experiments(
    *,
    setup: CanonicalGT3Setup,
    adapter: CarProfileAdapter,
    checks: list[HealthCheckItem],
    flags: dict[str, Any],
    stint: StintAnalysis,
    track_metrics: dict[str, float],
    observed_bounds: dict[str, dict[str, Any]],
    base_recs: list[SetupRecommendation],
    run_mode: RunMode,
) -> tuple[list[SpeedExperiment], dict[str, float]]:
    """Build prioritized speed experiments: fix active speed leaks first, then always push unused boundaries."""
    specs = {s.key: s for s in adapter.parameter_specs()}
    by_key = {c.key: c for c in checks}
    experiments: list[SpeedExperiment] = []
    used_keys: set[str] = set()
    combined_overrides: dict[str, float] = {}

    def _add_experiment(
        *,
        exp_id: str,
        kind: Literal["fix_leak", "push_boundary"],
        goal_tag: Literal["Qualifying Peak", "Race Long-Run", "Both"],
        title: str,
        knob_targets: dict[str, float],
        why_faster: str,
        boundary_warning: str,
        proof: list[str],
    ) -> bool:
        changes_list: list[dict[str, Any]] = []
        summary_bits: list[str] = []
        full_targets = {s.key: float(getattr(setup, s.key)) for s in adapter.parameter_specs()}

        for k, raw_to in knob_targets.items():
            if k not in specs:
                continue
            spec = specs[k]
            cur_val = float(getattr(setup, k))
            snapped = _step_round(raw_to, spec.step, spec.min_val, spec.max_val)
            delta = round(snapped - cur_val, 3)
            if abs(delta) < 1e-6:
                continue
            clicks = round(delta / spec.step, 1)
            full_targets[k] = snapped
            if k not in combined_overrides:
                combined_overrides[k] = snapped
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

        experiments.append(
            SpeedExperiment(
                id=exp_id,
                priority=len(experiments) + 1,
                kind=kind,
                goal_tag=goal_tag,
                title=title,
                clicks_summary=" • ".join(summary_bits),
                changes=changes_list,
                target_values=full_targets,
                why_faster=why_faster,
                boundary_warning=boundary_warning,
                telemetry_proof=proof,
                envelope_note=_envelope_hint_for_changes(changes_list, observed_bounds),
            )
        )
        return True

    # Tier 1: Active speed leaks (respecting Q vs Race sensitivity)
    for rec in base_recs:
        # In Qualifying mode, skip mild splitter watch (>1.2 mm) so we don't make the car overly conservative
        if run_mode == "qualifying" and rec.id == "protect_front_splitter" and flags["clean_min_split"] >= 1.2:
            continue
        for ch in rec.changes:
            used_keys.add(ch["key"])
            combined_overrides[ch["key"]] = float(ch["to_value"])
        experiments.append(
            SpeedExperiment(
                id=rec.id,
                priority=len(experiments) + 1,
                kind="fix_leak",
                goal_tag="Both",
                title=rec.title,
                clicks_summary=rec.clicks_summary,
                changes=rec.changes,
                target_values=rec.target_values,
                why_faster=rec.why_plain_english,
                boundary_warning=rec.expected_tradeoff,
                telemetry_proof=rec.telemetry_proof,
                envelope_note=_envelope_hint_for_changes(rec.changes, observed_bounds),
            )
        )

    # Race-specific Tier 1: Rear tire overheating / late-stint looseness protection without killing short-run bite
    if run_mode == "race" and "rear_arb_blades" not in used_keys:
        rear_tire_hot = by_key["tire_balance"].status in ("action", "watch") and "rear" in by_key["tire_balance"].headline.lower()
        rear_drifting_loose = (stint.countersteer_drift_bins or 0.0) >= 2.0 or (stint.balance_drift_us_deg or 0.0) <= -0.06
        if rear_tire_hot or rear_drifting_loose:
            knobs: dict[str, float] = {}
            if setup.rear_arb_blades > specs["rear_arb_blades"].min_val:
                knobs["rear_arb_blades"] = setup.rear_arb_blades - 1.0
            if setup.effective_brake_bias_pct > specs["effective_brake_bias_pct"].min_val + 0.5 and by_key["rear_stability"].status != "action":
                knobs["effective_brake_bias_pct"] = setup.effective_brake_bias_pct - 0.3
            if knobs:
                _add_experiment(
                    exp_id="race_save_rr_keep_turnin",
                    kind="fix_leak",
                    goal_tag="Race Long-Run",
                    title="Protect Rear Tires Over a Long Run Without Losing Turn-In",
                    knob_targets=knobs,
                    why_faster=(
                        "Softening Rear ARB 1 click takes slip and heat off the outside rear tire over a long stint, "
                        "while nudging brake bias slightly rearward preserves sharp lap-2 turn-in rotation."
                    ),
                    boundary_warning="Stop if the car starts pushing wide on mid-corner throttle or locks rears into heavy braking.",
                    proof=[
                        stint.tire_snapshot_summary,
                        f"Stint balance trend: {stint.balance_drift_label}.",
                    ],
                )

    # Tier 2: ALWAYS push the next speed boundary (so Tenths never stalls at 'Looks Optimized')
    max_speed_kph = float(track_metrics.get("max_speed_kph", 0.0))
    rear_is_calm = by_key["rear_stability"].status == "optimized"
    floor_margin_ok = flags["hs_min_rr"] >= (2.8 if run_mode == "qualifying" else 4.0)
    splitter_margin_ok = flags["clean_min_split"] >= (3.2 if run_mode == "qualifying" else 4.5)

    # Boundary Push 1 (Qualifying & High-Speed Tracks): Trim Rear Wing for free straight-line speed
    if (
        len(experiments) < 3
        and "rear_wing_deg" not in used_keys
        and rear_is_calm
        and setup.rear_wing_deg > specs["rear_wing_deg"].min_val
        and (run_mode == "qualifying" or max_speed_kph >= 255.0)
    ):
        _add_experiment(
            exp_id="push_trim_rear_wing",
            kind="push_boundary",
            goal_tag="Qualifying Peak" if run_mode == "qualifying" else "Both",
            title="Trim Rear Wing -1° to Hunt Straight-Line Speed",
            knob_targets={"rear_wing_deg": setup.rear_wing_deg - 1.0},
            why_faster=(
                "Your rear axle is calm with zero spin risk. Taking 1° of wing off cuts aerodynamic drag on the straights "
                "and shifts aero balance slightly forward for sharper high-speed turn-in."
            ),
            boundary_warning="You went too far if the tail feels nervous in fast sweepers or you start needing countersteer saves on exit.",
            proof=[
                f"Current rear wing: {setup.rear_wing_deg:g}° (top speed {max_speed_kph:.0f} km/h).",
                f"Rear stability has headroom: {flags['active_cs_bins']} countersteer bins, {flags['spin_lap_count']} spin laps.",
            ],
        )

    # Boundary Push 2: Push Aero Rake / Front Platform closer to peak downforce envelope
    if len(experiments) < 3 and floor_margin_ok and splitter_margin_ok:
        if "front_rh_mm" not in used_keys and setup.front_rh_mm >= specs["front_rh_mm"].min_val + 1.0:
            _add_experiment(
                exp_id="push_front_aero_rake",
                kind="push_boundary",
                goal_tag="Qualifying Peak" if run_mode == "qualifying" else "Both",
                title="Lower Front Ride Height to Sharpen Front Downforce",
                knob_targets={"front_rh_mm": setup.front_rh_mm - 1.0},
                why_faster=(
                    "You have extra splitter clearance under braking. Dropping static front height 1 mm adds aero rake "
                    "for stronger front bite in medium and fast turns without adding drag."
                ),
                boundary_warning="Stop if front splitter height dips below 2.0 mm under hard braking or entry feels overly darting.",
                proof=[
                    f"Min splitter clearance across clean laps: {flags['clean_min_split']:.2f} mm (headroom above 2.0 mm limit).",
                    f"High-speed min RR clearance: +{flags['hs_min_rr']:.1f} mm.",
                ],
            )
        elif "rear_rh_mm" not in used_keys and setup.rear_rh_mm + 1.0 <= specs["rear_rh_mm"].max_val:
            _add_experiment(
                exp_id="push_rear_aero_rake",
                kind="push_boundary",
                goal_tag="Qualifying Peak" if run_mode == "qualifying" else "Both",
                title="Add +1 mm Rear Rake for Stronger Mid-to-Fast Turn-In",
                knob_targets={"rear_rh_mm": setup.rear_rh_mm + 1.0},
                why_faster=(
                    "Your front ride height is already near minimum legal tech height, and your platform has clean margin. "
                    "Raising the rear +1 mm builds aero rake to help the nose turn in faster through medium/high-speed bends."
                ),
                boundary_warning="Back it off if high-speed corner exits start feeling light in the rear or RR tire heat climbs.",
                proof=[
                    f"Static front/rear height: {setup.front_rh_mm:.1f}/{setup.rear_rh_mm:.1f} mm (splitter min {flags['clean_min_split']:.2f} mm).",
                    f"Rear stability clean ({flags['active_cs_bins']} countersteer bins).",
                ],
            )

    # Boundary Push 3: Unlock Higher Mid-Corner Apex Speed (Rotation Push)
    if len(experiments) < 3 and rear_is_calm:
        us_threshold = -0.02 if run_mode == "qualifying" else 0.05
        if flags["mean_us"] >= us_threshold and "front_arb_blades" not in used_keys and setup.front_arb_blades > specs["front_arb_blades"].min_val:
            _add_experiment(
                exp_id="push_apex_rotation_farb",
                kind="push_boundary",
                goal_tag="Qualifying Peak" if run_mode == "qualifying" else "Both",
                title="Test -1 Click Front ARB for Faster Mid-Corner Apex Speed",
                knob_targets={"front_arb_blades": setup.front_arb_blades - 1.0},
                why_faster=(
                    "Your rear is planted and your slow/medium corners still have slight understeer margin. "
                    "Softening the Front ARB 1 click frees up outside-front grip so you can carry more speed to the apex and get back to throttle sooner."
                ),
                boundary_warning="You crossed the limit if the rear starts stepping out mid-corner or countersteer saves jump above 4–5 per lap.",
                proof=[
                    f"Slow/medium corner understeer averages {flags['mean_us']:+.2f}° with only {flags['active_cs_bins']} countersteer bins.",
                    f"Current ARBs: Front {setup.front_arb_blades:g} / Rear {setup.rear_arb_blades:g}.",
                ],
            )
        elif "effective_brake_bias_pct" not in used_keys and setup.effective_brake_bias_pct >= specs["effective_brake_bias_pct"].min_val + 0.5:
            _add_experiment(
                exp_id="push_trail_brake_bias",
                kind="push_boundary",
                goal_tag="Qualifying Peak" if run_mode == "qualifying" else "Both",
                title="Test -0.5% Brake Bias for Sharper Trail-Braking Entry",
                knob_targets={"effective_brake_bias_pct": setup.effective_brake_bias_pct - 0.5},
                why_faster=(
                    "With zero braking snap detected, moving brake bias 0.5% rearward helps rotate the car into the apex "
                    "under trail braking—often worth a tenth across slow/medium corners and easy to test live on your wheel."
                ),
                boundary_warning="Click it back forward immediately if the rear steps out on initial brake hit or ABS spikes.",
                proof=[
                    f"Active brake bias: {setup.effective_brake_bias_pct:.1f}%.",
                    f"Entry/rear stability clean ({flags['active_cs_bins']} countersteer bins).",
                ],
            )

    # Boundary Push 4 (Guarantee at least 1 push experiment if everything above was already at mechanical limits)
    if not any(e.kind == "push_boundary" for e in experiments) and len(experiments) < 3:
        if "diff_preload_nm" not in used_keys and setup.diff_preload_nm >= specs["diff_preload_nm"].min_val + 10.0:
            _add_experiment(
                exp_id="push_diff_coast_rotation",
                kind="push_boundary",
                goal_tag="Race Long-Run" if run_mode == "race" else "Qualifying Peak",
                title="Test -10 Nm Diff Preload to Free Up Mid-Corner Coasting",
                knob_targets={"diff_preload_nm": setup.diff_preload_nm - 10.0},
                why_faster=(
                    "Lowering differential preload lets the rear wheels turn more freely off-throttle through the apex, "
                    "reducing front-tire scrub (helping Race longevity) while letting you roll higher minimum speed."
                ),
                boundary_warning="Put preload back up if the rear feels loose on throttle transition or spins the inside rear tire.",
                proof=[
                    f"Current Diff Preload: {setup.diff_preload_nm:.0f} Nm.",
                    f"Slow/medium corner balance: {flags['mean_us']:+.2f}° understeer.",
                ],
            )
        elif "rear_spring_n_mm" not in used_keys and setup.rear_spring_n_mm + 5.0 <= specs["rear_spring_n_mm"].max_val:
            _add_experiment(
                exp_id="push_rear_spring_response",
                kind="push_boundary",
                goal_tag="Qualifying Peak" if run_mode == "qualifying" else "Race Long-Run",
                title="Test +5 N/mm Rear Spring for Crisper Exit Platform",
                knob_targets={"rear_spring_n_mm": setup.rear_spring_n_mm + 5.0},
                why_faster=(
                    "Stiffening the rear spring one step reduces squat on throttle pickup, keeping the front nose planted "
                    "so you can commit to full throttle slightly earlier."
                ),
                boundary_warning="Back off 1 step if exit traction gets twitchy over bumps or RR tire heat builds late in a stint.",
                proof=[
                    f"Current rear spring: {setup.rear_spring_n_mm:.0f} N/mm (exit rake {flags['exit_rake']:+.1f} mm).",
                ],
            )

    combined_full = {s.key: float(getattr(setup, s.key)) for s in adapter.parameter_specs()}
    combined_full.update(combined_overrides)
    return experiments, combined_full


def _build_corner_diagnostics_and_debrief(
    *,
    session: dict[str, Any],
    selected_lap: dict[str, Any],
    active_setup: CanonicalGT3Setup,
    active_profile: dict[str, list[float]],
    raw_corners: list[Any],
    adapter: CarProfileAdapter,
    compare_session_id: int | None,
    same_track_sessions: list[dict[str, Any]],
    db_path: Any,
) -> tuple[list[CornerDiagnosticItem], SessionDebrief | None, list[dict[str, Any]]]:
    priors = adapter.priors
    spd_kph = np.asarray(active_profile["speed_mps"], dtype=np.float64) * 3.6
    cf_rh = np.asarray(active_profile["cfsr_rh_mm"], dtype=np.float64)
    _, _, lr_comp, rr_comp, _ = _get_shock_comp_mm(active_profile, active_setup, priors)
    rear_bs = (lr_comp >= active_setup.rear_bump_gap_mm) | (rr_comp >= active_setup.rear_bump_gap_mm)
    cs_mask = _compute_countersteer_mask(active_profile)
    s_act = _compute_steer_activity_deg_s(active_profile, float(selected_lap["duration_sec"]))
    active_elapsed = _get_elapsed_sec(active_profile, float(selected_lap["duration_sec"]))

    # Resolve comparison candidate list & default chronological previous session
    ordered = sorted(same_track_sessions, key=_session_chronological_key)
    avail_compare = [
        {
            "id": int(s["id"]),
            "file_name": s["file_name"],
            "best_clean_lap_time_sec": s["best_clean_lap_time_sec"],
            "setup_name": s.get("setup_name"),
        }
        for s in reversed(ordered)
        if int(s["id"]) != int(session["id"])
    ]

    chosen_comp: dict[str, Any] | None = None
    if compare_session_id is not None:
        chosen_comp = next((s for s in ordered if int(s["id"]) == compare_session_id and int(s["id"]) != int(session["id"])), None)
    if chosen_comp is None and len(ordered) >= 2:
        idx = next((i for i, s in enumerate(ordered) if int(s["id"]) == int(session["id"])), -1)
        if idx > 0:
            chosen_comp = ordered[idx - 1]
        elif idx == 0:
            chosen_comp = ordered[1]

    comp_lap: dict[str, Any] | None = None
    comp_prof: dict[str, list[float]] | None = None
    comp_setup: CanonicalGT3Setup | None = None
    comp_us: np.ndarray | None = None
    comp_rear_bs: np.ndarray | None = None
    comp_cs: np.ndarray | None = None
    comp_s_act: np.ndarray | None = None
    comp_elapsed: np.ndarray | None = None

    if chosen_comp is not None:
        comp_laps = get_session_laps(int(chosen_comp["id"]), db_path=db_path)
        if comp_laps:
            comp_lap = _pick_fuel_matched_clean_lap(selected_lap, comp_laps)
            full_comp = get_lap_with_profile(int(chosen_comp["id"]), int(comp_lap["lap_number"]), db_path=db_path)
            if full_comp is not None:
                comp_prof = full_comp["binned_profile"]
                comp_setup = _apply_live_bias(CanonicalGT3Setup.model_validate(chosen_comp["canonical_setup"]), comp_lap)
                comp_turn_mask = segment_corner_phases(comp_prof)["turning"]
                comp_us = compute_baseline_understeer_deg(comp_prof, priors, comp_turn_mask)
                _, _, c_lr, c_rr, _ = _get_shock_comp_mm(comp_prof, comp_setup, priors)
                comp_rear_bs = (c_lr >= comp_setup.rear_bump_gap_mm) | (c_rr >= comp_setup.rear_bump_gap_mm)
                comp_cs = _compute_countersteer_mask(comp_prof)
                comp_s_act = _compute_steer_activity_deg_s(comp_prof, float(comp_lap["duration_sec"]))
                comp_elapsed = _get_elapsed_sec(comp_prof, float(comp_lap["duration_sec"]))

    n_bins = len(spd_kph)
    brk_a = np.asarray(active_profile["brake"], dtype=np.float64)
    abs_a = np.asarray(active_profile["brake_abs"], dtype=np.float64)
    pct_a = np.asarray(active_profile["lap_dist_pct"], dtype=np.float64) * 100.0

    corner_items: list[CornerDiagnosticItem] = []
    for c in raw_corners:
        s_idx = max(0, min(n_bins - 2, int(round(c.start_pct * 10.0))))
        e_idx = max(s_idx + 1, min(n_bins - 1, int(round(c.end_pct * 10.0))))
        pad_s = max(0, s_idx - 10)
        pad_e = min(n_bins - 1, e_idx + 10)
        sl = slice(s_idx, e_idx + 1)
        pad_sl = slice(pad_s, pad_e + 1)

        r_bs_pct = round(float(np.mean(rear_bs[sl]) * 100.0), 1)
        cs_cnt = int(np.sum(cs_mask[sl]))
        sa_mean = round(float(np.mean(s_act[sl])), 1)
        min_split = round(float(np.min(cf_rh[pad_sl])), 2)

        dt_d = min_vd = ex_vd = us_d = r_bs_d = sa_d = brk_d = abs_d = None
        cs_d = None
        if comp_prof is not None and comp_us is not None and comp_rear_bs is not None and comp_cs is not None and comp_s_act is not None and comp_elapsed is not None:
            dt_a = float(active_elapsed[e_idx] - active_elapsed[s_idx])
            dt_c = float(comp_elapsed[e_idx] - comp_elapsed[s_idx])
            dt_d = round(dt_a - dt_c, 3)

            spd_c = np.asarray(comp_prof["speed_mps"], dtype=np.float64) * 3.6
            min_vd = round(float(np.min(spd_kph[pad_sl]) - np.min(spd_c[pad_sl])), 1)
            ex_vd = round(float(spd_kph[e_idx] - spd_c[e_idx]), 1)

            c_active_turn = (np.abs(np.asarray(comp_prof["yaw_rate_rad_s"])[sl]) > 0.08) & (np.abs(np.asarray(comp_prof["steer_rad"])[sl]) > 0.10)
            c_base_us = float(np.mean(comp_us[sl][c_active_turn])) if np.any(c_active_turn) else float(np.mean(comp_us[sl]))
            us_d = round(float(c.base_us_deg - c_base_us), 2)
            cs_d = int(cs_cnt - int(np.sum(comp_cs[sl])))
            r_bs_d = round(float(r_bs_pct - np.mean(comp_rear_bs[sl]) * 100.0), 1)
            sa_d = round(float(sa_mean - np.mean(comp_s_act[sl])), 1)

            # Compare braking initiation & ABS just ahead of + inside turn
            b_sl = slice(max(0, s_idx - 35), e_idx + 1)
            brk_c = np.asarray(comp_prof["brake"], dtype=np.float64)
            abs_c = np.asarray(comp_prof["brake_abs"], dtype=np.float64)
            ba_idx = np.where(brk_a[b_sl] > 0.15)[0]
            bc_idx = np.where(brk_c[b_sl] > 0.15)[0]
            if ba_idx.size >= 3 and bc_idx.size >= 3:
                start_a = float(pct_a[b_sl][ba_idx[0]])
                start_c = float(pct_a[b_sl][bc_idx[0]])
                brk_d = round(start_a - start_c, 2)
                abs_d = round(float((np.mean(abs_a[b_sl][ba_idx]) - np.mean(abs_c[b_sl][bc_idx])) * 100.0), 1)

        corner_items.append(
            CornerDiagnosticItem(
                corner_number=c.corner_number,
                label=c.label,
                short_label=c.short_label,
                direction=c.direction,
                speed_class=c.speed_class,
                start_pct=c.start_pct,
                end_pct=c.end_pct,
                min_speed_kph=c.min_speed_kph,
                base_us_deg=c.base_us_deg,
                rear_bump_stop_pct=r_bs_pct,
                min_splitter_mm=min_split,
                countersteer_bins=cs_cnt,
                steer_activity_deg_s=sa_mean,
                dt_delta_sec=dt_d,
                min_speed_delta_kph=min_vd,
                exit_speed_delta_kph=ex_vd,
                us_delta_deg=us_d,
                countersteer_delta=cs_d,
                rear_bs_delta_pct=r_bs_d,
                steer_activity_delta=sa_d,
                braking_start_delta_pct=brk_d,
                abs_delta_pct=abs_d,
            )
        )

    debrief: SessionDebrief | None = None
    if chosen_comp is not None and comp_lap is not None and comp_prof is not None and comp_setup is not None:
        v1_diffs = adapter.diff_setups(comp_setup, active_setup)
        v1_list = [
            {
                "key": d.key,
                "label": d.label,
                "unit": d.unit,
                "from_value": d.baseline_value,
                "to_value": d.modified_value,
                "delta_value": d.delta_value,
                "delta_clicks": d.delta_clicks,
            }
            for d in v1_diffs
        ]
        v2_list: list[dict[str, Any]] = []
        v2_labels = {
            "tc_setting": ("Traction Control Map", "step"),
            "abs_setting": ("ABS Map", "step"),
            "front_toe_mm": ("Front Total Toe", "mm"),
            "lf_camber_deg": ("LF Camber", "deg"),
            "rf_camber_deg": ("RF Camber", "deg"),
            "lr_camber_deg": ("LR Camber", "deg"),
            "rr_camber_deg": ("RR Camber", "deg"),
        }
        for k, (lbl, unit) in v2_labels.items():
            b_v = comp_setup.v2_context.get(k)
            a_v = active_setup.v2_context.get(k)
            if b_v is not None and a_v is not None and abs(float(a_v) - float(b_v)) >= 1e-4:
                v2_list.append(
                    {
                        "key": k,
                        "label": lbl,
                        "unit": unit,
                        "from_value": float(b_v),
                        "to_value": float(a_v),
                        "delta_value": round(float(a_v) - float(b_v), 3),
                    }
                )

        lap_dt = round(float(selected_lap["duration_sec"]) - float(comp_lap["duration_sec"]), 3)
        fuel_d = None
        fuel_adj_dt = None
        if selected_lap.get("fuel_avg_l") is not None and comp_lap.get("fuel_avg_l") is not None:
            fuel_d = round(float(selected_lap["fuel_avg_l"]) - float(comp_lap["fuel_avg_l"]), 2)
            # Negative fuel_d means active lap is lighter -> remove ~0.025s/L advantage
            fuel_adj_dt = round(lap_dt - fuel_d * 0.025, 3)

        temp_d = None
        if session.get("track_temp_c") is not None and chosen_comp.get("track_temp_c") is not None:
            temp_d = round(float(session["track_temp_c"]) - float(chosen_comp["track_temp_c"]), 2)

        # Compute exit-pitch and platform deltas for plain-English wins & side effects
        what_improved: list[str] = []
        side_effects: list[str] = []

        # Exit rake comparison
        a_ex = (np.asarray(active_profile["throttle"]) > 0.85) & (np.asarray(active_profile["long_accel_mps2"]) > 1.8) & (np.asarray(active_profile["speed_mps"]) >= 22.0) & (np.asarray(active_profile["speed_mps"]) <= 56.0)
        c_ex = (np.asarray(comp_prof["throttle"]) > 0.85) & (np.asarray(comp_prof["long_accel_mps2"]) > 1.8) & (np.asarray(comp_prof["speed_mps"]) >= 22.0) & (np.asarray(comp_prof["speed_mps"]) <= 56.0)
        if np.any(a_ex) and np.any(c_ex):
            a_rake = float(np.mean(0.5 * (np.asarray(active_profile["lr_rh_mm"])[a_ex] + np.asarray(active_profile["rr_rh_mm"])[a_ex]) - 0.5 * (np.asarray(active_profile["lf_rh_mm"])[a_ex] + np.asarray(active_profile["rf_rh_mm"])[a_ex])))
            c_rake = float(np.mean(0.5 * (np.asarray(comp_prof["lr_rh_mm"])[c_ex] + np.asarray(comp_prof["rr_rh_mm"])[c_ex]) - 0.5 * (np.asarray(comp_prof["lf_rh_mm"])[c_ex] + np.asarray(comp_prof["rf_rh_mm"])[c_ex])))
            drake = a_rake - c_rake
            if drake >= 0.7:
                what_improved.append(f"Corner-exit pitch flattened by {drake:+.1f} mm (nose stays planted under throttle).")
            elif drake <= -0.7:
                side_effects.append(f"Corner-exit rake dropped {drake:+.1f} mm (more rear squat / front lift on throttle).")

        # Corner gains & losses
        for ci in corner_items:
            if ci.dt_delta_sec is not None and ci.dt_delta_sec <= -0.05:
                what_improved.append(f"{ci.short_label} ({ci.label}): gained {abs(ci.dt_delta_sec):.2f}s (US {ci.us_delta_deg:+.2f}°).")
            elif ci.dt_delta_sec is not None and ci.dt_delta_sec >= 0.05:
                side_effects.append(f"{ci.short_label} ({ci.label}): lost +{ci.dt_delta_sec:.2f}s.")
            if ci.rear_bs_delta_pct is not None and ci.rear_bs_delta_pct <= -15.0:
                what_improved.append(f"{ci.short_label}: rear bump-stop slamming dropped {ci.rear_bs_delta_pct:+.1f}%.")
            elif ci.rear_bs_delta_pct is not None and ci.rear_bs_delta_pct >= 15.0 and ci.speed_class != "Fast":
                side_effects.append(f"{ci.short_label}: rear bump-stop usage jumped +{ci.rear_bs_delta_pct:.1f}% (rougher over curbs).")
            if ci.countersteer_delta is not None and ci.countersteer_delta >= 3:
                side_effects.append(f"{ci.short_label}: needed +{ci.countersteer_delta} more countersteer bins.")

        # Braking vs Setup verdict
        late_brakes = [ci for ci in corner_items if ci.braking_start_delta_pct is not None and ci.braking_start_delta_pct >= 0.20]
        if len(v1_diffs) == 0:
            verdict = f"Identical V1 setup—the {lap_dt:+.3f}s change is driven by line, braking timing, and fuel load."
        elif lap_dt < -0.05:
            if side_effects:
                verdict = f"Net setup gain ({lap_dt:+.3f}s faster), though telemetry caught {len(side_effects)} side-effect(s) to trim next."
            else:
                verdict = f"Clean setup step forward ({lap_dt:+.3f}s faster) with stronger platform/balance metrics across sectors."
        else:
            if late_brakes:
                verdict = f"Mixed result ({lap_dt:+.3f}s): later braking/ABS shifted entry alongside the {len(v1_diffs)} setup change(s)."
            else:
                verdict = f"Setup changes shifted the car's behavior ({lap_dt:+.3f}s delta); check side effects below."

        if not what_improved:
            what_improved.append("Core corner speeds stayed consistent with your baseline run.")
        if not side_effects:
            side_effects.append("No major setup side effects flagged vs the comparison lap.")

        debrief = SessionDebrief(
            compare_session_id=int(chosen_comp["id"]),
            compare_file_name=chosen_comp["file_name"],
            compare_lap_number=int(comp_lap["lap_number"]),
            active_lap_time_sec=round(float(selected_lap["duration_sec"]), 3),
            compare_lap_time_sec=round(float(comp_lap["duration_sec"]), 3),
            lap_time_delta_sec=lap_dt,
            fuel_delta_l=fuel_d,
            fuel_adjusted_delta_sec=fuel_adj_dt,
            track_temp_delta_c=temp_d,
            v1_setup_changes=v1_list,
            v2_context_changes=v2_list,
            setup_vs_driver_verdict=verdict,
            what_improved=what_improved,
            side_effects=side_effects,
            corner_comparisons=corner_items,
        )

    return corner_items, debrief, avail_compare


def _build_transfer_memory(
    *,
    session: dict[str, Any],
    active_profile: dict[str, list[float]],
    selected_target_archetype: str | None,
    db_path: Any,
) -> TrackTransferMemory:
    car_path = session["car_path"]
    car_name = session["car_name"]
    saved_profiles = _sync_missing_track_profiles(car_path, db_path=db_path)

    metrics = compute_track_fingerprint(active_profile, session.get("track_length_km"))
    archetype = classify_track_archetype(metrics)
    current_fp = TrackFingerprintSummary(
        track_name=session["track_name"],
        track_display_name=session["track_display_name"],
        track_length_km=session.get("track_length_km"),
        track_archetype=archetype,
        metrics=metrics,
    )

    global_cal = get_active_calibration(car_path, track_name=None, db_path=db_path)
    mults = global_cal.get("multipliers") or {}
    learned_lessons: list[str] = []
    if mults:
        if "bump_stop_scale" in mults:
            learned_lessons.append(
                f"Bump-stop stiffness calibrated at {float(mults['bump_stop_scale']):.2f}× for {car_name} — transfers to every circuit."
            )
        if "pitch_scale" in mults:
            learned_lessons.append(
                f"Braking & throttle pitch compliance calibrated at {float(mults['pitch_scale']):.2f}× — directly predicts splitter & squat changes anywhere."
            )
        if "aero_df_scale" in mults:
            learned_lessons.append(
                f"Aero compression scale learned at {float(mults['aero_df_scale']):.2f}× (valid across {global_cal.get('sample_pair_count', 0)} A/B pairs)."
            )
    else:
        learned_lessons.append(
            f"Run RSI Calibration once you have 2+ clean {car_name} sessions so chassis response scales transfer automatically to future tracks."
        )

    saved_matches: list[TrackMatchItem] = []
    for tp in saved_profiles:
        sim_pct = _compute_fingerprint_similarity(metrics, tp["fingerprint"])
        same_arch = tp["track_archetype"] == archetype
        transfers = [
            "Core pitch/bump-stop compliance behavior and Car-Global RSI weights.",
            f"Baseline {tp['best_setup'].get('front_spring_n_mm', '—')}/{tp['best_setup'].get('rear_spring_n_mm', '—')} N/mm spring relationship.",
        ]
        re_tune = (
            ["Fine-tune brake bias & 1-click ARB balance for track-specific corners and temperatures."]
            if same_arch
            else ["Track style differs significantly—re-balance wing angle, ride-height support, and ARBs for the new corner speed mix."]
        )
        saved_matches.append(
            TrackMatchItem(
                track_name=tp["track_name"],
                track_display_name=tp["track_display_name"],
                track_archetype=tp["track_archetype"],
                similarity_pct=sim_pct,
                best_lap_time_sec=tp.get("best_lap_time_sec"),
                session_count=int(tp.get("session_count") or 1),
                transfers_well=transfers,
                re_tune_on_arrival=re_tune,
                best_setup_snapshot=tp["best_setup"],
            )
        )
    saved_matches.sort(key=lambda m: (-m.similarity_pct, m.track_display_name))

    target_id = selected_target_archetype or "high_speed_oval"
    valid_ids = {t["id"] for t in _TARGET_ARCHETYPES}
    if target_id not in valid_ids:
        target_id = "high_speed_oval"

    archetype_options = [
        TargetArchetypeOption(
            id=t["id"],
            label=t["label"],
            description=t["description"],
            similarity_to_current_pct=_compute_fingerprint_similarity(metrics, t["reference_metrics"]),
            transfers_directly=list(t["transfers_directly"]),
            re_tune_on_arrival=list(t["re_tune_on_arrival"]),
        )
        for t in _TARGET_ARCHETYPES
    ]

    return TrackTransferMemory(
        car_path=car_path,
        car_name=car_name,
        current_fingerprint=current_fp,
        car_global_calibration=global_cal,
        learned_global_lessons=learned_lessons,
        observed_bounds=get_observed_setup_bounds(car_path, db_path=db_path),
        saved_track_matches=saved_matches,
        selected_target_archetype=target_id,
        target_archetype_options=archetype_options,
    )


def build_engineer_report(
    session_id: int,
    lap_number: int | None = None,
    compare_session_id: int | None = None,
    target_archetype: str | None = None,
    run_mode: RunMode = "race",
    db_path: Any = None,
) -> EngineerReportResponse | None:
    """Build complete Find Speed coaching report: Q vs Race experiments, stint analysis, debrief, and track memory."""
    session = get_session(session_id, db_path=db_path)
    if session is None:
        return None

    all_laps_with_prof = get_session_laps_with_profiles(session_id, db_path=db_path)
    if not all_laps_with_prof:
        return None

    selected_lap = _pick_representative_lap(session, all_laps_with_prof, lap_number)
    active_profile = selected_lap["binned_profile"]

    active_setup = CanonicalGT3Setup.model_validate(session["canonical_setup"])
    active_setup = _apply_live_bias(active_setup, selected_lap)
    adapter = get_car_adapter(car_path=session["car_path"], car_id=session.get("car_id"))
    has_profile = bool(session.get("has_physics_profile", True))
    calibration = get_active_calibration(session["car_path"], session["track_name"], db_path=db_path)

    # Identify real spin / aborted incident laps (ignoring tiny <15s post-checkered snippets)
    spin_laps = [
        int(l["lap_number"])
        for l in all_laps_with_prof
        if (not l["is_clean"])
        and int(l["pit_samples"]) == 0
        and float(l["duration_sec"]) >= 15.0
        and float(l["max_dist_pct"]) >= 0.10
        and float(l["min_speed_mps"]) < 8.0
    ]

    # Run zero-delta baseline pass to segment corners & get exact baseline understeer angle
    sim_base = run_simulation(
        profile=active_profile,
        base_setup=active_setup,
        target_setup=active_setup,
        adapter=adapter,
        calibration_info=calibration,
    )
    raw_corners = [CornerImpactItem.model_validate(c) for c in sim_base["corners"]]

    all_sessions = list_sessions(db_path=db_path)
    same_track_sessions = [
        s for s in all_sessions
        if s["car_path"] == session["car_path"] and s["track_name"] == session["track_name"]
    ]

    corner_diags, debrief, avail_compare = _build_corner_diagnostics_and_debrief(
        session=session,
        selected_lap=selected_lap,
        active_setup=active_setup,
        active_profile=active_profile,
        raw_corners=raw_corners,
        adapter=adapter,
        compare_session_id=compare_session_id,
        same_track_sessions=same_track_sessions,
        db_path=db_path,
    )

    health_checks, diag_flags = _build_health_checks(
        session=session,
        selected_lap=selected_lap,
        all_laps_with_prof=all_laps_with_prof,
        setup=active_setup,
        adapter=adapter,
        corners=corner_diags,
        profile=active_profile,
        spin_laps=spin_laps,
    )

    stint_analysis = _build_stint_analysis(
        all_laps_with_prof=all_laps_with_prof,
        priors=adapter.priors,
        tires=diag_flags["tires"],
        run_mode=run_mode,
    )

    transfer_memory = _build_transfer_memory(
        session=session,
        active_profile=active_profile,
        selected_target_archetype=target_archetype,
        db_path=db_path,
    )

    if has_profile:
        recommendations, _ = _build_recommendations(
            setup=active_setup,
            adapter=adapter,
            checks=health_checks,
            flags=diag_flags,
        )
        experiments, combined_targets = _build_speed_experiments(
            setup=active_setup,
            adapter=adapter,
            checks=health_checks,
            flags=diag_flags,
            stint=stint_analysis,
            track_metrics=transfer_memory.current_fingerprint.metrics,
            observed_bounds=transfer_memory.observed_bounds,
            base_recs=recommendations,
            run_mode=run_mode,
        )
    else:
        recommendations = []
        experiments = []
        combined_targets = {}

    mode_label = "Qualifying (2-Lap Peak)" if run_mode == "qualifying" else "Race (Long-Run Pace)"
    leaks = [e for e in experiments if e.kind == "fix_leak"]
    pushes = [e for e in experiments if e.kind == "push_boundary"]
    if not has_profile:
        headline_verdict = (
            f"Telemetry & exact lap timing loaded for {session['car_name']}. "
            "Use IBT Reader for full channel & setup inspection; dedicated virtual click coaching for this car class is coming next."
        )
    elif leaks:
        headline_verdict = (
            f"{mode_label}: fix {len(leaks)} speed leak(s) first — top move: {leaks[0].clicks_summary}."
        )
    elif pushes:
        headline_verdict = (
            f"{mode_label}: baseline is solid — time to push the limit! Next experiment: {pushes[0].clicks_summary}."
        )
    else:
        headline_verdict = f"{mode_label}: strong baseline — test fine feel adjustments in Test Setup."

    selected_summary = {k: v for k, v in selected_lap.items() if k != "binned_profile"}
    return EngineerReportResponse(
        run_mode=run_mode,
        has_physics_profile=has_profile,
        session={
            "id": session["id"],
            "file_name": session["file_name"],
            "car_path": session["car_path"],
            "car_name": session["car_name"],
            "has_physics_profile": has_profile,
            "track_name": session["track_name"],
            "track_display_name": session["track_display_name"],
            "track_length_km": session.get("track_length_km"),
            "track_temp_c": session.get("track_temp_c"),
            "setup_name": session.get("setup_name"),
            "best_clean_lap_number": session.get("best_clean_lap_number"),
            "best_clean_lap_time_sec": session.get("best_clean_lap_time_sec"),
        },
        selected_lap=selected_summary,
        spin_incident_laps=spin_laps,
        headline_verdict=headline_verdict,
        calibration=calibration,
        stint_analysis=stint_analysis,
        experiments=experiments,
        health_checks=health_checks,
        recommendations=recommendations,
        combined_target_values=combined_targets,
        debrief=debrief,
        available_compare_sessions=avail_compare,
        corners=corner_diags,
        transfer_memory=transfer_memory,
    )
