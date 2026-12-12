"""Car-agnostic Complete IBT Reader service: exact laps, on-demand channels, 2-lap overlays & full setup sheet."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import numpy as np

from app.cars import CanonicalGT3Setup, get_car_adapter, has_dedicated_adapter, infer_car_group
from app.db import (
    CURRENT_TIMING_VERSION,
    get_active_ibt_layout,
    get_builtin_math_prefs,
    get_ibt_math_channel_by_key,
    get_lap_with_profile,
    get_session,
    get_session_laps,
    list_ibt_layouts,
    list_ibt_math_channels,
    list_sessions,
    update_session_laps_timing,
    upgrade_session_profile_from_db,
)
from app.parser import extract_and_filter_laps, read_ibt
from app.physics.aero_forces import (
    estimate_measured_aero_from_lap,
    extract_weather_from_ibt_channels,
    extract_weather_from_session,
)
from app.services.math_engine import (
    BUILTIN_MATH_BY_KEY,
    BUILTIN_MATH_CHANNELS,
    MathFormulaError,
    evaluate_math_formula,
    get_math_function_help,
    validate_and_extract_dependencies,
)

_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_FUEL_SENSITIVITY_SEC_PER_L = 0.0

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
        "panels": [
            {"id": "speed", "title": "Speed", "channels": ["Speed"]},
            {"id": "pedals", "title": "Throttle & Brake", "channels": ["Throttle", "Brake"]},
            {"id": "steer", "title": "Steering", "channels": ["SteeringWheelAngle"]},
        ],
    },
    {
        "id": "ride_heights",
        "label": "Aero Ride Heights",
        "panels": [
            {"id": "front_rh", "title": "Front Ride Heights", "channels": ["LFrideHeight", "RFrideHeight"]},
            {"id": "rear_rh", "title": "Rear Ride Heights", "channels": ["LRrideHeight", "RRrideHeight"]},
            {"id": "splitter", "title": "Splitter", "channels": ["CFSRrideHeight"]},
        ],
    },
    {
        "id": "shocks",
        "label": "Shock Travel",
        "panels": [
            {"id": "front_shocks", "title": "Front Shock Defl", "channels": ["LFshockDefl", "RFshockDefl"]},
            {"id": "rear_shocks", "title": "Rear Shock Defl", "channels": ["LRshockDefl", "RRshockDefl"]},
        ],
    },
    {
        "id": "chassis_g",
        "label": "G-Forces & Yaw",
        "panels": [
            {"id": "g_forces", "title": "Lat & Long G-Forces", "channels": ["LatAccel", "LongAccel"]},
            {"id": "yaw", "title": "Yaw Rate", "channels": ["YawRate"]},
            {"id": "steer", "title": "Steering", "channels": ["SteeringWheelAngle"]},
        ],
    },
    {
        "id": "drivetrain",
        "label": "Engine & Shifting",
        "panels": [
            {"id": "speed", "title": "Speed", "channels": ["Speed"]},
            {"id": "rpm", "title": "RPM", "channels": ["RPM"]},
            {"id": "gear", "title": "Gear", "channels": ["Gear"]},
            {"id": "throttle", "title": "Throttle", "channels": ["Throttle"]},
        ],
    },
    {
        "id": "tires_brakes",
        "label": "Tires & Brakes",
        "panels": [
            {"id": "pedals", "title": "Brake & Throttle", "channels": ["Brake", "Throttle"]},
            {"id": "abs_bias", "title": "ABS & Brake Bias", "channels": ["BrakeABSactive", "dcBrakeBias"]},
            {"id": "steer", "title": "Steering", "channels": ["SteeringWheelAngle"]},
        ],
    },
    {
        "id": "math_aero_balance",
        "label": "Racing Math: Rake, Grip & Balance",
        "panels": [
            {"id": "rake", "title": "Aero Rake", "channels": ["Math_AeroRake"]},
            {"id": "roll", "title": "Front & Rear Body Roll", "channels": ["Math_FrontRoll", "Math_RearRoll"]},
            {"id": "grip", "title": "Combined G-Force", "channels": ["Math_CombinedG"]},
            {"id": "os", "title": "Oversteer / Understeer Index", "channels": ["Math_OversteerIndex"]},
        ],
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


def _resolve_math_catalog(
    car_path: str | None = None,
    car_group: str | None = None,
    available_raw_names: set[str] | None = None,
    db_path: Any = None,
) -> list[dict[str, Any]]:
    """Build unified list of Built-In + scoped Custom math channels with dependency availability."""
    prefs = get_builtin_math_prefs(db_path=db_path)
    custom_rows = list_ibt_math_channels(car_path=car_path, car_group=car_group, db_path=db_path)
    out: list[dict[str, Any]] = []

    for b in BUILTIN_MATH_CHANNELS:
        try:
            deps = validate_and_extract_dependencies(b.formula)
        except MathFormulaError:
            deps = []
        missing = (
            [d for d in deps if d not in available_raw_names]
            if available_raw_names is not None
            else []
        )
        p = prefs.get(b.channel_key)
        out.append(
            {
                "id": None,
                "channel_key": b.channel_key,
                "name": b.name,
                "formula": b.formula,
                "unit": b.unit,
                "description": b.description,
                "scope_type": "default",
                "scope_value": "",
                "is_math": True,
                "is_builtin": True,
                "is_discrete": b.is_discrete,
                "dependencies": deps,
                "missing_deps": missing,
                "available": len(missing) == 0,
                "watch_enabled": bool(p["watch_enabled"]) if p else False,
                "alert_op": p["alert_op"] if p else None,
                "alert_threshold": p["alert_threshold"] if p else None,
                "alert_label": p["alert_label"] if p else None,
            }
        )

    for c in custom_rows:
        try:
            deps = validate_and_extract_dependencies(str(c["formula"]))
        except MathFormulaError:
            deps = []
        missing = (
            [d for d in deps if d not in available_raw_names]
            if available_raw_names is not None
            else []
        )
        out.append(
            {
                "id": c["id"],
                "channel_key": c["channel_key"],
                "name": c["name"],
                "formula": c["formula"],
                "unit": c["unit"],
                "description": c["description"],
                "scope_type": c["scope_type"],
                "scope_value": c["scope_value"],
                "is_math": True,
                "is_builtin": False,
                "is_discrete": str(c.get("unit") or "").strip().lower() == "flag",
                "dependencies": deps,
                "missing_deps": missing,
                "available": len(missing) == 0,
                "watch_enabled": bool(c.get("watch_enabled", False)),
                "alert_op": c.get("alert_op"),
                "alert_threshold": c.get("alert_threshold"),
                "alert_label": c.get("alert_label"),
            }
        )
    return out


def get_math_catalog_for_scope(
    car_path: str | None = None,
    car_group: str | None = None,
    db_path: Any = None,
) -> dict[str, Any]:
    """Return built-in pack, scoped custom math channels, and formula function docs."""
    merged = _resolve_math_catalog(car_path=car_path, car_group=car_group, db_path=db_path)
    return {
        "builtin": [m for m in merged if m["is_builtin"]],
        "custom": [m for m in merged if not m["is_builtin"]],
        "functions": get_math_function_help(),
    }


def _lookup_math_definitions(
    channel_keys: list[str],
    car_path: str | None = None,
    car_group: str | None = None,
    db_path: Any = None,
) -> dict[str, dict[str, Any]]:
    """Resolve requested Math_* / Custom_* definitions by channel_key."""
    wanted = set(channel_keys)
    merged = _resolve_math_catalog(car_path=car_path, car_group=car_group, db_path=db_path)
    by_key = {m["channel_key"]: m for m in merged if m["channel_key"] in wanted}
    for key in wanted:
        if key not in by_key and key.startswith("Custom_"):
            row = get_ibt_math_channel_by_key(key, db_path=db_path)
            if row is not None:
                try:
                    deps = validate_and_extract_dependencies(str(row["formula"]))
                except MathFormulaError:
                    deps = []
                by_key[key] = {
                    **row,
                    "is_math": True,
                    "is_builtin": False,
                    "is_discrete": str(row.get("unit") or "").strip().lower() == "flag",
                    "dependencies": deps,
                    "missing_deps": [],
                    "available": True,
                }
    return by_key


def _safe_is_file(fp: Path) -> bool:
    try:
        return fp.is_file()
    except OSError:
        return False


def refresh_stale_sessions_timing(
    session_id: int | None = None,
    db_path: Any = None,
) -> int:
    """Auto-upgrade pre-existing sessions (timing_version < CURRENT_TIMING_VERSION) & activate new car profiles."""
    sessions = [get_session(session_id, db_path=db_path)] if session_id is not None else list_sessions(db_path=db_path)
    refreshed = 0
    for sess in sessions:
        if sess is None or int(sess.get("timing_version", 1)) >= CURRENT_TIMING_VERSION:
            continue
        fp = Path(str(sess.get("file_path") or ""))
        adapter = get_car_adapter(car_path=sess["car_path"], car_id=sess.get("car_id"))
        has_prof = has_dedicated_adapter(car_path=sess["car_path"], car_id=sess.get("car_id"))
        if _safe_is_file(fp):
            try:
                ibt = read_ibt(fp, compute_hash=False)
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
                if sess.get("car_path"):
                    final_setup.car_path = str(sess["car_path"]).lower()
                if ibt.player_car_info.get("CarScreenName"):
                    final_setup.car_name = str(ibt.player_car_info["CarScreenName"])
                weather_meta = extract_weather_from_ibt_channels(ibt.channels, ibt.weekend_info)
                if laps:
                    update_session_laps_timing(
                        int(sess["id"]),
                        laps,
                        has_physics_profile=has_prof,
                        weather_meta=weather_meta,
                        canonical_setup=final_setup,
                        db_path=db_path,
                    )
                else:
                    upgrade_session_profile_from_db(
                        int(sess["id"]),
                        canonical_setup=final_setup,
                        lr_offset_mm=0.0,
                        has_physics_profile=has_prof,
                        db_path=db_path,
                    )
                refreshed += 1
                continue
            except Exception:
                pass

        # Fallback when raw .ibt file is outside sandbox / moved: re-extract setup from stored YAML
        # and apply car-specific LR rub-block offset ONCE if this car profile is newly activating.
        try:
            sess_laps = get_session_laps(int(sess["id"]), db_path=db_path)
            clean_s = [l for l in sess_laps if l["is_clean"]]
            rep_s = min(clean_s, key=lambda x: float(x["duration_sec"])) if clean_s else (sess_laps[0] if sess_laps else None)
            live_bias_s = rep_s.get("live_brake_bias_pct") if rep_s else None
            mod_raw = 1 if sess.get("setup_modified") else (0 if sess.get("setup_modified") is False else None)
            final_setup = adapter.extract_setup(
                sess.get("raw_car_setup") or {},
                {"DriverSetupName": sess.get("setup_name"), "DriverSetupIsModified": mod_raw},
                live_brake_bias_pct=live_bias_s,
            )
            if sess.get("car_path"):
                final_setup.car_path = str(sess["car_path"]).lower()
            if sess.get("car_name"):
                final_setup.car_name = str(sess["car_name"])
            lr_shift = (
                float(adapter.priors.lr_rh_sensor_offset_mm)
                if (
                    has_prof
                    and int(sess.get("timing_version", 1)) < 4
                    and not bool(sess.get("has_physics_profile"))
                )
                else 0.0
            )
            upgrade_session_profile_from_db(
                int(sess["id"]),
                canonical_setup=final_setup,
                lr_offset_mm=lr_shift,
                has_physics_profile=has_prof,
                db_path=db_path,
            )
            refreshed += 1
        except Exception:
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

    adapter = get_car_adapter(car_path=sess["car_path"], car_id=sess.get("car_id"))
    lr_rub_note = ' (-0.5" rub block adjusted)' if abs(adapter.priors.lr_rh_sensor_offset_mm) > 1e-6 else ""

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
                desc_txt = f"{vinfo.desc}{lr_rub_note}" if (name == "LRrideHeight" and lr_rub_note) else vinfo.desc
                channels_catalog.append(
                    {
                        "name": name,
                        "unit": vinfo.unit,
                        "desc": desc_txt,
                        "category": _categorize_channel(name),
                    }
                )
        except Exception:
            file_available = False
            file_meta["file_available_on_disk"] = False

    if not channels_catalog:
        for ch_name, (_, unit, desc, _) in _PROFILE_CHANNEL_FALLBACK.items():
            desc_txt = f"{desc}{lr_rub_note}" if (ch_name == "LRrideHeight" and lr_rub_note) else desc
            channels_catalog.append(
                {
                    "name": ch_name,
                    "unit": unit,
                    "desc": desc_txt,
                    "category": _categorize_channel(ch_name),
                }
            )

    has_prof = bool(sess.get("has_physics_profile", True))
    car_group, car_group_label = infer_car_group(
        car_path=sess["car_path"],
        car_name=sess["car_name"],
        discipline=adapter.priors.discipline if has_prof else None,
    )

    available_raw_names = {c["name"] for c in channels_catalog}
    math_channels = _resolve_math_catalog(
        car_path=sess["car_path"],
        car_group=car_group,
        available_raw_names=available_raw_names,
        db_path=db_path,
    )
    for m in math_channels:
        if not m["available"]:
            continue
        channels_catalog.append(
            {
                "name": m["channel_key"],
                "unit": m["unit"],
                "desc": f"{m['name']} — {m['description']}".strip(" —"),
                "category": "Math Channels (Built-In)" if m["is_builtin"] else "My Custom Math",
                "is_math": True,
                "is_builtin": m["is_builtin"],
            }
        )

    available_names = {c["name"] for c in channels_catalog}
    presets: list[dict[str, Any]] = []
    for pr in _RECOMMENDED_PRESETS:
        filtered_panels: list[dict[str, Any]] = []
        flat_channels: list[str] = []
        for panel in pr["panels"]:
            ch_in_file = [c for c in panel["channels"] if c in available_names]
            if ch_in_file:
                filtered_panels.append(
                    {
                        "id": panel["id"],
                        "title": panel.get("title"),
                        "channels": ch_in_file,
                    }
                )
                for c in ch_in_file:
                    if c not in flat_channels:
                        flat_channels.append(c)
        if filtered_panels:
            presets.append(
                {
                    "id": pr["id"],
                    "label": pr["label"],
                    "channels": flat_channels,
                    "panels": filtered_panels,
                }
            )

    saved_layouts = list_ibt_layouts(
        car_path=sess["car_path"],
        car_group=car_group,
        db_path=db_path,
    )
    active_layouts = {
        "channels": get_active_ibt_layout(
            "channels",
            car_path=sess["car_path"],
            car_group=car_group,
            db_path=db_path,
        ),
        "overlay": get_active_ibt_layout(
            "overlay",
            car_path=sess["car_path"],
            car_group=car_group,
            db_path=db_path,
        ),
    }

    # Measure weather, wind vectors, and straight-line downforce/drag from best clean lap
    aero_telemetry: dict[str, Any] | None = None
    watch_metrics: list[dict[str, Any]] = []
    rep_lap_num = sess.get("best_clean_lap_number") or (laps[0]["lap_number"] if laps else None)
    if rep_lap_num is not None:
        rep_full = get_lap_with_profile(session_id, int(rep_lap_num), db_path=db_path)
        if rep_full is not None:
            adapter = get_car_adapter(car_path=sess["car_path"], car_id=sess.get("car_id"))
            setup_obj = CanonicalGT3Setup.model_validate(sess["canonical_setup"])
            aero_telemetry = estimate_measured_aero_from_lap(
                profile=rep_full["binned_profile"],
                setup=setup_obj,
                priors=adapter.priors,
                weather=extract_weather_from_session(sess),
                has_physics_profile=bool(sess.get("has_physics_profile", True)),
            )
            if any(m["watch_enabled"] for m in math_channels):
                watch_metrics = evaluate_watch_metrics_for_lap(
                    session_id=session_id,
                    lap_number=int(rep_lap_num),
                    db_path=db_path,
                )

    return {
        "session": {
            "id": sess["id"],
            "file_name": sess["file_name"],
            "car_path": sess["car_path"],
            "car_name": sess["car_name"],
            "car_group": car_group,
            "car_group_label": car_group_label,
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
        "aero_telemetry": aero_telemetry,
        "laps": lap_rows,
        "stint_dropoff": stint_dropoff,
        "presets": presets,
        "saved_layouts": saved_layouts,
        "active_layouts": active_layouts,
        "math_channels": math_channels,
        "math_functions": get_math_function_help(),
        "watch_metrics": watch_metrics,
        "channels_catalog": channels_catalog,
        "setup_sections": _flatten_setup_yaml(sess.get("raw_car_setup") or {}),
    }


def _resample_channel_to_grid(
    dist_pct: np.ndarray,
    values: np.ndarray,
    grid: np.ndarray,
) -> list[float]:
    order = np.argsort(dist_pct, kind="mergesort")
    x = dist_pct[order].astype(np.float64)
    y = values[order].astype(np.float64)
    valid = np.isfinite(x) & np.isfinite(y)
    if not np.any(valid):
        return [0.0] * len(grid)
    xv = x[valid]
    yv = y[valid]
    # Deduplicate identical x coordinates gently to avoid staircase jitter on np.interp
    if xv.size > 1:
        uniq_mask = np.concatenate(([True], np.diff(xv) > 1e-7))
        xv = xv[uniq_mask]
        yv = yv[uniq_mask]
    interp = np.interp(grid, xv, yv)
    return [round(float(v), 6) for v in interp]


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

    requested = [c.strip() for c in channel_names if c.strip()][:16]
    if not requested:
        requested = ["Speed", "Throttle", "Brake", "SteeringWheelAngle"]

    n_pts = max(200, min(2000, int(points)))
    grid = np.linspace(0.0, 0.999, n_pts)
    dist_pct_out = [round(float(v * 100.0), 2) for v in grid]

    adapter = get_car_adapter(car_path=sess["car_path"], car_id=sess.get("car_id"))
    has_prof = bool(sess.get("has_physics_profile", True))
    car_group, _ = infer_car_group(
        car_path=sess["car_path"],
        car_name=sess["car_name"],
        discipline=adapter.priors.discipline if has_prof else None,
    )
    lr_offset_m = float(adapter.priors.lr_rh_sensor_offset_mm) / 1000.0
    lr_rub_note = ' (-0.5" rub block adjusted)' if abs(lr_offset_m) > 1e-6 else ""

    math_defs = _lookup_math_definitions(
        requested,
        car_path=sess["car_path"],
        car_group=car_group,
        db_path=db_path,
    )
    raw_requested = [c for c in requested if c not in math_defs]
    math_deps: list[str] = []
    for m_def in math_defs.values():
        for dep in m_def.get("dependencies", []):
            if dep not in math_deps:
                math_deps.append(dep)

    fp = Path(str(sess.get("file_path") or ""))
    series_out: dict[str, dict[str, Any]] = {}
    elapsed_out: list[float] | None = None

    if _safe_is_file(fp):
        try:
            wanted = list(dict.fromkeys(["Lap", "LapDistPct", "SessionTime", *raw_requested, *math_deps]))
            ibt = read_ibt(fp, channels=wanted, compute_hash=False)
            if "Lap" in ibt.channels and "LapDistPct" in ibt.channels:
                lap_arr = ibt.channels["Lap"].astype(np.int64)
                mask = lap_arr == int(lap_number)
                if int(np.sum(mask)) > 1:
                    dist_pct = ibt.channels["LapDistPct"][mask]
                    if "SessionTime" in ibt.channels:
                        st = ibt.channels["SessionTime"][mask]
                        elapsed_out = _resample_channel_to_grid(dist_pct, st - st[0], grid)

                    raw_arrays_for_math: dict[str, np.ndarray] = {}
                    for dep in math_deps:
                        if dep in ibt.channels:
                            dep_arr = ibt.channels[dep][mask]
                            if dep_arr.ndim == 1:
                                arr_f = dep_arr.astype(np.float64)
                                if dep == "LRrideHeight" and abs(lr_offset_m) > 1e-6:
                                    arr_f = arr_f + lr_offset_m
                                raw_arrays_for_math[dep] = arr_f

                    for ch in raw_requested:
                        if ch not in ibt.channels:
                            continue
                        arr = ibt.channels[ch][mask]
                        if arr.ndim > 1:
                            continue
                        arr_f = arr.astype(np.float64)
                        if ch == "LRrideHeight" and abs(lr_offset_m) > 1e-6:
                            arr_f = arr_f + lr_offset_m
                        vals = _resample_channel_to_grid(dist_pct, arr_f, grid)
                        vinfo = ibt.variables.get(ch)
                        finite_arr = arr_f[np.isfinite(arr_f)]
                        base_desc = vinfo.desc if vinfo else ch
                        series_out[ch] = {
                            "name": ch,
                            "unit": vinfo.unit if vinfo else "",
                            "desc": f"{base_desc}{lr_rub_note}" if (ch == "LRrideHeight" and lr_rub_note) else base_desc,
                            "values": vals,
                            "min": round(float(np.min(finite_arr)), 4) if finite_arr.size else 0.0,
                            "max": round(float(np.max(finite_arr)), 4) if finite_arr.size else 0.0,
                            "mean": round(float(np.mean(finite_arr)), 4) if finite_arr.size else 0.0,
                            "is_math": False,
                        }

                    dt_sec = 1.0 / max(1, int(ibt.tick_rate or 60))
                    for ch in requested:
                        if ch not in math_defs:
                            continue
                        m_def = math_defs[ch]
                        deps = m_def.get("dependencies", [])
                        if any(d not in raw_arrays_for_math for d in deps):
                            continue
                        try:
                            computed = evaluate_math_formula(
                                str(m_def["formula"]),
                                raw_arrays_for_math,
                                dt_sec=dt_sec,
                            )
                        except MathFormulaError:
                            continue
                        vals = _resample_channel_to_grid(dist_pct, computed, grid)
                        finite_arr = computed[np.isfinite(computed)]
                        series_out[ch] = {
                            "name": ch,
                            "unit": str(m_def.get("unit") or ""),
                            "desc": f"{m_def['name']} — {m_def['description']}".strip(" —"),
                            "values": vals,
                            "min": round(float(np.min(finite_arr)), 4) if finite_arr.size else 0.0,
                            "max": round(float(np.max(finite_arr)), 4) if finite_arr.size else 0.0,
                            "mean": round(float(np.mean(finite_arr)), 4) if finite_arr.size else 0.0,
                            "is_math": True,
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

    for ch in raw_requested:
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
            "desc": f"{desc}{lr_rub_note}" if (ch == "LRrideHeight" and lr_rub_note) else desc,
            "values": vals,
            "min": round(float(np.min(raw_vals)), 4) if raw_vals.size else 0.0,
            "max": round(float(np.max(raw_vals)), 4) if raw_vals.size else 0.0,
            "mean": round(float(np.mean(raw_vals)), 4) if raw_vals.size else 0.0,
            "is_math": False,
        }

    # Evaluate missing math channels using stored 1,000-pt profile fallback when .ibt not on disk
    missing_math = [c for c in requested if c in math_defs and c not in series_out]
    if missing_math:
        prof_arrays: dict[str, np.ndarray] = {}
        for ch_name, (p_key, _, _, scale) in _PROFILE_CHANNEL_FALLBACK.items():
            if p_key in profile:
                prof_arrays[ch_name] = np.asarray(profile[p_key], dtype=np.float64) * scale
        prof_dt = float(lap_rec["duration_sec"]) / max(1, len(prof_grid))
        for ch in missing_math:
            m_def = math_defs[ch]
            deps = m_def.get("dependencies", [])
            if any(d not in prof_arrays for d in deps):
                continue
            try:
                computed = evaluate_math_formula(str(m_def["formula"]), prof_arrays, dt_sec=prof_dt)
            except MathFormulaError:
                continue
            vals = _resample_channel_to_grid(prof_grid, computed, grid)
            finite_arr = computed[np.isfinite(computed)]
            series_out[ch] = {
                "name": ch,
                "unit": str(m_def.get("unit") or ""),
                "desc": f"{m_def['name']} — {m_def['description']}".strip(" —"),
                "values": vals,
                "min": round(float(np.min(finite_arr)), 4) if finite_arr.size else 0.0,
                "max": round(float(np.max(finite_arr)), 4) if finite_arr.size else 0.0,
                "mean": round(float(np.mean(finite_arr)), 4) if finite_arr.size else 0.0,
                "is_math": True,
            }

    return {
        "session_id": session_id,
        "lap_number": lap_number,
        "duration_sec": float(lap_rec["duration_sec"]),
        "lap_dist_pct": dist_pct_out,
        "elapsed_sec": elapsed_out,
        "channels": series_out,
    }


def _detect_lap_corner_segments(profile: dict[str, Any]) -> list[dict[str, Any]]:
    """Segment a 1,000-bin lap profile into corner windows for Watch Metrics breakdown."""
    pct = np.asarray(profile.get("lap_dist_pct") or [], dtype=np.float64) * 100.0
    ay = np.asarray(profile.get("lat_accel_mps2") or [], dtype=np.float64)
    yr = np.asarray(profile.get("yaw_rate_rad_s") or [], dtype=np.float64)
    st = np.asarray(profile.get("steer_rad") or [], dtype=np.float64)
    if pct.size == 0 or ay.size != pct.size or yr.size != pct.size or st.size != pct.size:
        return []

    corner_mask = (np.abs(st) > 0.16) & (np.abs(yr) > 0.10) & (np.abs(ay) > 4.0)
    idx = np.where(corner_mask)[0]
    if idx.size == 0:
        return []

    gap_max = 12
    segments: list[tuple[int, int]] = []
    start = int(idx[0])
    prev = int(idx[0])
    for cur_raw in idx[1:]:
        cur = int(cur_raw)
        if cur - prev <= gap_max:
            prev = cur
        else:
            if prev - start >= 6:
                segments.append((start, prev))
            start = cur
            prev = cur
    if prev - start >= 6:
        segments.append((start, prev))

    corners: list[dict[str, Any]] = []
    for c_idx, (s_i, e_i) in enumerate(segments, start=1):
        s_pct = round(float(pct[s_i]), 1)
        e_pct = round(float(pct[e_i]), 1)
        corners.append(
            {
                "corner_number": c_idx,
                "short_label": f"T{c_idx}",
                "label": f"Corner {c_idx} ({s_pct:.0f}%–{e_pct:.0f}%)",
                "start_pct": s_pct,
                "end_pct": e_pct,
                "s_idx": s_i,
                "e_idx": e_i,
            }
        )
    return corners


def _find_alert_zones(
    triggered_mask: np.ndarray,
    dist_pct_arr: np.ndarray,
    values_arr: np.ndarray,
    corners: list[dict[str, Any]],
    alert_op: str,
) -> list[dict[str, Any]]:
    """Group contiguous alert-triggering samples into track-pct zones mapped to nearest corners."""
    idx = np.where(triggered_mask)[0]
    if idx.size == 0:
        return []

    zones_idx: list[tuple[int, int]] = []
    start = int(idx[0])
    prev = int(idx[0])
    for cur_raw in idx[1:]:
        cur = int(cur_raw)
        if cur - prev <= 6:
            prev = cur
        else:
            zones_idx.append((start, prev))
            start = cur
            prev = cur
    zones_idx.append((start, prev))

    out: list[dict[str, Any]] = []
    for s_i, e_i in zones_idx[:8]:
        z_start = round(float(dist_pct_arr[s_i]), 1)
        z_end = round(float(dist_pct_arr[e_i]), 1)
        seg_vals = values_arr[s_i : e_i + 1]
        peak_val = round(float(np.min(seg_vals) if alert_op == "lt" else np.max(seg_vals)), 3)
        matching_corners = [
            c["short_label"]
            for c in corners
            if not (z_end < c["start_pct"] - 1.5 or z_start > c["end_pct"] + 1.5)
        ]
        loc = (
            ", ".join(matching_corners)
            if matching_corners
            else f"{z_start:.0f}%–{z_end:.0f}% lap"
        )
        out.append(
            {
                "start_pct": z_start,
                "end_pct": z_end,
                "peak_value": peak_val,
                "location_label": loc,
            }
        )
    return out


def preview_ibt_math_formula(
    session_id: int,
    lap_number: int | None,
    formula: str,
    unit: str = "",
    db_path: Any = None,
) -> dict[str, Any]:
    """Validate and evaluate an ad-hoc math formula against a real lap for live builder preview."""
    try:
        deps = validate_and_extract_dependencies(formula)
    except MathFormulaError as exc:
        return {
            "valid": False,
            "error": str(exc),
            "missing_channels": [],
            "dependencies": [],
            "unit": unit,
            "min": None,
            "max": None,
            "mean": None,
            "preview_values": [],
        }

    sess = get_session(session_id, db_path=db_path)
    if sess is None:
        return {
            "valid": False,
            "error": f"Session {session_id} not found.",
            "missing_channels": [],
            "dependencies": deps,
            "unit": unit,
            "min": None,
            "max": None,
            "mean": None,
            "preview_values": [],
        }

    laps = get_session_laps(session_id, db_path=db_path)
    target_lap = lap_number if lap_number is not None else sess.get("best_clean_lap_number")
    if target_lap is None and laps:
        target_lap = int(laps[0]["lap_number"])
    if target_lap is None:
        return {
            "valid": False,
            "error": "No laps available in this session for preview.",
            "missing_channels": [],
            "dependencies": deps,
            "unit": unit,
            "min": None,
            "max": None,
            "mean": None,
            "preview_values": [],
        }

    lap_rec = get_lap_with_profile(session_id, int(target_lap), db_path=db_path)
    if lap_rec is None:
        return {
            "valid": False,
            "error": f"Lap {target_lap} not found.",
            "missing_channels": [],
            "dependencies": deps,
            "unit": unit,
            "min": None,
            "max": None,
            "mean": None,
            "preview_values": [],
        }

    adapter = get_car_adapter(car_path=sess["car_path"], car_id=sess.get("car_id"))
    lr_offset_m = float(adapter.priors.lr_rh_sensor_offset_mm) / 1000.0
    fp = Path(str(sess.get("file_path") or ""))

    arrays: dict[str, np.ndarray] = {}
    dist_pct: np.ndarray | None = None
    dt_sec = 1.0 / 60.0
    missing: list[str] = []

    if _safe_is_file(fp):
        try:
            wanted = list(dict.fromkeys(["Lap", "LapDistPct", *deps]))
            ibt = read_ibt(fp, channels=wanted, compute_hash=False)
            missing = [d for d in deps if d not in ibt.channels]
            if not missing and "Lap" in ibt.channels and "LapDistPct" in ibt.channels:
                mask = ibt.channels["Lap"].astype(np.int64) == int(target_lap)
                if int(np.sum(mask)) > 1:
                    dist_pct = ibt.channels["LapDistPct"][mask]
                    dt_sec = 1.0 / max(1, int(ibt.tick_rate or 60))
                    for d in deps:
                        arr_f = ibt.channels[d][mask].astype(np.float64)
                        if d == "LRrideHeight" and abs(lr_offset_m) > 1e-6:
                            arr_f = arr_f + lr_offset_m
                        arrays[d] = arr_f
        except Exception:
            arrays = {}

    if not arrays and not missing:
        profile = lap_rec["binned_profile"]
        dist_pct = np.asarray(profile["lap_dist_pct"], dtype=np.float64)
        dt_sec = float(lap_rec["duration_sec"]) / max(1, len(dist_pct))
        for d in deps:
            fb = _PROFILE_CHANNEL_FALLBACK.get(d)
            if fb and fb[0] in profile:
                arrays[d] = np.asarray(profile[fb[0]], dtype=np.float64) * fb[3]
            else:
                missing.append(d)

    if missing:
        return {
            "valid": False,
            "error": f"Channel(s) not present in this .ibt file: {', '.join(missing)}.",
            "missing_channels": missing,
            "dependencies": deps,
            "unit": unit,
            "min": None,
            "max": None,
            "mean": None,
            "preview_values": [],
        }

    try:
        computed = evaluate_math_formula(formula, arrays, dt_sec=dt_sec)
    except MathFormulaError as exc:
        return {
            "valid": False,
            "error": str(exc),
            "missing_channels": [],
            "dependencies": deps,
            "unit": unit,
            "min": None,
            "max": None,
            "mean": None,
            "preview_values": [],
        }

    preview_grid = np.linspace(0.0, 0.999, 120)
    if dist_pct is not None and dist_pct.size == computed.size and dist_pct.size > 1:
        spark = _resample_channel_to_grid(dist_pct, computed, preview_grid)
    else:
        spark = [round(float(v), 4) for v in computed[:120]]

    finite = computed[np.isfinite(computed)]
    return {
        "valid": True,
        "error": None,
        "missing_channels": [],
        "dependencies": deps,
        "unit": unit,
        "min": round(float(np.min(finite)), 4) if finite.size else 0.0,
        "max": round(float(np.max(finite)), 4) if finite.size else 0.0,
        "mean": round(float(np.mean(finite)), 4) if finite.size else 0.0,
        "preview_values": spark,
    }


def evaluate_watch_metrics_for_lap(
    session_id: int,
    lap_number: int | None = None,
    db_path: Any = None,
) -> list[dict[str, Any]]:
    """Compute lap stats, per-corner breakdown, and threshold alerts for all watch-enabled math channels."""
    sess = get_session(session_id, db_path=db_path)
    if sess is None:
        return []

    laps = get_session_laps(session_id, db_path=db_path)
    if not laps:
        return []
    target_lap = lap_number if lap_number is not None else sess.get("best_clean_lap_number")
    if target_lap is None:
        target_lap = int(laps[0]["lap_number"])

    lap_rec = get_lap_with_profile(session_id, int(target_lap), db_path=db_path)
    if lap_rec is None:
        return []

    adapter = get_car_adapter(car_path=sess["car_path"], car_id=sess.get("car_id"))
    has_prof = bool(sess.get("has_physics_profile", True))
    car_group, _ = infer_car_group(
        car_path=sess["car_path"],
        car_name=sess["car_name"],
        discipline=adapter.priors.discipline if has_prof else None,
    )

    all_math = _resolve_math_catalog(car_path=sess["car_path"], car_group=car_group, db_path=db_path)
    watched = [m for m in all_math if m.get("watch_enabled")]
    if not watched:
        return []

    watched_keys = [m["channel_key"] for m in watched]
    ch_res = get_ibt_lap_channels(
        session_id=session_id,
        lap_number=int(target_lap),
        channel_names=watched_keys,
        points=1000,
        db_path=db_path,
    )
    if ch_res is None:
        return []

    dist_pct_arr = np.asarray(ch_res["lap_dist_pct"], dtype=np.float64)
    corners = _detect_lap_corner_segments(lap_rec["binned_profile"])

    results: list[dict[str, Any]] = []
    for m in watched:
        key = m["channel_key"]
        series = ch_res["channels"].get(key)
        if not series:
            continue
        vals = np.asarray(series["values"], dtype=np.float64)
        if vals.size == 0:
            continue

        corner_stats: list[dict[str, Any]] = []
        for c in corners:
            s_i = max(0, min(vals.size - 1, int(c["s_idx"])))
            e_i = max(s_i, min(vals.size - 1, int(c["e_idx"])))
            seg = vals[s_i : e_i + 1]
            corner_stats.append(
                {
                    "corner_number": c["corner_number"],
                    "short_label": c["short_label"],
                    "label": c["label"],
                    "start_pct": c["start_pct"],
                    "end_pct": c["end_pct"],
                    "mean": round(float(np.mean(seg)), 3),
                    "min": round(float(np.min(seg)), 3),
                    "max": round(float(np.max(seg)), 3),
                }
            )

        op = m.get("alert_op")
        thresh = m.get("alert_threshold")
        alert_triggered = False
        alert_pct = 0.0
        alert_peak: float | None = None
        alert_zones: list[dict[str, Any]] = []
        alert_summary: str | None = None

        if op in ("lt", "gt") and thresh is not None:
            t_val = float(thresh)
            mask = vals < t_val if op == "lt" else vals > t_val
            cnt = int(np.sum(mask))
            if cnt > 0:
                alert_triggered = True
                alert_pct = round((cnt / float(vals.size)) * 100.0, 1)
                alert_peak = round(float(np.min(vals[mask]) if op == "lt" else np.max(vals[mask])), 3)
                alert_zones = _find_alert_zones(mask, dist_pct_arr, vals, corners, op)
                locs = ", ".join(z["location_label"] for z in alert_zones[:3])
                rule_txt = m.get("alert_label") or f"{m['name']} {'<' if op == 'lt' else '>'} {t_val:g} {m['unit']}".strip()
                alert_summary = f"{rule_txt} triggered ({alert_pct:.1f}% of lap, peak {alert_peak:g} {m['unit']}) at {locs}."

        results.append(
            {
                "channel_key": key,
                "name": m["name"],
                "unit": m["unit"],
                "description": m["description"],
                "is_builtin": m["is_builtin"],
                "min": round(float(np.min(vals)), 3),
                "mean": round(float(np.mean(vals)), 3),
                "max": round(float(np.max(vals)), 3),
                "p05": round(float(np.percentile(vals, 5)), 3),
                "p95": round(float(np.percentile(vals, 95)), 3),
                "alert_op": op,
                "alert_threshold": thresh,
                "alert_label": m.get("alert_label"),
                "alert_triggered": alert_triggered,
                "alert_pct_of_lap": alert_pct,
                "alert_peak_value": alert_peak,
                "alert_zones": alert_zones,
                "alert_summary": alert_summary,
                "corners": corner_stats,
            }
        )
    return results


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

    base_watch = evaluate_watch_metrics_for_lap(base_session_id, base_lap, db_path=db_path)
    comp_watch = evaluate_watch_metrics_for_lap(comp_session_id, comp_lap, db_path=db_path)
    comp_by_key = {w["channel_key"]: w for w in comp_watch}
    watch_metric_diffs: list[dict[str, Any]] = []
    for bw in base_watch:
        cw = comp_by_key.get(bw["channel_key"])
        if cw is None:
            continue
        watch_metric_diffs.append(
            {
                "channel_key": bw["channel_key"],
                "name": bw["name"],
                "unit": bw["unit"],
                "base_mean": bw["mean"],
                "comp_mean": cw["mean"],
                "delta_mean": round(float(cw["mean"]) - float(bw["mean"]), 3),
                "base_min": bw["min"],
                "comp_min": cw["min"],
                "base_max": bw["max"],
                "comp_max": cw["max"],
                "base_alert_triggered": bw["alert_triggered"],
                "comp_alert_triggered": cw["alert_triggered"],
            }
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
        "watch_metric_diffs": watch_metric_diffs,
    }


def _build_lap_summary_rows(laps: list[dict[str, Any]]) -> list[dict[str, Any]]:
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
    return lap_rows


def get_session_lap_summaries(session_id: int, db_path: Any = None) -> dict[str, Any] | None:
    """Fast lap-list lookup for expanding runs in the Runs & Laps explorer without re-reading disk."""
    refresh_stale_sessions_timing(session_id=session_id, db_path=db_path)
    sess = get_session(session_id, db_path=db_path)
    if sess is None:
        return None
    laps = get_session_laps(session_id, db_path=db_path)
    return {
        "session_id": int(sess["id"]),
        "best_clean_lap_number": sess.get("best_clean_lap_number"),
        "best_clean_lap_time_sec": sess.get("best_clean_lap_time_sec"),
        "laps": _build_lap_summary_rows(laps),
    }


def _normalize_xy_to_unit_square(
    raw_x: np.ndarray,
    raw_y: np.ndarray,
) -> tuple[list[float], list[float]]:
    """Normalize track coordinates uniformly into [0.06, 0.94] preserving aspect ratio (SVG top-down)."""
    min_x = float(np.min(raw_x))
    min_y = float(np.min(raw_y))
    span_x = float(np.ptp(raw_x))
    span_y = float(np.ptp(raw_y))
    span = max(span_x, span_y, 1e-9)
    pad_x = (span - span_x) * 0.5
    pad_y = (span - span_y) * 0.5
    nx = 0.06 + ((raw_x - min_x + pad_x) / span) * 0.88
    # Flip Y so North points up in SVG (where y=0 is top)
    ny = 1.0 - (0.06 + ((raw_y - min_y + pad_y) / span) * 0.88)
    return [round(float(v), 5) for v in nx], [round(float(v), 5) for v in ny]


def _extract_track_map_for_lap(
    sess: dict[str, Any],
    lap_number: int,
    lap_rec: dict[str, Any],
    n_map_pts: int = 360,
) -> dict[str, Any] | None:
    """Extract normalized 2D track outline + corner anchors from GPS Lat/Lon or Speed+YawNorth."""
    corners = _detect_lap_corner_segments(lap_rec["binned_profile"])
    fp = Path(str(sess.get("file_path") or ""))
    grid = np.linspace(0.0, 0.999, n_map_pts)
    dist_pct_out = [round(float(v * 100.0), 2) for v in grid]

    source: str | None = None
    norm_x: list[float] | None = None
    norm_y: list[float] | None = None
    speed_out: list[float] | None = None

    if _safe_is_file(fp):
        try:
            ibt = read_ibt(fp, channels=("Lap", "LapDistPct", "Lat", "Lon", "Speed"), compute_hash=False)
            if (
                "Lap" in ibt.channels
                and "LapDistPct" in ibt.channels
                and "Lat" in ibt.channels
                and "Lon" in ibt.channels
            ):
                mask = ibt.channels["Lap"].astype(np.int64) == int(lap_number)
                if int(np.sum(mask)) > 20:
                    lat = ibt.channels["Lat"][mask].astype(np.float64)
                    lon = ibt.channels["Lon"][mask].astype(np.float64)
                    valid = np.isfinite(lat) & np.isfinite(lon) & ((np.abs(lat) > 1e-4) | (np.abs(lon) > 1e-4))
                    if int(np.sum(valid)) > 20 and float(np.ptp(lat[valid])) > 1e-6 and float(np.ptp(lon[valid])) > 1e-6:
                        dp = ibt.channels["LapDistPct"][mask][valid].astype(np.float64)
                        lat_r = np.asarray(_resample_channel_to_grid(dp, lat[valid], grid), dtype=np.float64)
                        lon_r = np.asarray(_resample_channel_to_grid(dp, lon[valid], grid), dtype=np.float64)
                        cos_lat = float(np.cos(np.deg2rad(np.mean(lat_r))))
                        raw_x = (lon_r - float(np.min(lon_r))) * cos_lat
                        raw_y = lat_r - float(np.min(lat_r))
                        norm_x, norm_y = _normalize_xy_to_unit_square(raw_x, raw_y)
                        if "Speed" in ibt.channels:
                            spd = ibt.channels["Speed"][mask][valid].astype(np.float64)
                            speed_out = _resample_channel_to_grid(dp, spd, grid)
                        source = "gps"
        except Exception:
            norm_x = None

    if norm_x is None or norm_y is None:
        prof = lap_rec.get("binned_profile") or {}
        yaw = prof.get("yaw_north_rad")
        spd_p = prof.get("speed_mps")
        dp_p = prof.get("lap_dist_pct")
        el_p = prof.get("elapsed_sec")
        if yaw and spd_p and dp_p and len(yaw) == len(spd_p):
            yaw_arr = np.asarray(yaw, dtype=np.float64)
            spd_arr = np.asarray(spd_p, dtype=np.float64)
            dp_arr = np.asarray(dp_p, dtype=np.float64)
            if el_p and len(el_p) == len(spd_arr):
                dt_arr = np.maximum(0.0, np.gradient(np.asarray(el_p, dtype=np.float64)))
            else:
                dt_arr = np.full(spd_arr.size, float(lap_rec.get("duration_sec") or 60.0) / max(1, spd_arr.size))
            vx = spd_arr * np.sin(yaw_arr)
            vy = spd_arr * np.cos(yaw_arr)
            px = np.cumsum(vx * dt_arr)
            py = np.cumsum(vy * dt_arr)
            if float(np.ptp(px)) > 1.0 and float(np.ptp(py)) > 1.0:
                px_r = np.asarray(_resample_channel_to_grid(dp_arr, px, grid), dtype=np.float64)
                py_r = np.asarray(_resample_channel_to_grid(dp_arr, py, grid), dtype=np.float64)
                norm_x, norm_y = _normalize_xy_to_unit_square(px_r, py_r)
                speed_out = _resample_channel_to_grid(dp_arr, spd_arr, grid)
                source = "dead_reckoning"

    if norm_x is None or norm_y is None or source is None:
        return None

    if speed_out is None:
        prof = lap_rec.get("binned_profile") or {}
        if prof.get("speed_mps") and prof.get("lap_dist_pct"):
            speed_out = _resample_channel_to_grid(
                np.asarray(prof["lap_dist_pct"], dtype=np.float64),
                np.asarray(prof["speed_mps"], dtype=np.float64),
                grid,
            )
        else:
            speed_out = [0.0] * len(norm_x)

    map_corners: list[dict[str, Any]] = []
    for c in corners:
        mid_pct = 0.5 * (float(c["start_pct"]) + float(c["end_pct"]))
        idx_m = max(0, min(len(norm_x) - 1, int(round((mid_pct / 100.0) * (len(norm_x) - 1)))))
        map_corners.append(
            {
                "corner_number": c["corner_number"],
                "short_label": c["short_label"],
                "label": c["label"],
                "start_pct": c["start_pct"],
                "end_pct": c["end_pct"],
                "x": norm_x[idx_m],
                "y": norm_y[idx_m],
            }
        )

    return {
        "source": source,
        "dist_pct": dist_pct_out,
        "x": norm_x,
        "y": norm_y,
        "speed_mps": speed_out,
        "corners": map_corners,
    }


def get_ibt_multi_lap_overlay(
    laps: list[dict[str, int]],
    channel_names: list[str] | None = None,
    ref_index: int = 0,
    points: int = 1200,
    x_axis_mode: str = "distance",
    db_path: Any = None,
) -> dict[str, Any] | None:
    """Load 1..4 laps (same or different sessions) onto a shared distance grid with exact Time Delta & Track Map."""
    if not laps:
        return None
    selected = laps[:4]
    ref_idx = max(0, min(len(selected) - 1, int(ref_index)))
    ch_list = [c.strip() for c in (channel_names or ["Speed", "Throttle", "Brake", "SteeringWheelAngle"]) if c.strip()][:16]
    n_pts = max(400, min(1500, int(points)))

    sess_cache: dict[int, dict[str, Any]] = {}
    lap_payloads: list[dict[str, Any]] = []
    for idx, entry in enumerate(selected):
        sid = int(entry["session_id"])
        lnum = int(entry["lap_number"])
        if sid not in sess_cache:
            s_row = get_session(sid, db_path=db_path)
            if s_row is None:
                return None
            sess_cache[sid] = s_row
        sess = sess_cache[sid]
        ch_data = get_ibt_lap_channels(sid, lnum, ch_list, points=n_pts, db_path=db_path)
        if ch_data is None:
            return None
        el = np.asarray(ch_data["elapsed_sec"], dtype=np.float64)
        dur = float(ch_data["duration_sec"])
        if el.size > 1 and el[-1] > 1.0:
            el = el * (dur / float(el[-1]))
        lap_payloads.append(
            {
                "index": idx,
                "session": sess,
                "lap_number": lnum,
                "duration_sec": dur,
                "lap_dist_pct": ch_data["lap_dist_pct"],
                "elapsed_sec_arr": el,
                "elapsed_sec": [round(float(v), 4) for v in el],
                "channels": ch_data["channels"],
            }
        )

    ref_payload = lap_payloads[ref_idx]
    ref_sess = ref_payload["session"]
    ref_el = ref_payload["elapsed_sec_arr"]
    ref_dur = float(ref_payload["duration_sec"])
    dist_pct_out = ref_payload["lap_dist_pct"]
    track_len_km = ref_sess.get("track_length_km")
    lap_dist_m = (
        [round(float((pct / 100.0) * float(track_len_km) * 1000.0), 1) for pct in dist_pct_out]
        if track_len_km is not None and float(track_len_km) > 0
        else None
    )

    ref_lap_rec = get_lap_with_profile(int(ref_sess["id"]), int(ref_payload["lap_number"]), db_path=db_path)
    corners_raw = _detect_lap_corner_segments(ref_lap_rec["binned_profile"]) if ref_lap_rec else []
    corners_out = [
        {
            "corner_number": c["corner_number"],
            "short_label": c["short_label"],
            "label": c["label"],
            "start_pct": c["start_pct"],
            "end_pct": c["end_pct"],
        }
        for c in corners_raw
    ]
    track_map = (
        _extract_track_map_for_lap(ref_sess, int(ref_payload["lap_number"]), ref_lap_rec)
        if ref_lap_rec is not None
        else None
    )

    laps_out: list[dict[str, Any]] = []
    for idx, lp in enumerate(lap_payloads):
        sess = lp["session"]
        is_ref = idx == ref_idx
        if is_ref:
            td = [0.0] * len(dist_pct_out)
            total_dt = 0.0
        else:
            td = [round(float(v), 4) for v in (lp["elapsed_sec_arr"] - ref_el)]
            total_dt = round(float(lp["duration_sec"]) - ref_dur, 4)

        laps_out.append(
            {
                "slot": idx,
                "session_id": int(sess["id"]),
                "lap_number": int(lp["lap_number"]),
                "file_name": sess["file_name"],
                "setup_name": sess.get("setup_name"),
                "car_name": sess["car_name"],
                "track_display_name": sess["track_display_name"],
                "track_length_km": sess.get("track_length_km"),
                "track_temp_c": sess.get("track_temp_c"),
                "recorded_at": sess.get("recorded_at"),
                "duration_sec": float(lp["duration_sec"]),
                "is_reference": is_ref,
                "total_delta_sec": total_dt,
                "time_delta_sec": td,
                "elapsed_sec": lp["elapsed_sec"],
                "channels": lp["channels"],
            }
        )

    setup_diffs_groups: list[dict[str, Any]] = []
    seen_comp_sids: set[int] = set()
    ref_sid = int(ref_sess["id"])
    for lp in lap_payloads:
        csid = int(lp["session"]["id"])
        if csid == ref_sid or csid in seen_comp_sids:
            continue
        seen_comp_sids.add(csid)
        comp_sess = lp["session"]
        diffs = _diff_raw_setup_yaml(ref_sess.get("raw_car_setup") or {}, comp_sess.get("raw_car_setup") or {})
        setup_diffs_groups.append(
            {
                "compare_session_id": csid,
                "compare_file_name": comp_sess["file_name"],
                "compare_setup_name": comp_sess.get("setup_name"),
                "diffs": diffs,
            }
        )

    watch_metrics = evaluate_watch_metrics_for_lap(ref_sid, int(ref_payload["lap_number"]), db_path=db_path)

    return {
        "x_axis_mode": "time" if x_axis_mode == "time" else "distance",
        "ref_index": ref_idx,
        "lap_dist_pct": dist_pct_out,
        "lap_dist_m": lap_dist_m,
        "corners": corners_out,
        "track_map": track_map,
        "laps": laps_out,
        "setup_diff_groups": setup_diffs_groups,
        "watch_metrics": watch_metrics,
    }


_TIRE_TEMP_NUM_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")
_VOLATILE_SETUP_TOKENS = ("LastTemps", "LastHotPressure", "TreadRemaining", "UpdateCount")


def _parse_omi_temps(raw_val: str, is_imo: bool) -> dict[str, Any] | None:
    nums = [float(x) for x in _TIRE_TEMP_NUM_RE.findall(str(raw_val or ""))]
    if len(nums) != 3:
        return None
    # Display left-to-right logically on the car: LF/LR show O-M-I (outside left -> inside right),
    # RF/RR show I-M-O (inside left -> outside right) matching iRacing's native LastTempsOMI / LastTempsIMO.
    labels = ["I", "M", "O"] if is_imo else ["O", "M", "I"]
    return {
        "temps_c": [round(nums[0], 1), round(nums[1], 1), round(nums[2], 1)],
        "labels": labels,
    }


def _classify_setup_section_zone(sec: dict[str, Any]) -> tuple[str, str]:
    """Map any iRacing setup YAML section into a physical car zone + clean sub-group title."""
    sid = str(sec.get("id") or "").lower()
    group = str(sec.get("group") or "").lower()
    title = str(sec.get("title") or "").lower()
    is_tire = "tire" in group or "tire" in sid

    if "leftfront" in sid or "left front" in title:
        return "left_front", ("Tires" if is_tire else "Chassis & Alignment")
    if "rightfront" in sid or "right front" in title:
        return "right_front", ("Tires" if is_tire else "Chassis & Alignment")
    if "leftrear" in sid or "left rear" in title:
        return "left_rear", ("Tires" if is_tire else "Chassis & Alignment")
    if "rightrear" in sid or "right rear" in title:
        return "right_rear", ("Tires" if is_tire else "Chassis & Alignment")

    if any(tok in sid for tok in ("frontarb", "frontbrakes", "frontdampers", "aerobalance", "splitter", "nose")) or sid.endswith(".front") or title == "front":
        sub = sec.get("title") if sec.get("title") != sec.get("group") else "Front Aero & ARB"
        return "front", str(sub)
    if any(tok in sid for tok in ("reararb", "reardampers", "rearwing", "wing", "tail")) or sid.endswith(".rear") or title == "rear":
        sub = sec.get("title") if sec.get("title") != sec.get("group") else "Rear Aero, ARB & Diff"
        return "rear", str(sub)
    if any(tok in sid for tok in ("incar", "gears", "differential", "tiretype", "drivetrain", "fuel", "driver")):
        return "center", str(sec.get("title") or "Cockpit & Drivetrain")

    return "other", str(f"{sec.get('group')} — {sec.get('title')}" if sec.get("group") != sec.get("title") else sec.get("title"))


def build_car_spatial_setup(
    session_id: int,
    compare_session_ids: list[int] | None = None,
    db_path: Any = None,
) -> dict[str, Any] | None:
    """Organize any car's setup YAML into a top-down Car Blueprint with O-M-I tire temps & multi-run diffs."""
    base_sess = get_session(session_id, db_path=db_path)
    if base_sess is None:
        return None

    base_sections = _flatten_setup_yaml(base_sess.get("raw_car_setup") or {})

    comp_sessions: list[dict[str, Any]] = []
    comp_flat_maps: list[dict[str, str]] = []
    seen_sids: set[int] = {int(session_id)}
    for csid in compare_session_ids or []:
        cid = int(csid)
        if cid in seen_sids:
            continue
        cs = get_session(cid, db_path=db_path)
        if cs is None:
            continue
        seen_sids.add(cid)
        comp_sessions.append(cs)
        flat: dict[str, str] = {}
        for csec in _flatten_setup_yaml(cs.get("raw_car_setup") or {}):
            for cit in csec["items"]:
                flat[f"{csec['id']}.{cit['key']}"] = str(cit["value"])
        comp_flat_maps.append(flat)

    zone_order = ("front", "left_front", "right_front", "center", "left_rear", "right_rear", "rear", "other")
    zones: dict[str, dict[str, Any]] = {
        z: {"groups": [], "tire_temps": None} for z in zone_order
    }
    group_buckets: dict[str, dict[str, list[dict[str, Any]]]] = {z: {} for z in zone_order}
    changed_count = 0

    for sec in base_sections:
        zone_key, sub_title = _classify_setup_section_zone(sec)
        bucket = group_buckets[zone_key].setdefault(sub_title, [])

        for it in sec["items"]:
            full_key = f"{sec['id']}.{it['key']}"
            raw_val = str(it["value"])
            is_volatile = any(tok in full_key for tok in _VOLATILE_SETUP_TOKENS)

            if zone_key in ("left_front", "right_front", "left_rear", "right_rear"):
                key_low = str(it["key"]).lower()
                if "lasttempsomi" in key_low:
                    parsed_t = _parse_omi_temps(raw_val, is_imo=False)
                    if parsed_t:
                        zones[zone_key]["tire_temps"] = parsed_t
                elif "lasttempsimo" in key_low:
                    parsed_t = _parse_omi_temps(raw_val, is_imo=True)
                    if parsed_t:
                        zones[zone_key]["tire_temps"] = parsed_t

            compare_vals: list[dict[str, Any]] = []
            any_changed = False
            for cs, cmap in zip(comp_sessions, comp_flat_maps):
                c_val = cmap.get(full_key, "—")
                changed = (not is_volatile) and (c_val != raw_val)
                if changed:
                    any_changed = True
                compare_vals.append(
                    {
                        "session_id": int(cs["id"]),
                        "setup_name": cs.get("setup_name"),
                        "file_name": cs["file_name"],
                        "value": c_val,
                        "changed": changed,
                    }
                )
            if any_changed:
                changed_count += 1

            bucket.append(
                {
                    "key": full_key,
                    "label": it["label"],
                    "value": raw_val,
                    "is_volatile": is_volatile,
                    "any_changed": any_changed,
                    "compare_values": compare_vals,
                }
            )

    for z in zone_order:
        zones[z]["groups"] = [
            {"title": g_title, "items": g_items}
            for g_title, g_items in group_buckets[z].items()
            if g_items
        ]

    # Pull Front/Rear weights cleanly from Front or InCarAdjustments into Center summary highlights
    center_highlights: list[dict[str, str]] = []
    for z_search in ("front", "center"):
        for grp in zones[z_search]["groups"]:
            for it in grp["items"]:
                kl = it["key"].lower()
                if any(w in kl for w in ("noseweight", "crossweight", "fwtdist", "brakebias", "brakeBias".lower(), "fuellevel")):
                    center_highlights.append({"label": it["label"], "value": it["value"]})

    return {
        "session": {
            "id": int(base_sess["id"]),
            "file_name": base_sess["file_name"],
            "setup_name": base_sess.get("setup_name"),
            "car_path": base_sess["car_path"],
            "car_name": base_sess["car_name"],
            "track_display_name": base_sess["track_display_name"],
            "recorded_at": base_sess.get("recorded_at"),
        },
        "compare_sessions": [
            {
                "id": int(cs["id"]),
                "file_name": cs["file_name"],
                "setup_name": cs.get("setup_name"),
                "recorded_at": cs.get("recorded_at"),
            }
            for cs in comp_sessions
        ],
        "changed_count": changed_count,
        "center_highlights": center_highlights[:6],
        "zones": zones,
    }


def build_multi_lap_shock_histograms(
    lap_refs: list[dict[str, Any]],
    db_path: Any = None,
) -> dict[str, Any]:
    """Return normalized sign_version=2 4-corner shock histograms, clicks & Guide diagnosis for 1..4 laps."""
    from app.physics.nextgen_chassis import classify_track_type
    from app.physics.shock_analyzer import (
        LS_HS_TRANSITION_IN_S,
        analyze_shocks_with_guide,
        compute_lap_shock_histograms_from_profile,
    )

    items: list[dict[str, Any]] = []
    for slot_idx, ref in enumerate((lap_refs or [])[:4]):
        sid = int(ref.get("session_id"))
        lnum = int(ref.get("lap_number"))
        sess = get_session(sid, db_path=db_path)
        lap = get_lap_with_profile(sid, lnum, db_path=db_path)
        if sess is None or lap is None:
            continue

        hist = compute_lap_shock_histograms_from_profile(lap.get("binned_profile"))
        canonical = None
        try:
            canonical = CanonicalGT3Setup.model_validate(sess.get("canonical_setup") or {})
        except Exception:
            canonical = None

        track_type = str(
            classify_track_type(
                lap.get("binned_profile"),
                float(sess.get("track_length_km") or 0.0) or None,
            ).get("track_type")
            or "intermediate_oval"
        )
        sess_ctx = str(sess.get("session_context") or "solo_practice")
        run_mode = "qualifying" if sess_ctx == "qualifying" else "race"
        analysis = analyze_shocks_with_guide(
            hist,
            canonical,
            track_type=track_type,
            run_mode=run_mode,
            raw_car_setup=sess.get("raw_car_setup"),
        )
        items.append(
            {
                "slot": slot_idx,
                "session_id": sid,
                "lap_number": lnum,
                "duration_sec": lap.get("duration_sec"),
                "is_clean": bool(lap.get("is_clean", False)),
                "file_name": sess.get("file_name"),
                "setup_name": sess.get("setup_name") or sess.get("file_name"),
                "session_context": sess_ctx,
                "car_path": sess.get("car_path"),
                "car_name": sess.get("car_name"),
                "track_name": sess.get("track_name"),
                "track_display_name": sess.get("track_display_name"),
                "histograms": hist,
                "analysis": analysis,
            }
        )

    return {
        "laps": items,
        "transition_velocity_in_s": LS_HS_TRANSITION_IN_S,
        "sign_version": 2,
    }
