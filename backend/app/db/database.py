"""SQLite persistence layer for imported .ibt sessions, laps, and Two-Tier RSI memory."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.cars.base import CanonicalGT3Setup
from app.parser.ibt_reader import ParsedIBT
from app.parser.lap_filter import ExtractedLap, deserialize_binned_profile, serialize_binned_profile

_REPO_ROOT = Path(__file__).resolve().parents[3]
CURRENT_TIMING_VERSION = 5


def _resolve_default_db_path() -> Path:
    if getattr(sys, "frozen", False):
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Tenths"
        return base / "tenths.db"
    return _REPO_ROOT / "data" / "tenths.db"


_DEFAULT_DB_PATH = _resolve_default_db_path()
_INITIALIZED_DBS: set[str] = set()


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
    conn = sqlite3.connect(str(db_path), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: str | Path | None = None) -> Path:
    """Create Tenths SQLite tables (sessions, laps, Two-Tier RSI calibration, audit log)."""
    resolved = get_db_path(db_path)
    init_key = str(resolved.resolve())
    if init_key in _INITIALIZED_DBS and resolved.exists() and resolved.stat().st_size > 0:
        return resolved
    with _connect(resolved) as conn:
        try:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("PRAGMA synchronous = NORMAL;")
        except sqlite3.OperationalError:
            pass
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                file_sha256 TEXT NOT NULL UNIQUE,
                file_name TEXT NOT NULL,
                file_path TEXT NOT NULL,
                imported_at TEXT NOT NULL,
                recorded_at TEXT,
                is_starred INTEGER NOT NULL DEFAULT 0,
                driver_note TEXT,
                session_context TEXT NOT NULL DEFAULT 'solo_practice',
                car_path TEXT NOT NULL,
                car_id INTEGER,
                car_name TEXT NOT NULL,
                track_name TEXT NOT NULL,
                track_display_name TEXT NOT NULL,
                track_length_km REAL,
                track_temp_c REAL,
                air_temp_c REAL,
                air_density_kg_m3 REAL,
                air_pressure_pa REAL,
                relative_humidity_pct REAL,
                wind_vel_mps REAL,
                wind_dir_rad REAL,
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

            CREATE TABLE IF NOT EXISTS user_settings (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ibt_channel_layouts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                scope_type TEXT NOT NULL DEFAULT 'default',
                scope_value TEXT NOT NULL DEFAULT '',
                panels_json TEXT NOT NULL,
                is_default_for_scope INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ibt_active_layouts (
                mode TEXT NOT NULL,
                scope_type TEXT NOT NULL,
                scope_value TEXT NOT NULL,
                layout_id INTEGER REFERENCES ibt_channel_layouts(id) ON DELETE SET NULL,
                panels_json TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (mode, scope_type, scope_value)
            );

            CREATE TABLE IF NOT EXISTS ibt_math_channels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel_key TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                formula TEXT NOT NULL,
                unit TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                scope_type TEXT NOT NULL DEFAULT 'default',
                scope_value TEXT NOT NULL DEFAULT '',
                watch_enabled INTEGER NOT NULL DEFAULT 0,
                alert_op TEXT,
                alert_threshold REAL,
                alert_label TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ibt_builtin_math_prefs (
                channel_key TEXT PRIMARY KEY,
                watch_enabled INTEGER NOT NULL DEFAULT 0,
                alert_op TEXT,
                alert_threshold REAL,
                alert_label TEXT,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS doe_studies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                car_path TEXT NOT NULL,
                track_name TEXT NOT NULL,
                objective TEXT NOT NULL DEFAULT 'lap_time',
                base_session_id INTEGER REFERENCES sessions(id) ON DELETE SET NULL,
                factors_json TEXT NOT NULL,
                matrix_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS car_tech_rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                car_path TEXT NOT NULL,
                track_name TEXT NOT NULL DEFAULT '',
                knob_limits_json TEXT NOT NULL DEFAULT '{}',
                output_limits_json TEXT NOT NULL DEFAULT '{}',
                updated_at TEXT NOT NULL,
                UNIQUE(car_path, track_name)
            );

            CREATE TABLE IF NOT EXISTS engineer_stint_prefs (
                car_path TEXT NOT NULL,
                track_name TEXT NOT NULL DEFAULT '',
                mode TEXT NOT NULL DEFAULT 'long_run',
                qual_laps INTEGER NOT NULL DEFAULT 2,
                long_run_laps INTEGER NOT NULL DEFAULT 30,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (car_path, track_name)
            );
            """
        )
        _ensure_schema_migrations(conn)
    _INITIALIZED_DBS.add(init_key)
    return resolved


_IRACING_FILENAME_TS_RE = re.compile(r"(\d{4}-\d{2}-\d{2})\s+(\d{2})-(\d{2})-(\d{2})")


def _infer_recorded_at_iso(
    session_start_date: int | None,
    file_name: str,
    fallback_iso: str,
) -> str:
    """Resolve the real drive timestamp from iRacing's filename or binary header."""
    m = _IRACING_FILENAME_TS_RE.search(file_name or "")
    if m:
        date_part, hh, mm, ss = m.groups()
        return f"{date_part}T{hh}:{mm}:{ss}"
    if session_start_date is not None and int(session_start_date) > 946684800:
        try:
            return datetime.fromtimestamp(int(session_start_date), timezone.utc).isoformat()
        except (OSError, OverflowError, ValueError):
            pass
    return fallback_iso


def _ensure_schema_migrations(conn: sqlite3.Connection) -> None:
    """Idempotently add new columns to pre-existing SQLite databases without losing history."""
    sess_cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(sessions)").fetchall()}
    if "timing_version" not in sess_cols:
        conn.execute("ALTER TABLE sessions ADD COLUMN timing_version INTEGER NOT NULL DEFAULT 1")
    if "has_physics_profile" not in sess_cols:
        conn.execute("ALTER TABLE sessions ADD COLUMN has_physics_profile INTEGER NOT NULL DEFAULT 1")
    if "air_density_kg_m3" not in sess_cols:
        conn.execute("ALTER TABLE sessions ADD COLUMN air_density_kg_m3 REAL")
    if "air_pressure_pa" not in sess_cols:
        conn.execute("ALTER TABLE sessions ADD COLUMN air_pressure_pa REAL")
    if "relative_humidity_pct" not in sess_cols:
        conn.execute("ALTER TABLE sessions ADD COLUMN relative_humidity_pct REAL")
    if "wind_vel_mps" not in sess_cols:
        conn.execute("ALTER TABLE sessions ADD COLUMN wind_vel_mps REAL")
    if "wind_dir_rad" not in sess_cols:
        conn.execute("ALTER TABLE sessions ADD COLUMN wind_dir_rad REAL")
    if "recorded_at" not in sess_cols:
        conn.execute("ALTER TABLE sessions ADD COLUMN recorded_at TEXT")
    if "is_starred" not in sess_cols:
        conn.execute("ALTER TABLE sessions ADD COLUMN is_starred INTEGER NOT NULL DEFAULT 0")
    if "driver_note" not in sess_cols:
        conn.execute("ALTER TABLE sessions ADD COLUMN driver_note TEXT")
    if "session_context" not in sess_cols:
        conn.execute("ALTER TABLE sessions ADD COLUMN session_context TEXT NOT NULL DEFAULT 'solo_practice'")

    missing_ts_rows = conn.execute(
        "SELECT id, file_name, imported_at FROM sessions WHERE recorded_at IS NULL OR recorded_at = ''"
    ).fetchall()
    for row in missing_ts_rows:
        inferred = _infer_recorded_at_iso(None, str(row["file_name"] or ""), str(row["imported_at"] or ""))
        conn.execute("UPDATE sessions SET recorded_at = ? WHERE id = ?", (inferred, int(row["id"])))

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

        from app.physics.aero_forces import extract_weather_from_ibt_channels
        w_meta = extract_weather_from_ibt_channels(ibt.channels, ibt.weekend_info)
        if air_temp is None:
            air_temp = w_meta["air_temp_c"]

        track_len_str = str(ibt.weekend_info.get("TrackLength") or "")
        track_len_km = None
        if track_len_str:
            try:
                track_len_km = float(track_len_str.split()[0])
            except (ValueError, IndexError):
                track_len_km = None

        resolved_file_name = display_file_name or ibt.file_path.name
        recorded_at_iso = _infer_recorded_at_iso(ibt.session_start_date, resolved_file_name, now_iso)
        resolved_car_path = (car_path_override or "").strip() or setup.car_path
        cur = conn.execute(
            """
            INSERT INTO sessions (
                file_sha256, file_name, file_path, imported_at, recorded_at,
                car_path, car_id, car_name,
                track_name, track_display_name, track_length_km, track_temp_c, air_temp_c,
                air_density_kg_m3, air_pressure_pa, relative_humidity_pct, wind_vel_mps, wind_dir_rad,
                setup_name, setup_modified, raw_car_setup_json, canonical_setup_json,
                best_clean_lap_number, best_clean_lap_time_sec, clean_lap_count, total_lap_count,
                timing_version, has_physics_profile
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ibt.file_sha256,
                resolved_file_name,
                str(ibt.file_path),
                now_iso,
                recorded_at_iso,
                resolved_car_path,
                ibt.player_car_info.get("CarID"),
                ibt.player_car_info.get("CarScreenName") or setup.car_name,
                str(ibt.weekend_info.get("TrackName") or "unknown"),
                str(ibt.weekend_info.get("TrackDisplayName") or ibt.weekend_info.get("TrackName") or "Unknown Track"),
                track_len_km,
                track_temp,
                air_temp,
                w_meta["air_density_kg_m3"],
                w_meta["air_pressure_pa"],
                w_meta["relative_humidity_pct"],
                w_meta["wind_vel_mps"],
                w_meta["wind_dir_rad"],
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
    weather_meta: dict[str, float | None] | None = None,
    canonical_setup: CanonicalGT3Setup | None = None,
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
        if canonical_setup is not None:
            conn.execute(
                "UPDATE sessions SET canonical_setup_json = ? WHERE id = ?",
                (canonical_setup.model_dump_json(), session_id),
            )
        if weather_meta:
            conn.execute(
                """
                UPDATE sessions
                SET air_temp_c = COALESCE(?, air_temp_c),
                    air_density_kg_m3 = ?,
                    air_pressure_pa = ?,
                    relative_humidity_pct = ?,
                    wind_vel_mps = ?,
                    wind_dir_rad = ?
                WHERE id = ?
                """,
                (
                    weather_meta.get("air_temp_c"),
                    weather_meta.get("air_density_kg_m3"),
                    weather_meta.get("air_pressure_pa"),
                    weather_meta.get("relative_humidity_pct"),
                    weather_meta.get("wind_vel_mps"),
                    weather_meta.get("wind_dir_rad"),
                    session_id,
                ),
            )


def upgrade_session_profile_from_db(
    session_id: int,
    canonical_setup: CanonicalGT3Setup,
    lr_offset_mm: float = 0.0,
    has_physics_profile: bool = True,
    db_path: str | Path | None = None,
) -> None:
    """Upgrade a stored session's canonical setup, physics flag, and optional LR rub-block offset in SQLite."""
    resolved = init_db(db_path)
    with _connect(resolved) as conn:
        conn.execute(
            """
            UPDATE sessions
            SET canonical_setup_json = ?,
                has_physics_profile = ?,
                timing_version = ?
            WHERE id = ?
            """,
            (
                canonical_setup.model_dump_json(),
                1 if has_physics_profile else 0,
                CURRENT_TIMING_VERSION,
                session_id,
            ),
        )
        if abs(lr_offset_mm) > 1e-6:
            rows = conn.execute(
                """
                SELECT id, hs_avg_lr_mm, min_lr_mm, binned_profile_blob
                FROM laps
                WHERE session_id = ?
                """,
                (session_id,),
            ).fetchall()
            for r in rows:
                prof = deserialize_binned_profile(bytes(r["binned_profile_blob"]))
                if "lr_rh_mm" in prof:
                    prof["lr_rh_mm"] = [round(float(v) + lr_offset_mm, 4) for v in prof["lr_rh_mm"]]
                new_hs_lr = round(float(r["hs_avg_lr_mm"]) + lr_offset_mm, 2) if r["hs_avg_lr_mm"] is not None else None
                new_min_lr = round(float(r["min_lr_mm"]) + lr_offset_mm, 2) if r["min_lr_mm"] is not None else None
                bot_pct = None
                if all(k in prof for k in ("lf_rh_mm", "rf_rh_mm", "lr_rh_mm", "rr_rh_mm")) and prof["lr_rh_mm"]:
                    n_bins = len(prof["lr_rh_mm"])
                    bot_cnt = sum(
                        1
                        for i in range(n_bins)
                        if min(
                            float(prof["lf_rh_mm"][i]),
                            float(prof["rf_rh_mm"][i]),
                            float(prof["lr_rh_mm"][i]),
                            float(prof["rr_rh_mm"][i]),
                        )
                        <= 0.0
                    )
                    bot_pct = round((bot_cnt / n_bins) * 100.0, 3)
                conn.execute(
                    """
                    UPDATE laps
                    SET hs_avg_lr_mm = ?,
                        min_lr_mm = ?,
                        bottoming_pct = COALESCE(?, bottoming_pct),
                        binned_profile_blob = ?
                    WHERE id = ?
                    """,
                    (
                        new_hs_lr,
                        new_min_lr,
                        bot_pct,
                        sqlite3.Binary(serialize_binned_profile(prof)),
                        int(r["id"]),
                    ),
                )


_VALID_SESSION_CONTEXTS = {"solo_practice", "qualifying", "race"}


def _normalize_session_context(val: Any) -> str:
    txt = str(val or "").strip().lower()
    if txt in _VALID_SESSION_CONTEXTS:
        return txt
    return "solo_practice"


def _row_to_session_dict(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    data["canonical_setup"] = json.loads(data.pop("canonical_setup_json"))
    data["raw_car_setup"] = json.loads(data.pop("raw_car_setup_json"))
    data["setup_modified"] = bool(data["setup_modified"]) if data["setup_modified"] is not None else None
    data["has_physics_profile"] = bool(data.get("has_physics_profile", 1))
    data["timing_version"] = int(data.get("timing_version", 1))
    data["is_starred"] = bool(data.get("is_starred", 0))
    data["driver_note"] = str(data.get("driver_note") or "")
    data["session_context"] = _normalize_session_context(data.get("session_context"))
    data["recorded_at"] = data.get("recorded_at") or data.get("imported_at")
    return data


def list_sessions(db_path: str | Path | None = None) -> list[dict[str, Any]]:
    """Return all imported sessions ordered newest driven first."""
    resolved = init_db(db_path)
    with _connect(resolved) as conn:
        rows = conn.execute(
            "SELECT * FROM sessions ORDER BY COALESCE(recorded_at, imported_at) DESC, id DESC"
        ).fetchall()
    return [_row_to_session_dict(row) for row in rows]


def update_session_metadata(
    session_id: int,
    is_starred: bool | None = None,
    driver_note: str | None = None,
    session_context: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Update bookmark star, driver note, and/or session context for a session."""
    resolved = init_db(db_path)
    with _connect(resolved) as conn:
        existing = conn.execute("SELECT * FROM sessions WHERE id = ?", (int(session_id),)).fetchone()
        if existing is None:
            return None
        next_starred = int(existing["is_starred"]) if is_starred is None else (1 if is_starred else 0)
        next_note = (
            existing["driver_note"]
            if driver_note is None
            else str(driver_note).strip()[:240]
        )
        existing_ctx = _normalize_session_context(
            existing["session_context"] if "session_context" in existing.keys() else "solo_practice"
        )
        next_context = existing_ctx if session_context is None else _normalize_session_context(session_context)
        conn.execute(
            "UPDATE sessions SET is_starred = ?, driver_note = ?, session_context = ? WHERE id = ?",
            (next_starred, next_note, next_context, int(session_id)),
        )
        updated = conn.execute("SELECT * FROM sessions WHERE id = ?", (int(session_id),)).fetchone()
    return _row_to_session_dict(updated) if updated is not None else None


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
        "cross_weight_pct",
        "rear_wing_deg",
        "front_spring_n_mm",
        "rear_spring_n_mm",
        "lf_spring_n_mm",
        "rf_spring_n_mm",
        "lr_spring_n_mm",
        "rr_spring_n_mm",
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


DEFAULT_USER_SETTINGS: dict[str, Any] = {
    "units": "metric",
    "theme": "S4SGoldBlue",
    "font_scale": 1.0,
    "high_contrast": False,
    "default_tab": "reader",
    "show_experimental_tabs": False,
}

_ALLOWED_FONT_SCALES = (0.9, 1.0, 1.15, 1.3, 1.45)


def _normalize_setting_value(key: str, val: Any) -> Any:
    if key == "units" and val in ("metric", "standard"):
        return val
    if key == "theme" and val in ("S4SGoldBlue", "StealthDark", "S4SGoldBlueLight"):
        return val
    if key == "font_scale" and isinstance(val, (int, float)) and not isinstance(val, bool):
        rounded = round(float(val), 2)
        if rounded in _ALLOWED_FONT_SCALES:
            return rounded
    if key == "high_contrast" and isinstance(val, bool):
        return val
    if key == "default_tab" and val in ("speed", "setup", "reader", "doe"):
        return val
    if key == "show_experimental_tabs" and isinstance(val, bool):
        return val
    return None


def get_user_settings(db_path: str | Path | None = None) -> tuple[dict[str, Any], bool]:
    """Return persisted user preferences merged over defaults, plus whether any were saved."""
    resolved = init_db(db_path)
    merged = dict(DEFAULT_USER_SETTINGS)
    with _connect(resolved) as conn:
        rows = conn.execute("SELECT key, value_json FROM user_settings").fetchall()
    has_saved = len(rows) > 0
    for row in rows:
        key = str(row["key"])
        if key not in DEFAULT_USER_SETTINGS:
            continue
        try:
            parsed = json.loads(str(row["value_json"]))
        except json.JSONDecodeError:
            continue
        normalized = _normalize_setting_value(key, parsed)
        if normalized is not None:
            merged[key] = normalized
    return merged, has_saved


def save_user_settings(
    updates: dict[str, Any],
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Upsert provided user preference keys into SQLite and return the merged settings dict."""
    resolved = init_db(db_path)
    now_iso = datetime.now(timezone.utc).isoformat()
    with _connect(resolved) as conn:
        for key, raw_val in updates.items():
            if key not in DEFAULT_USER_SETTINGS:
                continue
            normalized = _normalize_setting_value(key, raw_val)
            if normalized is None:
                continue
            conn.execute(
                """
                INSERT INTO user_settings (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (key, json.dumps(normalized), now_iso),
            )
    merged, _ = get_user_settings(db_path=resolved)
    return merged


_VALID_LAYOUT_SCOPES = ("default", "car_group", "car")
_VALID_LAYOUT_MODES = ("channels", "overlay")


def _normalize_scope(scope_type: str, scope_value: str | None) -> tuple[str, str]:
    st = (scope_type or "default").strip().lower()
    if st not in _VALID_LAYOUT_SCOPES:
        raise ValueError(f"Unsupported layout scope_type: {scope_type!r}")
    if st == "default":
        return ("default", "")
    sv = (scope_value or "").strip().lower()
    if not sv:
        raise ValueError(f"scope_value is required when scope_type is {st!r}")
    return (st, sv)


def _normalize_mode(mode: str) -> str:
    m = (mode or "").strip().lower()
    if m not in _VALID_LAYOUT_MODES:
        raise ValueError(f"Unsupported layout mode: {mode!r}")
    return m


def _normalize_layout_panels(panels: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate and normalize 1..8 non-empty panels (<=6 channels/panel, <=16 unique channels total)."""
    if not isinstance(panels, list) or not panels:
        raise ValueError("Layout must contain at least one panel.")
    normalized: list[dict[str, Any]] = []
    seen_global: set[str] = set()
    for idx, raw_panel in enumerate(panels):
        if len(normalized) >= 8:
            break
        if not isinstance(raw_panel, dict):
            continue
        raw_channels = raw_panel.get("channels") or []
        if not isinstance(raw_channels, list):
            continue
        panel_channels: list[str] = []
        seen_panel: set[str] = set()
        for raw_ch in raw_channels:
            ch = str(raw_ch or "").strip()
            if not ch or ch in seen_panel:
                continue
            if ch not in seen_global and len(seen_global) >= 16:
                continue
            seen_panel.add(ch)
            seen_global.add(ch)
            panel_channels.append(ch)
            if len(panel_channels) >= 6:
                break
        if not panel_channels:
            continue
        pid = str(raw_panel.get("id") or f"panel-{len(normalized) + 1}").strip() or f"panel-{len(normalized) + 1}"
        raw_title = raw_panel.get("title")
        title = str(raw_title).strip() if raw_title is not None and str(raw_title).strip() else None
        normalized.append(
            {
                "id": pid,
                "title": title,
                "channels": panel_channels,
            }
        )
    if not normalized:
        raise ValueError("Layout must contain at least one panel with one valid channel.")
    return normalized


def _row_to_ibt_layout_dict(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    data["panels"] = json.loads(data.pop("panels_json"))
    data["is_default_for_scope"] = bool(data.get("is_default_for_scope", 0))
    return data


def _row_to_active_layout_dict(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    data["panels"] = json.loads(data.pop("panels_json"))
    data["source"] = "sticky"
    return data


def list_ibt_layouts(
    car_path: str | None = None,
    car_group: str | None = None,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Return saved IBT layouts, optionally filtered to scopes relevant for the active car/group."""
    resolved = init_db(db_path)
    cp = (car_path or "").strip().lower()
    cg = (car_group or "").strip().lower()

    with _connect(resolved) as conn:
        if cp or cg:
            clauses = ["scope_type = 'default'"]
            params: list[Any] = []
            if cg:
                clauses.append("(scope_type = 'car_group' AND scope_value = ?)")
                params.append(cg)
            if cp:
                clauses.append("(scope_type = 'car' AND scope_value = ?)")
                params.append(cp)
            where_sql = " OR ".join(clauses)
            rows = conn.execute(
                f"""
                SELECT * FROM ibt_channel_layouts
                WHERE {where_sql}
                ORDER BY
                    CASE scope_type WHEN 'car' THEN 0 WHEN 'car_group' THEN 1 ELSE 2 END ASC,
                    updated_at DESC,
                    id DESC
                """,
                params,
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM ibt_channel_layouts
                ORDER BY
                    CASE scope_type WHEN 'car' THEN 0 WHEN 'car_group' THEN 1 ELSE 2 END ASC,
                    updated_at DESC,
                    id DESC
                """
            ).fetchall()
    return [_row_to_ibt_layout_dict(row) for row in rows]


def get_ibt_layout(
    layout_id: int,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Return a single saved IBT layout by ID, or None if missing."""
    resolved = init_db(db_path)
    with _connect(resolved) as conn:
        row = conn.execute(
            "SELECT * FROM ibt_channel_layouts WHERE id = ?",
            (int(layout_id),),
        ).fetchone()
    return _row_to_ibt_layout_dict(row) if row is not None else None


def create_ibt_layout(
    name: str,
    scope_type: str,
    scope_value: str | None,
    panels: list[dict[str, Any]],
    is_default_for_scope: bool = False,
    active_mode: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Create a named saved IBT channel layout in SQLite."""
    st, sv = _normalize_scope(scope_type, scope_value)
    clean_name = (name or "").strip()
    if not clean_name:
        if st == "default" or is_default_for_scope:
            clean_name = "Default View"
            if st == "default":
                is_default_for_scope = True
        else:
            raise ValueError("Layout name cannot be empty.")
    norm_panels = _normalize_layout_panels(panels)
    resolved = init_db(db_path)
    now_iso = datetime.now(timezone.utc).isoformat()
    panels_str = json.dumps(norm_panels)

    with _connect(resolved) as conn:
        if is_default_for_scope:
            conn.execute(
                "UPDATE ibt_channel_layouts SET is_default_for_scope = 0 WHERE scope_type = ? AND scope_value = ?",
                (st, sv),
            )
        cur = conn.execute(
            """
            INSERT INTO ibt_channel_layouts (
                name, scope_type, scope_value, panels_json, is_default_for_scope, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (clean_name, st, sv, panels_str, 1 if is_default_for_scope else 0, now_iso, now_iso),
        )
        new_id = int(cur.lastrowid)
        if is_default_for_scope:
            target_mode = _normalize_mode(active_mode) if active_mode else "channels"
            conn.execute(
                """
                INSERT INTO ibt_active_layouts (mode, scope_type, scope_value, layout_id, panels_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(mode, scope_type, scope_value) DO UPDATE SET
                    layout_id = excluded.layout_id,
                    panels_json = excluded.panels_json,
                    updated_at = excluded.updated_at
                """,
                (target_mode, st, sv, new_id, panels_str, now_iso),
            )
        row = conn.execute("SELECT * FROM ibt_channel_layouts WHERE id = ?", (new_id,)).fetchone()
    assert row is not None
    return _row_to_ibt_layout_dict(row)


def update_ibt_layout(
    layout_id: int,
    name: str | None = None,
    scope_type: str | None = None,
    scope_value: str | None = None,
    panels: list[dict[str, Any]] | None = None,
    is_default_for_scope: bool | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Update an existing saved IBT layout by ID, returning None if not found."""
    resolved = init_db(db_path)
    with _connect(resolved) as conn:
        existing = conn.execute(
            "SELECT * FROM ibt_channel_layouts WHERE id = ?",
            (int(layout_id),),
        ).fetchone()
        if existing is None:
            return None

        raw_st = existing["scope_type"] if scope_type is None else scope_type
        raw_sv = existing["scope_value"] if scope_value is None else scope_value
        if scope_type is not None and scope_type.strip().lower() == "default" and scope_value is None:
            raw_sv = ""
        st, sv = _normalize_scope(raw_st, raw_sv)

        new_panels_json = (
            existing["panels_json"]
            if panels is None
            else json.dumps(_normalize_layout_panels(panels))
        )
        new_default = (
            bool(existing["is_default_for_scope"])
            if is_default_for_scope is None
            else bool(is_default_for_scope)
        )
        new_name = existing["name"] if name is None else name.strip()
        if not new_name:
            if st == "default" or new_default:
                new_name = "Default View"
            else:
                raise ValueError("Layout name cannot be empty.")
        now_iso = datetime.now(timezone.utc).isoformat()

        if new_default:
            conn.execute(
                """
                UPDATE ibt_channel_layouts
                SET is_default_for_scope = 0
                WHERE scope_type = ? AND scope_value = ? AND id != ?
                """,
                (st, sv, int(layout_id)),
            )

        conn.execute(
            """
            UPDATE ibt_channel_layouts
            SET name = ?, scope_type = ?, scope_value = ?, panels_json = ?, is_default_for_scope = ?, updated_at = ?
            WHERE id = ?
            """,
            (new_name, st, sv, new_panels_json, 1 if new_default else 0, now_iso, int(layout_id)),
        )
        row = conn.execute("SELECT * FROM ibt_channel_layouts WHERE id = ?", (int(layout_id),)).fetchone()
    assert row is not None
    return _row_to_ibt_layout_dict(row)


def delete_ibt_layout(
    layout_id: int,
    db_path: str | Path | None = None,
) -> bool:
    """Delete a saved IBT layout by ID. Returns True if a row was deleted."""
    resolved = init_db(db_path)
    with _connect(resolved) as conn:
        cur = conn.execute("DELETE FROM ibt_channel_layouts WHERE id = ?", (int(layout_id),))
        return cur.rowcount > 0


def get_active_ibt_layout(
    mode: str,
    car_path: str | None = None,
    car_group: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Resolve the sticky active layout with priority: car -> car_group -> default."""
    m = _normalize_mode(mode)
    cp = (car_path or "").strip().lower()
    cg = (car_group or "").strip().lower()
    candidates: list[tuple[str, str]] = []
    if cp:
        candidates.append(("car", cp))
    if cg:
        candidates.append(("car_group", cg))
    candidates.append(("default", ""))

    resolved = init_db(db_path)
    with _connect(resolved) as conn:
        for st, sv in candidates:
            row = conn.execute(
                """
                SELECT * FROM ibt_active_layouts
                WHERE mode = ? AND scope_type = ? AND scope_value = ?
                """,
                (m, st, sv),
            ).fetchone()
            if row is not None:
                return _row_to_active_layout_dict(row)

        for st, sv in candidates:
            row = conn.execute(
                """
                SELECT * FROM ibt_channel_layouts
                WHERE scope_type = ? AND scope_value = ? AND is_default_for_scope = 1
                ORDER BY updated_at DESC, id DESC LIMIT 1
                """,
                (st, sv),
            ).fetchone()
            if row is not None:
                return {
                    "mode": m,
                    "scope_type": row["scope_type"],
                    "scope_value": row["scope_value"],
                    "layout_id": row["id"],
                    "panels": json.loads(row["panels_json"]),
                    "updated_at": row["updated_at"],
                    "source": "scope_default",
                }
    return None


def save_active_ibt_layout(
    mode: str,
    scope_type: str,
    scope_value: str | None,
    panels: list[dict[str, Any]],
    layout_id: int | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Persist the sticky working layout for (mode, scope_type, scope_value)."""
    m = _normalize_mode(mode)
    st, sv = _normalize_scope(scope_type, scope_value)
    norm_panels = _normalize_layout_panels(panels)
    resolved = init_db(db_path)
    now_iso = datetime.now(timezone.utc).isoformat()
    panels_str = json.dumps(norm_panels)

    with _connect(resolved) as conn:
        resolved_layout_id = layout_id
        if resolved_layout_id is not None:
            exists = conn.execute(
                "SELECT id FROM ibt_channel_layouts WHERE id = ?",
                (int(resolved_layout_id),),
            ).fetchone()
            if exists is None:
                resolved_layout_id = None

        conn.execute(
            """
            INSERT INTO ibt_active_layouts (mode, scope_type, scope_value, layout_id, panels_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(mode, scope_type, scope_value) DO UPDATE SET
                layout_id = excluded.layout_id,
                panels_json = excluded.panels_json,
                updated_at = excluded.updated_at
            """,
            (m, st, sv, resolved_layout_id, panels_str, now_iso),
        )
        row = conn.execute(
            """
            SELECT * FROM ibt_active_layouts
            WHERE mode = ? AND scope_type = ? AND scope_value = ?
            """,
            (m, st, sv),
        ).fetchone()
    assert row is not None
    return _row_to_active_layout_dict(row)


def delete_active_ibt_layout(
    mode: str,
    scope_type: str,
    scope_value: str | None,
    db_path: str | Path | None = None,
) -> bool:
    """Clear a sticky override for (mode, scope_type, scope_value) so parent scope takes effect."""
    m = _normalize_mode(mode)
    st, sv = _normalize_scope(scope_type, scope_value)
    resolved = init_db(db_path)
    with _connect(resolved) as conn:
        cur = conn.execute(
            "DELETE FROM ibt_active_layouts WHERE mode = ? AND scope_type = ? AND scope_value = ?",
            (m, st, sv),
        )
        return cur.rowcount > 0


_VALID_ALERT_OPS = (None, "lt", "gt")


def _normalize_alert_fields(
    alert_op: str | None,
    alert_threshold: float | None,
    alert_label: str | None,
) -> tuple[str | None, float | None, str | None]:
    op = (alert_op or "").strip().lower() or None
    if op not in _VALID_ALERT_OPS:
        raise ValueError(f"Unsupported alert_op: {alert_op!r} (expected 'lt', 'gt', or null)")
    if op is None:
        return (None, None, None)
    if alert_threshold is None or not isinstance(alert_threshold, (int, float)) or isinstance(alert_threshold, bool):
        raise ValueError("alert_threshold is required when alert_op is set.")
    lbl = (alert_label or "").strip() or None
    return (op, float(alert_threshold), lbl)


def _slugify_math_key(name: str) -> str:
    words = re.findall(r"[A-Za-z0-9]+", name)
    pascal = "".join(w[:1].upper() + w[1:] for w in words if w)
    if not pascal:
        pascal = "Channel"
    return f"Custom_{pascal[:40]}"


def _row_to_math_channel_dict(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    data["watch_enabled"] = bool(data.get("watch_enabled", 0))
    data["is_math"] = True
    data["is_builtin"] = False
    return data


def list_ibt_math_channels(
    car_path: str | None = None,
    car_group: str | None = None,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Return custom math channels matching default, car_group, or car scope."""
    resolved = init_db(db_path)
    cp = (car_path or "").strip().lower()
    cg = (car_group or "").strip().lower()

    with _connect(resolved) as conn:
        if cp or cg:
            clauses = ["scope_type = 'default'"]
            params: list[Any] = []
            if cg:
                clauses.append("(scope_type = 'car_group' AND scope_value = ?)")
                params.append(cg)
            if cp:
                clauses.append("(scope_type = 'car' AND scope_value = ?)")
                params.append(cp)
            where_sql = " OR ".join(clauses)
            rows = conn.execute(
                f"""
                SELECT * FROM ibt_math_channels
                WHERE {where_sql}
                ORDER BY
                    CASE scope_type WHEN 'car' THEN 0 WHEN 'car_group' THEN 1 ELSE 2 END ASC,
                    updated_at DESC,
                    id DESC
                """,
                params,
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM ibt_math_channels
                ORDER BY
                    CASE scope_type WHEN 'car' THEN 0 WHEN 'car_group' THEN 1 ELSE 2 END ASC,
                    updated_at DESC,
                    id DESC
                """
            ).fetchall()
    return [_row_to_math_channel_dict(r) for r in rows]


def get_ibt_math_channel(
    math_id: int,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Return a single custom math channel by ID."""
    resolved = init_db(db_path)
    with _connect(resolved) as conn:
        row = conn.execute("SELECT * FROM ibt_math_channels WHERE id = ?", (int(math_id),)).fetchone()
    return _row_to_math_channel_dict(row) if row is not None else None


def get_ibt_math_channel_by_key(
    channel_key: str,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Return a single custom math channel by unique channel_key."""
    resolved = init_db(db_path)
    with _connect(resolved) as conn:
        row = conn.execute(
            "SELECT * FROM ibt_math_channels WHERE channel_key = ?",
            (channel_key.strip(),),
        ).fetchone()
    return _row_to_math_channel_dict(row) if row is not None else None


def create_ibt_math_channel(
    name: str,
    formula: str,
    unit: str = "",
    description: str = "",
    scope_type: str = "default",
    scope_value: str | None = "",
    watch_enabled: bool = False,
    alert_op: str | None = None,
    alert_threshold: float | None = None,
    alert_label: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Persist a new custom math channel in SQLite with a unique Custom_* channel_key."""
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("Math channel name cannot be empty.")
    clean_formula = (formula or "").strip()
    if not clean_formula:
        raise ValueError("Formula cannot be empty.")
    st, sv = _normalize_scope(scope_type, scope_value)
    op, thresh, lbl = _normalize_alert_fields(alert_op, alert_threshold, alert_label)

    resolved = init_db(db_path)
    now_iso = datetime.now(timezone.utc).isoformat()
    base_key = _slugify_math_key(clean_name)

    with _connect(resolved) as conn:
        candidate = base_key
        suffix = 2
        while conn.execute(
            "SELECT 1 FROM ibt_math_channels WHERE channel_key = ?",
            (candidate,),
        ).fetchone():
            candidate = f"{base_key}_{suffix}"
            suffix += 1

        cur = conn.execute(
            """
            INSERT INTO ibt_math_channels (
                channel_key, name, formula, unit, description,
                scope_type, scope_value, watch_enabled,
                alert_op, alert_threshold, alert_label,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                candidate,
                clean_name,
                clean_formula,
                (unit or "").strip()[:24],
                (description or "").strip()[:300],
                st,
                sv,
                1 if watch_enabled else 0,
                op,
                thresh,
                lbl,
                now_iso,
                now_iso,
            ),
        )
        new_id = int(cur.lastrowid)
        row = conn.execute("SELECT * FROM ibt_math_channels WHERE id = ?", (new_id,)).fetchone()
    assert row is not None
    return _row_to_math_channel_dict(row)


def update_ibt_math_channel(
    math_id: int,
    name: str | None = None,
    formula: str | None = None,
    unit: str | None = None,
    description: str | None = None,
    scope_type: str | None = None,
    scope_value: str | None = None,
    watch_enabled: bool | None = None,
    alert_op: str | None = None,
    alert_threshold: float | None = None,
    alert_label: str | None = None,
    alert_fields_provided: bool = False,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Update an existing custom math channel by ID."""
    resolved = init_db(db_path)
    with _connect(resolved) as conn:
        existing = conn.execute(
            "SELECT * FROM ibt_math_channels WHERE id = ?",
            (int(math_id),),
        ).fetchone()
        if existing is None:
            return None

        new_name = existing["name"] if name is None else name.strip()
        if not new_name:
            raise ValueError("Math channel name cannot be empty.")
        new_formula = existing["formula"] if formula is None else formula.strip()
        if not new_formula:
            raise ValueError("Formula cannot be empty.")

        raw_st = existing["scope_type"] if scope_type is None else scope_type
        raw_sv = existing["scope_value"] if scope_value is None else scope_value
        if scope_type is not None and scope_type.strip().lower() == "default" and scope_value is None:
            raw_sv = ""
        st, sv = _normalize_scope(raw_st, raw_sv)

        new_unit = existing["unit"] if unit is None else unit.strip()[:24]
        new_desc = existing["description"] if description is None else description.strip()[:300]
        new_watch = bool(existing["watch_enabled"]) if watch_enabled is None else bool(watch_enabled)

        if alert_fields_provided:
            op, thresh, lbl = _normalize_alert_fields(alert_op, alert_threshold, alert_label)
        else:
            op = existing["alert_op"]
            thresh = existing["alert_threshold"]
            lbl = existing["alert_label"]

        now_iso = datetime.now(timezone.utc).isoformat()
        conn.execute(
            """
            UPDATE ibt_math_channels
            SET name = ?, formula = ?, unit = ?, description = ?,
                scope_type = ?, scope_value = ?, watch_enabled = ?,
                alert_op = ?, alert_threshold = ?, alert_label = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                new_name,
                new_formula,
                new_unit,
                new_desc,
                st,
                sv,
                1 if new_watch else 0,
                op,
                thresh,
                lbl,
                now_iso,
                int(math_id),
            ),
        )
        row = conn.execute("SELECT * FROM ibt_math_channels WHERE id = ?", (int(math_id),)).fetchone()
    assert row is not None
    return _row_to_math_channel_dict(row)


def delete_ibt_math_channel(
    math_id: int,
    db_path: str | Path | None = None,
) -> bool:
    """Delete a custom math channel by ID."""
    resolved = init_db(db_path)
    with _connect(resolved) as conn:
        cur = conn.execute("DELETE FROM ibt_math_channels WHERE id = ?", (int(math_id),))
        return cur.rowcount > 0


def get_builtin_math_prefs(
    db_path: str | Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Return user watch/alert preferences keyed by built-in Math_* channel_key."""
    resolved = init_db(db_path)
    with _connect(resolved) as conn:
        rows = conn.execute("SELECT * FROM ibt_builtin_math_prefs").fetchall()
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        item = dict(r)
        item["watch_enabled"] = bool(item.get("watch_enabled", 0))
        out[str(item["channel_key"])] = item
    return out


def upsert_builtin_math_pref(
    channel_key: str,
    watch_enabled: bool,
    alert_op: str | None = None,
    alert_threshold: float | None = None,
    alert_label: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Persist watch/alert settings for a built-in Math_* channel."""
    clean_key = (channel_key or "").strip()
    if not clean_key:
        raise ValueError("channel_key is required.")
    op, thresh, lbl = _normalize_alert_fields(alert_op, alert_threshold, alert_label)
    resolved = init_db(db_path)
    now_iso = datetime.now(timezone.utc).isoformat()
    with _connect(resolved) as conn:
        conn.execute(
            """
            INSERT INTO ibt_builtin_math_prefs (
                channel_key, watch_enabled, alert_op, alert_threshold, alert_label, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(channel_key) DO UPDATE SET
                watch_enabled = excluded.watch_enabled,
                alert_op = excluded.alert_op,
                alert_threshold = excluded.alert_threshold,
                alert_label = excluded.alert_label,
                updated_at = excluded.updated_at
            """,
            (clean_key, 1 if watch_enabled else 0, op, thresh, lbl, now_iso),
        )
        row = conn.execute(
            "SELECT * FROM ibt_builtin_math_prefs WHERE channel_key = ?",
            (clean_key,),
        ).fetchone()
    assert row is not None
    item = dict(row)
    item["watch_enabled"] = bool(item.get("watch_enabled", 0))
    return item


def list_sessions_with_raw_setup(
    car_path: str,
    track_name: str | None = None,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Fetch sessions for a car (and optional track) with parsed raw_car_setup and best clean lap metrics."""
    resolved = init_db(db_path)
    clauses = ["s.car_path = ?"]
    params: list[Any] = [car_path]
    if track_name is not None:
        clauses.append("s.track_name = ?")
        params.append(track_name)
    where_sql = " AND ".join(clauses)
    with _connect(resolved) as conn:
        rows = conn.execute(
            f"""
            SELECT
                s.id, s.file_name, s.imported_at, s.recorded_at, s.car_path, s.car_id, s.car_name,
                s.track_name, s.track_display_name, s.track_length_km,
                s.track_temp_c, s.air_temp_c, s.air_density_kg_m3,
                s.setup_name, s.is_starred, s.driver_note, s.session_context, s.raw_car_setup_json,
                s.best_clean_lap_number, s.best_clean_lap_time_sec,
                s.clean_lap_count, s.total_lap_count,
                l.max_speed_mps AS best_lap_max_speed_mps,
                l.min_speed_mps AS best_lap_min_speed_mps,
                l.fuel_avg_l AS best_lap_fuel_avg_l,
                l.live_brake_bias_pct AS best_lap_live_bias_pct,
                l.hs_avg_lf_mm, l.hs_avg_rf_mm, l.hs_avg_lr_mm, l.hs_avg_rr_mm, l.hs_avg_cfsr_mm,
                l.min_lf_mm, l.min_rf_mm, l.min_lr_mm, l.min_rr_mm, l.min_cfsr_mm,
                l.bottoming_pct
            FROM sessions s
            LEFT JOIN laps l
                ON l.session_id = s.id AND l.lap_number = s.best_clean_lap_number
            WHERE {where_sql}
            ORDER BY s.id ASC
            """,
            tuple(params),
        ).fetchall()

    out: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        item["session_context"] = _normalize_session_context(item.get("session_context"))
        raw_txt = item.pop("raw_car_setup_json", None) or "{}"
        try:
            item["raw_car_setup"] = json.loads(raw_txt)
        except Exception:
            item["raw_car_setup"] = {}
        out.append(item)
    return out


def _row_to_doe_study_dict(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    item["factors"] = json.loads(item.pop("factors_json", "[]") or "[]")
    item["matrix"] = json.loads(item.pop("matrix_json", "[]") or "[]")
    return item


def list_doe_studies(
    car_path: str | None = None,
    track_name: str | None = None,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """List saved DOE screening studies, optionally filtered by car_path and track_name."""
    resolved = init_db(db_path)
    clauses: list[str] = []
    params: list[Any] = []
    if car_path:
        clauses.append("car_path = ?")
        params.append(car_path)
    if track_name:
        clauses.append("track_name = ?")
        params.append(track_name)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with _connect(resolved) as conn:
        rows = conn.execute(
            f"SELECT * FROM doe_studies {where_sql} ORDER BY id DESC",
            tuple(params),
        ).fetchall()
    return [_row_to_doe_study_dict(r) for r in rows]


def get_doe_study(
    study_id: int,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Return a single saved DOE study by ID."""
    resolved = init_db(db_path)
    with _connect(resolved) as conn:
        row = conn.execute("SELECT * FROM doe_studies WHERE id = ?", (int(study_id),)).fetchone()
    return _row_to_doe_study_dict(row) if row is not None else None


def create_doe_study(
    *,
    name: str,
    car_path: str,
    track_name: str,
    objective: str,
    base_session_id: int | None,
    factors: list[dict[str, Any]],
    matrix: list[dict[str, Any]],
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Persist a new orthogonal DOE screening matrix study in SQLite."""
    resolved = init_db(db_path)
    now_iso = datetime.now(timezone.utc).isoformat()
    clean_name = (name or "").strip() or f"DOE Screening ({len(matrix)} runs)"
    with _connect(resolved) as conn:
        cur = conn.execute(
            """
            INSERT INTO doe_studies (
                name, car_path, track_name, objective, base_session_id,
                factors_json, matrix_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                clean_name,
                car_path,
                track_name,
                objective,
                int(base_session_id) if base_session_id is not None else None,
                json.dumps(factors),
                json.dumps(matrix),
                now_iso,
                now_iso,
            ),
        )
        new_id = int(cur.lastrowid)
        row = conn.execute("SELECT * FROM doe_studies WHERE id = ?", (new_id,)).fetchone()
    assert row is not None
    return _row_to_doe_study_dict(row)


def delete_doe_study(
    study_id: int,
    db_path: str | Path | None = None,
) -> bool:
    """Delete a saved DOE study by ID."""
    resolved = init_db(db_path)
    with _connect(resolved) as conn:
        cur = conn.execute("DELETE FROM doe_studies WHERE id = ?", (int(study_id),))
        return cur.rowcount > 0


def update_doe_study_matrix(
    study_id: int,
    matrix: list[dict[str, Any]],
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Update the matrix rows of an existing saved DOE study."""
    resolved = init_db(db_path)
    now_iso = datetime.now(timezone.utc).isoformat()
    with _connect(resolved) as conn:
        cur = conn.execute(
            "UPDATE doe_studies SET matrix_json = ?, updated_at = ? WHERE id = ?",
            (json.dumps(matrix), now_iso, int(study_id)),
        )
        if cur.rowcount <= 0:
            return None
        row = conn.execute("SELECT * FROM doe_studies WHERE id = ?", (int(study_id),)).fetchone()
    return _row_to_doe_study_dict(row) if row is not None else None


def _clean_limit_map(raw: dict[str, Any] | None) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    if not isinstance(raw, dict):
        return out
    for k, rng in raw.items():
        if not isinstance(rng, dict):
            continue
        entry: dict[str, float] = {}
        for bound_key in ("min", "max"):
            v = rng.get(bound_key)
            if v is not None and v != "":
                try:
                    fv = float(v)
                    if fv == fv:
                        entry[bound_key] = round(fv, 4)
                except (TypeError, ValueError):
                    pass
        if entry:
            out[str(k)] = entry
    return out


def get_car_tech_rules(
    car_path: str,
    track_name: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Return car-default + optional track-package override tech rules and merged effective limits."""
    resolved = init_db(db_path)
    clean_trk = (track_name or "").strip()
    with _connect(resolved) as conn:
        def_row = conn.execute(
            "SELECT * FROM car_tech_rules WHERE car_path = ? AND track_name = ''",
            (car_path,),
        ).fetchone()
        ovr_row = (
            conn.execute(
                "SELECT * FROM car_tech_rules WHERE car_path = ? AND track_name = ?",
                (car_path, clean_trk),
            ).fetchone()
            if clean_trk
            else None
        )

    def _unpack(r: sqlite3.Row | None) -> dict[str, Any] | None:
        if r is None:
            return None
        return {
            "car_path": str(r["car_path"]),
            "track_name": str(r["track_name"]),
            "knob_limits": _clean_limit_map(json.loads(r["knob_limits_json"] or "{}")),
            "output_limits": _clean_limit_map(json.loads(r["output_limits_json"] or "{}")),
            "updated_at": str(r["updated_at"]),
        }

    car_def = _unpack(def_row) or {
        "car_path": car_path,
        "track_name": "",
        "knob_limits": {},
        "output_limits": {},
        "updated_at": "",
    }
    trk_ovr = _unpack(ovr_row)

    eff_knobs = {k: dict(v) for k, v in car_def["knob_limits"].items()}
    eff_outputs = {k: dict(v) for k, v in car_def["output_limits"].items()}
    if trk_ovr:
        for k, rng in trk_ovr["knob_limits"].items():
            eff_knobs.setdefault(k, {}).update(rng)
        for k, rng in trk_ovr["output_limits"].items():
            eff_outputs.setdefault(k, {}).update(rng)

    return {
        "car_path": car_path,
        "track_name": clean_trk,
        "car_default": car_def,
        "track_override": trk_ovr,
        "effective": {
            "knob_limits": eff_knobs,
            "output_limits": eff_outputs,
        },
        "has_rules": bool(eff_knobs or eff_outputs),
    }


def upsert_car_tech_rules(
    *,
    car_path: str,
    track_name: str = "",
    knob_limits: dict[str, Any] | None = None,
    output_limits: dict[str, Any] | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Save or update editable tech limits for a car default or specific track package."""
    resolved = init_db(db_path)
    clean_trk = (track_name or "").strip()
    clean_knobs = _clean_limit_map(knob_limits)
    clean_outputs = _clean_limit_map(output_limits)
    now_iso = datetime.now(timezone.utc).isoformat()
    with _connect(resolved) as conn:
        conn.execute(
            """
            INSERT INTO car_tech_rules (
                car_path, track_name, knob_limits_json, output_limits_json, updated_at
            ) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(car_path, track_name) DO UPDATE SET
                knob_limits_json = excluded.knob_limits_json,
                output_limits_json = excluded.output_limits_json,
                updated_at = excluded.updated_at
            """,
            (car_path, clean_trk, json.dumps(clean_knobs), json.dumps(clean_outputs), now_iso),
        )
    return get_car_tech_rules(car_path, track_name=clean_trk or None, db_path=db_path)


def delete_car_tech_rules(
    car_path: str,
    track_name: str = "",
    db_path: str | Path | None = None,
) -> bool:
    """Clear saved tech rules for a car default or track override."""
    resolved = init_db(db_path)
    clean_trk = (track_name or "").strip()
    with _connect(resolved) as conn:
        cur = conn.execute(
            "DELETE FROM car_tech_rules WHERE car_path = ? AND track_name = ?",
            (car_path, clean_trk),
        )
        return cur.rowcount > 0


def _default_stint_prefs(car_path: str, track_name: str = "") -> dict[str, Any]:
    cp = (car_path or "").lower()
    tn = (track_name or "").lower()
    if any(tok in cp for tok in ("dirt", "latemodel", "sprint", "midget", "modified")):
        long_laps = 40
    elif any(tok in cp for tok in ("stockcar", "truck", "xfinity", "arca", "nextgen", "oval")):
        if "bristol" in tn:
            long_laps = 75
        elif any(tok in tn for tok in ("iowa", "martinsville", "richmond", "northwilkesboro")):
            long_laps = 50
        else:
            long_laps = 45
    else:
        long_laps = 25
    return {
        "car_path": car_path,
        "track_name": (track_name or "").strip(),
        "mode": "long_run",
        "qual_laps": 2,
        "long_run_laps": long_laps,
        "is_default": True,
        "updated_at": "",
    }


def get_engineer_stint_prefs(
    car_path: str,
    track_name: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Load saved Qualifying / Long-Run lap preferences for a car/track with discipline defaults."""
    resolved = init_db(db_path)
    clean_trk = (track_name or "").strip()
    with _connect(resolved) as conn:
        row = None
        if clean_trk:
            row = conn.execute(
                "SELECT * FROM engineer_stint_prefs WHERE car_path = ? AND track_name = ?",
                (car_path, clean_trk),
            ).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT * FROM engineer_stint_prefs WHERE car_path = ? AND track_name = ''",
                (car_path,),
            ).fetchone()
    if row is None:
        return _default_stint_prefs(car_path, clean_trk)
    item = dict(row)
    item["mode"] = "qualifying" if str(item.get("mode") or "") == "qualifying" else "long_run"
    item["qual_laps"] = max(1, min(10, int(item.get("qual_laps") or 2)))
    item["long_run_laps"] = max(5, min(250, int(item.get("long_run_laps") or 30)))
    item["is_default"] = False
    return item


def upsert_engineer_stint_prefs(
    *,
    car_path: str,
    track_name: str = "",
    mode: str = "long_run",
    qual_laps: int = 2,
    long_run_laps: int = 30,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Persist Qualifying / Long-Run stint length preferences for a car + track."""
    resolved = init_db(db_path)
    clean_trk = (track_name or "").strip()
    clean_mode = "qualifying" if str(mode or "").strip().lower() == "qualifying" else "long_run"
    clean_q = max(1, min(10, int(qual_laps)))
    clean_lr = max(5, min(250, int(long_run_laps)))
    now_iso = datetime.now(timezone.utc).isoformat()
    with _connect(resolved) as conn:
        conn.execute(
            """
            INSERT INTO engineer_stint_prefs (
                car_path, track_name, mode, qual_laps, long_run_laps, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(car_path, track_name) DO UPDATE SET
                mode = excluded.mode,
                qual_laps = excluded.qual_laps,
                long_run_laps = excluded.long_run_laps,
                updated_at = excluded.updated_at
            """,
            (car_path, clean_trk, clean_mode, clean_q, clean_lr, now_iso),
        )
    return get_engineer_stint_prefs(car_path, track_name=clean_trk, db_path=db_path)
