"""Car-agnostic Complete IBT Reader service: exact laps, on-demand channels, 2-lap overlays & full setup sheet."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import numpy as np

from app.cars import CanonicalGT3Setup, get_car_adapter, has_dedicated_adapter
from app.db import (
    CURRENT_TIMING_VERSION,
    get_lap_with_profile,
    get_session,
    get_session_laps,
    list_sessions,
    update_session_laps_timing,
)
from app.parser import extract_and_filter_laps, read_ibt

_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_FUEL_SENSITIVITY_SEC_PER_L = 0.025

# Fallback mapping when the raw .ibt file is no longer on disk (e.g., uploaded temp copy)
_PROFILE_CHANNEL_FALLBACK: dict[str, tuple[str, str, str, float]] = {
    "Speed": ("speed_mps", "m/s", "Vehicle speed (stored 1,000-pt profile)", 1.0),
    "Throttle": ("throttle", "%", "Throttle pedal position (0–1)", 1.0),
    "Brake": ("brake", "%", "Brake pedal position (0–1)", 1.0),
    "BrakeABSactive": ("brake_abs", "", "ABS active flag (0 or 1)", 1.0),
    "SteeringWheelAngle": ("steer_rad", "rad", "Steering wheel angle", 1.0),
    "YawRate": ("yaw_rate_rad_s", "rad/s", "Vehicle yaw rate", 1.0),
    "LatAccel": ("lat_accel_mps2", "m/s^2", "Lateral acceleration", 1.0),
    "LongAccel": ("long_accel_mps2", "m/s^2", "Longitudinal acceleration", 1.0),
    "LFrideHeight": ("lf_rh_mm", "m", "Left front ride height", 0.001),
    "RFrideHeight": ("rf_rh_mm", "m", "Right front ride height", 0.001),
    "LRrideHeight": ("lr_rh_mm", "m", "Left rear ride height", 0.001),
    "RRrideHeight": ("rr_rh_mm", "m", "Right rear ride height", 0.001),
    "CFSRrideHeight": ("cfsr_rh_mm", "m", "Center front splitter ride height", 0.001),
}

_RECOMMENDED_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "id": "driver_inputs",
        "label": "Driver Inputs & Speed",
        "channels": ["Speed", "Throttle", "Brake", "SteeringWheelAngle"],
    },
    {
        "id": "ride_heights",
        "label": "Aero Ride Heights",
        "channels": ["LFrideHeight", "RFrideHeight", "LRrideHeight", "RRrideHeight", "CFSRrideHeight"],
    },
    {
        "id": "shocks",
        "label": "Shock Travel",
        "channels": ["LFshockDefl", "RFshockDefl", "LRshockDefl", "RRshockDefl"],
    },
    {
        "id": "chassis_g",
        "label": "G-Forces & Yaw",
        "channels": ["LatAccel", "LongAccel", "YawRate", "SteeringWheelAngle"],
    },
    {
        "id": "drivetrain",
        "label": "Engine & Shifting",
        "channels": ["Speed", "RPM", "Gear", "Throttle"],
    },
)


def _humanize_key(key: str) -> str:
    spaced = _CAMEL_RE.sub(" ", str(key)).replace("_", " ").strip()
    return spaced or str(key)


def _categorize_channel(name: str) -> str:
    low = name.lower()
    if name in ("Throttle", "Brake", "Clutch", "SteeringWheelAngle", "SteeringWheelTorque", "BrakeABSactive", "Gear") or "steer" in low or "throttle" in low or "clutch" in low:
        return "Driver Inputs"
    if name in ("Speed", "RPM", "FuelLevel", "FuelUsePerHour", "OilTemp", "WaterTemp", "Voltage") or "fuel" in low or "engine" in low or "rpm" in low or "lapdelta" in low or "lapcurrent" in low:
        return "Speed & Engine"
    if "rideheight" in low or "shockdefl" in low or "shockvel" in low or "spring" in low:
        return "Suspension & Ride Heights"
    if "accel" in low or "yaw" in low or "pitch" in low or "roll" in low or "velocity" in low:
        return "Chassis & G-Forces"
    if "temp" in low or "wear" in low or "pressure" in low or "brake" in low or "tire" in low or low.startswith("dc"):
        return "Tires, Brakes & In-Car"
    if "lap" in low or "pit" in low or "track" in low or "air" in low or "wind" in low or "session" in low or "surface" in low:
        return "Track & Session"
    return "Other"


def _flatten_setup_yaml(raw_setup: dict[str, Any]) -> list[dict[str, Any]]:
    """Turn arbitrary iRacing CarSetup YAML (GT3, NASCAR Truck, Oval, Open Wheel) into clean display sections."""
    sections: list[dict[str, Any]] = []
    if not isinstance(raw_setup, dict):
        return sections

    def _collect_items(obj: dict[str, Any], prefix: str = "") -> list[dict[str, str]]:
        items: list[dict[str, str]] = []
        for k, v in obj.items():
            if k == "UpdateCount":
                continue
            label = f"{prefix}{_humanize_key(k)}" if prefix else _humanize_key(k)
            if isinstance(v, dict):
                items.extend(_collect_items(v, prefix=f"{label} • "))
            elif isinstance(v, list):
                items.append({"key": f"{prefix}{k}", "label": label, "value": ", ".join(str(x) for x in v)})
            elif v is not None and str(v) != "":
                items.append({"key": f"{prefix}{k}", "label": label, "value": str(v)})
        return items

    for top_key, top_val in raw_setup.items():
        if top_key == "UpdateCount":
            continue
        top_title = _humanize_key(top_key)
        if isinstance(top_val, dict):
            has_nested_dicts = any(isinstance(v, dict) for v in top_val.values())
            if has_nested_dicts:
                direct_items: list[dict[str, str]] = []
                for sub_key, sub_val in top_val.items():
                    if sub_key == "UpdateCount":
                        continue
                    if isinstance(sub_val, dict):
                        sub_items = _collect_items(sub_val)
                        if sub_items:
                            sections.append(
                                {
                                    "id": f"{top_key}.{sub_key}",
                                    "group": top_title,
                                    "title": _humanize_key(sub_key),
                                    "items": sub_items,
                                }
                            )
                    elif sub_val is not None and str(sub_val) != "":
                        direct_items.append({"key": sub_key, "label": _humanize_key(sub_key), "value": str(sub_val)})
                if direct_items:
                    sections.append(
                        {
                            "id": top_key,
                            "group": top_title,
                            "title": "General",
                            "items": direct_items,
                        }
                    )
            else:
                flat_items = _collect_items(top_val)
                if flat_items:
                    sections.append(
                        {
                            "id": top_key,
                            "group": top_title,
                            "title": top_title,
                            "items": flat_items,
                        }
                    )
        elif top_val is not None and str(top_val) != "":
            sections.append(
                {
                    "id": top_key,
                    "group": "General",
                    "title": top_title,
                    "items": [{"key": top_key, "label": top_title, "value": str(top_val)}],
                }
            )
    return sections


def _diff_raw_setup_yaml(base_raw: dict[str, Any], comp_raw: dict[str, Any]) -> list[dict[str, str]]:
    """Diff every setting between two arbitrary iRacing CarSetup YAML trees."""
    def _to_flat_map(raw: dict[str, Any]) -> dict[str, tuple[str, str]]:
        out: dict[str, tuple[str, str]] = {}
        for sec in _flatten_setup_yaml(raw):
            sec_prefix = f"{sec['group']} / {sec['title']}" if sec["group"] != sec["title"] else sec["title"]
            for it in sec["items"]:
                full_key = f"{sec['id']}.{it['key']}"
                out[full_key] = (f"{sec_prefix} • {it['label']}", it["value"])
        return out

    # Skip tire telemetry snapshot fields that change naturally every stint
    ignore_tokens = ("LastTemps", "LastHotPressure", "TreadRemaining", "UpdateCount")
    m_base = _to_flat_map(base_raw)
    m_comp = _to_flat_map(comp_raw)
    diffs: list[dict[str, str]] = []
    for k in sorted(set(m_base.keys()) | set(m_comp.keys())):
        if any(tok in k for tok in ignore_tokens):
            continue
        b_lbl, b_val = m_base.get(k, ("", "—"))
        c_lbl, c_val = m_comp.get(k, ("", "—"))
        if b_val != c_val:
            diffs.append(
                {
                    "key": k,
                    "label": c_lbl or b_lbl,
                    "base_value": b_val,
                    "comp_value": c_val,
                }
            )
    return diffs


def _lap_status_label(lap: dict[str, Any]) -> str:
    if int(lap.get("pit_samples") or 0) > 0:
        return "Out / Pit Lap"
    if float(lap.get("min_dist_pct") or 0.0) > 0.03 or float(lap.get("max_dist_pct") or 1.0) < 0.97:
        return "Incomplete"
    if int(lap.get("off_track_samples") or 0) > 0 or not bool(lap.get("is_official_lap", True)):
        return "1x Off-Track"
    if not bool(lap.get("is_clean")):
        return "Incident / Slow"
    return "Official"


def _safe_is_file(fp: Path) -> bool:
    try:
        return fp.is_file()
    except OSError:
        return False


def refresh_stale_sessions_timing(
    session_id: int | None = None,
    db_path: Any = None,
) -> int:
    """Auto-upgrade pre-existing sessions (timing_version < 2) to exact iRacing/MoTeC timing when .ibt is on disk."""
    sessions = [get_session(session_id, db_path=db_path)] if session_id is not None else list_sessions(db_path=db_path)
    refreshed = 0
    for sess in sessions:
        if sess is None or int(sess.get("timing_version", 1)) >= CURRENT_TIMING_VERSION:
            continue
        fp = Path(str(sess.get("file_path") or ""))
        if not _safe_is_file(fp):
            continue
        try:
            ibt = read_ibt(fp, compute_hash=False)
            adapter = get_car_adapter(car_path=sess["car_path"], car_id=sess.get("car_id"))
            has_prof = has_dedicated_adapter(car_path=sess["car_path"], car_id=sess.get("car_id"))
            setup = CanonicalGT3Setup.model_validate(sess["canonical_setup"])
            laps = extract_and_filter_laps(ibt, setup=setup, priors=adapter.priors)
            if laps:
                update_session_laps_timing(
                    int(sess["id"]),
                    laps,
                    has_physics_profile=has_prof,
                    db_path=db_path,
                )
                refreshed += 1
        except Exception:
            # Never crash listing if an older file is unreadable or moved
            continue
    return refreshed


def get_ibt_overview(session_id: int, db_path: Any = None) -> dict[str, Any] | None:
    """Return exact lap table, stint drop-off, grouped channel catalog, and full YAML setup sheet."""
    refresh_stale_sessions_timing(session_id=session_id, db_path=db_path)
    sess = get_session(session_id, db_path=db_path)
    if sess is None:
        return None
    laps = get_session_laps(session_id, db_path=db_path)

    clean_laps = [l for l in laps if l["is_clean"]]
    best_time = min((float(l["duration_sec"]) for l in clean_laps), default=None)

    lap_rows: list[dict[str, Any]] = []
    for l in laps:
        dur = float(l["duration_sec"])
        f_start = l.get("fuel_start_l")
        f_end = l.get("fuel_end_l")
        f_used = round(float(f_start) - float(f_end), 3) if (f_start is not None and f_end is not None) else None
        lap_rows.append(
            {
                "lap_number": int(l["lap_number"]),
                "duration_sec": round(dur, 4),
                "delta_to_best_sec": round(dur - best_time, 4) if best_time is not None else None,
                "is_clean": bool(l["is_clean"]),
                "is_official_lap": bool(l.get("is_official_lap", True)),
                "off_track_samples": int(l.get("off_track_samples", 0)),
                "timing_source": str(l.get("timing_source") or "tick_span"),
                "status_label": _lap_status_label(l),
                "exclusion_reason": l.get("exclusion_reason"),
                "fuel_start_l": f_start,
                "fuel_end_l": f_end,
                "fuel_avg_l": l.get("fuel_avg_l"),
                "fuel_used_l": f_used,
                "min_speed_mps": l["min_speed_mps"],
                "max_speed_mps": l["max_speed_mps"],
                "live_brake_bias_pct": l.get("live_brake_bias_pct"),
            }
        )

    # Stint pace drop-off across clean flying laps
    stint_dropoff: list[dict[str, Any]] = []
    if clean_laps:
        base_fuel = clean_laps[0].get("fuel_avg_l")
        lap1_dur = float(clean_laps[0]["duration_sec"])
        for idx_c, l in enumerate(clean_laps, start=1):
            dur = float(l["duration_sec"])
            f_val = l.get("fuel_avg_l")
            if base_fuel is not None and f_val is not None:
                # Add back the fuel-burn time gain so fuel-adjusted shows true tire/balance fade
                fuel_burned = float(base_fuel) - float(f_val)
                fuel_adj = round(dur + fuel_burned * _FUEL_SENSITIVITY_SEC_PER_L, 4)
            else:
                fuel_adj = round(dur, 4)
            stint_dropoff.append(
                {
                    "stint_lap_index": idx_c,
                    "lap_number": int(l["lap_number"]),
                    "duration_sec": round(dur, 4),
                    "fuel_adjusted_sec": fuel_adj,
                    "delta_from_lap1_sec": round(dur - lap1_dur, 4),
                    "fuel_avg_l": f_val,
                    "max_speed_mps": l["max_speed_mps"],
                }
            )

    fp = Path(str(sess.get("file_path") or ""))
    file_available = _safe_is_file(fp)
    file_meta: dict[str, Any] = {
        "file_name": sess["file_name"],
        "file_available_on_disk": file_available,
        "tick_rate": 60,
        "record_count": sum(int(l["row_count"]) for l in laps),
        "variable_count": len(_PROFILE_CHANNEL_FALLBACK),
    }

    channels_catalog: list[dict[str, Any]] = []
    if file_available:
        try:
            ibt_hdr = read_ibt(fp, channels=(), compute_hash=False)
            file_meta["tick_rate"] = ibt_hdr.tick_rate
            file_meta["record_count"] = ibt_hdr.record_count
            file_meta["variable_count"] = len(ibt_hdr.variables)
            for name, vinfo in sorted(ibt_hdr.variables.items(), key=lambda kv: kv[0].lower()):
                if vinfo.count > 1:
                    continue  # skip 64-car CarIdx arrays in single-car channel list
                channels_catalog.append(
                    {
                        "name": name,
                        "unit": vinfo.unit,
                        "desc": vinfo.desc,
                        "category": _categorize_channel(name),
                    }
                )
        except Exception:
            file_available = False
            file_meta["file_available_on_disk"] = False

    if not channels_catalog:
        for ch_name, (_, unit, desc, _) in _PROFILE_CHANNEL_FALLBACK.items():
            channels_catalog.append(
                {
                    "name": ch_name,
                    "unit": unit,
                    "desc": desc,
                    "category": _categorize_channel(ch_name),
                }
            )

    available_names = {c["name"] for c in channels_catalog}
    presets = [
        {
            "id": pr["id"],
            "label": pr["label"],
            "channels": [c for c in pr["channels"] if c in available_names],
        }
        for pr in _RECOMMENDED_PRESETS
    ]
    presets = [pr for pr in presets if pr["channels"]]

    return {
        "session": {
            "id": sess["id"],
            "file_name": sess["file_name"],
            "car_path": sess["car_path"],
            "car_name": sess["car_name"],
            "has_physics_profile": bool(sess.get("has_physics_profile", True)),
            "track_name": sess["track_name"],
            "track_display_name": sess["track_display_name"],
            "track_length_km": sess.get("track_length_km"),
            "track_temp_c": sess.get("track_temp_c"),
            "air_temp_c": sess.get("air_temp_c"),
            "setup_name": sess.get("setup_name"),
            "best_clean_lap_number": sess.get("best_clean_lap_number"),
            "best_clean_lap_time_sec": sess.get("best_clean_lap_time_sec"),
        },
        "file_meta": file_meta,
        "laps": lap_rows,
        "stint_dropoff": stint_dropoff,
        "presets": presets,
        "channels_catalog": channels_catalog,
        "setup_sections": _flatten_setup_yaml(sess.get("raw_car_setup") or {}),
    }


def _resample_channel_to_grid(
    dist_pct: np.ndarray,
    values: np.ndarray,
    grid: np.ndarray,
) -> list[float]:
    order = np.argsort(dist_pct, kind="mergesort")
    x = dist_pct[order]
    y = values[order].astype(np.float64)
    valid = np.isfinite(x) & np.isfinite(y)
    if not np.any(valid):
        return [0.0] * len(grid)
    interp = np.interp(grid, x[valid], y[valid])
    return [round(float(v), 4) for v in interp]


def get_ibt_lap_channels(
    session_id: int,
    lap_number: int,
    channel_names: list[str],
    points: int = 1000,
    db_path: Any = None,
) -> dict[str, Any] | None:
    """Read arbitrary .ibt channels for one lap on-demand (resampled to 0–100% track distance)."""
    sess = get_session(session_id, db_path=db_path)
    if sess is None:
        return None

    lap_rec = get_lap_with_profile(session_id, lap_number, db_path=db_path)
    if lap_rec is None:
        return None

    requested = [c.strip() for c in channel_names if c.strip()][:8]
    if not requested:
        requested = ["Speed", "Throttle", "Brake", "SteeringWheelAngle"]

    n_pts = max(200, min(2000, int(points)))
    grid = np.linspace(0.0, 0.999, n_pts)
    dist_pct_out = [round(float(v * 100.0), 2) for v in grid]

    fp = Path(str(sess.get("file_path") or ""))
    series_out: dict[str, dict[str, Any]] = {}
    elapsed_out: list[float] | None = None

    if _safe_is_file(fp):
        try:
            wanted = list(dict.fromkeys(["Lap", "LapDistPct", "SessionTime", *requested]))
            ibt = read_ibt(fp, channels=wanted, compute_hash=False)
            if "Lap" in ibt.channels and "LapDistPct" in ibt.channels:
                lap_arr = ibt.channels["Lap"].astype(np.int64)
                mask = lap_arr == int(lap_number)
                if int(np.sum(mask)) > 1:
                    dist_pct = ibt.channels["LapDistPct"][mask]
                    if "SessionTime" in ibt.channels:
                        st = ibt.channels["SessionTime"][mask]
                        elapsed_out = _resample_channel_to_grid(dist_pct, st - st[0], grid)
                    for ch in requested:
                        if ch not in ibt.channels:
                            continue
                        arr = ibt.channels[ch][mask]
                        if arr.ndim > 1:
                            continue
                        vals = _resample_channel_to_grid(dist_pct, arr, grid)
                        vinfo = ibt.variables.get(ch)
                        finite_arr = arr.astype(np.float64)
                        finite_arr = finite_arr[np.isfinite(finite_arr)]
                        series_out[ch] = {
                            "name": ch,
                            "unit": vinfo.unit if vinfo else "",
                            "desc": vinfo.desc if vinfo else ch,
                            "values": vals,
                            "min": round(float(np.min(finite_arr)), 4) if finite_arr.size else 0.0,
                            "max": round(float(np.max(finite_arr)), 4) if finite_arr.size else 0.0,
                            "mean": round(float(np.mean(finite_arr)), 4) if finite_arr.size else 0.0,
                        }
        except Exception:
            series_out = {}

    # Fallback to stored 1,000-pt profile if file missing or channel not extracted
    profile = lap_rec["binned_profile"]
    prof_grid = np.asarray(profile["lap_dist_pct"], dtype=np.float64)
    if elapsed_out is None:
        if "elapsed_sec" in profile and len(profile["elapsed_sec"]) == len(prof_grid):
            elapsed_out = _resample_channel_to_grid(prof_grid, np.asarray(profile["elapsed_sec"], dtype=np.float64), grid)
        else:
            dur = float(lap_rec["duration_sec"])
            elapsed_out = [round(float(v * dur), 4) for v in grid]

    for ch in requested:
        if ch in series_out or ch not in _PROFILE_CHANNEL_FALLBACK:
            continue
        p_key, unit, desc, scale = _PROFILE_CHANNEL_FALLBACK[ch]
        if p_key not in profile:
            continue
        raw_vals = np.asarray(profile[p_key], dtype=np.float64) * scale
        vals = _resample_channel_to_grid(prof_grid, raw_vals, grid)
        series_out[ch] = {
            "name": ch,
            "unit": unit,
            "desc": desc,
            "values": vals,
            "min": round(float(np.min(raw_vals)), 4) if raw_vals.size else 0.0,
            "max": round(float(np.max(raw_vals)), 4) if raw_vals.size else 0.0,
            "mean": round(float(np.mean(raw_vals)), 4) if raw_vals.size else 0.0,
        }

    return {
        "session_id": session_id,
        "lap_number": lap_number,
        "duration_sec": float(lap_rec["duration_sec"]),
        "lap_dist_pct": dist_pct_out,
        "elapsed_sec": elapsed_out,
        "channels": series_out,
    }


def get_ibt_lap_overlay(
    base_session_id: int,
    base_lap: int,
    comp_session_id: int,
    comp_lap: int,
    channel_names: list[str] | None = None,
    db_path: Any = None,
) -> dict[str, Any] | None:
    """Compare any two laps (same stint or cross-session) with exact distance-aligned Time Delta trace."""
    base_sess = get_session(base_session_id, db_path=db_path)
    comp_sess = get_session(comp_session_id, db_path=db_path)
    if base_sess is None or comp_sess is None:
        return None

    ch_list = channel_names or ["Speed", "Throttle", "Brake", "SteeringWheelAngle"]
    base_data = get_ibt_lap_channels(base_session_id, base_lap, ch_list, points=1000, db_path=db_path)
    comp_data = get_ibt_lap_channels(comp_session_id, comp_lap, ch_list, points=1000, db_path=db_path)
    if base_data is None or comp_data is None:
        return None

    b_el = np.asarray(base_data["elapsed_sec"], dtype=np.float64)
    c_el = np.asarray(comp_data["elapsed_sec"], dtype=np.float64)
    # Normalize endpoints gently to match official duration_sec cleanly across the full lap
    if b_el.size > 1 and b_el[-1] > 1.0:
        b_el = b_el * (float(base_data["duration_sec"]) / float(b_el[-1]))
    if c_el.size > 1 and c_el[-1] > 1.0:
        c_el = c_el * (float(comp_data["duration_sec"]) / float(c_el[-1]))

    time_delta = [round(float(v), 4) for v in (c_el - b_el)]
    setup_diffs = (
        _diff_raw_setup_yaml(base_sess.get("raw_car_setup") or {}, comp_sess.get("raw_car_setup") or {})
        if base_session_id != comp_session_id
        else []
    )

    return {
        "lap_dist_pct": base_data["lap_dist_pct"],
        "time_delta_sec": time_delta,
        "total_delta_sec": round(float(comp_data["duration_sec"]) - float(base_data["duration_sec"]), 4),
        "base": {
            "session_id": base_session_id,
            "file_name": base_sess["file_name"],
            "car_name": base_sess["car_name"],
            "track_display_name": base_sess["track_display_name"],
            "lap_number": base_lap,
            "duration_sec": float(base_data["duration_sec"]),
            "channels": base_data["channels"],
        },
        "comp": {
            "session_id": comp_session_id,
            "file_name": comp_sess["file_name"],
            "car_name": comp_sess["car_name"],
            "track_display_name": comp_sess["track_display_name"],
            "lap_number": comp_lap,
            "duration_sec": float(comp_data["duration_sec"]),
            "channels": comp_data["channels"],
        },
        "setup_diffs": setup_diffs,
    }
