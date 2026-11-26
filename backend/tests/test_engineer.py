"""Tests for Phase 4 Setup Engineer health audit, Setup-vs-Driver debrief, click advisor, and cross-track memory."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.cars import get_car_adapter
from app.db import list_track_profiles
from app.main import app
from app.physics.engineer import (
    _build_health_checks,
    _build_recommendations,
    _compute_fingerprint_similarity,
    _session_chronological_key,
    CornerDiagnosticItem,
    build_engineer_report,
    classify_track_archetype,
    compute_track_fingerprint,
)
from tests.conftest import build_synthetic_ibt


def _make_synthetic_profile(
    *,
    hs_rr_mm: float = 8.0,
    min_split_mm: float = 8.0,
    rear_bs_in_corner: bool = False,
    countersteer_bins: int = 0,
    rear_spring_n_mm: float = 195.0,
) -> dict[str, list[float]]:
    n = 1000
    pct = np.linspace(0.0, 0.999, n)
    spd = np.full(n, 72.0)  # ~259 km/h baseline straight/banking
    thr = np.full(n, 1.0)
    brk = np.zeros(n)
    brk_abs = np.zeros(n)
    ay = np.zeros(n)
    ax = np.zeros(n)
    yr = np.zeros(n)
    st = np.zeros(n)

    # Corner 1: slow hairpin around bins 200..260 (20-26%)
    spd[170:260] = 28.0
    brk[170:205] = 0.8
    thr[170:235] = 0.0
    ay[200:260] = 13.0
    yr[200:260] = 0.42
    st[200:260] = 0.42 * 2.72 / 28.0 * 18.5

    # Corner 2: exit acceleration 260..320
    spd[260:320] = np.linspace(30.0, 52.0, 60)
    thr[260:320] = 0.98
    ax[260:320] = 3.2

    lf_rh = np.full(n, 32.0)
    rf_rh = np.full(n, 30.0)
    lr_rh = np.full(n, 30.0)
    rr_rh = np.full(n, hs_rr_mm + 18.0)
    cfsr = np.full(n, 30.0)

    # High-speed banking zone (750..880)
    ay[750:880] = 14.0
    yr[750:880] = 0.22
    st[750:880] = 0.22 * 2.72 / 72.0 * 18.5
    rr_rh[750:880] = hs_rr_mm
    lr_rh[750:880] = max(2.0, hs_rr_mm + 4.0)

    # Braking nose-dive
    cfsr[185:205] = min_split_mm
    lf_rh[185:205] = min_split_mm + 2.0
    rf_rh[185:205] = min_split_mm + 2.0

    # Corner exit squat when soft rear spring
    if rear_spring_n_mm < 175.0:
        lr_rh[260:320] = 34.0
        rr_rh[260:320] = 34.0
        lf_rh[260:320] = 48.0
        rf_rh[260:320] = 48.0
    else:
        lr_rh[260:320] = 41.0
        rr_rh[260:320] = 41.0
        lf_rh[260:320] = 46.0
        rf_rh[260:320] = 46.0

    if countersteer_bins > 0:
        k = min(countersteer_bins, 40)
        st[210 : 210 + k] = -0.35  # opposite sign to positive yaw_rate

    lr_comp = np.full(n, 8.0)
    rr_comp = np.full(n, 8.0)
    if rear_bs_in_corner:
        rr_comp[200:250] = 20.0  # exceeds 15 mm bump gap inside Corner 1

    elapsed = np.linspace(0.0, 90.0, n)
    return {
        "lap_dist_pct": pct.tolist(),
        "elapsed_sec": elapsed.tolist(),
        "speed_mps": spd.tolist(),
        "lf_rh_mm": lf_rh.tolist(),
        "rf_rh_mm": rf_rh.tolist(),
        "lr_rh_mm": lr_rh.tolist(),
        "rr_rh_mm": rr_rh.tolist(),
        "cfsr_rh_mm": cfsr.tolist(),
        "steer_rad": st.tolist(),
        "yaw_rate_rad_s": yr.tolist(),
        "lat_accel_mps2": ay.tolist(),
        "long_accel_mps2": ax.tolist(),
        "throttle": thr.tolist(),
        "brake": brk.tolist(),
        "brake_abs": brk_abs.tolist(),
        "lf_shock_comp_mm": np.full(n, 10.0).tolist(),
        "rf_shock_comp_mm": np.full(n, 10.0).tolist(),
        "lr_shock_comp_mm": lr_comp.tolist(),
        "rr_shock_comp_mm": rr_comp.tolist(),
    }


def _make_corners(rear_bs_pct: float = 0.0, cs_bins: int = 0, min_split: float = 8.0) -> list[CornerDiagnosticItem]:
    return [
        CornerDiagnosticItem(
            corner_number=1,
            label="Turn 1 (Left)",
            short_label="T1",
            direction="Left",
            speed_class="Slow",
            start_pct=20.0,
            end_pct=26.0,
            min_speed_kph=100.8,
            base_us_deg=0.04,
            rear_bump_stop_pct=rear_bs_pct,
            min_splitter_mm=min_split,
            countersteer_bins=cs_bins,
            steer_activity_deg_s=28.0,
        )
    ]


def test_health_checks_and_recommendations_cover_real_failure_modes(tmp_path: Path) -> None:
    adapter = get_car_adapter("fordmustanggt3")
    from app.parser import read_ibt

    syn = build_synthetic_ibt(tmp_path / "syn_base.ibt", rear_arb=3)
    ibt = read_ibt(syn)
    setup = adapter.extract_setup(ibt.car_setup, ibt.driver_info)

    # 1. Healthy baseline
    prof_ok = _make_synthetic_profile(hs_rr_mm=6.0, min_split_mm=6.5, rear_bs_in_corner=False, countersteer_bins=0)
    setup_ok = setup.model_copy(update={"rear_spring_n_mm": 195.0, "front_spring_n_mm": 150.0, "front_bump_gap_mm": 6.0, "rear_bump_gap_mm": 22.0})
    lap_row = {"lap_number": 2, "is_clean": True, "duration_sec": 90.0, "bottoming_pct": 0.0, "min_rr_mm": 6.0, "min_cfsr_mm": 6.5}
    checks_ok, flags_ok = _build_health_checks(
        session={"raw_car_setup": ibt.car_setup},
        selected_lap=lap_row,
        all_laps_with_prof=[{**lap_row, "binned_profile": prof_ok}],
        setup=setup_ok,
        adapter=adapter,
        corners=_make_corners(rear_bs_pct=2.0, cs_bins=0, min_split=6.5),
        profile=prof_ok,
        spin_laps=[],
    )
    by_k_ok = {c.key: c for c in checks_ok}
    assert by_k_ok["banking_floor"].status == "optimized"
    assert by_k_ok["splitter_margin"].status == "optimized"
    assert by_k_ok["bump_stop_compliance"].status == "optimized"
    assert by_k_ok["exit_pitch"].status == "optimized"
    assert by_k_ok["rear_stability"].status == "optimized"

    # 2. Tail-happy + low braking splitter + spin lap -> recommends Rear ARB -1 & Front Bump Gap -2
    prof_edge = _make_synthetic_profile(hs_rr_mm=5.0, min_split_mm=0.7, rear_bs_in_corner=False, countersteer_bins=12)
    setup_edge = setup.model_copy(update={"front_spring_n_mm": 150.0, "rear_spring_n_mm": 195.0, "front_bump_gap_mm": 8.0, "rear_bump_gap_mm": 22.0, "rear_arb_blades": 3.0})
    lap_edge = {"lap_number": 5, "is_clean": True, "duration_sec": 90.0, "bottoming_pct": 0.0, "min_rr_mm": 5.0, "min_cfsr_mm": 0.7}
    checks_edge, flags_edge = _build_health_checks(
        session={"raw_car_setup": ibt.car_setup},
        selected_lap=lap_edge,
        all_laps_with_prof=[{**lap_edge, "binned_profile": prof_edge}],
        setup=setup_edge,
        adapter=adapter,
        corners=_make_corners(rear_bs_pct=3.0, cs_bins=12, min_split=0.7),
        profile=prof_edge,
        spin_laps=[3],
    )
    by_k_edge = {c.key: c for c in checks_edge}
    assert by_k_edge["splitter_margin"].status == "action"
    assert by_k_edge["rear_stability"].status == "action"

    recs_edge, combined = _build_recommendations(setup=setup_edge, adapter=adapter, checks=checks_edge, flags=flags_edge)
    rec_ids = {r.id for r in recs_edge}
    assert "protect_front_splitter" in rec_ids
    assert "calm_rear_snap" in rec_ids
    assert combined["front_bump_gap_mm"] == pytest.approx(6.0)
    assert combined["rear_arb_blades"] == pytest.approx(2.0)

    # 3. Over-tight rear bump stop slamming in corner -> opens rear bump gap
    prof_bs = _make_synthetic_profile(hs_rr_mm=7.0, min_split_mm=4.5, rear_bs_in_corner=True)
    setup_bs = setup.model_copy(update={"rear_bump_gap_mm": 15.0, "rear_spring_n_mm": 195.0})
    checks_bs, flags_bs = _build_health_checks(
        session={"raw_car_setup": ibt.car_setup},
        selected_lap=lap_row,
        all_laps_with_prof=[{**lap_row, "binned_profile": prof_bs}],
        setup=setup_bs,
        adapter=adapter,
        corners=_make_corners(rear_bs_pct=42.0, cs_bins=0, min_split=4.5),
        profile=prof_bs,
        spin_laps=[],
    )
    by_k_bs = {c.key: c for c in checks_bs}
    assert by_k_bs["bump_stop_compliance"].status == "action"
    recs_bs, combined_bs = _build_recommendations(setup=setup_bs, adapter=adapter, checks=checks_bs, flags=flags_bs)
    assert any(r.id == "open_rear_bump_gap" for r in recs_bs)
    assert combined_bs["rear_bump_gap_mm"] > 15.0


def test_chronological_sort_and_track_fingerprint_similarity() -> None:
    # Out-of-order import IDs should still sort chronologically by embedded timestamp
    s_new = {"id": 1, "file_name": "fordmustanggt3_daytona 2011 road 2026-11-25 22-33-44.ibt", "imported_at": "2026-11-26T01:00:00Z"}
    s_old = {"id": 2, "file_name": "fordmustanggt3_daytona 2011 road 2026-11-25 21-17-42.ibt", "imported_at": "2026-11-26T02:00:00Z"}
    assert sorted([s_new, s_old], key=_session_chronological_key)[0]["id"] == 2

    # Oval fingerprint similarity: Kentucky-style 1.5mi oval matches high-speed oval template higher than slow technical road
    kentucky_fp = {
        "max_speed_kph": 284.0,
        "mean_speed_kph": 252.0,
        "full_throttle_pct": 84.0,
        "heavy_braking_pct": 0.6,
        "high_speed_corner_pct": 52.0,
        "slow_corner_pct": 0.0,
        "curb_bump_severity": 11.0,
    }
    assert classify_track_archetype(kentucky_fp) == "High-Speed Oval / Tri-Oval"
    sim_kansas = _compute_fingerprint_similarity(
        kentucky_fp,
        {
            "max_speed_kph": 285.0,
            "mean_speed_kph": 255.0,
            "full_throttle_pct": 85.0,
            "heavy_braking_pct": 0.5,
            "high_speed_corner_pct": 55.0,
            "slow_corner_pct": 0.0,
            "curb_bump_severity": 10.0,
        },
    )
    sim_sebring = _compute_fingerprint_similarity(
        kentucky_fp,
        {
            "max_speed_kph": 242.0,
            "mean_speed_kph": 142.0,
            "full_throttle_pct": 48.0,
            "heavy_braking_pct": 20.0,
            "high_speed_corner_pct": 10.0,
            "slow_corner_pct": 28.0,
            "curb_bump_severity": 32.0,
        },
    )
    assert sim_kansas > 85.0
    assert sim_kansas > sim_sebring + 40.0

    # Direct fingerprint computation smoke check
    prof = _make_synthetic_profile()
    computed = compute_track_fingerprint(prof, track_length_km=5.729)
    assert computed["max_speed_kph"] > 200.0
    assert computed["track_length_km"] == pytest.approx(5.729)


def test_engineer_api_endpoint_and_track_profiles(temp_db: Path, tmp_path: Path) -> None:
    p_old = build_synthetic_ibt(tmp_path / "fordmustanggt3_test road 2026-11-25 20-00-00.ibt", rear_wing_deg=2, rear_arb=4)
    p_new = build_synthetic_ibt(tmp_path / "fordmustanggt3_test road 2026-11-25 21-00-00.ibt", rear_wing_deg=1, rear_arb=3)

    with TestClient(app) as client:
        # Import newest first so out-of-order chronological fallback is exercised end-to-end
        r_new = client.post("/api/sessions/import", json={"file_path": str(p_new)})
        r_old = client.post("/api/sessions/import", json={"file_path": str(p_old)})
        assert r_new.status_code == 200
        assert r_old.status_code == 200

        sid_new = r_new.json()["session_id"]
        sid_old = r_old.json()["session_id"]

        r_eng = client.get(f"/api/sessions/{sid_new}/engineer?target_archetype=high_speed_oval")
        assert r_eng.status_code == 200
        payload = r_eng.json()

        assert len(payload["health_checks"]) == 7
        assert payload["debrief"] is not None
        assert payload["debrief"]["compare_session_id"] == sid_old
        assert len(payload["debrief"]["v1_setup_changes"]) == 2
        assert payload["transfer_memory"]["selected_target_archetype"] == "high_speed_oval"
        assert len(payload["transfer_memory"]["saved_track_matches"]) == 1

        profiles = list_track_profiles(car_path="fordmustanggt3", db_path=temp_db)
        assert len(profiles) == 1
        assert profiles[0]["session_count"] == 2
