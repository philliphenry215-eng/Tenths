"""SQLite persistence layer for imported .ibt sessions, laps, and Two-Tier RSI memory."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.cars.base import CanonicalGT3Setup
from app.parser.ibt_reader import ParsedIBT
from app.parser.lap_filter import ExtractedLap, deserialize_binned_profile, serialize_binned_profile

_REPO_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_DB_PATH = _REPO_ROOT / "data" / "tenths.db"
CURRENT_TIMING_VERSION = 2


def get_db_path(db_path: str | Path | None = None) -> Path:
    """Resolve SQLite database path, favoring explicit arg, then TENTHS_DB_PATH, then data/tenths.db."""
    if db_path is not None:
        return Path(db_path)
    env_val = os.environ.get("TENTHS_DB_PATH")
    if env_val:
        return Path(env_val)
    return _DEFAULT_DB_PATH


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: str | Path | None = None) -> Path:
    """Create Tenths SQLite tables (sessions, laps, Two-Tier RSI calibration, audit log)."""
    resolved = get_db_path(db_path)
    with _connect(resolved) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                file_sha256 TEXT NOT NULL UNIQUE,
                file_name TEXT NOT NULL,
                file_path TEXT NOT NULL,
                imported_at TEXT NOT NULL,
                car_path TEXT NOT NULL,
                car_id INTEGER,
                car_name TEXT NOT NULL,
                track_name TEXT NOT NULL,
                track_display_name TEXT NOT NULL,
                track_length_km REAL,
                track_temp_c REAL,
                air_temp_c REAL,
                setup_name TEXT,
                setup_modified INTEGER,
                raw_car_setup_json TEXT NOT NULL,
                canonical_setup_json TEXT NOT NULL,
                best_clean_lap_number INTEGER,
                best_clean_lap_time_sec REAL,
                clean_lap_count INTEGER NOT NULL DEFAULT 0,
                total_lap_count INTEGER NOT NULL DEFAULT 0,
                timing_version INTEGER NOT NULL DEFAULT 2,
                has_physics_profile INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS laps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                lap_number INTEGER NOT NULL,
                row_count INTEGER NOT NULL,
                duration_sec REAL NOT NULL,
                is_clean INTEGER NOT NULL,
                exclusion_reason TEXT,
                min_dist_pct REAL NOT NULL,
                max_dist_pct REAL NOT NULL,
                pit_samples INTEGER NOT NULL,
                fuel_start_l REAL,
                fuel_end_l REAL,
                fuel_avg_l REAL,
                min_speed_mps REAL NOT NULL,
                max_speed_mps REAL NOT NULL,
                live_brake_bias_pct REAL,
                ride_height_source TEXT NOT NULL,
                hs_avg_lf_mm REAL,
                hs_avg_rf_mm REAL,
                hs_avg_lr_mm REAL,
                hs_avg_rr_mm REAL,
                hs_avg_cfsr_mm REAL,
                min_lf_mm REAL,
                min_rf_mm REAL,
                min_lr_mm REAL,
                min_rr_mm REAL,
                min_cfsr_mm REAL,
                bottoming_pct REAL,
                timing_source TEXT NOT NULL DEFAULT 'tick_span',
                is_official_lap INTEGER NOT NULL DEFAULT 1,
                off_track_samples INTEGER NOT NULL DEFAULT 0,
                binned_profile_blob BLOB NOT NULL,
                UNIQUE(session_id, lap_number)
            );

            CREATE TABLE IF NOT EXISTS calibration_profiles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                car_path TEXT NOT NULL,
                track_name TEXT,
                version INTEGER NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1,
                sample_pair_count INTEGER NOT NULL DEFAULT 0,
                multipliers_json TEXT NOT NULL,
                ride_height_rmse_mm REAL,
                balance_rmse_deg REAL,
                created_at TEXT NOT NULL,
                notes TEXT
            );

            CREATE TABLE IF NOT EXISTS prediction_audits (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                car_path TEXT NOT NULL,
                track_name TEXT NOT NULL,
                base_session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                target_session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                calibration_version INTEGER NOT NULL,
                pred_rh_rmse_before_mm REAL,
                pred_rh_rmse_after_mm REAL,
                accepted INTEGER NOT NULL,
                rejection_reason TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS track_profiles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                car_path TEXT NOT NULL,
                track_name TEXT NOT NULL,
                track_display_name TEXT NOT NULL,
                track_length_km REAL,
                track_archetype TEXT NOT NULL,
                best_session_id INTEGER REFERENCES sessions(id) ON DELETE SET NULL,
                best_lap_time_sec REAL,
                session_count INTEGER NOT NULL DEFAULT 1,
                fingerprint_json TEXT NOT NULL,
                best_setup_json TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(car_path, track_name)
            );
            """
        )
        _ensure_schema_migrations(conn)
    return resolved


def _ensure_schema_migrations(conn: sqlite3.Connection) -> None:
    """Idempotently add new columns to pre-existing SQLite databases without losing history."""
    sess_cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(sessions)").fetchall()}
    if "timing_version" not in sess_cols:
        conn.execute("ALTER TABLE sessions ADD COLUMN timing_version INTEGER NOT NULL DEFAULT 1")
    if "has_physics_profile" not in sess_cols:
        conn.execute("ALTER TABLE sessions ADD COLUMN has_physics_profile INTEGER NOT NULL DEFAULT 1")

    lap_cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(laps)").fetchall()}
    if "timing_source" not in lap_cols:
        conn.execute("ALTER TABLE laps ADD COLUMN timing_source TEXT NOT NULL DEFAULT 'tick_span'")
    if "is_official_lap" not in lap_cols:
        conn.execute("ALTER TABLE laps ADD COLUMN is_official_lap INTEGER NOT NULL DEFAULT 1")
    if "off_track_samples" not in lap_cols:
        conn.execute("ALTER TABLE laps ADD COLUMN off_track_samples INTEGER NOT NULL DEFAULT 0")


def _pick_representative_clean_lap(laps: list[ExtractedLap]) -> ExtractedLap | None:
    clean = [lap for lap in laps if lap.summary.is_clean]
    if not clean:
        return None
    return min(clean, key=lambda item: item.summary.duration_sec)


def upsert_session_with_laps(
    ibt: ParsedIBT,
    setup: CanonicalGT3Setup,
    laps: list[ExtractedLap],
    db_path: str | Path | None = None,
    force_reimport: bool = False,
    display_file_name: str | None = None,
    car_path_override: str | None = None,
    has_physics_profile: bool = True,
) -> tuple[int, bool]:
    """Store parsed session & laps in SQLite. Returns (session_id, already_existed)."""
    resolved = init_db(db_path)
    now_iso = datetime.now(timezone.utc).isoformat()

    with _connect(resolved) as conn:
        existing = conn.execute(
            "SELECT id FROM sessions WHERE file_sha256 = ?",
            (ibt.file_sha256,),
        ).fetchone()

        if existing is not None:
            session_id = int(existing["id"])
            if not force_reimport:
                return session_id, True
            conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))

        best_lap = _pick_representative_clean_lap(laps)
        clean_count = sum(1 for item in laps if item.summary.is_clean)

        track_temp = None
        if "TrackTempCrew" in ibt.channels and ibt.channels["TrackTempCrew"].size > 0:
            track_temp = round(float(ibt.channels["TrackTempCrew"][0]), 2)
        air_temp = None
        if "AirTemp" in ibt.channels and ibt.channels["AirTemp"].size > 0:
            air_temp = round(float(ibt.channels["AirTemp"][0]), 2)

        track_len_str = str(ibt.weekend_info.get("TrackLength") or "")
        track_len_km = None
        if track_len_str:
            try:
                track_len_km = float(track_len_str.split()[0])
            except (ValueError, IndexError):
                track_len_km = None

        resolved_car_path = (car_path_override or "").strip() or setup.car_path
        cur = conn.execute(
            """
            INSERT INTO sessions (
                file_sha256, file_name, file_path, imported_at,
                car_path, car_id, car_name,
                track_name, track_display_name, track_length_km, track_temp_c, air_temp_c,
                setup_name, setup_modified, raw_car_setup_json, canonical_setup_json,
                best_clean_lap_number, best_clean_lap_time_sec, clean_lap_count, total_lap_count,
                timing_version, has_physics_profile
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ibt.file_sha256,
                display_file_name or ibt.file_path.name,
                str(ibt.file_path),
                now_iso,
                resolved_car_path,
                ibt.player_car_info.get("CarID"),
                ibt.player_car_info.get("CarScreenName") or setup.car_name,
                str(ibt.weekend_info.get("TrackName") or "unknown"),
                str(ibt.weekend_info.get("TrackDisplayName") or ibt.weekend_info.get("TrackName") or "Unknown Track"),
                track_len_km,
                track_temp,
                air_temp,
                setup.setup_name,
                1 if setup.setup_modified else (0 if setup.setup_modified is False else None),
                json.dumps(ibt.car_setup),
                setup.model_dump_json(),
                best_lap.summary.lap_number if best_lap else None,
                best_lap.summary.duration_sec if best_lap else None,
                clean_count,
                len(laps),
                CURRENT_TIMING_VERSION,
                1 if has_physics_profile else 0,
            ),
        )
        session_id = int(cur.lastrowid)

        for item in laps:
            s = item.summary
            conn.execute(
                """
                INSERT INTO laps (
                    session_id, lap_number, row_count, duration_sec, is_clean, exclusion_reason,
                    min_dist_pct, max_dist_pct, pit_samples, fuel_start_l, fuel_end_l, fuel_avg_l,
                    min_speed_mps, max_speed_mps, live_brake_bias_pct, ride_height_source,
                    hs_avg_lf_mm, hs_avg_rf_mm, hs_avg_lr_mm, hs_avg_rr_mm, hs_avg_cfsr_mm,
                    min_lf_mm, min_rf_mm, min_lr_mm, min_rr_mm, min_cfsr_mm, bottoming_pct,
                    timing_source, is_official_lap, off_track_samples,
                    binned_profile_blob
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    s.lap_number,
                    s.row_count,
                    s.duration_sec,
                    1 if s.is_clean else 0,
                    s.exclusion_reason,
                    s.min_dist_pct,
                    s.max_dist_pct,
                    s.pit_samples,
                    s.fuel_start_l,
                    s.fuel_end_l,
                    s.fuel_avg_l,
                    s.min_speed_mps,
                    s.max_speed_mps,
                    s.live_brake_bias_pct,
                    s.ride_height_source,
                    s.hs_avg_lf_mm,
                    s.hs_avg_rf_mm,
                    s.hs_avg_lr_mm,
                    s.hs_avg_rr_mm,
                    s.hs_avg_cfsr_mm,
                    s.min_lf_mm,
                    s.min_rf_mm,
                    s.min_lr_mm,
                    s.min_rr_mm,
                    s.min_cfsr_mm,
                    s.bottoming_pct,
                    s.timing_source,
                    1 if s.is_official_lap else 0,
                    s.off_track_samples,
                    sqlite3.Binary(serialize_binned_profile(item.binned_profile)),
                ),
            )
    return session_id, False


def update_session_laps_timing(
    session_id: int,
    laps: list[ExtractedLap],
    has_physics_profile: bool | None = None,
    db_path: str | Path | None = None,
) -> None:
    """Refresh lap durations, official timing flags, and profiles in-place without deleting session_id."""
    resolved = init_db(db_path)
    best_lap = _pick_representative_clean_lap(laps)
    clean_count = sum(1 for item in laps if item.summary.is_clean)
    with _connect(resolved) as conn:
        for item in laps:
            s = item.summary
            conn.execute(
                """
                INSERT INTO laps (
                    session_id, lap_number, row_count, duration_sec, is_clean, exclusion_reason,
                    min_dist_pct, max_dist_pct, pit_samples, fuel_start_l, fuel_end_l, fuel_avg_l,
                    min_speed_mps, max_speed_mps, live_brake_bias_pct, ride_height_source,
                    hs_avg_lf_mm, hs_avg_rf_mm, hs_avg_lr_mm, hs_avg_rr_mm, hs_avg_cfsr_mm,
                    min_lf_mm, min_rf_mm, min_lr_mm, min_rr_mm, min_cfsr_mm, bottoming_pct,
                    timing_source, is_official_lap, off_track_samples,
                    binned_profile_blob
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id, lap_number) DO UPDATE SET
                    row_count = excluded.row_count,
                    duration_sec = excluded.duration_sec,
                    is_clean = excluded.is_clean,
                    exclusion_reason = excluded.exclusion_reason,
                    min_dist_pct = excluded.min_dist_pct,
                    max_dist_pct = excluded.max_dist_pct,
                    pit_samples = excluded.pit_samples,
                    fuel_start_l = excluded.fuel_start_l,
                    fuel_end_l = excluded.fuel_end_l,
                    fuel_avg_l = excluded.fuel_avg_l,
                    min_speed_mps = excluded.min_speed_mps,
                    max_speed_mps = excluded.max_speed_mps,
                    live_brake_bias_pct = excluded.live_brake_bias_pct,
                    ride_height_source = excluded.ride_height_source,
                    hs_avg_lf_mm = excluded.hs_avg_lf_mm,
                    hs_avg_rf_mm = excluded.hs_avg_rf_mm,
                    hs_avg_lr_mm = excluded.hs_avg_lr_mm,
                    hs_avg_rr_mm = excluded.hs_avg_rr_mm,
                    hs_avg_cfsr_mm = excluded.hs_avg_cfsr_mm,
                    min_lf_mm = excluded.min_lf_mm,
                    min_rf_mm = excluded.min_rf_mm,
                    min_lr_mm = excluded.min_lr_mm,
                    min_rr_mm = excluded.min_rr_mm,
                    min_cfsr_mm = excluded.min_cfsr_mm,
                    bottoming_pct = excluded.bottoming_pct,
                    timing_source = excluded.timing_source,
                    is_official_lap = excluded.is_official_lap,
                    off_track_samples = excluded.off_track_samples,
                    binned_profile_blob = excluded.binned_profile_blob
                """,
                (
                    session_id,
                    s.lap_number,
                    s.row_count,
                    s.duration_sec,
                    1 if s.is_clean else 0,
                    s.exclusion_reason,
                    s.min_dist_pct,
                    s.max_dist_pct,
                    s.pit_samples,
                    s.fuel_start_l,
                    s.fuel_end_l,
                    s.fuel_avg_l,
                    s.min_speed_mps,
                    s.max_speed_mps,
                    s.live_brake_bias_pct,
                    s.ride_height_source,
                    s.hs_avg_lf_mm,
                    s.hs_avg_rf_mm,
                    s.hs_avg_lr_mm,
                    s.hs_avg_rr_mm,
                    s.hs_avg_cfsr_mm,
                    s.min_lf_mm,
                    s.min_rf_mm,
                    s.min_lr_mm,
                    s.min_rr_mm,
                    s.min_cfsr_mm,
                    s.bottoming_pct,
                    s.timing_source,
                    1 if s.is_official_lap else 0,
                    s.off_track_samples,
                    sqlite3.Binary(serialize_binned_profile(item.binned_profile)),
                ),
            )
        if has_physics_profile is None:
            conn.execute(
                """
                UPDATE sessions
                SET best_clean_lap_number = ?, best_clean_lap_time_sec = ?,
                    clean_lap_count = ?, total_lap_count = ?, timing_version = ?
                WHERE id = ?
                """,
                (
                    best_lap.summary.lap_number if best_lap else None,
                    best_lap.summary.duration_sec if best_lap else None,
                    clean_count,
                    len(laps),
                    CURRENT_TIMING_VERSION,
                    session_id,
                ),
            )
        else:
            conn.execute(
                """
                UPDATE sessions
                SET best_clean_lap_number = ?, best_clean_lap_time_sec = ?,
                    clean_lap_count = ?, total_lap_count = ?, timing_version = ?,
                    has_physics_profile = ?
                WHERE id = ?
                """,
                (
                    best_lap.summary.lap_number if best_lap else None,
                    best_lap.summary.duration_sec if best_lap else None,
                    clean_count,
                    len(laps),
                    CURRENT_TIMING_VERSION,
                    1 if has_physics_profile else 0,
                    session_id,
                ),
            )


def _row_to_session_dict(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    data["canonical_setup"] = json.loads(data.pop("canonical_setup_json"))
    data["raw_car_setup"] = json.loads(data.pop("raw_car_setup_json"))
    data["setup_modified"] = bool(data["setup_modified"]) if data["setup_modified"] is not None else None
    data["has_physics_profile"] = bool(data.get("has_physics_profile", 1))
    data["timing_version"] = int(data.get("timing_version", 1))
    return data


def list_sessions(db_path: str | Path | None = None) -> list[dict[str, Any]]:
    """Return all imported sessions ordered newest first."""
    resolved = init_db(db_path)
    with _connect(resolved) as conn:
        rows = conn.execute("SELECT * FROM sessions ORDER BY id DESC").fetchall()
    return [_row_to_session_dict(row) for row in rows]


def get_session(session_id: int, db_path: str | Path | None = None) -> dict[str, Any] | None:
    """Return one session record by ID, or None if missing."""
    resolved = init_db(db_path)
    with _connect(resolved) as conn:
        row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    return _row_to_session_dict(row) if row is not None else None


def get_session_by_sha(file_sha256: str, db_path: str | Path | None = None) -> dict[str, Any] | None:
    """Return one session record by file SHA-256 hash."""
    resolved = init_db(db_path)
    with _connect(resolved) as conn:
        row = conn.execute("SELECT * FROM sessions WHERE file_sha256 = ?", (file_sha256,)).fetchone()
    return _row_to_session_dict(row) if row is not None else None


def get_session_laps(session_id: int, db_path: str | Path | None = None) -> list[dict[str, Any]]:
    """Return summary metadata for all laps belonging to a session."""
    resolved = init_db(db_path)
    with _connect(resolved) as conn:
        rows = conn.execute(
            """
            SELECT id, session_id, lap_number, row_count, duration_sec, is_clean, exclusion_reason,
                   min_dist_pct, max_dist_pct, pit_samples, fuel_start_l, fuel_end_l, fuel_avg_l,
                   min_speed_mps, max_speed_mps, live_brake_bias_pct, ride_height_source,
                   hs_avg_lf_mm, hs_avg_rf_mm, hs_avg_lr_mm, hs_avg_rr_mm, hs_avg_cfsr_mm,
                   min_lf_mm, min_rf_mm, min_lr_mm, min_rr_mm, min_cfsr_mm, bottoming_pct,
                   timing_source, is_official_lap, off_track_samples
            FROM laps
            WHERE session_id = ?
            ORDER BY lap_number ASC
            """,
            (session_id,),
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["is_clean"] = bool(item["is_clean"])
        item["is_official_lap"] = bool(item.get("is_official_lap", 1))
        item["off_track_samples"] = int(item.get("off_track_samples", 0))
        result.append(item)
    return result


def get_lap_with_profile(
    session_id: int,
    lap_number: int,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Return lap summary plus decompressed 1,000-point track-aligned telemetry profile."""
    resolved = init_db(db_path)
    with _connect(resolved) as conn:
        row = conn.execute(
            "SELECT * FROM laps WHERE session_id = ? AND lap_number = ?",
            (session_id, lap_number),
        ).fetchone()
    if row is None:
        return None
    item = dict(row)
    item["is_clean"] = bool(item["is_clean"])
    item["is_official_lap"] = bool(item.get("is_official_lap", 1))
    item["off_track_samples"] = int(item.get("off_track_samples", 0))
    blob = item.pop("binned_profile_blob")
    item["binned_profile"] = deserialize_binned_profile(bytes(blob))
    return item


def get_session_laps_with_profiles(
    session_id: int,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Return all laps for a session with decompressed 1,000-point profiles."""
    resolved = init_db(db_path)
    with _connect(resolved) as conn:
        rows = conn.execute(
            "SELECT * FROM laps WHERE session_id = ? ORDER BY lap_number ASC",
            (session_id,),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["is_clean"] = bool(item["is_clean"])
        item["is_official_lap"] = bool(item.get("is_official_lap", 1))
        item["off_track_samples"] = int(item.get("off_track_samples", 0))
        blob = item.pop("binned_profile_blob")
        item["binned_profile"] = deserialize_binned_profile(bytes(blob))
        out.append(item)
    return out


def _format_calibration_badge(row_dict: dict[str, Any], tier_label: str) -> str:
    pairs = int(row_dict.get("sample_pair_count") or 0)
    rh_rmse = row_dict.get("ride_height_rmse_mm")
    pair_word = "pair" if pairs == 1 else "pairs"
    if rh_rmse is not None:
        return f"Calibrated ({pairs} {pair_word}, {tier_label}) • RH Fit: ±{float(rh_rmse):.2f} mm"
    return f"Calibrated ({pairs} {pair_word}, {tier_label})"


def get_active_calibration(
    car_path: str,
    track_name: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Return active RSI calibration tier (Car+Track first, then Car-Global, else Uncalibrated)."""
    resolved = init_db(db_path)
    with _connect(resolved) as conn:
        if track_name:
            row = conn.execute(
                """
                SELECT * FROM calibration_profiles
                WHERE car_path = ? AND track_name = ? AND is_active = 1
                ORDER BY version DESC LIMIT 1
                """,
                (car_path, track_name),
            ).fetchone()
            if row is not None:
                data = dict(row)
                data["multipliers"] = json.loads(data.pop("multipliers_json"))
                data["status"] = "calibrated_car_track"
                data["badge"] = _format_calibration_badge(data, "Car+Track")
                return data

        row = conn.execute(
            """
            SELECT * FROM calibration_profiles
            WHERE car_path = ? AND track_name IS NULL AND is_active = 1
            ORDER BY version DESC LIMIT 1
            """,
            (car_path,),
        ).fetchone()
        if row is not None:
            data = dict(row)
            data["multipliers"] = json.loads(data.pop("multipliers_json"))
            data["status"] = "calibrated_car_global"
            data["badge"] = _format_calibration_badge(data, "Car-Global")
            return data

    return {
        "status": "uncalibrated",
        "badge": "Physics Estimate (Uncalibrated)",
        "car_path": car_path,
        "track_name": track_name,
        "sample_pair_count": 0,
        "multipliers": {},
        "ride_height_rmse_mm": None,
        "balance_rmse_deg": None,
    }


def get_observed_setup_bounds(
    car_path: str,
    db_path: str | Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Aggregate min/max legal setup values observed across imported sessions for a car."""
    resolved = init_db(db_path)
    tracked_keys = (
        "front_rh_mm",
        "rear_rh_mm",
        "rear_wing_deg",
        "front_spring_n_mm",
        "rear_spring_n_mm",
        "front_bump_gap_mm",
        "rear_bump_gap_mm",
        "front_arb_blades",
        "rear_arb_blades",
        "effective_brake_bias_pct",
        "diff_preload_nm",
    )
    with _connect(resolved) as conn:
        rows = conn.execute(
            "SELECT canonical_setup_json FROM sessions WHERE car_path = ?",
            (car_path,),
        ).fetchall()

    bounds: dict[str, dict[str, Any]] = {}
    for row in rows:
        setup = json.loads(row["canonical_setup_json"])
        for key in tracked_keys:
            val = setup.get(key)
            if val is None:
                continue
            fval = float(val)
            if key not in bounds:
                bounds[key] = {"min_observed": fval, "max_observed": fval, "session_count": 1}
            else:
                bounds[key]["min_observed"] = min(bounds[key]["min_observed"], fval)
                bounds[key]["max_observed"] = max(bounds[key]["max_observed"], fval)
                bounds[key]["session_count"] += 1
    return bounds


def save_calibration_profile(
    car_path: str,
    track_name: str | None,
    multipliers: dict[str, float],
    sample_pair_count: int,
    ride_height_rmse_mm: float | None,
    balance_rmse_deg: float | None,
    notes: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Persist a new active version of calibration weights for Car-Global or Car+Track."""
    resolved = init_db(db_path)
    now_iso = datetime.now(timezone.utc).isoformat()
    with _connect(resolved) as conn:
        if track_name is None:
            row = conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS max_ver FROM calibration_profiles WHERE car_path = ? AND track_name IS NULL",
                (car_path,),
            ).fetchone()
            conn.execute(
                "UPDATE calibration_profiles SET is_active = 0 WHERE car_path = ? AND track_name IS NULL",
                (car_path,),
            )
        else:
            row = conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS max_ver FROM calibration_profiles WHERE car_path = ? AND track_name = ?",
                (car_path, track_name),
            ).fetchone()
            conn.execute(
                "UPDATE calibration_profiles SET is_active = 0 WHERE car_path = ? AND track_name = ?",
                (car_path, track_name),
            )
        next_ver = int(row["max_ver"]) + 1
        cur = conn.execute(
            """
            INSERT INTO calibration_profiles (
                car_path, track_name, version, is_active, sample_pair_count,
                multipliers_json, ride_height_rmse_mm, balance_rmse_deg, created_at, notes
            ) VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?)
            """,
            (
                car_path,
                track_name,
                next_ver,
                sample_pair_count,
                json.dumps(multipliers),
                ride_height_rmse_mm,
                balance_rmse_deg,
                now_iso,
                notes,
            ),
        )
        new_id = int(cur.lastrowid)
        saved = conn.execute("SELECT * FROM calibration_profiles WHERE id = ?", (new_id,)).fetchone()
    assert saved is not None
    out = dict(saved)
    out["multipliers"] = json.loads(out.pop("multipliers_json"))
    out["status"] = "calibrated_car_global" if track_name is None else "calibrated_car_track"
    out["badge"] = _format_calibration_badge(out, "Car-Global" if track_name is None else "Car+Track")
    return out


def list_calibration_profiles(
    car_path: str,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Return all calibration profile versions stored for a car."""
    resolved = init_db(db_path)
    with _connect(resolved) as conn:
        rows = conn.execute(
            "SELECT * FROM calibration_profiles WHERE car_path = ? ORDER BY id DESC",
            (car_path,),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["is_active"] = bool(item["is_active"])
        item["multipliers"] = json.loads(item.pop("multipliers_json"))
        out.append(item)
    return out


def log_prediction_audit(
    car_path: str,
    track_name: str,
    base_session_id: int,
    target_session_id: int,
    calibration_version: int,
    pred_rh_rmse_before_mm: float | None,
    pred_rh_rmse_after_mm: float | None,
    accepted: bool,
    rejection_reason: str | None = None,
    db_path: str | Path | None = None,
) -> int:
    """Record an RSI calibration validation audit row in SQLite."""
    resolved = init_db(db_path)
    now_iso = datetime.now(timezone.utc).isoformat()
    with _connect(resolved) as conn:
        cur = conn.execute(
            """
            INSERT INTO prediction_audits (
                car_path, track_name, base_session_id, target_session_id,
                calibration_version, pred_rh_rmse_before_mm, pred_rh_rmse_after_mm,
                accepted, rejection_reason, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                car_path,
                track_name,
                base_session_id,
                target_session_id,
                calibration_version,
                pred_rh_rmse_before_mm,
                pred_rh_rmse_after_mm,
                1 if accepted else 0,
                rejection_reason,
                now_iso,
            ),
        )
        return int(cur.lastrowid)


def list_prediction_audits(
    car_path: str,
    limit: int = 20,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Return recent RSI prediction audit records for a car."""
    resolved = init_db(db_path)
    with _connect(resolved) as conn:
        rows = conn.execute(
            "SELECT * FROM prediction_audits WHERE car_path = ? ORDER BY id DESC LIMIT ?",
            (car_path, limit),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["accepted"] = bool(item["accepted"])
        out.append(item)
    return out


def _row_to_track_profile_dict(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    data["fingerprint"] = json.loads(data.pop("fingerprint_json"))
    data["best_setup"] = json.loads(data.pop("best_setup_json"))
    return data


def upsert_track_profile(
    car_path: str,
    track_name: str,
    track_display_name: str,
    track_length_km: float | None,
    track_archetype: str,
    best_session_id: int | None,
    best_lap_time_sec: float | None,
    session_count: int,
    fingerprint: dict[str, Any],
    best_setup: dict[str, Any],
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Store or update the telemetry fingerprint and best baseline setup for a car+track."""
    resolved = init_db(db_path)
    now_iso = datetime.now(timezone.utc).isoformat()
    with _connect(resolved) as conn:
        conn.execute(
            """
            INSERT INTO track_profiles (
                car_path, track_name, track_display_name, track_length_km, track_archetype,
                best_session_id, best_lap_time_sec, session_count,
                fingerprint_json, best_setup_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(car_path, track_name) DO UPDATE SET
                track_display_name = excluded.track_display_name,
                track_length_km = excluded.track_length_km,
                track_archetype = excluded.track_archetype,
                best_session_id = excluded.best_session_id,
                best_lap_time_sec = excluded.best_lap_time_sec,
                session_count = excluded.session_count,
                fingerprint_json = excluded.fingerprint_json,
                best_setup_json = excluded.best_setup_json,
                updated_at = excluded.updated_at
            """,
            (
                car_path,
                track_name,
                track_display_name,
                track_length_km,
                track_archetype,
                best_session_id,
                best_lap_time_sec,
                session_count,
                json.dumps(fingerprint),
                json.dumps(best_setup),
                now_iso,
            ),
        )
        row = conn.execute(
            "SELECT * FROM track_profiles WHERE car_path = ? AND track_name = ?",
            (car_path, track_name),
        ).fetchone()
    assert row is not None
    return _row_to_track_profile_dict(row)


def list_track_profiles(
    car_path: str | None = None,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Return persistent telemetry track profiles (filtered by car_path when given)."""
    resolved = init_db(db_path)
    with _connect(resolved) as conn:
        if car_path:
            rows = conn.execute(
                "SELECT * FROM track_profiles WHERE car_path = ? ORDER BY updated_at DESC",
                (car_path,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM track_profiles ORDER BY updated_at DESC"
            ).fetchall()
    return [_row_to_track_profile_dict(row) for row in rows]
