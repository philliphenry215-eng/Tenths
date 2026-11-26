"""Tests for the Ford Mustang GT3 Car Profile Adapter and Setup Coach metadata."""

from __future__ import annotations

import pytest

from app.cars import FordMustangGT3Adapter, get_car_adapter
from app.parser import read_ibt
from tests.conftest import REAL_BASE_IBT, REAL_MOD_IBT


def test_mustang_setup_coach_metadata_complete() -> None:
    adapter = FordMustangGT3Adapter()
    specs = adapter.parameter_specs()
    assert len(specs) == 11
    for spec in specs:
        assert spec.plain_english.strip()
        assert spec.plus_effect.strip()
        assert spec.minus_effect.strip()
        assert spec.beginner_tip.strip()
        assert spec.step > 0
        assert spec.min_val < spec.max_val


def test_registry_resolves_mustang_by_path_and_id() -> None:
    by_path = get_car_adapter(car_path="fordmustanggt3")
    by_id = get_car_adapter(car_id=185)
    assert isinstance(by_path, FordMustangGT3Adapter)
    assert isinstance(by_id, FordMustangGT3Adapter)


@pytest.mark.skipif(not REAL_BASE_IBT.is_file() or not REAL_MOD_IBT.is_file(), reason="Real Daytona .ibt files not present")
def test_real_mustang_setup_extraction_and_diff() -> None:
    base_ibt = read_ibt(REAL_BASE_IBT)
    mod_ibt = read_ibt(REAL_MOD_IBT)
    adapter = FordMustangGT3Adapter()

    # Baseline had YAML 54.0% but driver clicked dcBrakeBias to 52.5% live on Lap 2
    base_setup = adapter.extract_setup(base_ibt.car_setup, base_ibt.driver_info, live_brake_bias_pct=52.5)
    mod_setup = adapter.extract_setup(mod_ibt.car_setup, mod_ibt.driver_info, live_brake_bias_pct=52.5)

    assert base_setup.rear_wing_deg == pytest.approx(2.0)
    assert base_setup.front_arb_blades == pytest.approx(5.0)
    assert base_setup.rear_arb_blades == pytest.approx(4.0)
    assert base_setup.front_bump_gap_mm == pytest.approx(6.0)
    assert base_setup.rear_bump_gap_mm == pytest.approx(25.0)
    assert base_setup.yaml_brake_bias_pct == pytest.approx(54.0)
    assert base_setup.effective_brake_bias_pct == pytest.approx(52.5)
    assert base_setup.brake_bias_source == "live_telemetry"
    assert base_setup.brake_bias_override_delta_pct == pytest.approx(-1.5)
    assert base_setup.iracing_front_downforce_pct == pytest.approx(43.2)

    assert mod_setup.rear_wing_deg == pytest.approx(1.0)
    assert mod_setup.front_arb_blades == pytest.approx(3.0)
    assert mod_setup.rear_arb_blades == pytest.approx(2.0)
    assert mod_setup.front_bump_gap_mm == pytest.approx(5.0)
    assert mod_setup.rear_bump_gap_mm == pytest.approx(21.0)
    assert mod_setup.iracing_front_downforce_pct == pytest.approx(44.3)

    diffs = {d.key: d for d in adapter.diff_setups(base_setup, mod_setup)}
    assert diffs["rear_wing_deg"].delta_value == pytest.approx(-1.0)
    assert diffs["front_arb_blades"].delta_clicks == pytest.approx(-2.0)
    assert diffs["rear_arb_blades"].delta_clicks == pytest.approx(-2.0)
    assert diffs["front_bump_gap_mm"].delta_value == pytest.approx(-1.0)
    assert diffs["rear_bump_gap_mm"].delta_value == pytest.approx(-4.0)
    # Because live dcBrakeBias was 52.5% on both laps, there should be NO false brake bias diff!
    assert "effective_brake_bias_pct" not in diffs
