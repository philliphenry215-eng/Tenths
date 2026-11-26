"""Automatic corner detection and per-corner driver-friendly impact breakdown."""

from __future__ import annotations

from typing import Literal

import numpy as np
from pydantic import BaseModel

from app.physics.aero_platform import AeroPlatformResult
from app.physics.mechanical_balance import MechanicalBalanceResult, classify_feel_strength


class CornerImpactItem(BaseModel):
    """Detected corner/banking zone with zoom window and plain-English driver takeaway."""

    corner_number: int
    label: str
    short_label: str
    direction: Literal["Left", "Right", "Chicane"]
    speed_class: Literal["Slow", "Medium", "Fast"]
    start_pct: float
    end_pct: float
    zoom_start_pct: float
    zoom_end_pct: float
    min_speed_kph: float
    max_speed_kph: float
    peak_lat_g: float
    d_front_rh_mm: float
    d_rear_rh_mm: float
    min_rr_base_mm: float
    min_rr_sim_mm: float
    min_splitter_base_mm: float
    min_splitter_sim_mm: float
    base_us_deg: float
    sim_us_deg: float
    delta_us_deg: float
    shift_label: Literal["More Understeer", "More Oversteer", "Neutral / Minimal Change"]
    feel_strength: Literal["Unchanged", "Subtle", "Noticeable", "Big Shift", "Aggressive"]
    driver_takeaway: str


def _classify_shift(delta_deg: float) -> Literal["More Understeer", "More Oversteer", "Neutral / Minimal Change"]:
    if delta_deg >= 0.03:
        return "More Understeer"
    if delta_deg <= -0.03:
        return "More Oversteer"
    return "Neutral / Minimal Change"


def _build_corner_takeaway(
    *,
    speed_class: str,
    direction: str,
    d_front_rh: float,
    d_rear_rh: float,
    min_rr_base: float,
    min_rr_sim: float,
    min_split_base: float,
    min_split_sim: float,
    delta_us: float,
    shift_label: str,
    feel_strength: str,
) -> str:
    parts: list[str] = []

    if feel_strength != "Unchanged":
        dir_word = "more rotation (oversteer)" if delta_us < 0 else "more stability/push (understeer)"
        strength_phrase = "Big shift" if feel_strength == "Big Shift" else f"{feel_strength} shift"
        parts.append(f"{strength_phrase} toward {dir_word}")

    if min_rr_base <= 0.0 < min_rr_sim:
        parts.append(f"cures rear bottoming ({min_rr_base:.1f} → +{min_rr_sim:.1f} mm)")
    elif min_rr_sim <= 0.0 < min_rr_base:
        parts.append(f"adds rear floor contact ({min_rr_sim:.1f} mm)")
    elif min_split_sim <= 2.0 < min_split_base:
        parts.append(f"tightens splitter clearance ({min_split_sim:.1f} mm)")
    elif abs(d_rear_rh) >= 0.35 or abs(d_front_rh) >= 0.35:
        rh_bits: list[str] = []
        if abs(d_rear_rh) >= 0.35:
            rh_bits.append(f"rear {d_rear_rh:+.1f} mm")
        if abs(d_front_rh) >= 0.35:
            rh_bits.append(f"front {d_front_rh:+.1f} mm")
        parts.append("platform " + ", ".join(rh_bits))

    if not parts:
        return f"Minimal change in this {speed_class.lower()} {direction.lower()} zone."
    text = "; ".join(parts)
    return text[0].upper() + text[1:] + "."


def analyze_corners(
    profile: dict[str, list[float]],
    aero: AeroPlatformResult,
    balance: MechanicalBalanceResult,
) -> list[CornerImpactItem]:
    """Segment a 1,000-bin lap into distinct corners and compute per-corner impact summaries."""
    pct = np.asarray(profile["lap_dist_pct"], dtype=np.float64) * 100.0
    spd_kph = np.asarray(profile["speed_mps"], dtype=np.float64) * 3.6
    ay = np.asarray(profile["lat_accel_mps2"], dtype=np.float64)
    yr = np.asarray(profile["yaw_rate_rad_s"], dtype=np.float64)
    st = np.asarray(profile["steer_rad"], dtype=np.float64)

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

    lf_b = np.asarray(aero.lf_rh_base_mm, dtype=np.float64)
    rf_b = np.asarray(aero.rf_rh_base_mm, dtype=np.float64)
    lr_b = np.asarray(aero.lr_rh_base_mm, dtype=np.float64)
    rr_b = np.asarray(aero.rr_rh_base_mm, dtype=np.float64)
    cf_b = np.asarray(aero.cfsr_rh_base_mm, dtype=np.float64)

    lf_s = np.asarray(aero.lf_rh_sim_mm, dtype=np.float64)
    rf_s = np.asarray(aero.rf_rh_sim_mm, dtype=np.float64)
    lr_s = np.asarray(aero.lr_rh_sim_mm, dtype=np.float64)
    rr_s = np.asarray(aero.rr_rh_sim_mm, dtype=np.float64)
    cf_s = np.asarray(aero.cfsr_rh_sim_mm, dtype=np.float64)

    us_b = np.asarray(balance.us_base_deg, dtype=np.float64)
    us_s = np.asarray(balance.us_sim_deg, dtype=np.float64)

    items: list[CornerImpactItem] = []
    n_bins = len(pct)

    for c_num, (s, e) in enumerate(segments, 1):
        sl = slice(s, e + 1)
        pad_sl = slice(max(0, s - 10), min(n_bins, e + 11))

        yr_seg = yr[sl]
        has_left = bool(np.any(yr_seg > 0.12))
        has_right = bool(np.any(yr_seg < -0.12))
        if has_left and has_right:
            direction: Literal["Left", "Right", "Chicane"] = "Chicane"
        elif float(np.mean(yr_seg)) >= 0.0:
            direction = "Left"
        else:
            direction = "Right"

        min_kph = float(np.min(spd_kph[pad_sl]))
        max_kph = float(np.max(spd_kph[pad_sl]))
        peak_g = float(np.max(np.abs(ay[sl])) / 9.80665)

        if min_kph < 105.0:
            speed_class: Literal["Slow", "Medium", "Fast"] = "Slow"
        elif min_kph < 170.0:
            speed_class = "Medium"
        else:
            speed_class = "Fast"

        d_front = float(np.mean(0.5 * ((lf_s[sl] - lf_b[sl]) + (rf_s[sl] - rf_b[sl]))))
        d_rear = float(np.mean(0.5 * ((lr_s[sl] - lr_b[sl]) + (rr_s[sl] - rr_b[sl]))))
        min_rr_b = float(np.min(rr_b[pad_sl]))
        min_rr_s = float(np.min(rr_s[pad_sl]))
        min_cf_b = float(np.min(cf_b[pad_sl]))
        min_cf_s = float(np.min(cf_s[pad_sl]))

        active_turn = (np.abs(yr[sl]) > 0.08) & (np.abs(st[sl]) > 0.10)
        if np.any(active_turn):
            base_us = float(np.mean(us_b[sl][active_turn]))
            sim_us = float(np.mean(us_s[sl][active_turn]))
        else:
            base_us = float(np.mean(us_b[sl]))
            sim_us = float(np.mean(us_s[sl]))
        d_us = round(sim_us - base_us, 3)
        shift_label = _classify_shift(d_us)
        feel_strength = classify_feel_strength(d_us)

        start_pct = round(float(pct[s]), 1)
        end_pct = round(float(pct[e]), 1)
        zoom_start = round(max(0.0, start_pct - 2.0), 1)
        zoom_end = round(min(100.0, end_pct + 1.5), 1)

        label = f"Turn {c_num} ({direction})" if direction != "Chicane" else f"Turn {c_num} (Chicane)"
        short_label = f"T{c_num}"
        takeaway = _build_corner_takeaway(
            speed_class=speed_class,
            direction=direction,
            d_front_rh=d_front,
            d_rear_rh=d_rear,
            min_rr_base=min_rr_b,
            min_rr_sim=min_rr_s,
            min_split_base=min_cf_b,
            min_split_sim=min_cf_s,
            delta_us=d_us,
            shift_label=shift_label,
            feel_strength=feel_strength,
        )

        items.append(
            CornerImpactItem(
                corner_number=c_num,
                label=label,
                short_label=short_label,
                direction=direction,
                speed_class=speed_class,
                start_pct=start_pct,
                end_pct=end_pct,
                zoom_start_pct=zoom_start,
                zoom_end_pct=zoom_end,
                min_speed_kph=round(min_kph, 1),
                max_speed_kph=round(max_kph, 1),
                peak_lat_g=round(peak_g, 2),
                d_front_rh_mm=round(d_front, 2),
                d_rear_rh_mm=round(d_rear, 2),
                min_rr_base_mm=round(min_rr_b, 2),
                min_rr_sim_mm=round(min_rr_s, 2),
                min_splitter_base_mm=round(min_cf_b, 2),
                min_splitter_sim_mm=round(min_cf_s, 2),
                base_us_deg=round(base_us, 3),
                sim_us_deg=round(sim_us, 3),
                delta_us_deg=d_us,
                shift_label=shift_label,
                feel_strength=feel_strength,
                driver_takeaway=takeaway,
            )
        )

    return items
