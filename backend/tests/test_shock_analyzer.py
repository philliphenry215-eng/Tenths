"""Tests for iRacing Shock Tuning User Guide engine: 1.5 in/s transition, histograms, slope, and tie-down rules."""

from __future__ import annotations

import numpy as np

from app.cars import get_car_adapter
from app.physics.shock_analyzer import (
    LS_HS_TRANSITION_IN_S,
    analyze_shocks_with_guide,
    compute_lap_shock_histograms_60hz,
    compute_lap_shock_histograms_from_profile,
    compute_shock_histogram_from_velocity,
    normalize_shock_histogram_dict,
)


def _balanced_setup():
    adapter = get_car_adapter(car_path="stockcars chevycamarozl12022", car_id=139)
    return adapter.extract_setup({}, {}).model_copy(
        update={
            "lf_ls_comp": 5.0,
            "lf_hs_comp": 5.0,
            "lf_hs_comp_slope": 5.0,
            "lf_ls_reb": 5.0,
            "lf_hs_reb": 5.0,
            "lf_hs_reb_slope": 5.0,
            "rf_ls_comp": 5.0,
            "rf_hs_comp": 5.0,
            "rf_hs_comp_slope": 5.0,
            "rf_ls_reb": 5.0,
            "rf_hs_reb": 5.0,
            "rf_hs_reb_slope": 5.0,
            "lr_ls_comp": 5.0,
            "lr_hs_comp": 5.0,
            "lr_hs_comp_slope": 5.0,
            "lr_ls_reb": 5.0,
            "lr_hs_reb": 5.0,
            "lr_hs_reb_slope": 5.0,
            "rr_ls_comp": 5.0,
            "rr_hs_comp": 5.0,
            "rr_hs_comp_slope": 5.0,
            "rr_ls_reb": 5.0,
            "rr_hs_reb": 5.0,
            "rr_hs_reb_slope": 5.0,
        }
    )


def _balanced_hist() -> dict:
    # Gaussian centered in Low-Speed (< 1.5 in/s)
    rng = np.random.default_rng(7)
    return compute_shock_histogram_from_velocity(rng.normal(0.0, 0.8, size=4000))


def test_shock_histogram_1_5_in_s_transition_and_example_01_high_speed_shoulders() -> None:
    """Example 01 (Guide p. 13): High HS shoulders (> 1.5 in/s) trigger soften HS recommendations."""
    assert LS_HS_TRANSITION_IN_S == 1.5
    # Construct bimodal distribution with heavy outer > 1.5 in/s shoulders on bump and rebound
    vel = np.concatenate([
        np.full(350, -2.2),
        np.full(150, -0.7),
        np.full(150, 0.7),
        np.full(350, 2.2),
    ])
    h = compute_shock_histogram_from_velocity(vel)
    assert h["hi_reb_pct"] == 35.0
    assert h["hi_bump_pct"] == 35.0
    assert h["lo_reb_pct"] == 15.0
    assert h["lo_bump_pct"] == 15.0
    assert h["hs_shoulder_ratio"] > 1.0

    bal = _balanced_hist()
    analysis = analyze_shocks_with_guide(
        {"source": "60hz_shock_vel", "corners": {"lf": h, "rf": bal, "lr": bal, "rr": bal}},
        _balanced_setup(),
        track_type="intermediate_oval",
        run_mode="race",
    )
    assert analysis is not None
    lf = next(c for c in analysis["corners"] if c["corner"] == "lf")
    assert lf["status"] == "excessive_high_speed"
    assert lf["suggested_clicks"]["lf_hs_comp"] == 4.0
    assert lf["suggested_clicks"]["lf_hs_reb"] == 4.0


def test_shock_histogram_example_02_excessive_ls_compression() -> None:
    """Example 02 (Guide p. 14): High LS bump vs low LS rebound recommends +LS Rebound / -LS Comp."""
    vel = np.concatenate([
        np.full(120, -1.75),
        np.full(90, -2.25),
        np.full(50, -3.25),
        np.full(160, -0.7),
        np.full(300, 0.7),
        np.full(130, 1.75),
        np.full(100, 2.25),
        np.full(50, 3.25),
    ])
    h = compute_shock_histogram_from_velocity(vel)
    assert h["ls_imbalance_pct"] >= 6.0

    bal = _balanced_hist()
    analysis = analyze_shocks_with_guide(
        {"source": "60hz_shock_vel", "corners": {"lf": bal, "rf": bal, "lr": h, "rr": bal}},
        _balanced_setup(),
        track_type="intermediate_oval",
        run_mode="race",
    )
    assert analysis is not None
    lr = next(c for c in analysis["corners"] if c["corner"] == "lr")
    assert lr["status"] == "excessive_ls_comp"
    assert lr["suggested_clicks"]["lr_ls_reb"] == 6.0
    assert lr["suggested_clicks"]["lr_ls_comp"] == 4.0


def test_shock_slope_guidance_smooth_vs_bumpy_and_superspeedway_tiedown() -> None:
    """Guide p. 11 & p. 4/9: Smooth surface with stiff slopes recommends Digressive; SS Q respects aero tie-down."""
    bal = _balanced_hist()
    stiff_slope_setup = _balanced_setup().model_copy(
        update={
            "lf_hs_comp_slope": 9.0,
            "lf_hs_reb_slope": 9.0,
            "rf_ls_reb": 9.0,
            "rf_hs_comp": 2.0,
            "rf_ls_comp": 10.0,
        }
    )
    analysis = analyze_shocks_with_guide(
        {"source": "60hz_shock_vel", "corners": {"lf": bal, "rf": bal, "lr": bal, "rr": bal}},
        stiff_slope_setup,
        track_type="superspeedway",
        run_mode="qualifying",
    )
    assert analysis is not None
    assert analysis["surface_class"] == "smooth"
    lf = next(c for c in analysis["corners"] if c["corner"] == "lf")
    rf = next(c for c in analysis["corners"] if c["corner"] == "rf")
    assert lf["status"] == "slope_mismatch_smooth"
    assert lf["suggested_clicks"]["lf_hs_comp_slope"] == 7.0
    # In Superspeedway Qualifying, RF high rebound vs low comp is recognized as intentional Aero Tie-Down!
    assert rf["status"] == "aero_tiedown"


def test_iracing_shock_vel_positive_is_rebound_and_legacy_flips() -> None:
    """iRacing ShockVel is + on extension (Rebound) and - on compression (Bump)."""
    # 60Hz extension: ShockVel > 0 (+0.02 m/s = ~0.79 in/s Rebound)
    n = 120
    mask = np.ones(n, dtype=bool)
    vel_channels = {
        "LFshockVel": np.full(n, 0.02, dtype=np.float64),
        "RFshockVel": np.full(n, 0.015, dtype=np.float64),
        "LRshockVel": np.full(n, -0.01, dtype=np.float64),
        "RRshockVel": np.full(n, -0.01, dtype=np.float64),
    }
    h60 = compute_lap_shock_histograms_60hz(vel_channels, mask, tick_rate=60)
    assert h60 is not None
    assert h60["sign_version"] == 2
    assert h60["corners"]["lf"]["lo_reb_pct"] == 100.0
    assert h60["corners"]["lf"]["lo_bump_pct"] == 0.0
    assert h60["corners"]["lf"]["ls_imbalance_pct"] == -100.0
    assert h60["corners"]["lr"]["lo_bump_pct"] == 100.0

    # Matches ShockDefl fallback when deflection decreases over time (extension = rebound)
    dt = 1.0 / 60.0
    defl_m = np.linspace(0.05, 0.05 - 0.02 * dt * (n - 1), n)
    defl_channels = {
        "LFshockDefl": defl_m,
        "RFshockDefl": defl_m,
        "LRshockDefl": defl_m,
        "RRshockDefl": defl_m,
    }
    hdefl = compute_lap_shock_histograms_60hz(defl_channels, mask, tick_rate=60)
    assert hdefl is not None
    assert hdefl["corners"]["lf"]["lo_reb_pct"] == 100.0

    # Legacy stored 60hz_shock_vel (missing sign_version) flips on read + recommends 2 clicks for >=20% imb
    legacy_iowa = {
        "source": "60hz_shock_vel",
        "corners": {
            "lf": {
                "avg_reb_in_s": 0.45,
                "avg_bump_in_s": 0.72,
                "hi_reb_pct": 8.0,
                "lo_reb_pct": 20.5,
                "lo_bump_pct": 62.4,
                "hi_bump_pct": 9.1,
                "total_hi_pct": 17.1,
                "ls_imbalance_pct": 41.9,
                "hs_imbalance_pct": 1.1,
                "hs_shoulder_ratio": 0.25,
                "bin_centers_in_s": [-5.75 + 0.5 * i for i in range(24)],
                "pct_by_bin": [0.0] * 12 + [30.0, 20.0, 12.4] + [0.0] * 9,
            },
            "rf": _balanced_hist(),
            "lr": _balanced_hist(),
            "rr": _balanced_hist(),
        },
    }
    upgraded = compute_lap_shock_histograms_from_profile({"shock_histograms": legacy_iowa})
    assert upgraded is not None
    assert upgraded["sign_version"] == 2
    lf_up = upgraded["corners"]["lf"]
    assert lf_up["lo_reb_pct"] == 62.4
    assert lf_up["lo_bump_pct"] == 20.5
    assert lf_up["ls_imbalance_pct"] == -41.9
    assert lf_up["pct_by_bin"][11] == 30.0

    # Verify normalizing an already v2 dict is a safe idempotent no-op
    assert normalize_shock_histogram_dict(upgraded)["corners"]["lf"]["lo_reb_pct"] == 62.4

    iowa_setup = _balanced_setup().model_copy(update={"lf_ls_reb": 10.0, "lf_ls_comp": 1.0})
    analysis = analyze_shocks_with_guide(upgraded, iowa_setup, track_type="short_oval", run_mode="race")
    assert analysis is not None
    lf_rep = next(c for c in analysis["corners"] if c["corner"] == "lf")
    assert lf_rep["status"] == "excessive_ls_reb"
    assert lf_rep["suggested_clicks"]["lf_ls_reb"] == 8.0
    assert lf_rep["suggested_clicks"]["lf_ls_comp"] == 3.0
