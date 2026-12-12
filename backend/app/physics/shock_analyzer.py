"""iRacing Shock Tuning User Guide engine: 60Hz Shock Histograms, 1.5 in/s LS/HS split, Slope & Tie-Down diagnostics."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import numpy as np

from app.cars.base import CanonicalGT3Setup

# Official iRacing Shock Tuning User Guide transition velocity between Low-Speed and High-Speed
LS_HS_TRANSITION_IN_S = 1.5
_MM_PER_INCH = 25.4
_MPS_TO_IN_S = 1000.0 / _MM_PER_INCH

# 24 symmetric velocity bins of 0.5 in/s width from -6.0 (Rebound) to +6.0 (Compression/Bump)
HIST_BIN_EDGES_IN_S: tuple[float, ...] = tuple(round(-6.0 + 0.5 * i, 1) for i in range(25))
HIST_BIN_CENTERS_IN_S: tuple[float, ...] = tuple(round(-5.75 + 0.5 * i, 2) for i in range(24))
_CORNERS: tuple[tuple[str, str], ...] = (
    ("lf", "Left Front"),
    ("rf", "Right Front"),
    ("lr", "Left Rear"),
    ("rr", "Right Rear"),
)
# Indices within 24-bin array:
# [-6.0..-1.5) -> indices 0..8   (High-Speed Rebound, <= -1.5 in/s)
# [-1.5..0.0)  -> indices 9..11  (Low-Speed Rebound, -1.5..0.0 in/s)
# [0.0..+1.5)  -> indices 12..14 (Low-Speed Bump, 0.0..+1.5 in/s)
# [+1.5..+6.0] -> indices 15..23 (High-Speed Bump, > +1.5 in/s)
_HI_REB_IDX = slice(0, 9)
_LO_REB_IDX = slice(9, 12)
_LO_BUMP_IDX = slice(12, 15)
_HI_BUMP_IDX = slice(15, 24)


def compute_shock_histogram_from_velocity(vel_in_s: np.ndarray) -> dict[str, Any]:
    """Build an iRacing Shock Tuning Guide histogram from shock shaft velocity (in/s, +Bump / -Rebound)."""
    arr = np.asarray(vel_in_s, dtype=np.float64)
    arr = arr[np.isfinite(arr)]
    if arr.size == 0:
        return {
            "sign_version": 2,
            "avg_reb_in_s": 0.0,
            "avg_bump_in_s": 0.0,
            "hi_reb_pct": 0.0,
            "lo_reb_pct": 0.0,
            "lo_bump_pct": 0.0,
            "hi_bump_pct": 0.0,
            "total_hi_pct": 0.0,
            "ls_imbalance_pct": 0.0,
            "hs_imbalance_pct": 0.0,
            "hs_shoulder_ratio": 0.0,
            "bin_centers_in_s": list(HIST_BIN_CENTERS_IN_S),
            "pct_by_bin": [0.0] * len(HIST_BIN_CENTERS_IN_S),
        }

    # Sign convention matches iRacing Shock Histogram: left = Rebound (-), right = Bump/Compression (+)
    clipped = np.clip(arr, HIST_BIN_EDGES_IN_S[0] + 1e-5, HIST_BIN_EDGES_IN_S[-1] - 1e-5)
    counts, _ = np.histogram(clipped, bins=np.asarray(HIST_BIN_EDGES_IN_S, dtype=np.float64))
    pct_by_bin = [round(float(c / arr.size * 100.0), 2) for c in counts]

    reb_vals = -arr[arr < 0.0]
    bump_vals = arr[arr > 0.0]
    avg_reb = round(float(np.mean(reb_vals)), 3) if reb_vals.size > 0 else 0.0
    avg_bump = round(float(np.mean(bump_vals)), 3) if bump_vals.size > 0 else 0.0

    hi_reb_pct = round(float(np.mean(arr <= -LS_HS_TRANSITION_IN_S) * 100.0), 1)
    lo_reb_pct = round(float(np.mean((arr < 0.0) & (arr > -LS_HS_TRANSITION_IN_S)) * 100.0), 1)
    lo_bump_pct = round(float(np.mean((arr > 0.0) & (arr < LS_HS_TRANSITION_IN_S)) * 100.0), 1)
    hi_bump_pct = round(float(np.mean(arr >= LS_HS_TRANSITION_IN_S) * 100.0), 1)

    ls_inner_peak = max([pct_by_bin[11], pct_by_bin[12], 0.5])
    hs_outer_peak = max(max(pct_by_bin[_HI_REB_IDX]), max(pct_by_bin[_HI_BUMP_IDX]))

    return {
        "sign_version": 2,
        "avg_reb_in_s": avg_reb,
        "avg_bump_in_s": avg_bump,
        "hi_reb_pct": hi_reb_pct,
        "lo_reb_pct": lo_reb_pct,
        "lo_bump_pct": lo_bump_pct,
        "hi_bump_pct": hi_bump_pct,
        "total_hi_pct": round(hi_reb_pct + hi_bump_pct, 1),
        "ls_imbalance_pct": round(lo_bump_pct - lo_reb_pct, 1),
        "hs_imbalance_pct": round(hi_bump_pct - hi_reb_pct, 1),
        "hs_shoulder_ratio": round(float(hs_outer_peak / ls_inner_peak), 2),
        "bin_centers_in_s": list(HIST_BIN_CENTERS_IN_S),
        "pct_by_bin": pct_by_bin,
    }


def normalize_shock_histogram_dict(histograms: dict[str, Any] | None) -> dict[str, Any] | None:
    """Upgrade legacy `60hz_shock_vel` histograms (sign_version < 2) to correct +Bump / -Rebound polarity."""
    if not histograms or not isinstance(histograms.get("corners"), dict):
        return histograms
    source = str(histograms.get("source") or "")
    outer_version = int(histograms.get("sign_version") or 1)
    if source != "60hz_shock_vel" or outer_version >= 2:
        if "sign_version" not in histograms:
            copied = deepcopy(histograms)
            copied["sign_version"] = 2
            return copied
        return histograms

    fixed = deepcopy(histograms)
    fixed["sign_version"] = 2
    corners = fixed.get("corners", {})
    for _c_key, c_data in corners.items():
        if not isinstance(c_data, dict):
            continue
        if int(c_data.get("sign_version") or 1) >= 2:
            continue
        hi_reb = float(c_data.get("hi_reb_pct", 0.0))
        lo_reb = float(c_data.get("lo_reb_pct", 0.0))
        lo_bump = float(c_data.get("lo_bump_pct", 0.0))
        hi_bump = float(c_data.get("hi_bump_pct", 0.0))
        avg_reb = float(c_data.get("avg_reb_in_s", 0.0))
        avg_bump = float(c_data.get("avg_bump_in_s", 0.0))

        c_data["sign_version"] = 2
        c_data["hi_reb_pct"] = hi_bump
        c_data["lo_reb_pct"] = lo_bump
        c_data["lo_bump_pct"] = lo_reb
        c_data["hi_bump_pct"] = hi_reb
        c_data["avg_reb_in_s"] = avg_bump
        c_data["avg_bump_in_s"] = avg_reb
        c_data["total_hi_pct"] = round(hi_bump + hi_reb, 1)
        c_data["ls_imbalance_pct"] = round(lo_reb - lo_bump, 1)
        c_data["hs_imbalance_pct"] = round(hi_reb - hi_bump, 1)
        pct_bins = c_data.get("pct_by_bin")
        if isinstance(pct_bins, list) and pct_bins:
            c_data["pct_by_bin"] = list(reversed(pct_bins))
    return fixed


def compute_lap_shock_histograms_60hz(
    channels: dict[str, np.ndarray],
    mask: np.ndarray,
    tick_rate: int = 60,
) -> dict[str, Any] | None:
    """Compute exact 4-corner shock histograms from native 60 Hz iRacing ShockVel or ShockDefl channels."""
    vel_keys = ("LFshockVel", "RFshockVel", "LRshockVel", "RRshockVel")
    defl_keys = ("LFshockDefl", "RFshockDefl", "LRshockDefl", "RRshockDefl")

    has_vel = all(k in channels for k in vel_keys)
    has_defl = all(k in channels for k in defl_keys)
    if not has_vel and not has_defl:
        return None

    dt = 1.0 / max(float(tick_rate), 1.0)
    if "SessionTime" in channels:
        st = channels["SessionTime"][mask]
        if st.size >= 2:
            diffs = np.diff(st)
            pos = diffs[diffs > 1e-4]
            if pos.size > 0:
                dt = float(np.median(pos))

    out: dict[str, Any] = {
        "source": "60hz_shock_vel" if has_vel else "60hz_shock_defl_diff",
        "sign_version": 2,
        "corners": {},
    }
    for (c_key, _), v_name, d_name in zip(_CORNERS, vel_keys, defl_keys):
        if has_vel:
            # In iRacing telemetry, ShockVel is + on extension (Rebound) and - on compression (Bump),
            # verified against d(ShockDefl)/dt. Negate to match +Bump / -Rebound histogram bins.
            vel_in_s = -channels[v_name][mask] * _MPS_TO_IN_S
        else:
            defl_m = channels[d_name][mask]
            if defl_m.size < 2:
                vel_in_s = np.zeros(0, dtype=np.float64)
            else:
                vel_in_s = (np.diff(defl_m) / dt) * _MPS_TO_IN_S
        out["corners"][c_key] = compute_shock_histogram_from_velocity(vel_in_s)
    return out


def compute_lap_shock_histograms_from_profile(profile: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return precomputed 60Hz shock histograms if stored, else derive from binned ShockComp + Elapsed."""
    if not profile:
        return None
    stored = profile.get("shock_histograms")
    if isinstance(stored, dict) and isinstance(stored.get("corners"), dict):
        return normalize_shock_histogram_dict(stored)

    comp_keys = ("lf_shock_comp_mm", "rf_shock_comp_mm", "lr_shock_comp_mm", "rr_shock_comp_mm")
    if not all(k in profile for k in comp_keys):
        return None

    elapsed = profile.get("elapsed_sec")
    if elapsed and len(elapsed) == len(profile[comp_keys[0]]):
        t = np.asarray(elapsed, dtype=np.float64)
        dt = np.diff(t)
        valid_dt = dt[dt > 1e-4]
        fallback_dt = float(np.median(valid_dt)) if valid_dt.size > 0 else 0.05
        dt = np.where(dt > 1e-4, dt, fallback_dt)
    else:
        dt = np.full(max(1, len(profile[comp_keys[0]]) - 1), 0.05, dtype=np.float64)

    out: dict[str, Any] = {"source": "binned_fallback", "sign_version": 2, "corners": {}}
    for (c_key, _), ck in zip(_CORNERS, comp_keys):
        comp_mm = np.asarray(profile[ck], dtype=np.float64)
        vel_in_s = (np.diff(comp_mm) / _MM_PER_INCH) / dt if comp_mm.size >= 2 else np.zeros(0, dtype=np.float64)
        out["corners"][c_key] = compute_shock_histogram_from_velocity(vel_in_s)
    return out


def _extract_raw_shock_click(
    raw_car_setup: dict[str, Any] | None,
    corner_key: str,
    yaml_field: str,
) -> float | None:
    if not isinstance(raw_car_setup, dict):
        return None
    corner_map = {
        "lf": "LeftFront",
        "rf": "RightFront",
        "lr": "LeftRear",
        "rr": "RightRear",
    }
    chassis = raw_car_setup.get("Chassis")
    if not isinstance(chassis, dict):
        return None
    corner_block = chassis.get(corner_map.get(corner_key, ""))
    if not isinstance(corner_block, dict):
        return None
    raw_val = corner_block.get(yaml_field)
    if raw_val is None:
        return None
    if isinstance(raw_val, (int, float)):
        return float(raw_val)
    text = str(raw_val).strip().split()[0]
    try:
        return float(text)
    except ValueError:
        return None


def analyze_shocks_with_guide(
    histograms: dict[str, Any] | None,
    setup: CanonicalGT3Setup | None = None,
    track_type: str = "intermediate_oval",
    run_mode: str = "race",
    raw_car_setup: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Diagnose 4-corner shock histograms & garage clicks using iRacing Shock Tuning User Guide rules."""
    histograms = normalize_shock_histogram_dict(histograms)
    if not histograms or not isinstance(histograms.get("corners"), dict):
        return None

    corners_data: dict[str, Any] = histograms["corners"]
    total_hi_vals = [
        float(corners_data[c]["total_hi_pct"])
        for c, _ in _CORNERS
        if c in corners_data
    ]
    mean_hi_pct = float(np.mean(total_hi_vals)) if total_hi_vals else 0.0
    if mean_hi_pct < 25.0:
        surface_class = "smooth"
        surface_label = "Smooth Surface"
    elif mean_hi_pct < 52.0:
        surface_class = "moderate"
        surface_label = "Moderate Bumps"
    else:
        surface_class = "bumpy"
        surface_label = "Bumpy / Rough"

    corner_reports: list[dict[str, Any]] = []
    candidate_experiments: list[dict[str, Any]] = []

    for c_key, c_label in _CORNERS:
        h = corners_data.get(c_key)
        if not h:
            continue

        ls_c = getattr(setup, f"{c_key}_ls_comp", None) if setup is not None else None
        hs_c = getattr(setup, f"{c_key}_hs_comp", None) if setup is not None else None
        hs_cs = getattr(setup, f"{c_key}_hs_comp_slope", None) if setup is not None else None
        ls_r = getattr(setup, f"{c_key}_ls_reb", None) if setup is not None else None
        hs_r = getattr(setup, f"{c_key}_hs_reb", None) if setup is not None else None
        hs_rs = getattr(setup, f"{c_key}_hs_reb_slope", None) if setup is not None else None

        if ls_c is None:
            ls_c = _extract_raw_shock_click(raw_car_setup, c_key, "LsCompDamping")
        if hs_c is None:
            hs_c = _extract_raw_shock_click(raw_car_setup, c_key, "HsCompDamping")
        if hs_cs is None:
            hs_cs = _extract_raw_shock_click(raw_car_setup, c_key, "HsCompDmpSlope")
        if ls_r is None:
            ls_r = _extract_raw_shock_click(raw_car_setup, c_key, "LsRbdDamping")
        if hs_r is None:
            hs_r = _extract_raw_shock_click(raw_car_setup, c_key, "HsRbdDamping")
        if hs_rs is None:
            hs_rs = _extract_raw_shock_click(raw_car_setup, c_key, "HsRbdDmpSlope")

        hi_reb = float(h["hi_reb_pct"])
        lo_reb = float(h["lo_reb_pct"])
        lo_bump = float(h["lo_bump_pct"])
        hi_bump = float(h["hi_bump_pct"])
        ls_imb = float(h["ls_imbalance_pct"])
        hs_imb = float(h["hs_imbalance_pct"])
        shoulder = float(h["hs_shoulder_ratio"])
        total_hi = float(h["total_hi_pct"])

        status = "balanced"
        finding = "Shock velocity distribution looks balanced (clean curved-triangle shape)."
        suggested_clicks: dict[str, float] = {}

        # Rule 1: Intentional Superspeedway Aero Tie-Down Detection vs Load Variation Warning (Guide Pages 4 & 9)
        is_front = c_key in ("lf", "rf")
        is_tiedown = (ls_r is not None and hs_c is not None and (ls_r - hs_c) >= 5.0) or (
            hs_r is not None and hs_c is not None and (hs_r - hs_c) >= 6.0
        )
        if is_tiedown and track_type == "superspeedway" and run_mode == "qualifying":
            status = "aero_tiedown"
            finding = (
                f"{c_label} is running intentional aero tie-down damping (high Rebound vs Compression) "
                "to hold body attitude low at 180+ mph in Qualifying trim."
            )
            if is_front and ls_r is not None and ls_r < 10.0 and total_hi < 15.0:
                suggested_clicks[f"{c_key}_ls_reb"] = min(10.0, ls_r + 1.0)
        elif (shoulder >= 0.90 and total_hi >= 55.0) or (total_hi >= 62.0 and (hi_reb >= 28.0 or hi_bump >= 28.0)):
            # Rule 2: Example 01 / 04 LR — Excessive High-Speed Shoulders (Guide Pages 13 & 18)
            status = "excessive_high_speed"
            finding = (
                f"{c_label} shows heavy High-Speed shoulders ({hi_reb:.1f}% reb / {hi_bump:.1f}% bump > 1.5 in/s). "
                "Guide says: soften HS Comp & HS Rebound (and lower Slope if high) so shock moves toward low-speed."
            )
            if hs_c is not None and hs_c > 1.0:
                suggested_clicks[f"{c_key}_hs_comp"] = max(1.0, hs_c - 1.0)
            if hs_r is not None and hs_r > 1.0:
                suggested_clicks[f"{c_key}_hs_reb"] = max(1.0, hs_r - 1.0)
            if hs_cs is not None and hs_cs >= 6.0:
                suggested_clicks[f"{c_key}_hs_comp_slope"] = max(1.0, hs_cs - 1.0)
        elif abs(ls_imb) >= 6.0:
            # Rule 3: Example 02 — Low-Speed Compression vs Rebound Imbalance (Guide Page 14)
            ls_step = 2.0 if abs(ls_imb) >= 20.0 else 1.0
            if ls_imb > 0:
                status = "excessive_ls_comp"
                finding = (
                    f"{c_label} Low-Speed is bump-heavy ({lo_bump:.1f}% LS Bump vs {lo_reb:.1f}% LS Rebound). "
                    "Guide says: increase LS Rebound and/or lower LS Compression to balance weight transfer."
                )
                if ls_r is not None and ls_r < 10.0:
                    suggested_clicks[f"{c_key}_ls_reb"] = min(10.0, ls_r + ls_step)
                if ls_c is not None and ls_c > 1.0:
                    suggested_clicks[f"{c_key}_ls_comp"] = max(1.0, ls_c - ls_step)
            else:
                status = "excessive_ls_reb"
                finding = (
                    f"{c_label} Low-Speed is rebound-heavy ({lo_reb:.1f}% LS Rebound vs {lo_bump:.1f}% LS Bump), "
                    "which can pack down corner height over rapid inputs."
                )
                if ls_r is not None and ls_r > 1.0 and not (track_type == "superspeedway" and is_front):
                    suggested_clicks[f"{c_key}_ls_reb"] = max(1.0, ls_r - ls_step)
                if ls_c is not None and ls_c < 10.0:
                    suggested_clicks[f"{c_key}_ls_comp"] = min(10.0, ls_c + ls_step)
        elif surface_class == "smooth" and ((hs_cs is not None and hs_cs >= 7.0) or (hs_rs is not None and hs_rs >= 7.0)):
            # Rule 4: Slope mismatch on smooth surface (Guide Page 11)
            status = "slope_mismatch_smooth"
            finding = (
                f"Track surface reads smooth ({mean_hi_pct:.1f}% avg HS), yet {c_label} HS Slope is stiff/Linear "
                f"(Comp Slope {hs_cs or '?'}/10). Guide recommends lower Digressive slope to soak small ripples."
            )
            if hs_cs is not None and hs_cs >= 7.0:
                suggested_clicks[f"{c_key}_hs_comp_slope"] = max(1.0, hs_cs - 2.0)
            if hs_rs is not None and hs_rs >= 7.0:
                suggested_clicks[f"{c_key}_hs_reb_slope"] = max(1.0, hs_rs - 2.0)
        elif surface_class == "bumpy" and ((hs_cs is not None and hs_cs <= 3.0) or (hs_rs is not None and hs_rs <= 3.0)):
            # Rule 5: Slope mismatch on bumpy surface (Guide Page 11)
            status = "slope_mismatch_bumpy"
            finding = (
                f"Track reads bumpy ({mean_hi_pct:.1f}% avg HS), while {c_label} HS Slope is very Digressive ({hs_cs or '?'}/10). "
                "Guide recommends moving toward Linear slope (+2 clicks) to keep the chassis from blowing out over bumps."
            )
            if hs_cs is not None and hs_cs <= 3.0:
                suggested_clicks[f"{c_key}_hs_comp_slope"] = min(10.0, hs_cs + 2.0)
            if hs_rs is not None and hs_rs <= 3.0:
                suggested_clicks[f"{c_key}_hs_reb_slope"] = min(10.0, hs_rs + 2.0)
        elif abs(hs_imb) >= 7.0:
            status = "hs_asymmetry"
            if hs_imb > 0:
                finding = f"{c_label} spends {hi_bump:.1f}% in HS Bump vs {hi_reb:.1f}% HS Rebound — nudge HS Rebound +1 or HS Comp -1."
                if hs_r is not None and hs_r < 10.0:
                    suggested_clicks[f"{c_key}_hs_reb"] = min(10.0, hs_r + 1.0)
            else:
                finding = f"{c_label} spends {hi_reb:.1f}% in HS Rebound vs {hi_bump:.1f}% HS Bump — nudge HS Comp +1 or HS Reb -1."
                if hs_c is not None and hs_c < 10.0:
                    suggested_clicks[f"{c_key}_hs_comp"] = min(10.0, hs_c + 1.0)
        elif is_tiedown and run_mode == "race":
            status = "overdamped_tiedown_watch"
            finding = (
                f"{c_label} has extreme Rebound vs Compression split (tie-down). Great for aero hold, "
                "but watch contact-patch load variation and tire fade over long Race stints."
            )

        corner_entry = {
            "corner": c_key,
            "label": c_label,
            "status": status,
            "finding": finding,
            "suggested_clicks": suggested_clicks,
            "settings": {
                "ls_comp": ls_c,
                "hs_comp": hs_c,
                "hs_comp_slope": hs_cs,
                "ls_reb": ls_r,
                "hs_reb": hs_r,
                "hs_reb_slope": hs_rs,
            },
            "histogram": h,
        }
        corner_reports.append(corner_entry)

        if suggested_clicks:
            sev = 3 if "excessive_high_speed" in status else (2 if "slope" in status or "ls_" in status else 1)
            candidate_experiments.append(
                {
                    "severity": sev,
                    "corner": c_key,
                    "label": c_label,
                    "status": status,
                    "finding": finding,
                    "suggested_clicks": suggested_clicks,
                }
            )

    candidate_experiments.sort(key=lambda item: -item["severity"])
    return {
        "source": histograms.get("source", "binned_fallback"),
        "transition_velocity_in_s": LS_HS_TRANSITION_IN_S,
        "surface_class": surface_class,
        "surface_label": surface_label,
        "mean_hi_pct": round(mean_hi_pct, 1),
        "corners": corner_reports,
        "top_recommendations": candidate_experiments[:3],
    }
