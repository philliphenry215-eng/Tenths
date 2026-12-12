"""Base schemas and adapter interface for GT3 cars and Setup Coach metadata."""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from typing import Any, Literal

from pydantic import BaseModel, Field

_NUM_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")


def parse_numeric(value: Any, default: float | None = None) -> float | None:
    """Extract the leading numeric value from an iRacing setup string (e.g. '50.1 mm')."""
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return float(value)
    match = _NUM_RE.search(str(value))
    if not match:
        return default
    return float(match.group(0))


class SetupParameterSpec(BaseModel):
    """Defines garage step limits and plain-English Setup Coach guidance for one knob."""

    key: str
    label: str
    category: Literal[
        "Aero Platform",
        "Springs & Bump Stops",
        "Anti-Roll Bars",
        "Brakes & Diff",
        "Shocks & Dampers",
    ]
    unit: str
    step: float
    min_val: float
    max_val: float
    bounds_verified: bool = Field(
        default=False,
        description="True when limits were verified directly inside iRacing's garage screen.",
    )
    plain_english: str
    plus_effect: str
    minus_effect: str
    beginner_tip: str


class CarPhysicalPriors(BaseModel):
    """Physical constants and default priors for a GT3 chassis."""

    mass_kg: float
    front_weight_dist: float
    wheelbase_m: float
    front_track_m: float
    rear_track_m: float
    steering_ratio: float
    front_motion_ratio: float
    rear_motion_ratio: float
    critical_splitter_rh_mm: float = 2.0
    cg_height_m: float = 0.44
    wing_cl_a_rear_per_deg: float = 0.055
    wing_aero_bal_per_deg: float = -1.10
    rake_aero_bal_per_mm: float = 0.18
    front_bump_stiffness_n_mm: float = 240.0
    rear_bump_stiffness_n_mm: float = 220.0
    front_arb_base_roll_nm_deg: float = 320.0
    rear_arb_base_roll_nm_deg: float = 240.0
    min_legal_static_rh_mm: float = 50.0
    # Aero downforce (CL*A), drag (CD*A), and straight-line speed priors (GT3 defaults)
    base_cl_a_front_m2: float = 0.56
    base_cl_a_rear_m2: float = 0.74
    base_cd_a_m2: float = 0.68
    wing_cd_a_per_deg: float = 0.018
    rake_cl_a_front_per_mm: float = 0.0045
    rake_cd_a_per_mm: float = 0.0020
    ref_wing_deg: float = 2.0
    engine_power_kw: float = 395.0
    rolling_resistance_coeff: float = 0.015
    discipline: Literal["gt3", "nascar_nextgen"] = "gt3"
    lr_rh_sensor_offset_mm: float = 0.0
    has_adjustable_wing: bool = True
    has_bump_rubber_gap: bool = True


class CanonicalGT3Setup(BaseModel):
    """Normalized V1 GT3 setup extracted from CarSetup YAML + live telemetry overrides."""

    car_path: str
    car_name: str
    setup_name: str | None = None
    setup_modified: bool | None = None

    # V1 Aero Platform & Ride Heights
    front_rh_mm: float
    rear_rh_mm: float
    lf_rh_mm: float
    rf_rh_mm: float
    lr_rh_mm: float
    rr_rh_mm: float
    center_splitter_rh_mm: float | None = None
    static_rake_mm: float
    rear_wing_deg: float

    # V1 Springs & Bump Stops (corner springs, collars, ARB attach, weights & shocks for asymmetric oval cars)
    front_spring_n_mm: float
    rear_spring_n_mm: float
    lf_spring_n_mm: float | None = None
    rf_spring_n_mm: float | None = None
    lr_spring_n_mm: float | None = None
    rr_spring_n_mm: float | None = None
    lf_collar_mm: float | None = None
    rf_collar_mm: float | None = None
    lr_collar_mm: float | None = None
    rr_collar_mm: float | None = None
    cross_weight_pct: float | None = None
    nose_weight_pct: float | None = None
    lf_corner_weight_n: float | None = None
    rf_corner_weight_n: float | None = None
    lr_corner_weight_n: float | None = None
    rr_corner_weight_n: float | None = None
    front_bump_gap_mm: float
    rear_bump_gap_mm: float

    # V1 Mechanical Balance (ARBs, Brakes, Diff)
    front_arb_blades: float
    rear_arb_blades: float
    front_arb_attached: bool | None = None
    rear_arb_attached: bool | None = None
    yaml_brake_bias_pct: float
    effective_brake_bias_pct: float
    brake_bias_source: Literal["live_telemetry", "yaml_garage"] = "yaml_garage"
    brake_bias_override_delta_pct: float = 0.0
    diff_preload_nm: float

    # 4-Corner Shocks & Dampers (optional; populated for Next Gen & V2 cars)
    lf_ls_comp: float | None = None
    lf_hs_comp: float | None = None
    lf_hs_comp_slope: float | None = None
    lf_ls_reb: float | None = None
    lf_hs_reb: float | None = None
    lf_hs_reb_slope: float | None = None
    rf_ls_comp: float | None = None
    rf_hs_comp: float | None = None
    rf_hs_comp_slope: float | None = None
    rf_ls_reb: float | None = None
    rf_hs_reb: float | None = None
    rf_hs_reb_slope: float | None = None
    lr_ls_comp: float | None = None
    lr_hs_comp: float | None = None
    lr_hs_comp_slope: float | None = None
    lr_ls_reb: float | None = None
    lr_hs_reb: float | None = None
    lr_hs_reb_slope: float | None = None
    rr_ls_comp: float | None = None
    rr_hs_comp: float | None = None
    rr_hs_comp_slope: float | None = None
    rr_ls_reb: float | None = None
    rr_hs_reb: float | None = None
    rr_hs_reb_slope: float | None = None

    # iRacing's own AeroBalanceCalc snapshot (when provided in YAML)
    iracing_front_downforce_pct: float | None = None
    iracing_front_rh_at_speed_mm: float | None = None
    iracing_rear_rh_at_speed_mm: float | None = None

    # V2-ready context snapshot (displayed in session diff context without simulating yet)
    v2_context: dict[str, Any] = Field(default_factory=dict)


class SetupDiffItem(BaseModel):
    """One changed setup knob between two sessions with plain-English coaching."""

    key: str
    label: str
    category: str
    unit: str
    baseline_value: float
    modified_value: float
    delta_value: float
    delta_clicks: float | None = None
    direction: Literal["increased", "decreased"]
    plain_english_effect: str
    beginner_tip: str


class CarProfileAdapter(ABC):
    """Abstract adapter translating car-specific CarSetup YAML into Tenths canonical schema."""

    car_path: str
    car_id: int | None
    display_name: str
    priors: CarPhysicalPriors

    @abstractmethod
    def parameter_specs(self) -> list[SetupParameterSpec]:
        """Return all V1 tunable parameter specs and Setup Coach notes."""

    @abstractmethod
    def extract_setup(
        self,
        car_setup: dict[str, Any],
        driver_info: dict[str, Any] | None = None,
        live_brake_bias_pct: float | None = None,
    ) -> CanonicalGT3Setup:
        """Map raw CarSetup YAML + optional live brake bias into CanonicalGT3Setup."""

    def diff_setups(
        self,
        baseline: CanonicalGT3Setup,
        modified: CanonicalGT3Setup,
    ) -> list[SetupDiffItem]:
        """Compute exact click diffs and plain-English coaching between two setups."""
        specs_by_key = {spec.key: spec for spec in self.parameter_specs()}
        diffs: list[SetupDiffItem] = []

        for key, spec in specs_by_key.items():
            base_val = getattr(baseline, key, None)
            mod_val = getattr(modified, key, None)
            if base_val is None or mod_val is None:
                continue
            delta = round(float(mod_val) - float(base_val), 4)
            if abs(delta) < 1e-6:
                continue
            clicks = round(delta / spec.step, 2) if spec.step > 0 else None
            direction: Literal["increased", "decreased"] = "increased" if delta > 0 else "decreased"
            effect = spec.plus_effect if delta > 0 else spec.minus_effect
            diffs.append(
                SetupDiffItem(
                    key=key,
                    label=spec.label,
                    category=spec.category,
                    unit=spec.unit,
                    baseline_value=float(base_val),
                    modified_value=float(mod_val),
                    delta_value=delta,
                    delta_clicks=clicks,
                    direction=direction,
                    plain_english_effect=effect,
                    beginner_tip=spec.beginner_tip,
                )
            )
        return diffs
