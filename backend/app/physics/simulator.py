"""Simulation orchestrator combining Module A, Module B, Garage Change Sheet & Race Engineer Summary."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel

from app.cars.base import CanonicalGT3Setup, CarProfileAdapter
from app.physics.aero_forces import (
    WeatherInput,
    WeatherOverride,
    apply_weather_override,
    compute_lap_wind_vectors,
    simulate_aero_forces_and_speed,
)
from app.physics.aero_platform import (
    AeroPlatformResult,
    CalibrationMultipliers,
    simulate_aero_platform,
)
from app.physics.corners import analyze_corners
from app.physics.mechanical_balance import (
    MechanicalBalanceResult,
    classify_feel_strength,
    compute_front_lltd,
    simulate_mechanical_balance,
)
from app.physics.nextgen_chassis import predict_collar_delta_effects


class GarageChangeItem(BaseModel):
    """Actionable single-knob instruction for the iRacing garage."""

    key: str
    label: str
    category: str
    unit: str
    from_value: float
    to_value: float
    delta_value: float
    delta_clicks: float | None = None
    instruction: str
    plain_english_effect: str
    beginner_tip: str
    tech_status: Literal["verified_from_your_data", "check_tech_in_garage", "likely_fails_tech"]


class GarageChangeSheet(BaseModel):
    """Exact iRacing garage changes and tech-inspection reminders."""

    changes: list[GarageChangeItem]
    tech_reminders: list[str]


def apply_setup_changes(
    base_setup: CanonicalGT3Setup,
    adapter: CarProfileAdapter,
    target_values: dict[str, float] | None = None,
    click_deltas: dict[str, float] | None = None,
    collar_jacobian: dict[str, list[float]] | None = None,
) -> CanonicalGT3Setup:
    """Create a modified CanonicalGT3Setup from explicit target values and/or click deltas."""
    updated = base_setup.model_copy(deep=True)
    specs_by_key = {spec.key: spec for spec in adapter.parameter_specs()}

    if click_deltas:
        for key, clicks in click_deltas.items():
            if key not in specs_by_key:
                continue
            cur = getattr(updated, key, None)
            if cur is None:
                continue
            spec = specs_by_key[key]
            setattr(updated, key, round(float(cur) + float(clicks) * spec.step, 3))

    if target_values:
        for key, val in target_values.items():
            if key not in specs_by_key or val is None:
                continue
            setattr(updated, key, round(float(val), 3))

    collar_keys = ("lf_collar_mm", "rf_collar_mm", "lr_collar_mm", "rr_collar_mm")
    collar_deltas = {
        k: round(float(getattr(updated, k) or 0.0) - float(getattr(base_setup, k) or 0.0), 3)
        for k in collar_keys
        if getattr(updated, k) is not None and getattr(base_setup, k) is not None
    }
    has_collar_change = any(abs(v) > 1e-6 for v in collar_deltas.values())

    if adapter.priors.discipline == "nascar_nextgen" and has_collar_change:
        coupled = predict_collar_delta_effects(base_setup, collar_deltas, jacobian=collar_jacobian)
        updated.lf_rh_mm = coupled["lf_rh_mm"]
        updated.rf_rh_mm = coupled["rf_rh_mm"]
        updated.lr_rh_mm = coupled["lr_rh_mm"]
        updated.rr_rh_mm = coupled["rr_rh_mm"]
        updated.front_rh_mm = coupled["front_rh_mm"]
        updated.rear_rh_mm = coupled["rear_rh_mm"]
        updated.center_splitter_rh_mm = coupled["front_rh_mm"]
        updated.cross_weight_pct = coupled["cross_weight_pct"]
    else:
        # Synchronize corner ride heights & static rake when axle ride heights move (GT3 / direct RH mode)
        d_front_rh = updated.front_rh_mm - base_setup.front_rh_mm
        d_rear_rh = updated.rear_rh_mm - base_setup.rear_rh_mm
        if abs(d_front_rh) > 1e-6:
            updated.lf_rh_mm = round(base_setup.lf_rh_mm + d_front_rh, 2)
            updated.rf_rh_mm = round(base_setup.rf_rh_mm + d_front_rh, 2)
            if updated.center_splitter_rh_mm is not None:
                updated.center_splitter_rh_mm = round(updated.center_splitter_rh_mm + d_front_rh, 2)
        if abs(d_rear_rh) > 1e-6:
            updated.lr_rh_mm = round(base_setup.lr_rh_mm + d_rear_rh, 2)
            updated.rr_rh_mm = round(base_setup.rr_rh_mm + d_rear_rh, 2)

    updated.static_rake_mm = round(updated.rear_rh_mm - updated.front_rh_mm, 2)
    if updated.lf_spring_n_mm is not None and updated.rf_spring_n_mm is not None:
        updated.front_spring_n_mm = round((updated.lf_spring_n_mm + updated.rf_spring_n_mm) / 2.0, 2)
    if updated.lr_spring_n_mm is not None and updated.rr_spring_n_mm is not None:
        updated.rear_spring_n_mm = round((updated.lr_spring_n_mm + updated.rr_spring_n_mm) / 2.0, 2)
    return updated


def _evaluate_tech_status(
    key: str,
    to_value: float,
    min_legal_rh_mm: float,
    observed_bounds: dict[str, dict[str, Any]] | None,
) -> Literal["verified_from_your_data", "check_tech_in_garage", "likely_fails_tech"]:
    if key in ("front_rh_mm", "rear_rh_mm") and to_value < min_legal_rh_mm:
        return "likely_fails_tech"
    if observed_bounds and key in observed_bounds:
        lo = observed_bounds[key]["min_observed"]
        hi = observed_bounds[key]["max_observed"]
        if lo - 1e-6 <= to_value <= hi + 1e-6:
            return "verified_from_your_data"
    return "check_tech_in_garage"


def build_garage_change_sheet(
    base_setup: CanonicalGT3Setup,
    target_setup: CanonicalGT3Setup,
    adapter: CarProfileAdapter,
    observed_bounds: dict[str, dict[str, Any]] | None = None,
) -> GarageChangeSheet:
    """Build exact Garage Change Sheet + iRacing tech reminders for only modified parameters."""
    diffs = adapter.diff_setups(base_setup, target_setup)
    changes: list[GarageChangeItem] = []

    for diff in diffs:
        clicks_str = ""
        if diff.delta_clicks is not None:
            sign_c = "+" if diff.delta_clicks > 0 else ""
            if abs(diff.delta_clicks - round(diff.delta_clicks)) < 0.05:
                clicks_str = f" ({sign_c}{int(round(diff.delta_clicks))} clicks)"
            else:
                clicks_str = f" ({sign_c}{diff.delta_clicks:g} clicks)"

        instruction = (
            f"{diff.label}: {diff.baseline_value:g} -> {diff.modified_value:g} {diff.unit}{clicks_str}"
        )
        changes.append(
            GarageChangeItem(
                key=diff.key,
                label=diff.label,
                category=diff.category,
                unit=diff.unit,
                from_value=diff.baseline_value,
                to_value=diff.modified_value,
                delta_value=diff.delta_value,
                delta_clicks=diff.delta_clicks,
                instruction=instruction,
                plain_english_effect=diff.plain_english_effect,
                beginner_tip=diff.beginner_tip,
                tech_status=_evaluate_tech_status(
                    diff.key,
                    diff.modified_value,
                    adapter.priors.min_legal_static_rh_mm,
                    observed_bounds,
                ),
            )
        )

    reminders: list[str] = []
    min_rh = adapter.priors.min_legal_static_rh_mm
    is_nextgen = adapter.priors.discipline == "nascar_nextgen"
    collar_changed = any(c.key.endswith("_collar_mm") for c in changes)
    if is_nextgen and collar_changed:
        cw_str = f"{target_setup.cross_weight_pct:.1f}%" if target_setup.cross_weight_pct is not None else "—"
        reminders.append(
            f"Predicted static outputs after perch clicks: LF {target_setup.lf_rh_mm:.1f} mm, "
            f"RF {target_setup.rf_rh_mm:.1f} mm, RR {target_setup.rr_rh_mm:.1f} mm | "
            f"Cross Weight {cw_str} (confirm exact garage numbers in iRacing)."
        )
    if target_setup.lf_rh_mm < min_rh or target_setup.rf_rh_mm < min_rh or target_setup.rr_rh_mm < min_rh:
        reminders.append(
            f"Tech warning: predicted corner static ride height below {min_rh:.1f} mm may fail iRacing tech inspection."
        )
    spring_changed = (
        abs(target_setup.front_spring_n_mm - base_setup.front_spring_n_mm) > 1e-6
        or abs(target_setup.rear_spring_n_mm - base_setup.rear_spring_n_mm) > 1e-6
        or (target_setup.lf_spring_n_mm != base_setup.lf_spring_n_mm)
        or (target_setup.rf_spring_n_mm != base_setup.rf_spring_n_mm)
        or (target_setup.lr_spring_n_mm != base_setup.lr_spring_n_mm)
        or (target_setup.rr_spring_n_mm != base_setup.rr_spring_n_mm)
    )
    if spring_changed:
        perch_name = "Shock Collar Offset" if adapter.priors.discipline == "nascar_nextgen" else "Spring Perch Offset"
        reminders.append(
            f"Spring rate changed: re-check {perch_name} in the iRacing garage so static ride height and cross weight stay on target."
        )
    if (
        base_setup.cross_weight_pct is not None
        and target_setup.cross_weight_pct is not None
        and abs(target_setup.cross_weight_pct - base_setup.cross_weight_pct) > 1e-6
    ):
        reminders.append(
            "Cross Weight (Wedge) changed: adjust LR/RR or RF/LF Shock Collar Offsets symmetrically so diagonal % hits target without upsetting ride heights."
        )
    if abs(target_setup.effective_brake_bias_pct - base_setup.effective_brake_bias_pct) > 1e-6:
        reminders.append(
            "Brake bias changed: you can adjust this in the garage OR click it live on the steering wheel (dcBrakeBias)."
        )
    if any(c.tech_status == "check_tech_in_garage" for c in changes):
        reminders.append(
            "One or more target values haven't been seen in your imported .ibt files yet—confirm the slider allows that value in iRacing's garage."
        )

    return GarageChangeSheet(changes=changes, tech_reminders=reminders)


def build_race_engineer_summary(
    aero: AeroPlatformResult,
    balance: MechanicalBalanceResult,
    sheet: GarageChangeSheet,
    calibration_badge: str,
) -> list[str]:
    """Generate concise plain-English Race Engineer bullets summarizing predicted car behavior."""
    if not sheet.changes:
        return [
            f"No setup changes applied ({calibration_badge}). All traces match your real logged lap."
        ]

    bullets: list[str] = [f"Confidence mode: {calibration_badge}."]

    # High-speed ride height & aero balance summary
    d_hs_front = round(
        0.5 * ((aero.hs_avg_lf_sim_mm - aero.hs_avg_lf_base_mm) + (aero.hs_avg_rf_sim_mm - aero.hs_avg_rf_base_mm)),
        2,
    )
    d_hs_rear = round(
        0.5 * ((aero.hs_avg_lr_sim_mm - aero.hs_avg_lr_base_mm) + (aero.hs_avg_rr_sim_mm - aero.hs_avg_rr_base_mm)),
        2,
    )
    if abs(d_hs_front) >= 0.1 or abs(d_hs_rear) >= 0.1 or abs(aero.hs_d_aero_bal_pct) >= 0.05:
        aero_dir = "forward (more high-speed rotation)" if aero.hs_d_aero_bal_pct > 0.05 else (
            "rearward (more high-speed stability)" if aero.hs_d_aero_bal_pct < -0.05 else "neutral"
        )
        bullets.append(
            f"Aero Platform: High-speed front RH changes {d_hs_front:+.2f} mm, rear RH changes {d_hs_rear:+.2f} mm; "
            f"aero balance shifts {aero.hs_d_aero_bal_pct:+.2f}% ({aero_dir})."
        )

    # Bottoming / splitter clearance summary
    if aero.bottoming_pct_base > 0 or aero.bottoming_pct_sim > 0:
        bullets.append(
            f"Ground Clearance: Floor bottoming changes from {aero.bottoming_pct_base:.2f}% to {aero.bottoming_pct_sim:.2f}% "
            f"(min RR {aero.min_rr_base_mm:.2f} -> {aero.min_rr_sim_mm:.2f} mm, min splitter {aero.min_cfsr_base_mm:.2f} -> {aero.min_cfsr_sim_mm:.2f} mm)."
        )
    else:
        bullets.append(
            f"Ground Clearance: Clean (0.0% floor contact). Minimum front splitter clearance moves "
            f"{aero.min_cfsr_base_mm:.2f} -> {aero.min_cfsr_sim_mm:.2f} mm."
        )

    # Corner-phase mechanical balance summary
    entry = balance.phases["entry"]
    mid = balance.phases["mid"]
    ex = balance.phases["exit"]
    bullets.append(
        f"Corner Balance: Entry {entry.delta_us_deg:+.3f}° ({entry.shift_label}), "
        f"Mid-Corner {mid.delta_us_deg:+.3f}° ({mid.shift_label}), "
        f"Exit {ex.delta_us_deg:+.3f}° ({ex.shift_label})."
    )

    return bullets


def build_overall_verdict(
    aero: AeroPlatformResult,
    balance: MechanicalBalanceResult,
    sheet: GarageChangeSheet,
) -> str:
    """Create a single driver-friendly headline summarizing how the setup changes will feel."""
    if not sheet.changes:
        return "No setup changes applied yet — click + or − on any knob on the left to preview how the car will feel."

    entry = balance.phases["entry"]
    mid = balance.phases["mid"]
    ex = balance.phases["exit"]
    high_spd = balance.phases["high_speed"]
    low_spd = balance.phases["low_speed"]

    # Pick strongest balance signal across phases
    strongest = max((entry, mid, ex, high_spd, low_spd), key=lambda p: abs(p.delta_us_deg))
    strength = classify_feel_strength(strongest.delta_us_deg)

    if strength == "Unchanged":
        bal_phrase = "Minimal balance change across corners"
    else:
        dir_text = "Oversteer (more rotation)" if strongest.delta_us_deg < 0 else "Understeer (more stability)"
        affected: list[str] = []
        if abs(entry.delta_us_deg) >= 0.05:
            affected.append("entry")
        if abs(mid.delta_us_deg) >= 0.05:
            affected.append("mid-corner")
        if abs(ex.delta_us_deg) >= 0.05:
            affected.append("exit")
        if len(affected) > 1:
            where = ", ".join(affected[:-1]) + f" & {affected[-1]}"
        elif affected:
            where = affected[0]
        else:
            where = "fast corners"
        strength_phrase = "Big shift" if strength == "Big Shift" else f"{strength} shift"
        bal_phrase = f"{strength_phrase} toward {dir_text} on {where}"

    d_hs_rear = 0.5 * ((aero.hs_avg_lr_sim_mm - aero.hs_avg_lr_base_mm) + (aero.hs_avg_rr_sim_mm - aero.hs_avg_rr_base_mm))
    d_hs_front = 0.5 * ((aero.hs_avg_lf_sim_mm - aero.hs_avg_lf_base_mm) + (aero.hs_avg_rf_sim_mm - aero.hs_avg_rf_base_mm))

    platform_bits: list[str] = []
    if aero.bottoming_pct_base > 0.0 and aero.bottoming_pct_sim == 0.0:
        platform_bits.append("curing floor bottoming")
    elif aero.bottoming_pct_sim > aero.bottoming_pct_base + 0.05:
        platform_bits.append(f"increasing floor contact ({aero.bottoming_pct_sim:.1f}%)")
    if abs(d_hs_rear) >= 0.35:
        platform_bits.append(f"shifting high-speed rear RH {d_hs_rear:+.2f} mm")
    if abs(d_hs_front) >= 0.35:
        platform_bits.append(f"front RH {d_hs_front:+.2f} mm")

    if platform_bits:
        if len(platform_bits) > 1:
            plat_str = ", ".join(platform_bits[:-1]) + f" and {platform_bits[-1]}"
        else:
            plat_str = platform_bits[0]
        return f"{bal_phrase}, while {plat_str}."
    return f"{bal_phrase}."


def run_simulation(
    profile: dict[str, list[float]],
    base_setup: CanonicalGT3Setup,
    target_setup: CanonicalGT3Setup,
    adapter: CarProfileAdapter,
    calibration_info: dict[str, Any] | None = None,
    observed_bounds: dict[str, dict[str, Any]] | None = None,
    base_weather: WeatherInput | None = None,
    weather_override: WeatherOverride | None = None,
) -> dict[str, Any]:
    """Run complete Module A + Module B perturbation simulation over a 1,000-point lap profile."""
    cal_info = calibration_info or {
        "status": "uncalibrated",
        "badge": "Physics Estimate (Uncalibrated)",
        "multipliers": {},
    }
    multipliers = CalibrationMultipliers.from_dict_clamped(cal_info.get("multipliers"))
    resolved_base_weather = base_weather or WeatherInput()
    resolved_sim_weather = apply_weather_override(resolved_base_weather, weather_override)
    sim_headwind, _, _ = compute_lap_wind_vectors(profile, resolved_sim_weather)

    lltd_base = compute_front_lltd(base_setup, adapter.priors)
    lltd_target = compute_front_lltd(target_setup, adapter.priors)

    aero = simulate_aero_platform(
        profile=profile,
        base_setup=base_setup,
        target_setup=target_setup,
        priors=adapter.priors,
        multipliers=multipliers,
        lltd_base=lltd_base,
        lltd_target=lltd_target,
        air_density_kg_m3=resolved_sim_weather.air_density_kg_m3,
        headwind_mps=sim_headwind,
    )
    balance = simulate_mechanical_balance(
        profile=profile,
        base_setup=base_setup,
        target_setup=target_setup,
        aero_result=aero,
        priors=adapter.priors,
        multipliers=multipliers,
    )
    hs_d_front = 0.5 * ((aero.hs_avg_lf_sim_mm - aero.hs_avg_lf_base_mm) + (aero.hs_avg_rf_sim_mm - aero.hs_avg_rf_base_mm))
    hs_d_rear = 0.5 * ((aero.hs_avg_lr_sim_mm - aero.hs_avg_lr_base_mm) + (aero.hs_avg_rr_sim_mm - aero.hs_avg_rr_base_mm))
    hs_d_rake_mm = hs_d_rear - hs_d_front

    aero_forces = simulate_aero_forces_and_speed(
        profile=profile,
        base_setup=base_setup,
        target_setup=target_setup,
        priors=adapter.priors,
        multipliers=multipliers,
        base_weather=resolved_base_weather,
        sim_weather=resolved_sim_weather,
        hs_d_rake_mm=hs_d_rake_mm,
        bottoming_pct_sim=aero.bottoming_pct_sim,
        splitter_stall_pct_sim=aero.splitter_stall_pct_sim,
    )
    sheet = build_garage_change_sheet(base_setup, target_setup, adapter, observed_bounds=observed_bounds)
    badge = str(cal_info.get("badge") or "Physics Estimate (Uncalibrated)")
    summary = build_race_engineer_summary(aero, balance, sheet, badge)
    overall_verdict = build_overall_verdict(aero, balance, sheet)
    corners = analyze_corners(profile, aero, balance)

    return {
        "calibration": {
            "status": cal_info.get("status", "uncalibrated"),
            "badge": badge,
            "multipliers": multipliers.model_dump(),
            "sample_pair_count": cal_info.get("sample_pair_count", 0),
            "ride_height_rmse_mm": cal_info.get("ride_height_rmse_mm"),
            "balance_rmse_deg": cal_info.get("balance_rmse_deg"),
        },
        "overall_verdict": overall_verdict,
        "baseline_setup": base_setup.model_dump(),
        "target_setup": target_setup.model_dump(),
        "race_engineer_summary": summary,
        "garage_change_sheet": sheet.model_dump(),
        "corners": [c.model_dump() for c in corners],
        "aero_forces": aero_forces,
        "aero_summary": {
            k: v
            for k, v in aero.model_dump().items()
            if not isinstance(v, list) or k in ("bottoming_zones_sim", "splitter_zones_sim")
        },
        "balance_summary": {
            "lltd_front_base": balance.lltd_front_base,
            "lltd_front_sim": balance.lltd_front_sim,
            "d_lltd_front": balance.d_lltd_front,
            "phases": {k: v.model_dump() for k, v in balance.phases.items()},
        },
        "traces": {
            "lap_dist_pct": profile["lap_dist_pct"],
            "speed_mps": profile["speed_mps"],
            "phase_labels": balance.phase_labels,
            "lf_rh_base_mm": aero.lf_rh_base_mm,
            "rf_rh_base_mm": aero.rf_rh_base_mm,
            "lr_rh_base_mm": aero.lr_rh_base_mm,
            "rr_rh_base_mm": aero.rr_rh_base_mm,
            "cfsr_rh_base_mm": aero.cfsr_rh_base_mm,
            "lf_rh_sim_mm": aero.lf_rh_sim_mm,
            "rf_rh_sim_mm": aero.rf_rh_sim_mm,
            "lr_rh_sim_mm": aero.lr_rh_sim_mm,
            "rr_rh_sim_mm": aero.rr_rh_sim_mm,
            "cfsr_rh_sim_mm": aero.cfsr_rh_sim_mm,
            "rake_base_mm": aero.rake_base_mm,
            "rake_sim_mm": aero.rake_sim_mm,
            "d_aero_bal_pct": aero.d_aero_bal_pct,
            "us_base_deg": balance.us_base_deg,
            "us_sim_deg": balance.us_sim_deg,
            "d_us_deg": balance.d_us_deg,
        },
    }
