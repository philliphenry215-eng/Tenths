"""Tests for auto_learner caching so background 8s sync polls stay instant."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from app.services import auto_learner


def test_sync_skips_repeated_calibration_when_no_new_files(tmp_path: Path) -> None:
    db_path = tmp_path / "tenths_test.db"
    watch_dir = tmp_path / "telemetry"
    watch_dir.mkdir()

    fake_sessions = [
        {
            "id": 1,
            "file_name": "run1.ibt",
            "file_path": str(watch_dir / "run1.ibt"),
            "car_path": "fordmustanggt3",
            "track_name": "roadamerica",
            "has_physics_profile": True,
        }
    ]

    auto_learner._TIMING_REFRESHED_DBS.clear()
    auto_learner._CALIBRATION_CHECKED_SIG.clear()

    with (
        patch.object(auto_learner, "refresh_stale_sessions_timing") as mock_timing,
        patch.object(auto_learner, "list_sessions", return_value=fake_sessions),
        patch.object(auto_learner, "auto_calibrate_if_needed", return_value=None) as mock_cal,
    ):
        res1 = auto_learner.sync_telemetry_library([(watch_dir, "Test")], db_path=db_path)
        assert res1["imported_count"] == 0
        assert mock_timing.call_count == 1
        assert mock_cal.call_count == 1

        # Second no-op poll should skip both timing refresh and calibration check
        res2 = auto_learner.sync_telemetry_library([(watch_dir, "Test")], db_path=db_path)
        assert res2["imported_count"] == 0
        assert mock_timing.call_count == 1
        assert mock_cal.call_count == 1

    # When a new session appears for the same car/track, calibration check runs again
    fake_sessions_v2 = fake_sessions + [
        {
            "id": 2,
            "file_name": "run2.ibt",
            "file_path": str(watch_dir / "run2.ibt"),
            "car_path": "fordmustanggt3",
            "track_name": "roadamerica",
            "has_physics_profile": True,
        }
    ]
    with (
        patch.object(auto_learner, "refresh_stale_sessions_timing") as mock_timing2,
        patch.object(auto_learner, "list_sessions", return_value=fake_sessions_v2),
        patch.object(auto_learner, "auto_calibrate_if_needed", return_value=None) as mock_cal2,
    ):
        auto_learner.sync_telemetry_library([(watch_dir, "Test")], db_path=db_path)
        assert mock_timing2.call_count == 0
        assert mock_cal2.call_count == 1
