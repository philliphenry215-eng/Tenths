"""Unit and real-telemetry integration tests for .ibt parsing and clean-lap filtering."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.cars import get_car_adapter
from app.parser import extract_and_filter_laps, read_ibt
from tests.conftest import REAL_BASE_IBT, REAL_MOD_IBT, build_synthetic_ibt


def test_synthetic_ibt_parsing_and_clean_lap_filtering(tmp_path: Path) -> None:
    ibt_path = build_synthetic_ibt(tmp_path / "synthetic.ibt")
    ibt = read_ibt(ibt_path)

    assert ibt.ver == 2
    assert ibt.tick_rate == 10
    assert ibt.player_car_info["CarPath"] == "fordmustanggt3"
    assert ibt.weekend_info["TrackDisplayName"] == "Test Circuit — GP"  # cp1252 em-dash preserved

    adapter = get_car_adapter(ibt.player_car_info["CarPath"], ibt.player_car_info["CarID"])
    setup = adapter.extract_setup(ibt.car_setup, ibt.driver_info)
    laps = extract_and_filter_laps(ibt, setup=setup, priors=adapter.priors)

    by_num = {lap.summary.lap_number: lap for lap in laps}
    assert set(by_num.keys()) == {1, 2, 3}

    # Lap 1: pit road out-lap excluded
    assert by_num[1].summary.is_clean is False
    assert "pit road" in (by_num[1].summary.exclusion_reason or "").lower()

    # Lap 2: clean flying lap (30.0s, live brake bias 52.5%, 1000-point profile)
    lap2 = by_num[2]
    assert lap2.summary.is_clean is True
    assert lap2.summary.duration_sec == pytest.approx(30.0, abs=0.15)
    assert lap2.summary.live_brake_bias_pct == pytest.approx(52.5, abs=0.01)
    assert lap2.summary.ride_height_source == "direct_sensor"
    assert len(lap2.binned_profile["lap_dist_pct"]) == 1000
    assert len(lap2.binned_profile["lf_rh_mm"]) == 1000

    # Lap 3: incomplete coverage excluded
    assert by_num[3].summary.is_clean is False
    assert "incomplete" in (by_num[3].summary.exclusion_reason or "").lower()


def test_shock_defl_fallback_reconstruction(tmp_path: Path) -> None:
    ibt_path = build_synthetic_ibt(tmp_path / "fallback.ibt", zero_ride_heights=True)
    ibt = read_ibt(ibt_path)
    adapter = get_car_adapter(ibt.player_car_info["CarPath"], ibt.player_car_info["CarID"])
    setup = adapter.extract_setup(ibt.car_setup, ibt.driver_info)
    laps = extract_and_filter_laps(ibt, setup=setup, priors=adapter.priors)

    lap2 = next(l for l in laps if l.summary.lap_number == 2)
    assert lap2.summary.ride_height_source == "shock_defl_fallback"
    assert lap2.summary.hs_avg_lf_mm is not None
    assert lap2.summary.hs_avg_lf_mm < setup.lf_rh_mm  # high-speed downforce compressed ride height below static


@pytest.mark.skipif(not REAL_BASE_IBT.is_file() or not REAL_MOD_IBT.is_file(), reason="Real Daytona .ibt files not present")
def test_real_daytona_mustang_ibt_parsing() -> None:
    base_ibt = read_ibt(REAL_BASE_IBT)
    mod_ibt = read_ibt(REAL_MOD_IBT)

    assert base_ibt.player_car_info["CarPath"] == "fordmustanggt3"
    assert base_ibt.weekend_info["TrackName"] == "daytona 2011 road"

    adapter = get_car_adapter("fordmustanggt3", 185)
    base_laps = {l.summary.lap_number: l for l in extract_and_filter_laps(base_ibt, priors=adapter.priors)}
    mod_laps = {l.summary.lap_number: l for l in extract_and_filter_laps(mod_ibt, priors=adapter.priors)}

    # Baseline file: Lap 1 out-lap excluded, Lap 2 clean (~106.70s), Lap 3 incomplete excluded
    assert base_laps[1].summary.is_clean is False
    assert base_laps[2].summary.is_clean is True
    assert base_laps[2].summary.duration_sec == pytest.approx(106.70, abs=0.05)
    assert base_laps[2].summary.live_brake_bias_pct == pytest.approx(52.5, abs=0.05)
    assert base_laps[2].summary.ride_height_source == "direct_sensor"
    assert base_laps[2].summary.hs_avg_cfsr_mm is not None
    assert base_laps[3].summary.is_clean is False

    # Modified file: Lap 3 out-lap excluded, Laps 4/5/6 clean, Lap 7 incomplete excluded
    assert mod_laps[3].summary.is_clean is False
    assert mod_laps[4].summary.is_clean is True
    assert mod_laps[5].summary.is_clean is True
    assert mod_laps[6].summary.is_clean is True
    assert mod_laps[4].summary.duration_sec == pytest.approx(105.833, abs=0.05)
    assert mod_laps[6].summary.duration_sec == pytest.approx(105.500, abs=0.05)
    assert mod_laps[7].summary.is_clean is False
