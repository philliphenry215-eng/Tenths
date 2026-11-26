"""REST API endpoints for Phase 1: .ibt import, baseline inspection, Car Profiles & A/B comparison."""

from __future__ import annotations

import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from pydantic import BaseModel

from app.cars import CanonicalGT3Setup, get_car_adapter, has_dedicated_adapter, list_car_adapters
from app.db import (
    get_active_calibration,
    get_lap_with_profile,
    get_observed_setup_bounds,
    get_session,
    get_session_laps,
    list_calibration_profiles,
    list_prediction_audits,
    list_sessions,
    upsert_session_with_laps,
)
from app.parser import extract_and_filter_laps, read_ibt
from app.physics import (
    CalibrationPairSpec,
    apply_setup_changes,
    build_engineer_report,
    refresh_track_profile_for_session,
    run_rsi_calibration,
    run_simulation,
)
from app.services import (
    get_ibt_lap_channels,
    get_ibt_lap_overlay,
    get_ibt_overview,
    refresh_stale_sessions_timing,
)

router = APIRouter(prefix="/api", tags=["tenths"])


class ImportSessionRequest(BaseModel):
    """Request body for importing a local .ibt telemetry file by path."""

    file_path: str
    force_reimport: bool = False


class SimulateRequest(BaseModel):
    """Request body for running virtual setup perturbation simulation."""

    session_id: int
    lap_number: int | None = None
    target_values: dict[str, float] | None = None
    click_deltas: dict[str, float] | None = None
    use_calibration: bool = True


class CalibrateRequest(BaseModel):
    """Request body for fitting Two-Tier RSI empirical calibration multipliers."""

    car_path: str
    track_name: str | None = None
    pairs: list[CalibrationPairSpec] | None = None
    ridge_lambda: float = 0.35


def _ingest_ibt_file(
    file_path: Path,
    force_reimport: bool = False,
    display_file_name: str | None = None,
) -> dict[str, Any]:
    try:
        ibt = read_ibt(file_path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    car_path = str(ibt.player_car_info.get("CarPath") or "").strip()
    car_id_raw = ibt.player_car_info.get("CarID")
    car_id = int(car_id_raw) if car_id_raw is not None else None
    has_profile = has_dedicated_adapter(car_path=car_path, car_id=car_id)
    adapter = get_car_adapter(car_path=car_path, car_id=car_id)

    initial_setup = adapter.extract_setup(ibt.car_setup, ibt.driver_info)
    laps = extract_and_filter_laps(ibt, setup=initial_setup, priors=adapter.priors)

    clean_laps = [lap for lap in laps if lap.summary.is_clean]
    rep_lap = min(clean_laps, key=lambda x: x.summary.duration_sec) if clean_laps else (laps[0] if laps else None)
    live_bias = rep_lap.summary.live_brake_bias_pct if rep_lap else None

    final_setup = adapter.extract_setup(
        ibt.car_setup,
        ibt.driver_info,
        live_brake_bias_pct=live_bias,
    )
    if car_path:
        final_setup.car_path = car_path.lower()
    if ibt.player_car_info.get("CarScreenName"):
        final_setup.car_name = str(ibt.player_car_info["CarScreenName"])

    session_id, already_existed = upsert_session_with_laps(
        ibt=ibt,
        setup=final_setup,
        laps=laps,
        force_reimport=force_reimport,
        display_file_name=display_file_name,
        car_path_override=car_path.lower() if car_path else None,
        has_physics_profile=has_profile,
    )
    refresh_track_profile_for_session(session_id)
    session = get_session(session_id)
    assert session is not None
    return {
        "session_id": session_id,
        "already_existed": already_existed,
        "file_name": session["file_name"],
        "car_path": session["car_path"],
        "car_name": session["car_name"],
        "has_physics_profile": bool(session.get("has_physics_profile", True)),
        "track_name": session["track_name"],
        "track_display_name": session["track_display_name"],
        "clean_lap_count": session["clean_lap_count"],
        "total_lap_count": session["total_lap_count"],
        "best_clean_lap_number": session["best_clean_lap_number"],
        "best_clean_lap_time_sec": session["best_clean_lap_time_sec"],
    }


def _select_lap(
    session: dict[str, Any],
    laps: list[dict[str, Any]],
    requested_lap: int | None,
) -> dict[str, Any]:
    if not laps:
        raise HTTPException(status_code=404, detail=f"Session {session['id']} contains no laps")
    if requested_lap is not None:
        for lap in laps:
            if lap["lap_number"] == requested_lap:
                return lap
        raise HTTPException(
            status_code=404,
            detail=f"Lap {requested_lap} not found in session {session['id']}",
        )
    best_num = session.get("best_clean_lap_number")
    if best_num is not None:
        for lap in laps:
            if lap["lap_number"] == best_num:
                return lap
    clean = [lap for lap in laps if lap["is_clean"]]
    return clean[0] if clean else laps[0]


def _pick_fuel_matched_laps(
    base_laps: list[dict[str, Any]],
    mod_laps: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    base_clean = [lap for lap in base_laps if lap["is_clean"]] or base_laps
    mod_clean = [lap for lap in mod_laps if lap["is_clean"]] or mod_laps

    best_pair: tuple[dict[str, Any], dict[str, Any]] | None = None
    best_score = float("inf")
    for b_lap in base_clean:
        for m_lap in mod_clean:
            b_fuel = b_lap.get("fuel_avg_l")
            m_fuel = m_lap.get("fuel_avg_l")
            fuel_diff = abs(b_fuel - m_fuel) if (b_fuel is not None and m_fuel is not None) else 0.0
            score = fuel_diff + 0.01 * m_lap["duration_sec"]
            if score < best_score:
                best_score = score
                best_pair = (b_lap, m_lap)
    assert best_pair is not None
    return best_pair


def _apply_lap_brake_bias_override(
    setup: CanonicalGT3Setup,
    lap: dict[str, Any],
) -> tuple[CanonicalGT3Setup, list[str]]:
    notes: list[str] = []
    live_bias = lap.get("live_brake_bias_pct")
    updated = setup.model_copy()
    if live_bias is not None and live_bias > 0:
        updated.effective_brake_bias_pct = round(float(live_bias), 2)
        updated.brake_bias_source = "live_telemetry"
        updated.brake_bias_override_delta_pct = round(
            updated.effective_brake_bias_pct - updated.yaml_brake_bias_pct,
            2,
        )
        if abs(updated.brake_bias_override_delta_pct) >= 0.05:
            notes.append(
                f"Live wheel override detected on Lap {lap['lap_number']}: garage YAML was "
                f"{updated.yaml_brake_bias_pct:.1f}%, but you ran {updated.effective_brake_bias_pct:.1f}% "
                f"({updated.brake_bias_override_delta_pct:+.1f}%) via dcBrakeBias."
            )
    return updated, notes


def _build_v2_context_diffs(base_ctx: dict[str, Any], mod_ctx: dict[str, Any]) -> list[dict[str, Any]]:
    labels = {
        "front_toe_mm": ("Front Total Toe", "mm"),
        "lf_camber_deg": ("Left Front Camber", "deg"),
        "rf_camber_deg": ("Right Front Camber", "deg"),
        "lr_camber_deg": ("Left Rear Camber", "deg"),
        "rr_camber_deg": ("Right Rear Camber", "deg"),
        "lr_toe_mm": ("Left Rear Toe", "mm"),
        "rr_toe_mm": ("Right Rear Toe", "mm"),
        "abs_setting": ("ABS Map", "step"),
        "tc_setting": ("Traction Control Map", "step"),
        "throttle_shape": ("Throttle Shape Map", "step"),
    }
    diffs = []
    for key, (label, unit) in labels.items():
        b_val = base_ctx.get(key)
        m_val = mod_ctx.get(key)
        if b_val is None or m_val is None:
            continue
        delta = round(float(m_val) - float(b_val), 3)
        if abs(delta) >= 1e-4:
            diffs.append(
                {
                    "key": key,
                    "label": label,
                    "unit": unit,
                    "baseline": b_val,
                    "modified": m_val,
                    "delta": delta,
                    "note": "Tracked for V2 Tires/Alignment & Electronics context (not simulated in V1).",
                }
            )
    return diffs


def _opt_delta(a: float | None, b: float | None, digits: int = 3) -> float | None:
    if a is None or b is None:
        return None
    return round(float(b) - float(a), digits)


def _assess_rsi_eligibility(
    base_sess: dict[str, Any],
    mod_sess: dict[str, Any],
    base_lap: dict[str, Any],
    mod_lap: dict[str, Any],
    v1_diff_count: int,
) -> dict[str, Any]:
    same_car = base_sess["car_path"] == mod_sess["car_path"]
    same_track = base_sess["track_name"] == mod_sess["track_name"]
    both_clean = bool(base_lap["is_clean"] and mod_lap["is_clean"])

    temp_delta = _opt_delta(base_sess.get("track_temp_c"), mod_sess.get("track_temp_c"), digits=2)
    fuel_delta = _opt_delta(base_lap.get("fuel_avg_l"), mod_lap.get("fuel_avg_l"), digits=2)

    reasons: list[str] = []
    if not same_car:
        reasons.append("Different cars cannot calibrate together.")
    if not same_track:
        reasons.append("Track-level calibration requires both sessions on the same circuit.")
    if not both_clean:
        reasons.append("Both selected laps must be clean flying laps.")
    if v1_diff_count == 0:
        reasons.append("No V1 setup differences detected between these two sessions.")
    if temp_delta is not None and abs(temp_delta) > 8.0:
        reasons.append(f"Track temp changed by {temp_delta:+.1f}°C (>8°C limit for clean aero/grip comparison).")

    eligible = same_car and same_track and both_clean and v1_diff_count > 0 and (
        temp_delta is None or abs(temp_delta) <= 8.0
    )
    return {
        "eligible_for_rsi_calibration": eligible,
        "same_car": same_car,
        "same_track": same_track,
        "both_laps_clean": both_clean,
        "v1_setup_changes_count": v1_diff_count,
        "track_temp_delta_c": temp_delta,
        "fuel_delta_l": fuel_delta,
        "reasons": reasons if reasons else ["Clean apples-to-apples A/B pair ready for Phase 2 RSI calibration."],
    }


@router.get("/health")
def health_check() -> dict[str, str]:
    """Verify backend API availability."""
    return {"status": "ok", "phase": "phase_4"}


def _discover_watched_telemetry_dirs(repo_root: Path) -> list[tuple[Path, str]]:
    """Return distinct existing telemetry directories to scan read-only."""
    home = Path.home()
    candidates: list[tuple[Path, str]] = [
        (repo_root / "Telemetry Files", "Telemetry Files"),
        (home / "Documents" / "iRacing" / "telemetry", "Documents\\iRacing\\telemetry"),
        (home / "OneDrive" / "Documents" / "iRacing" / "telemetry", "OneDrive iRacing telemetry"),
    ]
    onedrive_env = os.environ.get("OneDrive")
    if onedrive_env:
        candidates.append((Path(onedrive_env) / "Documents" / "iRacing" / "telemetry", "OneDrive iRacing telemetry"))

    seen_dirs: set[str] = set()
    active_dirs: list[tuple[Path, str]] = []
    for folder_path, label in candidates:
        try:
            resolved = folder_path.resolve()
            if not resolved.is_dir():
                continue
        except OSError:
            continue
        key = str(resolved).lower()
        if key in seen_dirs:
            continue
        seen_dirs.add(key)
        active_dirs.append((resolved, label))
    return active_dirs


@router.get("/local-files")
def list_local_telemetry_files() -> dict[str, Any]:
    """Scan local Telemetry Files/ and Documents\\iRacing\\telemetry\\ folders (read-only) for .ibt files."""
    repo_root = Path(__file__).resolve().parents[3]
    watched_dirs = _discover_watched_telemetry_dirs(repo_root)
    existing = list_sessions()
    by_name = {s["file_name"]: s["id"] for s in existing}
    by_path: dict[str, int] = {}
    for s in existing:
        try:
            by_path[str(Path(s["file_path"]).resolve()).lower()] = int(s["id"])
        except OSError:
            pass

    now_epoch = time.time()
    seen_files: set[str] = set()
    files: list[dict[str, Any]] = []
    for folder_path, source_label in watched_dirs:
        try:
            entries = list(folder_path.glob("*.ibt"))
        except OSError:
            continue
        for entry in entries:
            try:
                resolved = entry.resolve()
                resolved_key = str(resolved).lower()
                if resolved_key in seen_files or not resolved.is_file():
                    continue
                seen_files.add(resolved_key)
                st = resolved.stat()
            except OSError:
                continue

            session_id = by_path.get(resolved_key) or by_name.get(resolved.name)
            mtime = float(st.st_mtime)
            files.append(
                {
                    "file_name": resolved.name,
                    "file_path": str(resolved),
                    "size_mb": round(st.st_size / (1024 * 1024), 2),
                    "already_imported": session_id is not None,
                    "session_id": session_id,
                    "source_folder": source_label,
                    "modified_epoch": round(mtime, 3),
                    "is_ready": (now_epoch - mtime) >= 3.0,
                }
            )

    files.sort(key=lambda item: (-float(item["modified_epoch"]), item["file_name"].lower()))
    return {
        "folder": "Telemetry Files",
        "watched_folders": [str(p) for p, _ in watched_dirs],
        "files": files,
    }


@router.get("/cars")
def get_cars() -> dict[str, Any]:
    """List supported GT3 Car Profile Adapters."""
    cars = []
    for adapter in list_car_adapters():
        cars.append(
            {
                "car_path": adapter.car_path,
                "car_id": adapter.car_id,
                "display_name": adapter.display_name,
                "priors": adapter.priors.model_dump(),
                "parameter_count": len(adapter.parameter_specs()),
            }
        )
    return {"cars": cars}


@router.get("/cars/{car_path}")
def get_car_detail(car_path: str) -> dict[str, Any]:
    """Return full specs, legal click limits, and Setup Coach guides for a car."""
    adapter = get_car_adapter(car_path=car_path)
    if adapter.car_path != car_path.lower():
        raise HTTPException(status_code=404, detail=f"Car profile not found: {car_path}")
    return {
        "car_path": adapter.car_path,
        "car_id": adapter.car_id,
        "display_name": adapter.display_name,
        "priors": adapter.priors.model_dump(),
        "parameters": [spec.model_dump() for spec in adapter.parameter_specs()],
    }


@router.post("/sessions/import")
def import_session(req: ImportSessionRequest) -> dict[str, Any]:
    """Import an .ibt file from a local Windows path into SQLite."""
    return _ingest_ibt_file(Path(req.file_path), force_reimport=req.force_reimport)


@router.post("/sessions/upload")
async def upload_session(
    file: UploadFile = File(...),
    force_reimport: bool = Query(default=False),
) -> dict[str, Any]:
    """Upload an .ibt file from the browser, parse it, and store in SQLite."""
    filename = file.filename or "uploaded.ibt"
    if not filename.lower().endswith(".ibt"):
        raise HTTPException(status_code=400, detail="Only .ibt telemetry files are supported.")
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir) / Path(filename).name
        with open(tmp_path, "wb") as out_fh:
            shutil.copyfileobj(file.file, out_fh)
        return _ingest_ibt_file(tmp_path, force_reimport=force_reimport, display_file_name=Path(filename).name)


@router.get("/sessions")
def get_sessions() -> dict[str, Any]:
    """List all imported .ibt sessions (auto-upgrading stale timing rows on first load)."""
    refresh_stale_sessions_timing()
    sessions = list_sessions()
    summaries = []
    for s in sessions:
        summaries.append(
            {
                "id": s["id"],
                "file_name": s["file_name"],
                "imported_at": s["imported_at"],
                "car_path": s["car_path"],
                "car_name": s["car_name"],
                "has_physics_profile": bool(s.get("has_physics_profile", True)),
                "track_name": s["track_name"],
                "track_display_name": s["track_display_name"],
                "track_temp_c": s["track_temp_c"],
                "setup_name": s["setup_name"],
                "setup_modified": s["setup_modified"],
                "best_clean_lap_number": s["best_clean_lap_number"],
                "best_clean_lap_time_sec": s["best_clean_lap_time_sec"],
                "clean_lap_count": s["clean_lap_count"],
                "total_lap_count": s["total_lap_count"],
            }
        )
    return {"sessions": summaries}


@router.get("/sessions/compare")
def compare_sessions(
    base_id: int = Query(..., description="Baseline session ID"),
    mod_id: int = Query(..., description="Modified session ID"),
    base_lap: int | None = Query(default=None, description="Explicit baseline lap number"),
    mod_lap: int | None = Query(default=None, description="Explicit modified lap number"),
    match_fuel: bool = Query(default=True, description="Automatically match clean laps by closest fuel load"),
) -> dict[str, Any]:
    """Compare two imported .ibt sessions: exact setup diffs, Setup Coach tips, and real telemetry deltas."""
    base_sess = get_session(base_id)
    mod_sess = get_session(mod_id)
    if base_sess is None:
        raise HTTPException(status_code=404, detail=f"Baseline session {base_id} not found")
    if mod_sess is None:
        raise HTTPException(status_code=404, detail=f"Modified session {mod_id} not found")

    base_laps = get_session_laps(base_id)
    mod_laps = get_session_laps(mod_id)

    if base_lap is None and mod_lap is None and match_fuel:
        sel_base, sel_mod = _pick_fuel_matched_laps(base_laps, mod_laps)
        selection_mode = "fuel_matched_clean"
    else:
        sel_base = _select_lap(base_sess, base_laps, base_lap)
        sel_mod = _select_lap(mod_sess, mod_laps, mod_lap)
        selection_mode = "explicit_or_fastest_clean"

    base_setup = CanonicalGT3Setup.model_validate(base_sess["canonical_setup"])
    mod_setup = CanonicalGT3Setup.model_validate(mod_sess["canonical_setup"])

    base_setup, base_notes = _apply_lap_brake_bias_override(base_setup, sel_base)
    mod_setup, mod_notes = _apply_lap_brake_bias_override(mod_setup, sel_mod)

    adapter = get_car_adapter(car_path=base_sess["car_path"], car_id=base_sess.get("car_id"))
    v1_diffs = adapter.diff_setups(base_setup, mod_setup)
    v2_diffs = _build_v2_context_diffs(base_setup.v2_context, mod_setup.v2_context)

    telemetry_deltas = {
        "lap_time_sec": _opt_delta(sel_base["duration_sec"], sel_mod["duration_sec"], digits=3),
        "best_clean_lap_time_sec": _opt_delta(
            base_sess.get("best_clean_lap_time_sec"),
            mod_sess.get("best_clean_lap_time_sec"),
            digits=3,
        ),
        "fuel_avg_l": _opt_delta(sel_base.get("fuel_avg_l"), sel_mod.get("fuel_avg_l"), digits=3),
        "max_speed_mps": _opt_delta(sel_base["max_speed_mps"], sel_mod["max_speed_mps"], digits=2),
        "hs_avg_lf_mm": _opt_delta(sel_base.get("hs_avg_lf_mm"), sel_mod.get("hs_avg_lf_mm"), digits=2),
        "hs_avg_rf_mm": _opt_delta(sel_base.get("hs_avg_rf_mm"), sel_mod.get("hs_avg_rf_mm"), digits=2),
        "hs_avg_lr_mm": _opt_delta(sel_base.get("hs_avg_lr_mm"), sel_mod.get("hs_avg_lr_mm"), digits=2),
        "hs_avg_rr_mm": _opt_delta(sel_base.get("hs_avg_rr_mm"), sel_mod.get("hs_avg_rr_mm"), digits=2),
        "hs_avg_cfsr_mm": _opt_delta(sel_base.get("hs_avg_cfsr_mm"), sel_mod.get("hs_avg_cfsr_mm"), digits=2),
        "min_lf_mm": _opt_delta(sel_base.get("min_lf_mm"), sel_mod.get("min_lf_mm"), digits=2),
        "min_rf_mm": _opt_delta(sel_base.get("min_rf_mm"), sel_mod.get("min_rf_mm"), digits=2),
        "min_lr_mm": _opt_delta(sel_base.get("min_lr_mm"), sel_mod.get("min_lr_mm"), digits=2),
        "min_rr_mm": _opt_delta(sel_base.get("min_rr_mm"), sel_mod.get("min_rr_mm"), digits=2),
        "min_cfsr_mm": _opt_delta(sel_base.get("min_cfsr_mm"), sel_mod.get("min_cfsr_mm"), digits=2),
        "bottoming_pct": _opt_delta(sel_base.get("bottoming_pct"), sel_mod.get("bottoming_pct"), digits=3),
    }

    rsi_eligibility = _assess_rsi_eligibility(base_sess, mod_sess, sel_base, sel_mod, len(v1_diffs))

    return {
        "selection_mode": selection_mode,
        "baseline": {
            "session_id": base_id,
            "file_name": base_sess["file_name"],
            "lap": sel_base,
            "setup": base_setup.model_dump(),
        },
        "modified": {
            "session_id": mod_id,
            "file_name": mod_sess["file_name"],
            "lap": sel_mod,
            "setup": mod_setup.model_dump(),
        },
        "live_override_notes": base_notes + mod_notes,
        "v1_setup_diffs": [d.model_dump() for d in v1_diffs],
        "v2_context_diffs": v2_diffs,
        "telemetry_deltas": telemetry_deltas,
        "rsi_pair_eligibility": rsi_eligibility,
    }


@router.get("/sessions/{session_id}/baseline")
def get_session_baseline(
    session_id: int,
    lap_number: int | None = Query(default=None, description="Specific lap number to inspect"),
) -> dict[str, Any]:
    """Return baseline setup, clean laps, telemetry profile, Setup Coach specs, and RSI badge."""
    session = get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail=f"Session {session_id} not found")

    laps = get_session_laps(session_id)
    selected = _select_lap(session, laps, lap_number)
    lap_with_profile = get_lap_with_profile(session_id, selected["lap_number"])
    assert lap_with_profile is not None

    canonical = CanonicalGT3Setup.model_validate(session["canonical_setup"])
    canonical, override_notes = _apply_lap_brake_bias_override(canonical, selected)

    adapter = get_car_adapter(car_path=session["car_path"], car_id=session.get("car_id"))
    calibration = get_active_calibration(session["car_path"], session["track_name"])

    return {
        "session": {
            "id": session["id"],
            "file_name": session["file_name"],
            "car_path": session["car_path"],
            "car_name": session["car_name"],
            "has_physics_profile": bool(session.get("has_physics_profile", True)),
            "track_name": session["track_name"],
            "track_display_name": session["track_display_name"],
            "track_length_km": session["track_length_km"],
            "track_temp_c": session["track_temp_c"],
            "air_temp_c": session["air_temp_c"],
            "setup_name": session["setup_name"],
            "setup_modified": session["setup_modified"],
        },
        "canonical_setup": canonical.model_dump(),
        "live_override_notes": override_notes,
        "laps": laps,
        "selected_lap": {
            key: val for key, val in lap_with_profile.items() if key != "binned_profile"
        },
        "profile": lap_with_profile["binned_profile"],
        "parameter_specs": [spec.model_dump() for spec in adapter.parameter_specs()],
        "priors": adapter.priors.model_dump(),
        "observed_bounds": get_observed_setup_bounds(session["car_path"]),
        "calibration": calibration,
    }


@router.post("/simulate")
def simulate_setup(req: SimulateRequest) -> dict[str, Any]:
    """Simulate virtual setup changes on top of a baseline .ibt lap."""
    session = get_session(req.session_id)
    if session is None:
        raise HTTPException(status_code=404, detail=f"Session {req.session_id} not found")

    laps = get_session_laps(req.session_id)
    selected = _select_lap(session, laps, req.lap_number)
    lap_with_profile = get_lap_with_profile(req.session_id, selected["lap_number"])
    assert lap_with_profile is not None

    base_setup = CanonicalGT3Setup.model_validate(session["canonical_setup"])
    base_setup, override_notes = _apply_lap_brake_bias_override(base_setup, selected)

    adapter = get_car_adapter(car_path=session["car_path"], car_id=session.get("car_id"))
    target_setup = apply_setup_changes(
        base_setup=base_setup,
        adapter=adapter,
        target_values=req.target_values,
        click_deltas=req.click_deltas,
    )

    if req.use_calibration:
        cal_info = get_active_calibration(session["car_path"], session["track_name"])
    else:
        cal_info = {
            "status": "uncalibrated",
            "badge": "Physics Estimate (Uncalibrated)",
            "multipliers": {},
            "sample_pair_count": 0,
        }

    observed_bounds = get_observed_setup_bounds(session["car_path"])
    result = run_simulation(
        profile=lap_with_profile["binned_profile"],
        base_setup=base_setup,
        target_setup=target_setup,
        adapter=adapter,
        calibration_info=cal_info,
        observed_bounds=observed_bounds,
    )
    result["session_id"] = req.session_id
    result["lap_number"] = selected["lap_number"]
    result["live_override_notes"] = override_notes
    return result


@router.post("/calibrate")
def calibrate_rsi(req: CalibrateRequest) -> dict[str, Any]:
    """Run Two-Tier RSI calibration from imported A/B .ibt pairs and update SQLite."""
    result = run_rsi_calibration(
        car_path=req.car_path,
        track_name=req.track_name,
        pairs=req.pairs,
        ridge_lambda=req.ridge_lambda,
    )
    return result.model_dump()


@router.get("/calibration/{car_path}")
def get_calibration_status(
    car_path: str,
    track_name: str | None = Query(default=None, description="Optional track name for Tier 2 lookup"),
) -> dict[str, Any]:
    """Return active RSI calibration profiles, user-data observed bounds, and prediction audits."""
    active_tier = get_active_calibration(car_path, track_name=track_name)
    global_tier = get_active_calibration(car_path, track_name=None)
    return {
        "car_path": car_path,
        "track_name": track_name,
        "active": active_tier,
        "car_global": global_tier,
        "observed_bounds": get_observed_setup_bounds(car_path),
        "profile_history": list_calibration_profiles(car_path),
        "audits": list_prediction_audits(car_path),
    }


@router.get("/sessions/{session_id}/engineer")
def get_session_engineer_report(
    session_id: int,
    lap_number: int | None = Query(default=None, description="Specific lap number to audit"),
    compare_session_id: int | None = Query(default=None, description="Prior session ID for Setup-vs-Driver debrief"),
    target_archetype: str | None = Query(default=None, description="Upcoming track style for cross-track transfer guidance"),
    run_mode: str = Query(default="race", description="Target run mode: 'qualifying' (2-lap peak) or 'race' (long-run pace)"),
) -> dict[str, Any]:
    """Run Find Speed coaching audit, Q vs Race experiments, Setup-vs-Driver debrief, and track memory."""
    mode = "qualifying" if run_mode.lower().startswith("q") else "race"
    report = build_engineer_report(
        session_id=session_id,
        lap_number=lap_number,
        compare_session_id=compare_session_id,
        target_archetype=target_archetype,
        run_mode=mode,
    )
    if report is None:
        raise HTTPException(status_code=404, detail=f"Session {session_id} or its laps could not be found")
    return report.model_dump()


@router.get("/sessions/{session_id}/ibt/overview")
def get_ibt_reader_overview(session_id: int) -> dict[str, Any]:
    """Complete IBT Reader overview: exact MoTeC/iRacing lap table, stint drop-off, channel catalog, and full YAML setup."""
    data = get_ibt_overview(session_id)
    if data is None:
        raise HTTPException(status_code=404, detail=f"Session {session_id} not found")
    return data


@router.get("/sessions/{session_id}/ibt/channels")
def get_ibt_reader_channels(
    session_id: int,
    lap_number: int = Query(..., description="Lap number to inspect"),
    channels: str = Query(default="Speed,Throttle,Brake,SteeringWheelAngle", description="Comma-separated .ibt channel names"),
    points: int = Query(default=1000, ge=200, le=2000),
) -> dict[str, Any]:
    """Extract arbitrary 60Hz .ibt channels for a lap on-demand (up to 8 channels)."""
    ch_list = [c.strip() for c in channels.split(",") if c.strip()]
    data = get_ibt_lap_channels(session_id, lap_number, ch_list, points=points)
    if data is None:
        raise HTTPException(status_code=404, detail=f"Session {session_id} or Lap {lap_number} not found")
    return data


@router.get("/ibt/overlay")
def get_ibt_reader_overlay(
    base_session_id: int = Query(..., description="Lap A session ID"),
    base_lap: int = Query(..., description="Lap A lap number"),
    comp_session_id: int = Query(..., description="Lap B session ID"),
    comp_lap: int = Query(..., description="Lap B lap number"),
    channels: str = Query(default="Speed,Throttle,Brake,SteeringWheelAngle", description="Comma-separated channels to overlay"),
) -> dict[str, Any]:
    """Overlay any two laps (same stint or two different .ibt files) with exact Time Delta trace and setup diffs."""
    ch_list = [c.strip() for c in channels.split(",") if c.strip()]
    data = get_ibt_lap_overlay(base_session_id, base_lap, comp_session_id, comp_lap, channel_names=ch_list)
    if data is None:
        raise HTTPException(status_code=404, detail="One or both laps could not be found for overlay comparison")
    return data
