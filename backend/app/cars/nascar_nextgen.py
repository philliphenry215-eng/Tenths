"""Car Profile Adapters for iRacing NASCAR Cup Series Next Gen (Chevy, Ford, Toyota — identical scan)."""

from __future__ import annotations

import re
from typing import Any

from .base import (
    CanonicalGT3Setup,
    CarPhysicalPriors,
    CarProfileAdapter,
    SetupParameterSpec,
    parse_numeric,
)

_ARB_ARM_RE = re.compile(r"P(\d+)", re.IGNORECASE)

# All 3 NASCAR Cup Series Next Gen cars share the exact same iRacing scan,
# chassis geometry, motion ratios, weight distribution, and LR rub-block sensor offset.
_NEXTGEN_PRIORS = CarPhysicalPriors(
    mass_kg=1644.0,  # ~3,625 lbs with driver & fuel (~16,126 N corner weights observed)
    front_weight_dist=0.505,
    wheelbase_m=2.794,  # 110.0 in
    front_track_m=1.562,
    rear_track_m=1.562,
    steering_ratio=14.0,
    front_motion_ratio=0.65,
    rear_motion_ratio=0.68,
    critical_splitter_rh_mm=1.5,
    cg_height_m=0.48,
    wing_cl_a_rear_per_deg=0.0,
    wing_aero_bal_per_deg=0.0,
    wing_cd_a_per_deg=0.0,
    rake_aero_bal_per_mm=0.22,
    rake_cl_a_front_per_mm=0.0055,
    rake_cd_a_per_mm=0.0018,
    ref_wing_deg=0.0,
    front_bump_stiffness_n_mm=0.0,
    rear_bump_stiffness_n_mm=0.0,
    front_arb_base_roll_nm_deg=420.0,
    rear_arb_base_roll_nm_deg=280.0,
    min_legal_static_rh_mm=12.7,
    base_cl_a_front_m2=0.42,
    base_cl_a_rear_m2=0.58,
    base_cd_a_m2=0.84,
    engine_power_kw=500.0,  # ~670 hp intermediate/oval package
    rolling_resistance_coeff=0.015,
    discipline="nascar_nextgen",
    lr_rh_sensor_offset_mm=-12.7,  # Subtract 0.500" missing LR rub block to match MoTeC / real-world height
    has_adjustable_wing=False,
    has_bump_rubber_gap=False,
)

_CORNER_SHOCK_META: tuple[tuple[str, str], ...] = (
    ("lf", "Left Front"),
    ("rf", "Right Front"),
    ("lr", "Left Rear"),
    ("rr", "Right Rear"),
)

_SHOCK_CHANNEL_DEFS: tuple[tuple[str, str, str, str, str, str], ...] = (
    (
        "ls_comp",
        "LS Comp",
        "Controls low-speed (< 1.5 in/s) shock resistance during cornering roll, braking dive, or throttle squat.",
        "Stiffens low-speed compression (+1 click) — transfers load to this tire faster during driver input transitions.",
        "Softens low-speed compression (-1 click) — lets the corner absorb load gently into the spring first.",
        "Per iRacing Shock Guide, LS Comp governs weight transfer speed during braking, throttle, and steering.",
    ),
    (
        "hs_comp",
        "HS Comp",
        "Controls high-speed (> 1.5 in/s) shock resistance over track bumps, seams, and transitions.",
        "Stiffens high-speed compression (+1 click) — holds the chassis higher over bumps and prevents bottoming impacts.",
        "Softens high-speed compression (-1 click) — lets the tire stay planted over small ripples (lower load variation).",
        "Smooth tracks reward lower HS Comp for aero stability; bumpy tracks need higher HS Comp to prevent slamming.",
    ),
    (
        "hs_comp_slope",
        "HS Comp Slope",
        "Shapes the high-speed compression curve from Digressive (1 = smooth/flat) to Linear (10 = stiffens over big bumps).",
        "Moves toward Linear (+1 click) — builds more damping force against big bumps and track transitions.",
        "Moves toward Digressive (-1 click) — blows off sharp high-speed bumps on smooth tracks like Pocono or COTA.",
        "Set HS Comp Slope first to match track smoothness (1-4 smooth, 6-10 bumpy), then fine-tune HS clicks.",
    ),
    (
        "ls_reb",
        "LS Rebound",
        "Controls how slowly the shock extends (< 1.5 in/s) when weight transfers off this corner.",
        "Slows low-speed extension (+1 click) — loads adjacent tires on weight transfer and holds the body tied down at speed.",
        "Frees up low-speed extension (-1 click) — lets the corner recover height faster instead of packing down.",
        "On Superspeedways, high front rebound helps tie the nose down at 180+ mph, though over-damping increases load variation.",
    ),
    (
        "hs_reb",
        "HS Rebound",
        "Controls high-speed (> 1.5 in/s) shock extension immediately after hitting a bump.",
        "Slows high-speed extension (+1 click) — keeps the corner from springing back violently after a bump.",
        "Frees up high-speed extension (-1 click) — prevents the shock from packing down ('locked down') over rapid bumps.",
        "Keep HS Rebound fairly balanced with HS Compression to minimize tire contact-patch load variation.",
    ),
    (
        "hs_reb_slope",
        "HS Reb Slope",
        "Shapes high-speed rebound from Digressive (1 = blows off bump spikes) to Linear (10 = stiffer extension force).",
        "Moves high-speed rebound toward Linear (+1 click) — adds extension control over big transitions and dips.",
        "Moves high-speed rebound toward Digressive (-1 click) — lets the tire track ripples cleanly without kicking the body.",
        "Usually roughed out near HS Comp Slope first, then fine-tuned from your Shock Histogram.",
    ),
)


def _build_nextgen_shock_specs() -> tuple[SetupParameterSpec, ...]:
    specs: list[SetupParameterSpec] = []
    for c_key, c_label in _CORNER_SHOCK_META:
        for s_key, s_label, plain, plus_fx, minus_fx, tip in _SHOCK_CHANNEL_DEFS:
            specs.append(
                SetupParameterSpec(
                    key=f"{c_key}_{s_key}",
                    label=f"{c_label} {s_label}",
                    category="Shocks & Dampers",
                    unit="clicks",
                    step=1.0,
                    min_val=1.0,
                    max_val=10.0,
                    bounds_verified=True,
                    plain_english=plain,
                    plus_effect=plus_fx,
                    minus_effect=minus_fx,
                    beginner_tip=tip,
                )
            )
    return tuple(specs)


_NEXTGEN_SPECS: tuple[SetupParameterSpec, ...] = (
    SetupParameterSpec(
        key="lf_collar_mm",
        label="LF Shock Collar Offset",
        category="Aero Platform",
        unit="mm",
        step=1.0,
        min_val=50.0,
        max_val=175.0,
        bounds_verified=False,
        plain_english=(
            "Real Next Gen garage spring perch on Left Front. Ride heights & Cross Weight are read-only outputs of your 4 perches."
        ),
        plus_effect="Raises LF Shock Collar (+1 mm) — DROPS LF static ride height ~0.46 mm / RF ~0.41 mm and ADDS Cross Weight (~+0.65% to +0.85%).",
        minus_effect="Lowers LF Shock Collar (-1 mm) — RAISES LF static ride height ~0.46 mm / RF ~0.41 mm and TAKES OUT Cross Weight (~-0.65% to -0.85%).",
        beginner_tip="Remember: higher Shock Collar Offset number moves the perch DOWN the body, which LOWERS static ride height.",
    ),
    SetupParameterSpec(
        key="rf_collar_mm",
        label="RF Shock Collar Offset",
        category="Aero Platform",
        unit="mm",
        step=1.0,
        min_val=50.0,
        max_val=175.0,
        bounds_verified=False,
        plain_english=(
            "Real Next Gen garage spring perch on Right Front. Controls nose aero clearance and diagonal wedge."
        ),
        plus_effect="Raises RF Shock Collar (+1 mm) — DROPS RF static ride height ~0.66 mm / LF ~0.48 mm and TAKES OUT Cross Weight (~-0.68% to -0.85%).",
        minus_effect="Lowers RF Shock Collar (-1 mm) — RAISES RF static ride height ~0.66 mm / LF ~0.48 mm and ADDS Cross Weight (~+0.68% to +0.85%).",
        beginner_tip="Move LF +1 mm and RF +1 mm together to drop the front nose evenly while keeping Cross Weight nearly flat.",
    ),
    SetupParameterSpec(
        key="lr_collar_mm",
        label="LR Shock Collar Offset",
        category="Aero Platform",
        unit="mm",
        step=1.0,
        min_val=50.0,
        max_val=175.0,
        bounds_verified=False,
        plain_english=(
            "Real Next Gen garage spring perch on Left Rear. Shifts LR rub-block clearance and takes/adds wedge."
        ),
        plus_effect="Raises LR Shock Collar (+1 mm) — DROPS LR height ~0.70 mm and TAKES OUT Cross Weight (~-0.72% to -0.85%).",
        minus_effect="Lowers LR Shock Collar (-1 mm) — RAISES LR height ~0.70 mm and ADDS Cross Weight (~+0.72% to +0.85%).",
        beginner_tip="Move LR +1 mm and RR +1 mm together to tuck rear spoiler height with minimal Cross Weight swing.",
    ),
    SetupParameterSpec(
        key="rr_collar_mm",
        label="RR Shock Collar Offset",
        category="Aero Platform",
        unit="mm",
        step=1.0,
        min_val=50.0,
        max_val=175.0,
        bounds_verified=False,
        plain_english=(
            "Real Next Gen garage spring perch on Right Rear. Sets RR static height, spoiler angle, and diagonal wedge."
        ),
        plus_effect="Raises RR Shock Collar (+1 mm) — DROPS RR height ~0.73 mm and ADDS Cross Weight (~+0.68% to +0.85%).",
        minus_effect="Lowers RR Shock Collar (-1 mm) — RAISES RR height ~0.73 mm and TAKES OUT Cross Weight (~-0.68% to -0.85%).",
        beginner_tip="Because LF/RR share one diagonal and RF/LR the other, raising RR collar (+1 mm) raises wedge and drops RR corner.",
    ),
    SetupParameterSpec(
        key="lf_spring_n_mm",
        label="Left Front Spring",
        category="Springs & Bump Stops",
        unit="N/mm",
        step=8.75,
        min_val=120.0,
        max_val=820.0,
        bounds_verified=False,
        plain_english=(
            "Coil spring rate on the inside (Left Front) corner. Soft LF springs keep the inside front tire biting on the apron and transitions."
        ),
        plus_effect="Stiffens Left Front roll & heave support—reduces nose travel, shifts balance slightly tighter mid-corner.",
        minus_effect="Softens Left Front—lets the inside front follow oval transitions and helps carry exit compliance.",
        beginner_tip="Most Next Gen oval setups run a much softer LF spring (~175–245 N/mm / 1,000–1,400 lbs/in) than the heavily loaded RF corner.",
    ),
    SetupParameterSpec(
        key="rf_spring_n_mm",
        label="Right Front Spring",
        category="Springs & Bump Stops",
        unit="N/mm",
        step=8.75,
        min_val=250.0,
        max_val=820.0,
        bounds_verified=False,
        plain_english=(
            "Primary load-bearing front coil spring in left-hand turns. Holds the right-front corner off the asphalt under banking & G-load."
        ),
        plus_effect="Holds the Right Front nose higher in banked turns (less RF splitter drag/contact) and pushes mid-corner balance toward understeer.",
        minus_effect="Lets the RF compress further for more mechanical front bite—watch RF tire heat and minimum ride height.",
        beginner_tip="If the RF tire is scorching hot or the nose bottoms on entry, stepping RF spring up 100 lbs/in (~17.5 N/mm) stabilizes the platform quickly.",
    ),
    SetupParameterSpec(
        key="lr_spring_n_mm",
        label="Left Rear Spring",
        category="Springs & Bump Stops",
        unit="N/mm",
        step=8.75,
        min_val=120.0,
        max_val=820.0,
        bounds_verified=False,
        plain_english=(
            "Coil spring rate on the Left Rear corner. Works with LR rub-block clearance and rear traction on power pickup."
        ),
        plus_effect="Stiffens Left Rear support—raises LR floor/rub-block clearance on banking and frees up rotation slightly.",
        minus_effect="Softens Left Rear—improves forward drive and bump absorption off the corner, while allowing more LR compression.",
        beginner_tip="Remember Tenths already subtracts the missing 0.5\" rub block from LR height—if min LR goes negative, check LR spring or LR collar offset.",
    ),
    SetupParameterSpec(
        key="rr_spring_n_mm",
        label="Right Rear Spring",
        category="Springs & Bump Stops",
        unit="N/mm",
        step=8.75,
        min_val=175.0,
        max_val=820.0,
        bounds_verified=False,
        plain_english=(
            "Loaded outside rear coil spring in left turns. Supports rear aero platform and dictates how hard the RR tire gets worked."
        ),
        plus_effect="Controls RR compression at high speed and tightens up exit squat, shifting balance toward OVERSTEER (more rotation).",
        minus_effect="Plants the Right Rear tire on throttle and over rough bumps, calming exit oversteer (toward UNDERSTEER).",
        beginner_tip="When RR tire temp climbs higher than RF late in a run, softening RR spring slightly or dropping Rear ARB helps save the right rear.",
    ),
    SetupParameterSpec(
        key="front_arb_blades",
        label="Front ARB Arm (P1–P5)",
        category="Anti-Roll Bars",
        unit="clicks",
        step=1.0,
        min_val=1.0,
        max_val=5.0,
        bounds_verified=False,
        plain_english=(
            "Next Gen Front Anti-Roll Bar arm position (P1 = softest, P5 = stiffest). Adjusts front roll stiffness without touching ride heights."
        ),
        plus_effect="Stiffens Front ARB (+1 position)—crisp initial turn-in response, then shifts mid-corner and exit balance TIGHTER (understeer).",
        minus_effect="Softens Front ARB (−1 position)—helps the front tires rotate through the middle of the corner (more OVERSTEER).",
        beginner_tip="ARB arm positions (P1–P5) are cleaner than coil spring swaps when you like your aero ride heights and just want mid-corner rotation.",
    ),
    SetupParameterSpec(
        key="rear_arb_blades",
        label="Rear ARB Arm (P1–P5)",
        category="Anti-Roll Bars",
        unit="clicks",
        step=1.0,
        min_val=1.0,
        max_val=5.0,
        bounds_verified=False,
        plain_english=(
            "Next Gen Rear Anti-Roll Bar arm position (P1 = softest, P5 = stiffest). Controls rear roll resistance and corner-exit bite."
        ),
        plus_effect="Stiffens Rear ARB (+1 position)—frees the car up and rotates the rear faster (more OVERSTEER).",
        minus_effect="Softens Rear ARB (−1 position)—locks down the rear axle on throttle and protects RR tire wear (toward UNDERSTEER).",
        beginner_tip="If the car gets loose off Turn 2/4 late in a fuel stint, dropping Rear ARB 1 step is one of the safest long-run fixes.",
    ),
    SetupParameterSpec(
        key="effective_brake_bias_pct",
        label="Front Brake Bias",
        category="Brakes & Diff",
        unit="%",
        step=0.2,
        min_val=34.0,
        max_val=65.0,
        bounds_verified=False,
        plain_english=(
            "Percentage of braking force sent to the front axle (typically lower on Next Gen ovals ~38–50% than GT3s). "
            "Live steering-wheel dcBrakeBias overrides are read automatically."
        ),
        plus_effect="Shifts braking forward—steadier straight-line braking and entry UNDERSTEER (helps calm entry looseness).",
        minus_effect="Shifts braking rearward—helps pitch the nose into Turn 1/3 under light trail braking (more entry rotation), watch rear wheel hop.",
        beginner_tip="Short tracks like Martinsville/Phoenix lean heavily on brake bias—use live dcBrakeBias telemetry to check what you actually ran.",
    ),
    SetupParameterSpec(
        key="diff_preload_nm",
        label="Rear Diff Preload",
        category="Brakes & Diff",
        unit="Nm",
        step=7.0,
        min_val=0.0,
        max_val=150.0,
        bounds_verified=False,
        plain_english=(
            "Differential static preload clamping torque between LR and RR axles."
        ),
        plus_effect="Ties left and right rear wheels together more tightly—more off-throttle stability on entry and firmer forward drive off the corner.",
        minus_effect="Frees up coasting turn-in rotation into tight corners without adding extra cross weight.",
        beginner_tip="Lower diff preload frees corner roll speed on flat tracks; higher preload stabilizes loose entry.",
    ),
    *_build_nextgen_shock_specs(),
)


def _parse_arb_arm(value: Any, default: float = 3.0) -> float:
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return float(value)
    match = _ARB_ARM_RE.search(str(value))
    if match:
        return float(match.group(1))
    parsed = parse_numeric(value, default)
    return parsed if parsed is not None else default


class NascarNextGenAdapter(CarProfileAdapter):
    """Shared profile adapter for NASCAR Cup Series Next Gen cars (identical chassis scan)."""

    car_path = "stockcars chevycamarozl12022"
    car_id: int | None = 139
    display_name = "NASCAR Cup Next Gen"
    priors = _NEXTGEN_PRIORS

    def parameter_specs(self) -> list[SetupParameterSpec]:
        return list(_NEXTGEN_SPECS)

    def extract_setup(
        self,
        car_setup: dict[str, Any],
        driver_info: dict[str, Any] | None = None,
        live_brake_bias_pct: float | None = None,
    ) -> CanonicalGT3Setup:
        driver_info = driver_info or {}
        chassis = car_setup.get("Chassis") or {}

        front = chassis.get("Front") or {}
        front_arb = chassis.get("FrontArb") or {}
        rear = chassis.get("Rear") or {}

        lf = chassis.get("LeftFront") or {}
        rf = chassis.get("RightFront") or {}
        lr = chassis.get("LeftRear") or {}
        rr = chassis.get("RightRear") or {}

        lf_rh = parse_numeric(lf.get("RideHeight"), 36.0) or 36.0
        rf_rh = parse_numeric(rf.get("RideHeight"), 45.0) or 45.0
        rr_rh = parse_numeric(rr.get("RideHeight"), 42.0) or 42.0

        # iRacing Next Gen YAML usually omits LeftRear.RideHeight (measured from ShockCollarOffset).
        # Apply the same -12.7 mm (-0.500") missing rub-block correction when LR static height is derived.
        raw_lr_rh = parse_numeric(lr.get("RideHeight"))
        if raw_lr_rh is not None:
            lr_rh = round(float(raw_lr_rh) + self.priors.lr_rh_sensor_offset_mm, 2)
        else:
            lr_rh = round(max(self.priors.min_legal_static_rh_mm, rr_rh + self.priors.lr_rh_sensor_offset_mm), 2)

        front_rh = round((lf_rh + rf_rh) / 2.0, 2)
        rear_rh = round((lr_rh + rr_rh) / 2.0, 2)

        lf_spring = parse_numeric(lf.get("SpringRate"), 210.0) or 210.0
        rf_spring = parse_numeric(rf.get("SpringRate"), 700.0) or 700.0
        lr_spring = parse_numeric(lr.get("SpringRate"), 525.0) or 525.0
        rr_spring = parse_numeric(rr.get("SpringRate"), 788.0) or 788.0

        lf_collar = parse_numeric(lf.get("ShockCollarOffset"), 108.0) or 108.0
        rf_collar = parse_numeric(rf.get("ShockCollarOffset"), 91.0) or 91.0
        lr_collar = parse_numeric(lr.get("ShockCollarOffset"), 135.0) or 135.0
        rr_collar = parse_numeric(rr.get("ShockCollarOffset"), 105.0) or 105.0

        cross_weight = parse_numeric(front.get("CrossWeight"), 52.0)
        nose_weight = parse_numeric(front.get("NoseWeight"), 50.5)

        lf_cw = parse_numeric(lf.get("CornerWeight"))
        rf_cw = parse_numeric(rf.get("CornerWeight"))
        lr_cw = parse_numeric(lr.get("CornerWeight"))
        rr_cw = parse_numeric(rr.get("CornerWeight"))

        front_arb_pos = _parse_arb_arm(front_arb.get("ArbArm"), 3.0)
        rear_arb_pos = _parse_arb_arm(rear.get("ArbArm"), 3.0)
        front_arb_attached = (parse_numeric(front_arb.get("Attach"), 1.0) or 0.0) >= 0.5
        rear_arb_attached = (parse_numeric(rear.get("Attach"), 1.0) or 0.0) >= 0.5

        yaml_bias = parse_numeric(front.get("FrontBrakeBias"), 45.0) or 45.0
        if live_brake_bias_pct is not None and live_brake_bias_pct > 0:
            effective_bias = round(float(live_brake_bias_pct), 2)
            bias_source = "live_telemetry"
            bias_delta = round(effective_bias - yaml_bias, 2)
        else:
            effective_bias = yaml_bias
            bias_source = "yaml_garage"
            bias_delta = 0.0

        diff_preload = parse_numeric(rear.get("DiffPreload"), 40.0)
        if diff_preload is None:
            diff_preload = 40.0

        setup_modified_raw = driver_info.get("DriverSetupIsModified")
        setup_modified = bool(int(setup_modified_raw)) if setup_modified_raw is not None else None

        v2_context = {
            "lf_camber_deg": parse_numeric(lf.get("Camber")),
            "rf_camber_deg": parse_numeric(rf.get("Camber")),
            "lr_camber_deg": parse_numeric(lr.get("Camber")),
            "rr_camber_deg": parse_numeric(rr.get("Camber")),
            "lf_toe_mm": parse_numeric(lf.get("ToeIn")),
            "rf_toe_mm": parse_numeric(rf.get("ToeIn")),
            "lr_toe_mm": parse_numeric(lr.get("ToeIn")),
            "rr_toe_mm": parse_numeric(rr.get("ToeIn")),
            "lf_caster_deg": parse_numeric(lf.get("Caster")),
            "rf_caster_deg": parse_numeric(rf.get("Caster")),
            "lf_collar_mm": lf_collar,
            "rf_collar_mm": rf_collar,
            "lr_collar_mm": lr_collar,
            "rr_collar_mm": rr_collar,
            "front_arb_diameter_mm": parse_numeric(front_arb.get("Diameter")),
            "rear_arb_diameter_mm": parse_numeric(rear.get("Diameter")),
            "front_arb_attach": front_arb.get("Attach"),
            "rear_arb_attach": rear.get("Attach"),
            "final_drive_ratio": parse_numeric(rear.get("FinalDriveRatio")),
            "steering_pinion": parse_numeric(front.get("SteeringPinion")),
            "front_mc_mm": parse_numeric(front.get("FrontMc")),
            "rear_mc_mm": parse_numeric(front.get("RearMc")),
            "lr_rh_rub_block_offset_mm": self.priors.lr_rh_sensor_offset_mm,
            "lr_static_rh_reported": raw_lr_rh is not None,
        }

        return CanonicalGT3Setup(
            car_path=self.car_path,
            car_name=self.display_name,
            setup_name=driver_info.get("DriverSetupName"),
            setup_modified=setup_modified,
            front_rh_mm=front_rh,
            rear_rh_mm=rear_rh,
            lf_rh_mm=lf_rh,
            rf_rh_mm=rf_rh,
            lr_rh_mm=lr_rh,
            rr_rh_mm=rr_rh,
            center_splitter_rh_mm=front_rh,
            static_rake_mm=round(rear_rh - front_rh, 2),
            rear_wing_deg=0.0,
            front_spring_n_mm=round((lf_spring + rf_spring) / 2.0, 2),
            rear_spring_n_mm=round((lr_spring + rr_spring) / 2.0, 2),
            lf_spring_n_mm=lf_spring,
            rf_spring_n_mm=rf_spring,
            lr_spring_n_mm=lr_spring,
            rr_spring_n_mm=rr_spring,
            lf_collar_mm=lf_collar,
            rf_collar_mm=rf_collar,
            lr_collar_mm=lr_collar,
            rr_collar_mm=rr_collar,
            cross_weight_pct=cross_weight,
            nose_weight_pct=nose_weight,
            lf_corner_weight_n=lf_cw,
            rf_corner_weight_n=rf_cw,
            lr_corner_weight_n=lr_cw,
            rr_corner_weight_n=rr_cw,
            front_bump_gap_mm=999.0,
            rear_bump_gap_mm=999.0,
            front_arb_blades=front_arb_pos,
            rear_arb_blades=rear_arb_pos,
            front_arb_attached=front_arb_attached,
            rear_arb_attached=rear_arb_attached,
            yaml_brake_bias_pct=yaml_bias,
            effective_brake_bias_pct=effective_bias,
            brake_bias_source=bias_source,
            brake_bias_override_delta_pct=bias_delta,
            diff_preload_nm=diff_preload,
            lf_ls_comp=parse_numeric(lf.get("LsCompression")),
            lf_hs_comp=parse_numeric(lf.get("HsCompression")),
            lf_hs_comp_slope=parse_numeric(lf.get("HsCompSlope")),
            lf_ls_reb=parse_numeric(lf.get("LsRebound")),
            lf_hs_reb=parse_numeric(lf.get("HsRebound")),
            lf_hs_reb_slope=parse_numeric(lf.get("HsRebSlope")),
            rf_ls_comp=parse_numeric(rf.get("LsCompression")),
            rf_hs_comp=parse_numeric(rf.get("HsCompression")),
            rf_hs_comp_slope=parse_numeric(rf.get("HsCompSlope")),
            rf_ls_reb=parse_numeric(rf.get("LsRebound")),
            rf_hs_reb=parse_numeric(rf.get("HsRebound")),
            rf_hs_reb_slope=parse_numeric(rf.get("HsRebSlope")),
            lr_ls_comp=parse_numeric(lr.get("LsCompression")),
            lr_hs_comp=parse_numeric(lr.get("HsCompression")),
            lr_hs_comp_slope=parse_numeric(lr.get("HsCompSlope")),
            lr_ls_reb=parse_numeric(lr.get("LsRebound")),
            lr_hs_reb=parse_numeric(lr.get("HsRebound")),
            lr_hs_reb_slope=parse_numeric(lr.get("HsRebSlope")),
            rr_ls_comp=parse_numeric(rr.get("LsCompression")),
            rr_hs_comp=parse_numeric(rr.get("HsCompression")),
            rr_hs_comp_slope=parse_numeric(rr.get("HsCompSlope")),
            rr_ls_reb=parse_numeric(rr.get("LsRebound")),
            rr_hs_reb=parse_numeric(rr.get("HsRebound")),
            rr_hs_reb_slope=parse_numeric(rr.get("HsRebSlope")),
            v2_context=v2_context,
        )


class NascarChevyCamaroNextGenAdapter(NascarNextGenAdapter):
    car_path = "stockcars chevycamarozl12022"
    car_id = 139
    display_name = "NASCAR Cup Next Gen Chevrolet Camaro ZL1"


class NascarFordMustangNextGenAdapter(NascarNextGenAdapter):
    car_path = "stockcars fordmustang2022"
    car_id = 140
    display_name = "NASCAR Cup Next Gen Ford Mustang"


class NascarToyotaCamryNextGenAdapter(NascarNextGenAdapter):
    car_path = "stockcars toyotacamry2022"
    car_id = 141
    display_name = "NASCAR Cup Next Gen Toyota Camry"
