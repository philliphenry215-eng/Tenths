"""GT3 perturbation physics and Two-Tier RSI calibration engine."""

from .aero_platform import (
    AeroPlatformResult,
    BottomingZone,
    CalibrationMultipliers,
    simulate_aero_platform,
)
from .calibration import (
    CalibrationPairSpec,
    CalibrationResult,
    discover_eligible_pairs,
    run_rsi_calibration,
)
from .corners import CornerImpactItem, analyze_corners
from .engineer import (
    EngineerReportResponse,
    build_engineer_report,
    classify_track_archetype,
    compute_track_fingerprint,
    refresh_track_profile_for_session,
)
from .mechanical_balance import (
    MechanicalBalanceResult,
    PhaseBalanceSummary,
    classify_feel_strength,
    compute_axle_roll_stiffness,
    compute_baseline_understeer_deg,
    compute_front_lltd,
    segment_corner_phases,
    simulate_mechanical_balance,
)
from .simulator import (
    apply_setup_changes,
    build_garage_change_sheet,
    build_overall_verdict,
    build_race_engineer_summary,
    run_simulation,
)

__all__ = [
    "AeroPlatformResult",
    "BottomingZone",
    "CalibrationMultipliers",
    "CalibrationPairSpec",
    "CalibrationResult",
    "CornerImpactItem",
    "EngineerReportResponse",
    "MechanicalBalanceResult",
    "PhaseBalanceSummary",
    "analyze_corners",
    "apply_setup_changes",
    "build_engineer_report",
    "build_garage_change_sheet",
    "build_overall_verdict",
    "build_race_engineer_summary",
    "classify_feel_strength",
    "classify_track_archetype",
    "compute_axle_roll_stiffness",
    "compute_baseline_understeer_deg",
    "compute_front_lltd",
    "compute_track_fingerprint",
    "discover_eligible_pairs",
    "refresh_track_profile_for_session",
    "run_rsi_calibration",
    "run_simulation",
    "segment_corner_phases",
    "simulate_aero_platform",
    "simulate_mechanical_balance",
]
