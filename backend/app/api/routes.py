"""REST API endpoints for Phase 1: .ibt import, baseline inspection, Car Profiles & A/B comparison."""

from __future__ import annotations

import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, field_validator

from app.cars import CanonicalGT3Setup, get_car_adapter, has_dedicated_adapter, list_car_adapters
from app.version import APP_VERSION
from app.db import (
    create_ibt_layout,
    create_ibt_math_channel,
    delete_active_ibt_layout,
    delete_car_tech_rules,
    delete_doe_study,
    delete_ibt_layout,
    delete_ibt_math_channel,
    get_active_calibration,
    get_active_ibt_layout,
    get_car_tech_rules,
    get_lap_with_profile,
    get_observed_setup_bounds,
    get_session,
    get_session_laps,
    get_user_settings,
    list_calibration_profiles,
    list_doe_studies,
    list_ibt_layouts,
    list_prediction_audits,
    list_sessions,
    list_sessions_with_raw_setup,
    save_active_ibt_layout,
    save_user_settings,
    update_ibt_layout,
    update_ibt_math_channel,
    update_session_metadata,
    upsert_builtin_math_pref,
    upsert_car_tech_rules,
    upsert_engineer_stint_prefs,
    upsert_session_with_laps,
)
from app.parser import extract_and_filter_laps, read_ibt
from app.physics import (
    CalibrationPairSpec,
    CrewBriefRequest,
    DoeAnalyzeRequest,
    DoeMatrixRequest,
    EngineeringSimulateRequest,
    JarvisAskRequest,
    WeatherOverride,
    analyze_doe_track,
    answer_jarvis_question,
    apply_setup_changes,
    build_ab_engineering_debrief,
    build_crew_chief_brief,
    build_engineer_report,
    build_lean_engineer_brief,
    extract_weather_from_session,
    fit_static_output_model,
    generate_doe_matrix,
    get_car_twin_summary,
    get_crew_context,
    mark_doe_row_failed_tech,
    match_study_runs_to_sessions,
    simulate_car_twin_setup,
    synthesize_hybrid_engineering_plans,
    refresh_track_profile_for_session,
    run_rsi_calibration,
    run_simulation,
)
from app.services import (
    auto_calibrate_if_needed,
    build_car_spatial_setup,
    build_multi_lap_shock_histograms,
    check_for_updates,
    evaluate_watch_metrics_for_lap,
    get_ibt_lap_channels,
    get_ibt_lap_overlay,
    get_ibt_multi_lap_overlay,
    get_ibt_overview,
    get_math_catalog_for_scope,
    get_session_lap_summaries,
    get_update_status,
    ingest_ibt_file,
    install_downloaded_update,
    preview_ibt_math_formula,
    refresh_stale_sessions_timing,
    start_update_download,
    sync_telemetry_library,
)
from app.services.math_engine import (
    BUILTIN_MATH_BY_KEY,
    MathFormulaError,
    validate_and_extract_dependencies,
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
    weather_override: WeatherOverride | None = None


class CalibrateRequest(BaseModel):
    """Request body for fitting Two-Tier RSI empirical calibration multipliers."""

    car_path: str
    track_name: str | None = None
    pairs: list[CalibrationPairSpec] | None = None
    ridge_lambda: float = 0.35


class UpdateSettingsRequest(BaseModel):
    """Request body for persisting Tenths user preferences."""

    units: Literal["metric", "standard"] | None = None
    theme: Literal["S4SGoldBlue", "StealthDark", "S4SGoldBlueLight"] | None = None
    font_scale: float | None = None
    high_contrast: bool | None = None
    default_tab: Literal["speed", "setup", "reader", "doe"] | None = None
    show_experimental_tabs: bool | None = None

    @field_validator("font_scale")
    @classmethod
    def _validate_font_scale(cls, value: float | None) -> float | None:
        if value is None:
            return None
        rounded = round(float(value), 2)
        if rounded not in {0.9, 1.0, 1.15, 1.3, 1.45}:
            raise ValueError("font_scale must be one of 0.9, 1.0, 1.15, 1.3, 1.45")
        return rounded


class LayoutPanelPayload(BaseModel):
    """One chart strip inside a saved or active IBT channel layout."""

    id: str | None = None
    title: str | None = None
    channels: list[str]


class CreateIbtLayoutRequest(BaseModel):
    """Request body for saving a new named IBT channel layout."""

    name: str = ""
    scope_type: Literal["default", "car_group", "car"] = "default"
    scope_value: str | None = ""
    panels: list[LayoutPanelPayload]
    is_default_for_scope: bool = False
    active_mode: Literal["channels", "overlay"] | None = None


class UpdateIbtLayoutRequest(BaseModel):
    """Request body for updating an existing named IBT channel layout."""

    name: str | None = None
    scope_type: Literal["default", "car_group", "car"] | None = None
    scope_value: str | None = None
    panels: list[LayoutPanelPayload] | None = None
    is_default_for_scope: bool | None = None


class SaveActiveIbtLayoutRequest(BaseModel):
    """Request body for persisting the sticky working layout for a mode & scope."""

    mode: Literal["channels", "overlay"]
    scope_type: Literal["default", "car_group", "car"] = "default"
    scope_value: str | None = ""
    layout_id: int | None = None
    panels: list[LayoutPanelPayload]


class CreateIbtMathRequest(BaseModel):
    """Request body for creating a custom telemetry math channel."""

    name: str
    formula: str
    unit: str = ""
    description: str = ""
    scope_type: Literal["default", "car_group", "car"] = "default"
    scope_value: str | None = ""
    watch_enabled: bool = False
    alert_op: Literal["lt", "gt"] | None = None
    alert_threshold: float | None = None
    alert_label: str | None = None


class UpdateIbtMathRequest(BaseModel):
    """Request body for updating a custom telemetry math channel."""

    name: str | None = None
    formula: str | None = None
    unit: str | None = None
    description: str | None = None
    scope_type: Literal["default", "car_group", "car"] | None = None
    scope_value: str | None = None
    watch_enabled: bool | None = None
    alert_op: Literal["lt", "gt"] | None = None
    alert_threshold: float | None = None
    alert_label: str | None = None
    clear_alert: bool = False


class UpdateBuiltinMathPrefRequest(BaseModel):
    """Request body for updating watch/alert settings on a built-in Math_* channel."""

    watch_enabled: bool
    alert_op: Literal["lt", "gt"] | None = None
    alert_threshold: float | None = None
    alert_label: str | None = None


class PreviewMathFormulaRequest(BaseModel):
    """Request body for live formula validation & preview against a lap."""

    lap_number: int | None = None
    formula: str
    unit: str = ""


def _ingest_ibt_file(
    file_path: Path,
    force_reimport: bool = False,
    display_file_name: str | None = None,
) -> dict[str, Any]:
    try:
        res = ingest_ibt_file(
            file_path,
            force_reimport=force_reimport,
            display_file_name=display_file_name,
            require_complete_lap=False,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    auto_calibrate_if_needed(str(res["car_path"]), track_name=str(res["track_name"]))
    res.pop("skipped", None)
    return res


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
    return {"status": "ok", "version": APP_VERSION, "phase": "phase_4"}


@router.get("/settings")
def read_user_settings() -> dict[str, Any]:
    """Return permanently saved user preferences (units, theme, text scale, contrast, startup tab)."""
    settings, has_saved = get_user_settings()
    return {"settings": settings, "has_saved_settings": has_saved}


@router.put("/settings")
def update_user_settings(req: UpdateSettingsRequest) -> dict[str, Any]:
    """Persist user preferences into local SQLite storage."""
    updates = req.model_dump(exclude_none=True)
    merged = save_user_settings(updates)
    return {"settings": merged, "has_saved_settings": True}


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


@router.post("/library/sync")
def sync_telemetry_library_endpoint() -> dict[str, Any]:
    """Scan local telemetry folders, absorb any .ibt with >= 1 complete lap, and auto-run RSI."""
    repo_root = Path(__file__).resolve().parents[3]
    watched_dirs = _discover_watched_telemetry_dirs(repo_root)
    return sync_telemetry_library(watched_dirs)


@router.get("/crew/context")
def get_crew_chief_context() -> dict[str, Any]:
    """Return driven cars, tracks, latest weather, and past setups (without raw filenames)."""
    return get_crew_context()


@router.post("/crew/brief")
def post_crew_chief_brief(req: CrewBriefRequest) -> dict[str, Any]:
    """Think over earned history, today's weather, and driver feel prompt to propose next exploration."""
    brief = build_crew_chief_brief(req)
    if brief is None:
        raise HTTPException(status_code=404, detail=f"No telemetry found for car '{req.car_path}' yet.")
    return brief


@router.post("/crew/ask")
def post_crew_chief_ask(req: JarvisAskRequest) -> dict[str, Any]:
    """Run live physics, camber/spring, shock histogram, or memory calculations for any driver question."""
    if not (req.question or "").strip():
        raise HTTPException(status_code=400, detail="Please enter a question or what-if setup change.")
    ans = answer_jarvis_question(req)
    if ans is None:
        raise HTTPException(status_code=404, detail=f"No telemetry found for car '{req.car_path}' yet.")
    return ans.model_dump()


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
    if not has_dedicated_adapter(car_path=car_path):
        raise HTTPException(status_code=404, detail=f"Car profile not found: {car_path}")
    adapter = get_car_adapter(car_path=car_path)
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
                "recorded_at": s.get("recorded_at"),
                "is_starred": bool(s.get("is_starred", False)),
                "driver_note": s.get("driver_note") or "",
                "session_context": s.get("session_context") or "solo_practice",
                "car_path": s["car_path"],
                "car_name": s["car_name"],
                "has_physics_profile": bool(s.get("has_physics_profile", True)),
                "track_name": s["track_name"],
                "track_display_name": s["track_display_name"],
                "track_temp_c": s["track_temp_c"],
                "air_temp_c": s.get("air_temp_c"),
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
    base_weather = extract_weather_from_session(session)
    result = run_simulation(
        profile=lap_with_profile["binned_profile"],
        base_setup=base_setup,
        target_setup=target_setup,
        adapter=adapter,
        calibration_info=cal_info,
        observed_bounds=observed_bounds,
        base_weather=base_weather,
        weather_override=req.weather_override,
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
    """Extract arbitrary 60Hz .ibt channels for a lap on-demand (up to 16 channels)."""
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


class UpdateSessionMetaRequest(BaseModel):
    """Request body for starring a run, saving a 1-line driver note, or tagging session context."""

    is_starred: bool | None = None
    driver_note: str | None = None
    session_context: Literal["solo_practice", "qualifying", "race"] | None = None


class MultiShockRequest(BaseModel):
    """Request body for 1..4 lap normalized 4-corner shock velocity histograms."""

    laps: list[LapSelectionRef]


class EngineerStintPrefsRequest(BaseModel):
    """Request body for saving car/track Qualifying vs Long-Run target lap preferences."""

    car_path: str
    track_name: str = ""
    mode: Literal["qualifying", "long_run"] = "long_run"
    qual_laps: int = 2
    long_run_laps: int = 30


class LapSelectionRef(BaseModel):
    """Single lap reference (session + lap number) for multi-lap telemetry overlay."""

    session_id: int
    lap_number: int


class MultiOverlayRequest(BaseModel):
    """Request body for 1..4 lap synchronized telemetry overlay + 2D Track Map."""

    laps: list[LapSelectionRef]
    ref_index: int = 0
    channels: list[str] = ["Speed", "Throttle", "Brake", "SteeringWheelAngle"]
    points: int = 1200
    x_axis_mode: Literal["distance", "time"] = "distance"


@router.patch("/sessions/{session_id}/meta")
def patch_session_meta(session_id: int, req: UpdateSessionMetaRequest) -> dict[str, Any]:
    """Star/unstar a run, save a quick driver note, or tag solo_practice/qualifying/race."""
    updated = update_session_metadata(
        session_id=session_id,
        is_starred=req.is_starred,
        driver_note=req.driver_note,
        session_context=req.session_context,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Session {session_id} not found")
    return {
        "session": {
            "id": updated["id"],
            "file_name": updated["file_name"],
            "imported_at": updated["imported_at"],
            "recorded_at": updated.get("recorded_at"),
            "is_starred": bool(updated.get("is_starred", False)),
            "driver_note": updated.get("driver_note") or "",
            "session_context": updated.get("session_context") or "solo_practice",
            "car_path": updated["car_path"],
            "car_name": updated["car_name"],
            "has_physics_profile": bool(updated.get("has_physics_profile", True)),
            "track_name": updated["track_name"],
            "track_display_name": updated["track_display_name"],
            "track_temp_c": updated["track_temp_c"],
            "air_temp_c": updated.get("air_temp_c"),
            "setup_name": updated["setup_name"],
            "setup_modified": updated["setup_modified"],
            "best_clean_lap_number": updated["best_clean_lap_number"],
            "best_clean_lap_time_sec": updated["best_clean_lap_time_sec"],
            "clean_lap_count": updated["clean_lap_count"],
            "total_lap_count": updated["total_lap_count"],
        }
    }


@router.get("/sessions/{session_id}/laps")
def get_session_laps_fast(session_id: int) -> dict[str, Any]:
    """Return exact lap summaries for expanding a run in the Runs & Laps Explorer."""
    data = get_session_lap_summaries(session_id)
    if data is None:
        raise HTTPException(status_code=404, detail=f"Session {session_id} not found")
    return data


@router.post("/ibt/multi-overlay")
def post_ibt_multi_overlay(req: MultiOverlayRequest) -> dict[str, Any]:
    """Load 1..4 laps (same run or across runs) with exact Time Delta, setup diffs, and GPS Track Map."""
    if not req.laps or len(req.laps) > 4:
        raise HTTPException(status_code=400, detail="Select between 1 and 4 laps to plot.")
    data = get_ibt_multi_lap_overlay(
        laps=[{"session_id": l.session_id, "lap_number": l.lap_number} for l in req.laps],
        channel_names=req.channels,
        ref_index=req.ref_index,
        points=req.points,
        x_axis_mode=req.x_axis_mode,
    )
    if data is None:
        raise HTTPException(status_code=404, detail="One or more selected laps could not be loaded.")
    return data


@router.get("/sessions/{session_id}/setup-blueprint")
def get_session_setup_blueprint(
    session_id: int,
    compare_session_ids: str | None = Query(default=None, description="Comma-separated compare session IDs"),
) -> dict[str, Any]:
    """Return Car-Spatial Setup Blueprint (Front/LF/RF/Center/LR/RR/Rear) with optional multi-run diffs."""
    comp_ids: list[int] = []
    if compare_session_ids:
        for tok in compare_session_ids.split(","):
            tok = tok.strip()
            if tok.isdigit():
                comp_ids.append(int(tok))
    data = build_car_spatial_setup(session_id, compare_session_ids=comp_ids)
    if data is None:
        raise HTTPException(status_code=404, detail=f"Session {session_id} not found")
    return data


@router.get("/ibt/layouts")
def list_saved_ibt_layouts(
    car_path: str | None = Query(default=None, description="Optional CarPath filter"),
    car_group: str | None = Query(default=None, description="Optional car group filter"),
) -> dict[str, Any]:
    """Return saved custom IBT channel layouts and resolved sticky active layouts."""
    layouts = list_ibt_layouts(car_path=car_path, car_group=car_group)
    return {
        "layouts": layouts,
        "active_channels": get_active_ibt_layout("channels", car_path=car_path, car_group=car_group),
        "active_overlay": get_active_ibt_layout("overlay", car_path=car_path, car_group=car_group),
    }


@router.post("/ibt/layouts")
def create_saved_ibt_layout(req: CreateIbtLayoutRequest) -> dict[str, Any]:
    """Create a named custom IBT channel layout scoped to default, car_group, or car."""
    try:
        layout = create_ibt_layout(
            name=req.name,
            scope_type=req.scope_type,
            scope_value=req.scope_value,
            panels=[p.model_dump() for p in req.panels],
            is_default_for_scope=req.is_default_for_scope,
            active_mode=req.active_mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"layout": layout}


@router.put("/ibt/layouts/active")
def put_active_ibt_layout(req: SaveActiveIbtLayoutRequest) -> dict[str, Any]:
    """Persist the sticky working layout for Channel Inspector or 2-Lap Overlay."""
    try:
        active = save_active_ibt_layout(
            mode=req.mode,
            scope_type=req.scope_type,
            scope_value=req.scope_value,
            panels=[p.model_dump() for p in req.panels],
            layout_id=req.layout_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"active": active}


@router.delete("/ibt/layouts/active")
def clear_active_ibt_layout_endpoint(
    mode: Literal["channels", "overlay"] = Query(...),
    scope_type: Literal["default", "car_group", "car"] = Query(...),
    scope_value: str | None = Query(default=""),
) -> dict[str, Any]:
    """Remove a sticky layout override for a car/group so parent scope takes effect."""
    try:
        cleared = delete_active_ibt_layout(
            mode=mode,
            scope_type=scope_type,
            scope_value=scope_value,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"cleared": cleared}


@router.put("/ibt/layouts/{layout_id}")
def update_saved_ibt_layout(layout_id: int, req: UpdateIbtLayoutRequest) -> dict[str, Any]:
    """Update a named custom IBT channel layout."""
    try:
        updated = update_ibt_layout(
            layout_id=layout_id,
            name=req.name,
            scope_type=req.scope_type,
            scope_value=req.scope_value,
            panels=[p.model_dump() for p in req.panels] if req.panels is not None else None,
            is_default_for_scope=req.is_default_for_scope,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Layout {layout_id} not found")
    return {"layout": updated}


@router.delete("/ibt/layouts/{layout_id}")
def delete_saved_ibt_layout(layout_id: int) -> dict[str, Any]:
    """Delete a named custom IBT channel layout."""
    deleted = delete_ibt_layout(layout_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Layout {layout_id} not found")
    return {"deleted": True, "layout_id": layout_id}


@router.get("/ibt/math")
def list_ibt_math_definitions(
    car_path: str | None = Query(default=None, description="Optional CarPath filter"),
    car_group: str | None = Query(default=None, description="Optional car group filter"),
) -> dict[str, Any]:
    """Return built-in Racing Math Pack, scoped custom math channels, and formula function docs."""
    return get_math_catalog_for_scope(car_path=car_path, car_group=car_group)


@router.post("/ibt/math")
def create_custom_ibt_math(req: CreateIbtMathRequest) -> dict[str, Any]:
    """Create a validated custom math channel in SQLite."""
    try:
        validate_and_extract_dependencies(req.formula)
        item = create_ibt_math_channel(
            name=req.name,
            formula=req.formula,
            unit=req.unit,
            description=req.description,
            scope_type=req.scope_type,
            scope_value=req.scope_value,
            watch_enabled=req.watch_enabled,
            alert_op=req.alert_op,
            alert_threshold=req.alert_threshold,
            alert_label=req.alert_label,
        )
    except (MathFormulaError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"math_channel": item}


@router.put("/ibt/math/builtin/{channel_key}")
def update_builtin_math_preferences(channel_key: str, req: UpdateBuiltinMathPrefRequest) -> dict[str, Any]:
    """Toggle Watch Metric or alert rule for a built-in Math_* channel."""
    if channel_key not in BUILTIN_MATH_BY_KEY:
        raise HTTPException(status_code=404, detail=f"Unknown built-in math channel '{channel_key}'")
    try:
        pref = upsert_builtin_math_pref(
            channel_key=channel_key,
            watch_enabled=req.watch_enabled,
            alert_op=req.alert_op,
            alert_threshold=req.alert_threshold,
            alert_label=req.alert_label,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"pref": pref}


@router.put("/ibt/math/{math_id}")
def update_custom_ibt_math(math_id: int, req: UpdateIbtMathRequest) -> dict[str, Any]:
    """Update an existing custom math channel."""
    try:
        if req.formula is not None:
            validate_and_extract_dependencies(req.formula)
        alert_provided = req.clear_alert or (req.alert_op is not None) or (req.alert_threshold is not None)
        updated = update_ibt_math_channel(
            math_id=math_id,
            name=req.name,
            formula=req.formula,
            unit=req.unit,
            description=req.description,
            scope_type=req.scope_type,
            scope_value=req.scope_value,
            watch_enabled=req.watch_enabled,
            alert_op=None if req.clear_alert else req.alert_op,
            alert_threshold=None if req.clear_alert else req.alert_threshold,
            alert_label=None if req.clear_alert else req.alert_label,
            alert_fields_provided=alert_provided,
        )
    except (MathFormulaError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Custom math channel {math_id} not found")
    return {"math_channel": updated}


@router.delete("/ibt/math/{math_id}")
def delete_custom_ibt_math(math_id: int) -> dict[str, Any]:
    """Delete a custom math channel."""
    deleted = delete_ibt_math_channel(math_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Custom math channel {math_id} not found")
    return {"deleted": True, "math_id": math_id}


@router.post("/sessions/{session_id}/ibt/math/preview")
def preview_custom_ibt_math(session_id: int, req: PreviewMathFormulaRequest) -> dict[str, Any]:
    """Validate and preview a math formula live on a session lap."""
    if get_session(session_id) is None:
        raise HTTPException(status_code=404, detail=f"Session {session_id} not found")
    return preview_ibt_math_formula(
        session_id=session_id,
        lap_number=req.lap_number,
        formula=req.formula,
        unit=req.unit,
    )


@router.get("/sessions/{session_id}/ibt/watch-metrics")
def get_session_watch_metrics(
    session_id: int,
    lap_number: int | None = Query(default=None, description="Lap number to evaluate"),
) -> dict[str, Any]:
    """Evaluate all watch-enabled math metrics with corner breakdown & alert zones."""
    if get_session(session_id) is None:
        raise HTTPException(status_code=404, detail=f"Session {session_id} not found")
    metrics = evaluate_watch_metrics_for_lap(session_id=session_id, lap_number=lap_number)
    return {"session_id": session_id, "lap_number": lap_number, "metrics": metrics}


@router.post("/doe/analyze")
def post_doe_analyze(req: DoeAnalyzeRequest) -> dict[str, Any]:
    """Fit Gaussian Process + Ridge surrogate across logged runs and formulate optimal setups."""
    res = analyze_doe_track(req)
    if res is None:
        raise HTTPException(
            status_code=404,
            detail=f"No clean sessions found for {req.car_path} @ {req.track_name}",
        )
    return res


@router.post("/doe/matrix/generate")
def post_doe_matrix_generate(req: DoeMatrixRequest) -> dict[str, Any]:
    """Generate and persist a standard orthogonal DOE screening matrix."""
    try:
        study = generate_doe_matrix(req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if study is None:
        raise HTTPException(
            status_code=404,
            detail=f"No baseline session found for {req.car_path}",
        )
    return {"study": study}


@router.get("/doe/studies")
def get_doe_studies_endpoint(
    car_path: str | None = Query(default=None),
    track_name: str | None = Query(default=None),
) -> dict[str, Any]:
    """List saved DOE screening studies with live auto-matched .ibt run status."""
    raw = list_doe_studies(car_path=car_path, track_name=track_name)
    track_cache: dict[tuple[str, str], list[dict[str, Any]]] = {}
    enriched: list[dict[str, Any]] = []
    for st in raw:
        key = (str(st["car_path"]), str(st["track_name"]))
        if key not in track_cache:
            track_cache[key] = list_sessions_with_raw_setup(key[0], track_name=key[1])
        enriched.append(match_study_runs_to_sessions(st, track_cache[key]))
    return {"studies": enriched}


@router.delete("/doe/studies/{study_id}")
def delete_doe_study_endpoint(study_id: int) -> dict[str, Any]:
    """Delete a saved DOE screening study."""
    deleted = delete_doe_study(study_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"DOE study {study_id} not found")
    return {"deleted": True, "study_id": study_id}


class DoeFailTechRequest(BaseModel):
    reason: str | None = None


@router.post("/doe/studies/{study_id}/rows/{run_number}/fail-tech")
def post_doe_fail_tech(
    study_id: int,
    run_number: int,
    req: DoeFailTechRequest | None = None,
) -> dict[str, Any]:
    """Flag a DOE matrix row as failed iRacing tech and generate a moderated legal replacement run."""
    try:
        updated = mark_doe_row_failed_tech(
            study_id=study_id,
            run_number=run_number,
            reason=req.reason if req else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail=f"DOE study {study_id} not found")
    return {"study": updated}


class DoeTechRulesUpsertRequest(BaseModel):
    car_path: str
    track_name: str = ""
    knob_limits: dict[str, dict[str, float | None]] = {}
    output_limits: dict[str, dict[str, float | None]] = {}


@router.get("/doe/tech-rules")
def get_doe_tech_rules_endpoint(
    car_path: str = Query(...),
    track_name: str | None = Query(default=None),
) -> dict[str, Any]:
    """Return saved car/track tech rules plus observed static ride-height & cross-weight envelope."""
    rules = get_car_tech_rules(car_path, track_name=track_name)
    car_sessions = list_sessions_with_raw_setup(car_path)
    static_model = fit_static_output_model(car_sessions) if car_sessions else {"envelope": {}}
    return {
        "tech_rules": rules,
        "observed_output_envelope": static_model["envelope"],
    }


@router.put("/doe/tech-rules")
def put_doe_tech_rules_endpoint(req: DoeTechRulesUpsertRequest) -> dict[str, Any]:
    """Save editable per-car or per-track tech limits."""
    saved = upsert_car_tech_rules(
        car_path=req.car_path,
        track_name=req.track_name,
        knob_limits=req.knob_limits,
        output_limits=req.output_limits,
    )
    return {"tech_rules": saved}


@router.delete("/doe/tech-rules")
def delete_doe_tech_rules_endpoint(
    car_path: str = Query(...),
    track_name: str = Query(default=""),
) -> dict[str, Any]:
    """Clear saved tech rules for a car default or track override."""
    deleted = delete_car_tech_rules(car_path=car_path, track_name=track_name)
    return {"deleted": deleted}


@router.get("/engineering/twin-summary")
def get_engineering_twin_summary(
    car_path: str = Query(...),
    track_name: str | None = Query(default=None),
    baseline_session_id: int | None = Query(default=None),
) -> dict[str, Any]:
    """Return Car-Wide 4-Corner Digital Twin history, accuracy, tracks, baseline & knob specs."""
    try:
        return get_car_twin_summary(
            car_path=car_path,
            track_name=track_name,
            baseline_session_id=baseline_session_id,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/engineering/simulate")
def post_engineering_simulate(req: EngineeringSimulateRequest) -> dict[str, Any]:
    """Simulate target setup clicks across all 4 corners using Car-Wide Digital Twin + Physics."""
    try:
        return simulate_car_twin_setup(req)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/engineering/debrief")
def get_engineering_debrief(
    session_a_id: int = Query(...),
    session_b_id: int = Query(...),
) -> dict[str, Any]:
    """Build a car-agnostic A vs B Setup Debrief comparing any two recorded runs."""
    try:
        return build_ab_engineering_debrief(session_a_id=session_a_id, session_b_id=session_b_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/engineering/synthesize")
def get_engineering_synthesize(
    car_path: str = Query(...),
    track_name: str = Query(...),
    objective: Literal["lap_time", "top_speed"] = Query(default="lap_time"),
) -> dict[str, Any]:
    """Identify winning setup pillars across runs and synthesize verified hybrid engineering blueprints."""
    try:
        return synthesize_hybrid_engineering_plans(
            car_path=car_path,
            track_name=track_name,
            objective=objective,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/ibt/shocks")
def post_ibt_multi_shocks(req: MultiShockRequest) -> dict[str, Any]:
    """Return normalized 4-corner shock histograms & Guide diagnosis for up to 4 laps."""
    if not req.laps:
        raise HTTPException(status_code=400, detail="Select at least 1 lap to view shock histograms")
    return build_multi_lap_shock_histograms([{"session_id": l.session_id, "lap_number": l.lap_number} for l in req.laps])


@router.get("/engineer/brief")
def get_lean_engineer_brief(
    car_path: str = Query(...),
    track_name: str = Query(...),
    baseline_session_id: int | None = Query(default=None),
    mode: Literal["qualifying", "long_run"] | None = Query(default=None),
) -> dict[str, Any]:
    """Build Option A Lean Engineer briefing (shocks, handling chain, Q/Long-Run, cross-track, DOE test plan)."""
    brief = build_lean_engineer_brief(
        car_path=car_path,
        track_name=track_name,
        baseline_session_id=baseline_session_id,
        mode_override=mode,
    )
    if brief is None:
        raise HTTPException(status_code=404, detail="No telemetry runs found for this car & track.")
    return brief


@router.put("/engineer/stint-prefs")
def put_engineer_stint_prefs(req: EngineerStintPrefsRequest) -> dict[str, Any]:
    """Persist Qualifying / Long-Run target lap preferences for a car + track."""
    return upsert_engineer_stint_prefs(
        car_path=req.car_path,
        track_name=req.track_name,
        mode=req.mode,
        qual_laps=req.qual_laps,
        long_run_laps=req.long_run_laps,
    )


@router.get("/updates/check")
def get_updates_check(force: bool = Query(default=False)) -> dict[str, Any]:
    """Check GitHub Releases for a newer Tenths Windows installer."""
    return check_for_updates(force=force)


@router.post("/updates/download")
def post_updates_download() -> dict[str, Any]:
    """Start downloading the latest installer in the background with SHA-256 verification."""
    try:
        return start_update_download()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/updates/status")
def get_updates_status() -> dict[str, Any]:
    """Return live download & checksum verification progress."""
    return get_update_status()


@router.post("/updates/install")
def post_updates_install() -> dict[str, Any]:
    """Launch the downloaded silent installer and exit installed Tenths.exe cleanly."""
    try:
        return install_downloaded_update()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
