"""Directional physics sanity checks matching docs/03-gt3-physics-and-calibration-model.md."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from app.cars import FordMustangGT3Adapter
from app.parser import extract_and_filter_laps, read_ibt
from app.physics import apply_setup_changes, build_garage_change_sheet, run_simulation
from tests.conftest import REAL_BASE_IBT, build_synthetic_ibt


def _load_synthetic_baseline(tmp_path: Path):
    ibt_path = build_synthetic_ibt(tmp_path / "physics_base.ibt")
    ibt = read_ibt(ibt_path)
    adapter = FordMustangGT3Adapter()
    base_setup = adapter.extract_setup(ibt.car_setup, ibt.driver_info, live_brake_bias_pct=52.5)
    laps = extract_and_filter_laps(ibt, setup=base_setup, priors=adapter.priors)
    lap2 = next(l for l in laps if l.summary.lap_number == 2)
    return adapter, base_setup, lap2.binned_profile


def test_zero_change_identity(tmp_path: Path) -> None:
    adapter, base_setup, profile = _load_synthetic_baseline(tmp_path)
    res = run_simulation(profile=profile, base_setup=base_setup, target_setup=base_setup, adapter=adapter)

    traces = res["traces"]
    assert np.allclose(traces["lf_rh_sim_mm"], traces["lf_rh_base_mm"], atol=1e-6)
    assert np.allclose(traces["rr_rh_sim_mm"], traces["rr_rh_base_mm"], atol=1e-6)
    assert np.allclose(traces["us_sim_deg"], traces["us_base_deg"], atol=1e-6)
    assert res["garage_change_sheet"]["changes"] == []


def test_intuition_table_all_10_directions(tmp_path: Path) -> None:
    adapter, base_setup, profile = _load_synthetic_baseline(tmp_path)

    # 1. Lower Front Ride Height (-) -> lower front RH, higher rake, lower splitter, more high-speed oversteer
    t_lower_f = apply_setup_changes(base_setup, adapter, click_deltas={"front_rh_mm": -10})  # -1.0 mm
    r1 = run_simulation(profile, base_setup, t_lower_f, adapter)
    assert r1["aero_summary"]["hs_avg_lf_sim_mm"] < r1["aero_summary"]["hs_avg_lf_base_mm"]
    assert r1["aero_summary"]["hs_d_aero_bal_pct"] > 0.0
    assert r1["balance_summary"]["phases"]["high_speed"]["delta_us_deg"] < 0.0

    # 2. Raise Rear Ride Height (+) -> higher rear RH, higher rake, more high-speed oversteer
    t_raise_r = apply_setup_changes(base_setup, adapter, click_deltas={"rear_rh_mm": 10})  # +1.0 mm
    r2 = run_simulation(profile, base_setup, t_raise_r, adapter)
    assert r2["aero_summary"]["hs_avg_lr_sim_mm"] > r2["aero_summary"]["hs_avg_lr_base_mm"]
    assert r2["aero_summary"]["hs_d_aero_bal_pct"] > 0.0
    assert r2["balance_summary"]["phases"]["high_speed"]["delta_us_deg"] < 0.0

    # 3. Add Rear Wing (+2 deg) -> lower high-speed rear RH, rearward aero bal, more high-speed understeer
    t_wing = apply_setup_changes(base_setup, adapter, click_deltas={"rear_wing_deg": 2})
    r3 = run_simulation(profile, base_setup, t_wing, adapter)
    assert r3["aero_summary"]["hs_avg_lr_sim_mm"] < r3["aero_summary"]["hs_avg_lr_base_mm"]
    assert r3["aero_summary"]["hs_d_aero_bal_pct"] < 0.0
    assert r3["balance_summary"]["phases"]["high_speed"]["delta_us_deg"] > 0.0

    # 4. Stiffen Front Springs (+20 N/mm) -> higher min front RH, more mid-corner understeer
    t_fspr = apply_setup_changes(base_setup, adapter, click_deltas={"front_spring_n_mm": 4})
    r4 = run_simulation(profile, base_setup, t_fspr, adapter)
    assert r4["aero_summary"]["min_lf_sim_mm"] > r4["aero_summary"]["min_lf_base_mm"]
    assert r4["balance_summary"]["phases"]["mid"]["delta_us_deg"] > 0.0

    # 5. Stiffen Rear Springs (+20 N/mm) -> higher min rear RH, more mid-corner oversteer
    t_rspr = apply_setup_changes(base_setup, adapter, click_deltas={"rear_spring_n_mm": 4})
    r5 = run_simulation(profile, base_setup, t_rspr, adapter)
    assert r5["aero_summary"]["min_lr_sim_mm"] > r5["aero_summary"]["min_lr_base_mm"]
    assert r5["balance_summary"]["phases"]["mid"]["delta_us_deg"] < 0.0

    # 6a. Shrink Front Bump Rubber Gap (-) -> higher min front RH, shifts toward understeer
    t_fbg = apply_setup_changes(base_setup, adapter, click_deltas={"front_bump_gap_mm": -4})
    r6a = run_simulation(profile, base_setup, t_fbg, adapter)
    assert r6a["aero_summary"]["min_lf_sim_mm"] >= r6a["aero_summary"]["min_lf_base_mm"]
    assert r6a["balance_summary"]["phases"]["mid"]["delta_us_deg"] > 0.0

    # 6b. Shrink Rear Bump Rubber Gap (-) -> higher min/HS rear RH, shifts toward oversteer
    t_rbg = apply_setup_changes(base_setup, adapter, click_deltas={"rear_bump_gap_mm": -12})
    r6b = run_simulation(profile, base_setup, t_rbg, adapter)
    assert r6b["aero_summary"]["hs_avg_lr_sim_mm"] >= r6b["aero_summary"]["hs_avg_lr_base_mm"]
    assert r6b["balance_summary"]["phases"]["mid"]["delta_us_deg"] < 0.0

    # 7. Stiffen Front ARB (+1) -> more Entry/Mid/Exit understeer
    t_farb = apply_setup_changes(base_setup, adapter, click_deltas={"front_arb_blades": 1})
    r7 = run_simulation(profile, base_setup, t_farb, adapter)
    assert r7["balance_summary"]["phases"]["entry"]["delta_us_deg"] > 0.0
    assert r7["balance_summary"]["phases"]["mid"]["delta_us_deg"] > 0.0
    assert r7["balance_summary"]["phases"]["exit"]["delta_us_deg"] > 0.0

    # 8. Stiffen Rear ARB (+1) -> more Entry/Mid/Exit oversteer
    t_rarb = apply_setup_changes(base_setup, adapter, click_deltas={"rear_arb_blades": 1})
    r8 = run_simulation(profile, base_setup, t_rarb, adapter)
    assert r8["balance_summary"]["phases"]["entry"]["delta_us_deg"] < 0.0
    assert r8["balance_summary"]["phases"]["mid"]["delta_us_deg"] < 0.0
    assert r8["balance_summary"]["phases"]["exit"]["delta_us_deg"] < 0.0

    # 9. Brake Bias Forward (+1.5%) -> more Entry understeer, zero Mid/Exit direct shift
    t_bb = apply_setup_changes(base_setup, adapter, target_values={"effective_brake_bias_pct": 54.0})
    r9 = run_simulation(profile, base_setup, t_bb, adapter)
    assert r9["balance_summary"]["phases"]["entry"]["delta_us_deg"] > 0.0
    assert r9["balance_summary"]["phases"]["mid"]["delta_us_deg"] == pytest.approx(0.0, abs=1e-6)
    assert r9["balance_summary"]["phases"]["exit"]["delta_us_deg"] == pytest.approx(0.0, abs=1e-6)

    # 10. Increase Diff Preload (+25 Nm) -> more Entry off-throttle stability / understeer
    t_diff = apply_setup_changes(base_setup, adapter, click_deltas={"diff_preload_nm": 5})
    r10 = run_simulation(profile, base_setup, t_diff, adapter)
    assert r10["balance_summary"]["phases"]["entry"]["delta_us_deg"] > 0.0


def test_garage_change_sheet_tech_guardrails_and_observed_bounds(tmp_path: Path) -> None:
    adapter, base_setup, _profile = _load_synthetic_baseline(tmp_path)
    target = apply_setup_changes(
        base_setup,
        adapter,
        target_values={"front_rh_mm": 49.5, "front_spring_n_mm": 205.0, "rear_arb_blades": 3.0},
    )
    observed = {
        "rear_arb_blades": {"min_observed": 2.0, "max_observed": 4.0, "session_count": 2},
    }
    sheet = build_garage_change_sheet(base_setup, target, adapter, observed_bounds=observed)
    by_key = {c.key: c for c in sheet.changes}

    assert by_key["front_rh_mm"].tech_status == "likely_fails_tech"
    assert by_key["front_spring_n_mm"].tech_status == "check_tech_in_garage"
    assert by_key["rear_arb_blades"].tech_status == "verified_from_your_data"

    joined_reminders = " ".join(sheet.tech_reminders).lower()
    assert "50.0 mm" in joined_reminders
    assert "spring perch offset" in joined_reminders


def test_overall_verdict_feel_strength_and_corners(tmp_path: Path) -> None:
    adapter, base_setup, profile = _load_synthetic_baseline(tmp_path)
    r_zero = run_simulation(profile, base_setup, base_setup, adapter)
    assert "no setup changes" in r_zero["overall_verdict"].lower()
    assert r_zero["balance_summary"]["phases"]["mid"]["feel_strength"] == "Unchanged"
    assert len(r_zero["corners"]) >= 2

    t_wing = apply_setup_changes(base_setup, adapter, click_deltas={"rear_wing_deg": -2, "rear_arb_blades": 2})
    r_mod = run_simulation(profile, base_setup, t_wing, adapter)
    assert "oversteer" in r_mod["overall_verdict"].lower()
    assert r_mod["balance_summary"]["phases"]["mid"]["feel_strength"] != "Unchanged"
    for c in r_mod["corners"]:
        assert 0.0 <= c["zoom_start_pct"] < c["zoom_end_pct"] <= 100.0
        assert c["driver_takeaway"].strip()


@pytest.mark.skipif(not REAL_BASE_IBT.is_file(), reason="Real Daytona .ibt file not present")
def test_real_daytona_corner_detection() -> None:
    adapter = FordMustangGT3Adapter()
    ibt = read_ibt(REAL_BASE_IBT)
    setup = adapter.extract_setup(ibt.car_setup, ibt.driver_info, live_brake_bias_pct=52.5)
    lap2 = next(l for l in extract_and_filter_laps(ibt, setup=setup, priors=adapter.priors) if l.summary.lap_number == 2)
    target = apply_setup_changes(
        setup,
        adapter,
        click_deltas={"rear_wing_deg": -1, "rear_bump_gap_mm": -4, "front_arb_blades": -2, "rear_arb_blades": -2},
    )
    res = run_simulation(lap2.binned_profile, setup, target, adapter)
    assert len(res["corners"]) >= 6
    assert any("bottoming" in c["driver_takeaway"].lower() or "rear" in c["driver_takeaway"].lower() for c in res["corners"])
