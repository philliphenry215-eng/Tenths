"""Lap segmentation, clean-lap filtering, ride-height extraction, and 1,000-bin profiling."""

from __future__ import annotations

import json
import zlib
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np

from app.cars.base import CanonicalGT3Setup, CarPhysicalPriors, parse_numeric
from app.parser.ibt_reader import ParsedIBT

PROFILE_BIN_COUNT = 1000


@dataclass
class LapSummary:
    """Computed metrics and cleanliness metadata for a single lap."""

    lap_number: int
    row_count: int
    duration_sec: float
    is_clean: bool
    exclusion_reason: str | None
    min_dist_pct: float
    max_dist_pct: float
    pit_samples: int
    fuel_start_l: float | None
    fuel_end_l: float | None
    fuel_avg_l: float | None
    min_speed_mps: float
    max_speed_mps: float
    live_brake_bias_pct: float | None
    ride_height_source: Literal["direct_sensor", "shock_defl_fallback", "unavailable"]
    hs_avg_lf_mm: float | None
    hs_avg_rf_mm: float | None
    hs_avg_lr_mm: float | None
    hs_avg_rr_mm: float | None
    hs_avg_cfsr_mm: float | None
    min_lf_mm: float | None
    min_rf_mm: float | None
    min_lr_mm: float | None
    min_rr_mm: float | None
    min_cfsr_mm: float | None
    bottoming_pct: float | None


@dataclass
class ExtractedLap:
    """Full lap payload combining summary metrics and 1,000-point track-aligned profile."""

    summary: LapSummary
    binned_profile: dict[str, list[float]]


def serialize_binned_profile(profile: dict[str, list[float]]) -> bytes:
    """Compress a 1,000-point lap profile dictionary into a compact SQLite BLOB."""
    payload = json.dumps(profile, separators=(",", ":")).encode("utf-8")
    return zlib.compress(payload, level=6)


def deserialize_binned_profile(blob: bytes) -> dict[str, list[float]]:
    """Decompress a SQLite BLOB back into a 1,000-point lap profile dictionary."""
    raw = zlib.decompress(blob).decode("utf-8")
    return json.loads(raw)


def _has_signal(arr: np.ndarray | None) -> bool:
    return arr is not None and arr.size > 0 and float(np.ptp(arr)) > 1e-4


def _extract_corner_ride_heights_mm(
    channels: dict[str, np.ndarray],
    mask: np.ndarray,
    setup: CanonicalGT3Setup | None,
    priors: CarPhysicalPriors | None,
) -> tuple[dict[str, np.ndarray], Literal["direct_sensor", "shock_defl_fallback", "unavailable"]]:
    """Read direct corner + splitter ride heights (mm) or reconstruct from shock deflection."""
    direct_keys = ("LFrideHeight", "RFrideHeight", "LRrideHeight", "RRrideHeight")
    if all(k in channels and _has_signal(channels[k][mask]) for k in direct_keys):
        lf = channels["LFrideHeight"][mask] * 1000.0
        rf = channels["RFrideHeight"][mask] * 1000.0
        lr = channels["LRrideHeight"][mask] * 1000.0
        rr = channels["RRrideHeight"][mask] * 1000.0
        if "CFSRrideHeight" in channels and _has_signal(channels["CFSRrideHeight"][mask]):
            cfsr = channels["CFSRrideHeight"][mask] * 1000.0
        else:
            cfsr = 0.5 * (lf + rf)
        return {"lf": lf, "rf": rf, "lr": lr, "rr": rr, "cfsr": cfsr}, "direct_sensor"

    shock_keys = ("LFshockDefl", "RFshockDefl", "LRshockDefl", "RRshockDefl")
    if all(k in channels and _has_signal(channels[k][mask]) for k in shock_keys):
        front_mr = priors.front_motion_ratio if priors else 0.64
        rear_mr = priors.rear_motion_ratio if priors else 0.76
        lf0 = setup.lf_rh_mm if setup else 50.0
        rf0 = setup.rf_rh_mm if setup else 50.0
        lr0 = setup.lr_rh_mm if setup else 50.0
        rr0 = setup.rr_rh_mm if setup else 50.0
        lf = lf0 - (channels["LFshockDefl"][mask] * 1000.0) / front_mr
        rf = rf0 - (channels["RFshockDefl"][mask] * 1000.0) / front_mr
        lr = lr0 - (channels["LRshockDefl"][mask] * 1000.0) / rear_mr
        rr = rr0 - (channels["RRshockDefl"][mask] * 1000.0) / rear_mr
        cfsr = 0.5 * (lf + rf)
        return {"lf": lf, "rf": rf, "lr": lr, "rr": rr, "cfsr": cfsr}, "shock_defl_fallback"

    zeros = np.zeros(int(np.sum(mask)), dtype=np.float64)
    return {"lf": zeros, "rf": zeros, "lr": zeros, "rr": zeros, "cfsr": zeros}, "unavailable"


def _resample_series(dist_pct: np.ndarray, values: np.ndarray, grid: np.ndarray) -> list[float]:
    order = np.argsort(dist_pct, kind="mergesort")
    x = dist_pct[order]
    y = values[order]
    valid = np.isfinite(x) & np.isfinite(y)
    if not np.any(valid):
        return [0.0] * len(grid)
    interpolated = np.interp(grid, x[valid], y[valid])
    return [round(float(v), 4) for v in interpolated]


def _opt_round(val: float | None, digits: int = 2) -> float | None:
    if val is None or not np.isfinite(val):
        return None
    return round(float(val), digits)


def _resolve_static_shock_defl_mm(ibt: ParsedIBT) -> tuple[float, float, float, float] | None:
    """Resolve static (pit-rest) shock deflections in mm for bump-stop contact calculations."""
    channels = ibt.channels
    shock_keys = ("LFshockDefl", "RFshockDefl", "LRshockDefl", "RRshockDefl")
    if not all(k in channels for k in shock_keys):
        return None

    if "OnPitRoad" in channels and "Speed" in channels:
        pit_stop = (channels["OnPitRoad"] > 0.5) & (channels["Speed"] < 1.0)
        if int(np.sum(pit_stop)) >= 10:
            vals = tuple(float(np.median(channels[k][pit_stop]) * 1000.0) for k in shock_keys)
            if all(np.isfinite(v) for v in vals):
                return vals  # type: ignore[return-value]

    chassis = (ibt.car_setup or {}).get("Chassis") or {}
    if isinstance(chassis, dict):
        corner_names = ("LeftFront", "RightFront", "LeftRear", "RightRear")
        parsed: list[float] = []
        for cname in corner_names:
            cdict = chassis.get(cname) or {}
            if not isinstance(cdict, dict):
                break
            val = parse_numeric(cdict.get("ShockDefl"))
            if val is None or not np.isfinite(val):
                break
            parsed.append(float(val))
        if len(parsed) == 4:
            return (parsed[0], parsed[1], parsed[2], parsed[3])

    return None


def extract_and_filter_laps(
    ibt: ParsedIBT,
    setup: CanonicalGT3Setup | None = None,
    priors: CarPhysicalPriors | None = None,
    min_lap_seconds: float = 20.0,
) -> list[ExtractedLap]:
    """Split a ParsedIBT recording into laps, evaluate cleanliness, and build 1,000-bin profiles."""
    channels = ibt.channels
    if "Lap" not in channels or ibt.record_count == 0:
        return []

    lap_arr = channels["Lap"].astype(np.int64)
    tick_rate = ibt.tick_rate if ibt.tick_rate > 0 else 60
    grid = np.linspace(0.0, 0.999, PROFILE_BIN_COUNT)
    static_shock_defl = _resolve_static_shock_defl_mm(ibt)

    unique_laps = sorted(int(x) for x in np.unique(lap_arr) if int(x) > 0)
    results: list[ExtractedLap] = []

    for lap_num in unique_laps:
        mask = lap_arr == lap_num
        row_count = int(np.sum(mask))
        if row_count == 0:
            continue

        if "SessionTime" in channels:
            t_arr = channels["SessionTime"][mask]
            duration_sec = float(max(row_count / tick_rate, float(t_arr[-1] - t_arr[0]) + (1.0 / tick_rate)))
            # Prefer exact timing difference if consecutive ticks align
            span = float(t_arr[-1] - t_arr[0])
            if span > 0:
                duration_sec = round(span + (1.0 / tick_rate), 3)
            else:
                duration_sec = round(row_count / tick_rate, 3)
        else:
            duration_sec = round(row_count / tick_rate, 3)

        dist_pct = channels["LapDistPct"][mask] if "LapDistPct" in channels else np.linspace(0.0, 1.0, row_count)
        min_pct = float(np.min(dist_pct))
        max_pct = float(np.max(dist_pct))

        pit_arr = channels["OnPitRoad"][mask] if "OnPitRoad" in channels else np.zeros(row_count, dtype=np.int64)
        pit_samples = int(np.sum(pit_arr > 0))

        speed = channels["Speed"][mask] if "Speed" in channels else np.zeros(row_count, dtype=np.float64)
        min_speed = float(np.min(speed))
        max_speed = float(np.max(speed))

        exclusion_reason: str | None = None
        if pit_samples > 0:
            exclusion_reason = "Out-lap or in-lap (pit road detected)"
        elif min_pct > 0.03 or max_pct < 0.97:
            exclusion_reason = f"Incomplete lap distance coverage ({min_pct * 100:.1f}%–{max_pct * 100:.1f}%)"
        elif row_count < int(tick_rate * min_lap_seconds):
            exclusion_reason = f"Too short ({duration_sec:.1f}s < {min_lap_seconds:.0f}s minimum)"
        elif min_speed < 8.0:
            exclusion_reason = f"Possible stop, spin, or off-track (min speed {min_speed:.1f} m/s)"

        is_clean = exclusion_reason is None

        fuel_start: float | None = None
        fuel_end: float | None = None
        fuel_avg: float | None = None
        if "FuelLevel" in channels:
            fuel = channels["FuelLevel"][mask]
            fuel_start = _opt_round(float(fuel[0]), 3)
            fuel_end = _opt_round(float(fuel[-1]), 3)
            fuel_avg = _opt_round(float(np.mean(fuel)), 3)

        live_bias: float | None = None
        if "dcBrakeBias" in channels:
            bias_vals = channels["dcBrakeBias"][mask]
            valid_bias = bias_vals[bias_vals > 0]
            if valid_bias.size > 0:
                live_bias = round(float(np.median(valid_bias)), 2)

        rh, rh_source = _extract_corner_ride_heights_mm(channels, mask, setup, priors)

        if rh_source != "unavailable":
            hs_mask = speed >= 65.0
            if int(np.sum(hs_mask)) < 20 and speed.size > 0:
                threshold = float(np.percentile(speed, 80))
                hs_mask = speed >= threshold

            hs_avg_lf = _opt_round(float(np.mean(rh["lf"][hs_mask]))) if np.any(hs_mask) else None
            hs_avg_rf = _opt_round(float(np.mean(rh["rf"][hs_mask]))) if np.any(hs_mask) else None
            hs_avg_lr = _opt_round(float(np.mean(rh["lr"][hs_mask]))) if np.any(hs_mask) else None
            hs_avg_rr = _opt_round(float(np.mean(rh["rr"][hs_mask]))) if np.any(hs_mask) else None
            hs_avg_cfsr = _opt_round(float(np.mean(rh["cfsr"][hs_mask]))) if np.any(hs_mask) else None

            min_lf = _opt_round(float(np.min(rh["lf"])))
            min_rf = _opt_round(float(np.min(rh["rf"])))
            min_lr = _opt_round(float(np.min(rh["lr"])))
            min_rr = _opt_round(float(np.min(rh["rr"])))
            min_cfsr = _opt_round(float(np.min(rh["cfsr"])))

            min_corner = np.minimum(np.minimum(rh["lf"], rh["rf"]), np.minimum(rh["lr"], rh["rr"]))
            bottoming_pct = round(float(np.mean(min_corner <= 0.0) * 100.0), 3)
        else:
            hs_avg_lf = hs_avg_rf = hs_avg_lr = hs_avg_rr = hs_avg_cfsr = None
            min_lf = min_rf = min_lr = min_rr = min_cfsr = None
            bottoming_pct = None

        zeros = np.zeros(row_count, dtype=np.float64)
        elapsed_series = (
            _resample_series(
                dist_pct,
                channels["SessionTime"][mask] - channels["SessionTime"][mask][0],
                grid,
            )
            if "SessionTime" in channels and row_count > 0
            else [round(float(v * duration_sec), 4) for v in grid]
        )
        binned_profile: dict[str, list[float]] = {
            "lap_dist_pct": [round(float(v), 4) for v in grid],
            "elapsed_sec": elapsed_series,
            "speed_mps": _resample_series(dist_pct, speed, grid),
            "lf_rh_mm": _resample_series(dist_pct, rh["lf"], grid),
            "rf_rh_mm": _resample_series(dist_pct, rh["rf"], grid),
            "lr_rh_mm": _resample_series(dist_pct, rh["lr"], grid),
            "rr_rh_mm": _resample_series(dist_pct, rh["rr"], grid),
            "cfsr_rh_mm": _resample_series(dist_pct, rh["cfsr"], grid),
            "steer_rad": _resample_series(dist_pct, channels.get("SteeringWheelAngle", zeros)[mask] if "SteeringWheelAngle" in channels else zeros, grid),
            "yaw_rate_rad_s": _resample_series(dist_pct, channels.get("YawRate", zeros)[mask] if "YawRate" in channels else zeros, grid),
            "lat_accel_mps2": _resample_series(dist_pct, channels.get("LatAccel", zeros)[mask] if "LatAccel" in channels else zeros, grid),
            "long_accel_mps2": _resample_series(dist_pct, channels.get("LongAccel", zeros)[mask] if "LongAccel" in channels else zeros, grid),
            "throttle": _resample_series(dist_pct, channels.get("Throttle", zeros)[mask] if "Throttle" in channels else zeros, grid),
            "brake": _resample_series(dist_pct, channels.get("Brake", zeros)[mask] if "Brake" in channels else zeros, grid),
            "brake_abs": _resample_series(dist_pct, channels.get("BrakeABSactive", zeros)[mask].astype(np.float64) if "BrakeABSactive" in channels else zeros, grid),
        }
        if static_shock_defl is not None and all(
            k in channels and _has_signal(channels[k][mask])
            for k in ("LFshockDefl", "RFshockDefl", "LRshockDefl", "RRshockDefl")
        ):
            lf_s0, rf_s0, lr_s0, rr_s0 = static_shock_defl
            binned_profile["lf_shock_comp_mm"] = _resample_series(
                dist_pct, channels["LFshockDefl"][mask] * 1000.0 - lf_s0, grid
            )
            binned_profile["rf_shock_comp_mm"] = _resample_series(
                dist_pct, channels["RFshockDefl"][mask] * 1000.0 - rf_s0, grid
            )
            binned_profile["lr_shock_comp_mm"] = _resample_series(
                dist_pct, channels["LRshockDefl"][mask] * 1000.0 - lr_s0, grid
            )
            binned_profile["rr_shock_comp_mm"] = _resample_series(
                dist_pct, channels["RRshockDefl"][mask] * 1000.0 - rr_s0, grid
            )

        summary = LapSummary(
            lap_number=lap_num,
            row_count=row_count,
            duration_sec=duration_sec,
            is_clean=is_clean,
            exclusion_reason=exclusion_reason,
            min_dist_pct=round(min_pct, 4),
            max_dist_pct=round(max_pct, 4),
            pit_samples=pit_samples,
            fuel_start_l=fuel_start,
            fuel_end_l=fuel_end,
            fuel_avg_l=fuel_avg,
            min_speed_mps=round(min_speed, 2),
            max_speed_mps=round(max_speed, 2),
            live_brake_bias_pct=live_bias,
            ride_height_source=rh_source,
            hs_avg_lf_mm=hs_avg_lf,
            hs_avg_rf_mm=hs_avg_rf,
            hs_avg_lr_mm=hs_avg_lr,
            hs_avg_rr_mm=hs_avg_rr,
            hs_avg_cfsr_mm=hs_avg_cfsr,
            min_lf_mm=min_lf,
            min_rf_mm=min_rf,
            min_lr_mm=min_lr,
            min_rr_mm=min_rr,
            min_cfsr_mm=min_cfsr,
            bottoming_pct=bottoming_pct,
        )
        results.append(ExtractedLap(summary=summary, binned_profile=binned_profile))

    return results
