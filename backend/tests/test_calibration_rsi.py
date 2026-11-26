"""Tests for Two-Tier RSI calibration convergence, anti-degradation guardrails & real Daytona data."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from app.cars import FordMustangGT3Adapter
from app.db import (
    get_active_calibration,
    get_lap_with_profile,
    list_prediction_audits,
    upsert_session_with_laps,
)
from app.parser import extract_and_filter_laps, read_ibt
from app.physics import (
    CalibrationMultipliers,
    CalibrationPairSpec,
    apply_setup_changes,
    compute_front_lltd,
    run_rsi_calibration,
    run_simulation,
    simulate_aero_platform,
)
from tests.conftest import REAL_BASE_IBT, REAL_MOD_IBT, build_synthetic_ibt


def _inject_simulated_pair(
    tmp_path: Path,
    temp_db: Path,
    true_mult: CalibrationMultipliers,
    invert_rh: bool = False,
) -> tuple[int, int]:
    """Create two sessions in SQLite where Session 2 follows true_mult (or inverted noise)."""
    adapter = FordMustangGT3Adapter()
    p1 = build_synthetic_ibt(tmp_path / "rsi_s1.ibt", rear_wing_deg=2, front_arb=5, rear_arb=4)
    ibt1 = read_ibt(p1)
    s1 = adapter.extract_setup(ibt1.car_setup, ibt1.driver_info, live_brake_bias_pct=52.5)
    laps1 = extract_and_filter_laps(ibt1, setup=s1, priors=adapter.priors)
    id1, _ = upsert_session_with_laps(ibt1, s1, laps1, db_path=temp_db)

    p2 = build_synthetic_ibt(tmp_path / "rsi_s2.ibt", rear_wing_deg=5, front_arb=5, rear_arb=4)
    ibt2 = read_ibt(p2)
    s2 = adapter.extract_setup(ibt2.car_setup, ibt2.driver_info, live_brake_bias_pct=52.5)
    laps2 = extract_and_filter_laps(ibt2, setup=s2, priors=adapter.priors)

    lap1_prof = next(l for l in laps1 if l.summary.lap_number == 2).binned_profile
    lltd1 = compute_front_lltd(s1, adapter.priors)
    lltd2 = compute_front_lltd(s2, adapter.priors)
    true_aero = simulate_aero_platform(lap1_prof, s1, s2, adapter.priors, true_mult, lltd1, lltd2)

    lap2 = next(l for l in laps2 if l.summary.lap_number == 2)
    if invert_rh:
        # Deliberately flip sign opposite to physics prediction
        for k, sim_attr, base_attr in (
            ("lf_rh_mm", "lf_rh_sim_mm", "lf_rh_base_mm"),
            ("rf_rh_mm", "rf_rh_sim_mm", "rf_rh_base_mm"),
            ("lr_rh_mm", "lr_rh_sim_mm", "lr_rh_base_mm"),
            ("rr_rh_mm", "rr_rh_sim_mm", "rr_rh_base_mm"),
            ("cfsr_rh_mm", "cfsr_rh_sim_mm", "cfsr_rh_base_mm"),
        ):
            base_arr = np.asarray(getattr(true_aero, base_attr))
            sim_arr = np.asarray(getattr(true_aero, sim_attr))
            lap2.binned_profile[k] = [round(float(x), 4) for x in (base_arr - 2.0 * (sim_arr - base_arr))]
    else:
        lap2.binned_profile["lf_rh_mm"] = true_aero.lf_rh_sim_mm
        lap2.binned_profile["rf_rh_mm"] = true_aero.rf_rh_sim_mm
        lap2.binned_profile["lr_rh_mm"] = true_aero.lr_rh_sim_mm
        lap2.binned_profile["rr_rh_mm"] = true_aero.rr_rh_sim_mm
        lap2.binned_profile["cfsr_rh_mm"] = true_aero.cfsr_rh_sim_mm

    id2, _ = upsert_session_with_laps(ibt2, s2, laps2, db_path=temp_db)
    return id1, id2


def test_rsi_calibration_converges_on_synthetic_aero_scale(tmp_path: Path, temp_db: Path) -> None:
    id1, id2 = _inject_simulated_pair(
        tmp_path,
        temp_db,
        CalibrationMultipliers(aero_df_scale=1.9),
        invert_rh=False,
    )

    res = run_rsi_calibration(
        car_path="fordmustanggt3",
        pairs=[CalibrationPairSpec(base_session_id=id1, mod_session_id=id2, base_lap=2, mod_lap=2)],
        db_path=temp_db,
        ridge_lambda=0.05,
    )
    assert res.accepted is True
    assert res.rh_rmse_after_mm < res.rh_rmse_before_mm
    assert res.learned_multipliers["aero_df_scale"] > 1.4
    assert 0.4 <= res.learned_multipliers["aero_df_scale"] <= 2.5
    # Unobserved parameter remains anchored at 1.0
    assert res.learned_multipliers["brake_bias_scale"] == pytest.approx(1.0, abs=0.02)

    active = get_active_calibration("fordmustanggt3", track_name="test track road", db_path=temp_db)
    assert active["status"] == "calibrated_car_track"
    audits = list_prediction_audits("fordmustanggt3", db_path=temp_db)
    assert len(audits) == 1 and audits[0]["accepted"] is True


def test_rsi_anti_degradation_rejects_inverted_pair(tmp_path: Path, temp_db: Path) -> None:
    id1, id2 = _inject_simulated_pair(
        tmp_path,
        temp_db,
        CalibrationMultipliers(aero_df_scale=1.2),
        invert_rh=True,
    )
    res = run_rsi_calibration(
        car_path="fordmustanggt3",
        pairs=[CalibrationPairSpec(base_session_id=id1, mod_session_id=id2, base_lap=2, mod_lap=2)],
        db_path=temp_db,
    )
    assert res.accepted is False
    assert "contradicts" in (res.rejection_reason or "").lower()
    active = get_active_calibration("fordmustanggt3", track_name="test track road", db_path=temp_db)
    assert active["status"] == "uncalibrated"
    audits = list_prediction_audits("fordmustanggt3", db_path=temp_db)
    assert len(audits) == 1 and audits[0]["accepted"] is False


@pytest.mark.skipif(not REAL_BASE_IBT.is_file() or not REAL_MOD_IBT.is_file(), reason="Real Daytona .ibt files not present")
def test_real_daytona_prediction_and_rsi_calibration(temp_db: Path) -> None:
    adapter = FordMustangGT3Adapter()
    b_ibt = read_ibt(REAL_BASE_IBT)
    m_ibt = read_ibt(REAL_MOD_IBT)

    b_setup = adapter.extract_setup(b_ibt.car_setup, b_ibt.driver_info, live_brake_bias_pct=52.5)
    m_setup = adapter.extract_setup(m_ibt.car_setup, m_ibt.driver_info, live_brake_bias_pct=52.5)

    b_laps = extract_and_filter_laps(b_ibt, setup=b_setup, priors=adapter.priors)
    m_laps = extract_and_filter_laps(m_ibt, setup=m_setup, priors=adapter.priors)

    base_id, _ = upsert_session_with_laps(b_ibt, b_setup, b_laps, db_path=temp_db)
    mod_id, _ = upsert_session_with_laps(m_ibt, m_setup, m_laps, db_path=temp_db)

    # 1. Uncalibrated physics prediction from Baseline Lap 2 -> Modified Setup
    lap2_prof = get_lap_with_profile(base_id, 2, db_path=temp_db)["binned_profile"]
    target_from_base = apply_setup_changes(
        b_setup,
        adapter,
        target_values={
            "front_rh_mm": m_setup.front_rh_mm,
            "rear_rh_mm": m_setup.rear_rh_mm,
            "rear_wing_deg": m_setup.rear_wing_deg,
            "front_bump_gap_mm": m_setup.front_bump_gap_mm,
            "rear_bump_gap_mm": m_setup.rear_bump_gap_mm,
            "front_arb_blades": m_setup.front_arb_blades,
            "rear_arb_blades": m_setup.rear_arb_blades,
        },
    )
    uncal = run_simulation(lap2_prof, b_setup, target_from_base, adapter)
    # Must directionally predict higher high-speed rear RH, reduced RR bottoming, and sharper high-speed rotation
    assert uncal["aero_summary"]["hs_avg_lr_sim_mm"] > uncal["aero_summary"]["hs_avg_lr_base_mm"]
    assert uncal["aero_summary"]["hs_avg_rr_sim_mm"] > uncal["aero_summary"]["hs_avg_rr_base_mm"]
    assert uncal["aero_summary"]["min_rr_sim_mm"] > uncal["aero_summary"]["min_rr_base_mm"]
    assert uncal["balance_summary"]["phases"]["high_speed"]["delta_us_deg"] < 0.0

    # 2. Run Two-Tier RSI Calibration automatically discovering the Daytona A/B pair
    cal_res = run_rsi_calibration("fordmustanggt3", db_path=temp_db)
    assert cal_res.accepted is True
    assert cal_res.pair_count == 1
    assert cal_res.rh_rmse_after_mm <= cal_res.rh_rmse_before_mm
    assert cal_res.learned_multipliers["brake_bias_scale"] == pytest.approx(1.0, abs=0.05)

    active_daytona = get_active_calibration("fordmustanggt3", track_name="daytona 2011 road", db_path=temp_db)
    active_global = get_active_calibration("fordmustanggt3", track_name=None, db_path=temp_db)
    assert active_daytona["status"] == "calibrated_car_track"
    assert active_global["status"] == "calibrated_car_global"
