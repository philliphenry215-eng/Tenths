"""Car Profile Adapter for the Ford Mustang GT3 (car_path='fordmustanggt3', CarID=185)."""

from __future__ import annotations

from typing import Any

from .base import (
    CanonicalGT3Setup,
    CarPhysicalPriors,
    CarProfileAdapter,
    SetupParameterSpec,
    parse_numeric,
)

_MUSTANG_SPECS: tuple[SetupParameterSpec, ...] = (
    SetupParameterSpec(
        key="front_rh_mm",
        label="Front Ride Height",
        category="Aero Platform",
        unit="mm",
        step=0.1,
        min_val=45.0,
        max_val=75.0,
        bounds_verified=False,
        plain_english=(
            "How high the front of the car sits above the asphalt at rest. "
            "Controls splitter ground clearance and aerodynamic rake."
        ),
        plus_effect="Raises the front nose, reduces rake, shifts aero balance slightly rearward (more stability/understeer at high speed), and adds splitter ground clearance.",
        minus_effect="Lowers the front nose, increases rake, pulls aero downforce forward (sharper high-speed turn-in), and raises front splitter bottoming risk.",
        beginner_tip="Never lower front ride height just for front grip without checking high-speed splitter clearance—once the splitter scrapes hard, downforce stalls suddenly.",
    ),
    SetupParameterSpec(
        key="rear_rh_mm",
        label="Rear Ride Height",
        category="Aero Platform",
        unit="mm",
        step=0.1,
        min_val=45.0,
        max_val=80.0,
        bounds_verified=False,
        plain_english=(
            "How high the rear of the car sits at rest. Together with front ride height, "
            "sets the car's rake (nose-down angle)."
        ),
        plus_effect="Raises the rear, increases rake, shifts aero balance forward (more high-speed rotation/oversteer), and gives the rear floor more room before bottoming.",
        minus_effect="Lowers the rear, reduces rake, shifts aero balance rearward (more high-speed stability/understeer), and lowers rear clearance over banking/bumps.",
        beginner_tip="At high-speed tracks like Daytona, watch high-speed rear ride height closely so the rear diffuser doesn't bottom out in the banking.",
    ),
    SetupParameterSpec(
        key="rear_wing_deg",
        label="Rear Wing Angle",
        category="Aero Platform",
        unit="deg",
        step=1.0,
        min_val=0.0,
        max_val=12.0,
        bounds_verified=False,
        plain_english=(
            "The angle of the rear wing. Higher angles push the rear tires harder into the track "
            "at speed in exchange for extra straight-line drag."
        ),
        plus_effect="Adds rear downforce, shifts aero balance rearward (more high-speed stability/understeer), compresses rear springs further at top speed, and increases drag.",
        minus_effect="Removes rear downforce and drag, shifts aero balance forward (more high-speed oversteer/turn-in), and lets the rear sit higher on long straights.",
        beginner_tip="Wing clicks are your cleanest high-speed balance dial—if the car feels loose in fast sweepers or exits above 160 km/h, start here before over-softening the rear.",
    ),
    SetupParameterSpec(
        key="front_spring_n_mm",
        label="Front Spring Rate",
        category="Springs & Bump Stops",
        unit="N/mm",
        step=5.0,
        min_val=120.0,
        max_val=260.0,
        bounds_verified=False,
        plain_english=(
            "Stiffness of the left/right front coil springs. Controls how much the nose dives "
            "under braking and supports aero loads."
        ),
        plus_effect="Reduces braking nose dive, keeps front ride height steadier over fast corners, and shifts mechanical balance toward understeer.",
        minus_effect="Allows more front compliance over bumps/curbs and lets the nose pitch deeper on brakes, adding mechanical front bite (toward oversteer).",
        beginner_tip="If you need more platform control without killing low-speed bump compliance, look at Bump Rubber Gap before jumping several clicks stiffer on main springs.",
    ),
    SetupParameterSpec(
        key="rear_spring_n_mm",
        label="Rear Spring Rate",
        category="Springs & Bump Stops",
        unit="N/mm",
        step=5.0,
        min_val=110.0,
        max_val=250.0,
        bounds_verified=False,
        plain_english=(
            "Stiffness of the left/right rear coil springs. Controls rear squat under throttle "
            "and rear platform height at high speed."
        ),
        plus_effect="Reduces rear squat on power and compression at top speed, preserving rake while shifting mechanical balance toward oversteer.",
        minus_effect="Adds rear mechanical compliance and traction over rough exits, shifting mid-corner balance toward understeer.",
        beginner_tip="Too soft a rear spring can look okay in slow corners while letting the rear sag and bottom out on fast straights or high-G banking.",
    ),
    SetupParameterSpec(
        key="front_bump_gap_mm",
        label="Front Bump Rubber Gap",
        category="Springs & Bump Stops",
        unit="mm",
        step=1.0,
        min_val=0.0,
        max_val=40.0,
        bounds_verified=False,
        plain_english=(
            "Free suspension travel before the front rubber bump stop engages and acts as a "
            "secondary, much stiffer helper spring."
        ),
        plus_effect="Delays bump-stop contact (larger gap), keeping the front softer longer under braking/aero load—more compliance, but lowers minimum front ride height.",
        minus_effect="Engages the bump stop earlier (smaller gap), capping nose dive and protecting the splitter from bottoming while adding mid/entry understeer once engaged.",
        beginner_tip="Think of bump gap as an 'invisible floor stop'—tightening it by 1–2 mm can cure high-speed bottoming without ruining slow-corner feel.",
    ),
    SetupParameterSpec(
        key="rear_bump_gap_mm",
        label="Rear Bump Rubber Gap",
        category="Springs & Bump Stops",
        unit="mm",
        step=1.0,
        min_val=0.0,
        max_val=45.0,
        bounds_verified=False,
        plain_english=(
            "Free suspension travel at the rear before the rear rubber bump stop engages under "
            "heavy aero downforce or banking compression."
        ),
        plus_effect="Allows more rear compression before bump stops engage—gentler over exit bumps, but lowers high-speed rear ride height.",
        minus_effect="Engages rear bump stops sooner (smaller gap), holding the rear higher at top speed and preventing rear floor bottoming.",
        beginner_tip="Notice how in your Daytona test, shrinking rear bump gap from 25 mm to 21 mm alongside -1° wing helped lift the rear at 235+ km/h and stopped RR bottoming.",
    ),
    SetupParameterSpec(
        key="front_arb_blades",
        label="Front ARB (Anti-Roll Bar)",
        category="Anti-Roll Bars",
        unit="clicks",
        step=1.0,
        min_val=1.0,
        max_val=6.0,
        bounds_verified=False,
        plain_english=(
            "Links the left and right front wheels to resist body roll in corners without "
            "changing straight-line bump stiffness."
        ),
        plus_effect="Stiffens front roll resistance—makes turn-in feel crisper initially, then shifts mid-corner and exit balance toward UNDERSTEER.",
        minus_effect="Softens front roll resistance—lets the front tires follow bumps/camber better and shifts cornering balance toward OVERSTEER (more front grip).",
        beginner_tip="ARBs are the easiest tool for pure cornering balance without upsetting straight-line ride heights. Go 1 click softer in front if the car pushes mid-corner.",
    ),
    SetupParameterSpec(
        key="rear_arb_blades",
        label="Rear ARB (Anti-Roll Bar)",
        category="Anti-Roll Bars",
        unit="clicks",
        step=1.0,
        min_val=1.0,
        max_val=6.0,
        bounds_verified=False,
        plain_english=(
            "Links the left and right rear wheels to control rear body roll. "
            "One of the quickest ways to dial rotation vs. power-down stability."
        ),
        plus_effect="Stiffens rear roll resistance—frees the car up and shifts entry, mid-corner, and exit balance toward OVERSTEER (more rotation).",
        minus_effect="Softens rear roll resistance—plants the rear tires over apexes and throttle application, shifting balance toward UNDERSTEER (more stability).",
        beginner_tip="If the rear steps out when getting back on throttle, try 1 click softer on the Rear ARB before pulling rear wing angle.",
    ),
    SetupParameterSpec(
        key="effective_brake_bias_pct",
        label="Brake Bias (Front %)",
        category="Brakes & Diff",
        unit="%",
        step=0.1,
        min_val=45.0,
        max_val=65.0,
        bounds_verified=False,
        plain_english=(
            "Percentage of braking force sent to the front wheels. Can also be clicked live on "
            "the steering wheel (Tenths automatically reads your live dcBrakeBias telemetry)."
        ),
        plus_effect="Shifts braking forward—more straight-line braking stability and entry UNDERSTEER; harder to rotate on trail-braking.",
        minus_effect="Shifts braking rearward—helps the car rotate into the corner while trail-braking (more entry OVERSTEER), with higher rear-lock risk if pushed too far.",
        beginner_tip="Remember that wheel clicks change dcBrakeBias live on track! Tenths compares what you actually ran on the lap, not just what was saved in the garage.",
    ),
    SetupParameterSpec(
        key="diff_preload_nm",
        label="Differential Preload",
        category="Brakes & Diff",
        unit="Nm",
        step=5.0,
        min_val=0.0,
        max_val=200.0,
        bounds_verified=False,
        plain_english=(
            "Static clamping torque tying the two rear wheels together before throttle/braking "
            "forces act on the differential."
        ),
        plus_effect="Locks the rear axle together more strongly—stabilizes off-throttle turn-in (more entry understeer) and keeps inside wheelspin in check on exit.",
        minus_effect="Lets the left and right rear wheels spin at different speeds more freely—sharper off-throttle turn-in rotation, with slightly less initial exit lock.",
        beginner_tip="Lower preload if the car feels reluctant to turn when lifting off into slow hairpins; raise preload if it feels nervous on initial coasting entry.",
    ),
)


class FordMustangGT3Adapter(CarProfileAdapter):
    """Profile adapter tuned for iRacing's Ford Mustang GT3 (CarPath='fordmustanggt3')."""

    car_path = "fordmustanggt3"
    car_id = 185
    display_name = "Ford Mustang GT3"
    priors = CarPhysicalPriors(
        mass_kg=1360.0,  # ~1270-1300kg chassis + fuel/driver (~14,600 N corner weights observed at 110L fuel)
        front_weight_dist=0.460,
        wheelbase_m=2.720,
        front_track_m=1.675,
        rear_track_m=1.660,
        steering_ratio=18.5,
        front_motion_ratio=0.64,
        rear_motion_ratio=0.76,
        critical_splitter_rh_mm=2.0,
        wing_aero_bal_per_deg=-1.10,
    )

    def parameter_specs(self) -> list[SetupParameterSpec]:
        return list(_MUSTANG_SPECS)

    def extract_setup(
        self,
        car_setup: dict[str, Any],
        driver_info: dict[str, Any] | None = None,
        live_brake_bias_pct: float | None = None,
    ) -> CanonicalGT3Setup:
        driver_info = driver_info or {}
        tires_aero = car_setup.get("TiresAero") or {}
        aero_calc = tires_aero.get("AeroBalanceCalc") or {}
        chassis = car_setup.get("Chassis") or {}

        front_section = chassis.get("FrontBrakesLights") or {}
        rear_section = chassis.get("Rear") or {}
        in_car = chassis.get("InCarAdjustments") or {}
        diff_section = chassis.get("GearsDifferential") or {}

        lf = chassis.get("LeftFront") or {}
        rf = chassis.get("RightFront") or {}
        lr = chassis.get("LeftRear") or {}
        rr = chassis.get("RightRear") or {}

        lf_rh = parse_numeric(lf.get("RideHeight"), 50.0) or 50.0
        rf_rh = parse_numeric(rf.get("RideHeight"), lf_rh) or lf_rh
        lr_rh = parse_numeric(lr.get("RideHeight"), 50.0) or 50.0
        rr_rh = parse_numeric(rr.get("RideHeight"), lr_rh) or lr_rh
        front_rh = round((lf_rh + rf_rh) / 2.0, 2)
        rear_rh = round((lr_rh + rr_rh) / 2.0, 2)

        lf_spring = parse_numeric(lf.get("SpringRate"), 195.0) or 195.0
        rf_spring = parse_numeric(rf.get("SpringRate"), lf_spring) or lf_spring
        lr_spring = parse_numeric(lr.get("SpringRate"), 165.0) or 165.0
        rr_spring = parse_numeric(rr.get("SpringRate"), lr_spring) or lr_spring

        lf_bump = parse_numeric(lf.get("BumpRubberGap"), 6.0) or 6.0
        rf_bump = parse_numeric(rf.get("BumpRubberGap"), lf_bump) or lf_bump
        lr_bump = parse_numeric(lr.get("BumpRubberGap"), 20.0) or 20.0
        rr_bump = parse_numeric(rr.get("BumpRubberGap"), lr_bump) or lr_bump

        wing_raw = rear_section.get("RearWingAngle") or aero_calc.get("RearWingAngle")
        rear_wing = parse_numeric(wing_raw, 2.0) or 2.0

        yaml_bias = parse_numeric(in_car.get("BrakePressureBias"), 54.0) or 54.0
        if live_brake_bias_pct is not None and live_brake_bias_pct > 0:
            effective_bias = round(float(live_brake_bias_pct), 2)
            bias_source = "live_telemetry"
            bias_delta = round(effective_bias - yaml_bias, 2)
        else:
            effective_bias = yaml_bias
            bias_source = "yaml_garage"
            bias_delta = 0.0

        setup_modified_raw = driver_info.get("DriverSetupIsModified")
        setup_modified = bool(int(setup_modified_raw)) if setup_modified_raw is not None else None

        v2_context = {
            "front_toe_mm": parse_numeric(front_section.get("TotalToeIn")),
            "lf_camber_deg": parse_numeric(lf.get("Camber")),
            "rf_camber_deg": parse_numeric(rf.get("Camber")),
            "lr_camber_deg": parse_numeric(lr.get("Camber")),
            "rr_camber_deg": parse_numeric(rr.get("Camber")),
            "lr_toe_mm": parse_numeric(lr.get("ToeIn")),
            "rr_toe_mm": parse_numeric(rr.get("ToeIn")),
            "abs_setting": parse_numeric(in_car.get("AbsSetting")),
            "tc_setting": parse_numeric(in_car.get("TcSetting")),
            "throttle_shape": parse_numeric(in_car.get("ThrottleShapeSetting")),
            "gear_stack": diff_section.get("GearStack"),
            "dampers": car_setup.get("Dampers") or {},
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
            center_splitter_rh_mm=parse_numeric(front_section.get("CenterFrontSplitterHeight")),
            static_rake_mm=round(rear_rh - front_rh, 2),
            rear_wing_deg=rear_wing,
            front_spring_n_mm=round((lf_spring + rf_spring) / 2.0, 2),
            rear_spring_n_mm=round((lr_spring + rr_spring) / 2.0, 2),
            front_bump_gap_mm=round((lf_bump + rf_bump) / 2.0, 2),
            rear_bump_gap_mm=round((lr_bump + rr_bump) / 2.0, 2),
            front_arb_blades=parse_numeric(front_section.get("ArbBlades"), 3.0) or 3.0,
            rear_arb_blades=parse_numeric(rear_section.get("RarbBlades"), 3.0) or 3.0,
            yaml_brake_bias_pct=yaml_bias,
            effective_brake_bias_pct=effective_bias,
            brake_bias_source=bias_source,
            brake_bias_override_delta_pct=bias_delta,
            diff_preload_nm=parse_numeric(diff_section.get("DiffPreload"), 80.0) or 80.0,
            iracing_front_downforce_pct=parse_numeric(aero_calc.get("FrontDownforce")),
            iracing_front_rh_at_speed_mm=parse_numeric(aero_calc.get("FrontRhAtSpeed")),
            iracing_rear_rh_at_speed_mm=parse_numeric(aero_calc.get("RearRhAtSpeed")),
            v2_context=v2_context,
        )
