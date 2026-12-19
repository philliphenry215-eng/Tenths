"""Automatic .ibt telemetry library ingestion (good & bad runs with >= 1 complete lap) and automatic RSI calibration."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from app.cars import get_car_adapter, has_dedicated_adapter
from app.db import (
    get_active_calibration,
    get_db_path,
    get_session,
    list_sessions,
    upsert_session_with_laps,
)
from app.parser import ExtractedLap, extract_and_filter_laps, read_ibt
from app.physics import (
    discover_eligible_pairs,
    refresh_track_profile_for_session,
    run_rsi_calibration,
)
from app.services.ibt_inspector import refresh_stale_sessions_timing

# Cache (resolved_path_lower -> mtime_int) for .ibt files already checked and skipped (0 complete laps)
_SKIPPED_INCOMPLETE_CACHE: dict[str, int] = {}
# Cache DB paths whose stale lap timing was already refreshed in this process
_TIMING_REFRESHED_DBS: set[str] = set()
# Cache (resolved_db, car_path, track_name) -> (session_count, max_session_id) already calibration-checked
_CALIBRATION_CHECKED_SIG: dict[tuple[str, str, str], tuple[int, int]] = {}


def has_at_least_one_complete_lap(laps: list[ExtractedLap]) -> bool:
    """Return True if the recording contains >= 1 complete lap (fast, slow, 1x, or spin — all teach Tenths)."""
    for lap in laps:
        s = lap.summary
        if s.min_dist_pct <= 0.03 and s.max_dist_pct >= 0.97 and s.duration_sec >= 15.0:
            return True
    return False


def ingest_ibt_file(
    file_path: Path,
    *,
    force_reimport: bool = False,
    display_file_name: str | None = None,
    require_complete_lap: bool = False,
    db_path: Any = None,
) -> dict[str, Any]:
    """Parse and persist one .ibt file; optionally skip recordings with zero complete laps."""
    ibt = read_ibt(file_path)

    car_path = str(ibt.player_car_info.get("CarPath") or "").strip()
    car_id_raw = ibt.player_car_info.get("CarID")
    car_id = int(car_id_raw) if car_id_raw is not None else None
    has_profile = has_dedicated_adapter(car_path=car_path, car_id=car_id)
    adapter = get_car_adapter(car_path=car_path, car_id=car_id)

    initial_setup = adapter.extract_setup(ibt.car_setup, ibt.driver_info)
    laps = extract_and_filter_laps(ibt, setup=initial_setup, priors=adapter.priors)

    if require_complete_lap and not has_at_least_one_complete_lap(laps):
        return {
            "skipped": True,
            "reason": "no_complete_lap",
            "file_name": display_file_name or file_path.name,
        }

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
        db_path=db_path,
    )
    refresh_track_profile_for_session(session_id, db_path=db_path)
    session = get_session(session_id, db_path=db_path)
    assert session is not None
    return {
        "skipped": False,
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


def auto_calibrate_if_needed(
    car_path: str,
    track_name: str | None = None,
    db_path: Any = None,
) -> dict[str, Any] | None:
    """Silently run Two-Tier RSI Calibration whenever new eligible A/B pairs exist for this car/track."""
    if not has_dedicated_adapter(car_path=car_path):
        return None
    pairs = discover_eligible_pairs(car_path=car_path, track_name=track_name, db_path=db_path)
    if not pairs:
        return None
    active = get_active_calibration(car_path=car_path, track_name=track_name, db_path=db_path)
    current_pair_count = int(active.get("sample_pair_count") or 0)
    needs_fit = (active.get("status") == "uncalibrated") or (len(pairs) > current_pair_count)
    if not needs_fit:
        return None

    res = run_rsi_calibration(
        car_path=car_path,
        track_name=track_name,
        pairs=pairs,
        db_path=db_path,
    )
    return {
        "car_path": car_path,
        "track_name": track_name,
        "accepted": res.accepted,
        "pair_count": res.pair_count,
        "summary": res.summary,
    }


def sync_telemetry_library(
    watched_dirs: list[tuple[Path, str]],
    db_path: Any = None,
    max_new_per_sync: int = 25,
) -> dict[str, Any]:
    """Auto-absorb settled .ibt files with >= 1 complete lap and auto-run RSI calibration in the background."""
    resolved_db = str(get_db_path(db_path).resolve())
    if resolved_db not in _TIMING_REFRESHED_DBS:
        refresh_stale_sessions_timing(db_path=db_path)
        _TIMING_REFRESHED_DBS.add(resolved_db)
    existing = list_sessions(db_path=db_path)
    known_names = {str(s["file_name"]).lower() for s in existing}
    known_paths: set[str] = set()
    for s in existing:
        try:
            known_paths.add(str(Path(s["file_path"]).resolve()).lower())
        except OSError:
            pass

    now_epoch = time.time()
    imported: list[dict[str, Any]] = []
    skipped_incomplete = 0
    seen_disk: set[str] = set()
    touched_car_tracks: set[tuple[str, str]] = set()

    for folder_path, _source_label in watched_dirs:
        try:
            entries = sorted(folder_path.glob("*.ibt"), key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            continue
        for entry in entries:
            if len(imported) >= max_new_per_sync:
                break
            try:
                resolved = entry.resolve()
                r_key = str(resolved).lower()
                if r_key in seen_disk or not resolved.is_file():
                    continue
                seen_disk.add(r_key)
                if r_key in known_paths or resolved.name.lower() in known_names:
                    continue
                st = resolved.stat()
                if (now_epoch - float(st.st_mtime)) < 3.0:
                    continue  # iRacing may still be writing this file
                mtime_int = int(st.st_mtime)
                if _SKIPPED_INCOMPLETE_CACHE.get(r_key) == mtime_int:
                    skipped_incomplete += 1
                    continue
            except OSError:
                continue

            try:
                res = ingest_ibt_file(
                    resolved,
                    require_complete_lap=True,
                    db_path=db_path,
                )
                if res.get("skipped"):
                    _SKIPPED_INCOMPLETE_CACHE[r_key] = mtime_int
                    skipped_incomplete += 1
                else:
                    imported.append(res)
                    known_paths.add(r_key)
                    known_names.add(resolved.name.lower())
                    touched_car_tracks.add((str(res["car_path"]), str(res["track_name"])))
            except Exception:
                continue

    imported_car_tracks = set(touched_car_tracks)
    all_sessions = list_sessions(db_path=db_path) if imported else existing
    pair_sigs: dict[tuple[str, str], tuple[int, int]] = {}
    for s in all_sessions:
        if s.get("has_physics_profile"):
            key = (str(s["car_path"]), str(s["track_name"]))
            touched_car_tracks.add(key)
            cnt, mx = pair_sigs.get(key, (0, 0))
            pair_sigs[key] = (cnt + 1, max(mx, int(s.get("id") or 0)))

    auto_calibrated: list[dict[str, Any]] = []
    for car_p, trk_n in sorted(touched_car_tracks):
        sig_key = (resolved_db, car_p, trk_n)
        cur_sig = pair_sigs.get((car_p, trk_n), (0, 0))
        if (car_p, trk_n) not in imported_car_tracks and _CALIBRATION_CHECKED_SIG.get(sig_key) == cur_sig:
            continue
        try:
            cal_res = auto_calibrate_if_needed(car_p, track_name=trk_n, db_path=db_path)
            _CALIBRATION_CHECKED_SIG[sig_key] = cur_sig
            if cal_res is not None:
                auto_calibrated.append(cal_res)
        except Exception:
            continue

    return {
        "imported_count": len(imported),
        "imported_files": [item["file_name"] for item in imported],
        "skipped_incomplete_count": skipped_incomplete,
        "total_sessions": len(all_sessions),
        "auto_calibrated": auto_calibrated,
        "watched_folders": [str(p) for p, _ in watched_dirs],
    }
