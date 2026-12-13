"""Application services for on-demand .ibt telemetry inspection and overlays."""

from .auto_learner import (
    auto_calibrate_if_needed,
    has_at_least_one_complete_lap,
    ingest_ibt_file,
    sync_telemetry_library,
)
from .ibt_inspector import (
    build_car_spatial_setup,
    build_multi_lap_shock_histograms,
    evaluate_watch_metrics_for_lap,
    get_ibt_lap_channels,
    get_ibt_lap_overlay,
    get_ibt_multi_lap_overlay,
    get_ibt_overview,
    get_math_catalog_for_scope,
    get_session_lap_summaries,
    preview_ibt_math_formula,
    refresh_stale_sessions_timing,
)
from .updater import (
    check_for_updates,
    get_update_status,
    install_downloaded_update,
    start_update_download,
)

__all__ = [
    "auto_calibrate_if_needed",
    "build_car_spatial_setup",
    "build_multi_lap_shock_histograms",
    "check_for_updates",
    "evaluate_watch_metrics_for_lap",
    "get_ibt_lap_channels",
    "get_ibt_lap_overlay",
    "get_ibt_multi_lap_overlay",
    "get_ibt_overview",
    "get_math_catalog_for_scope",
    "get_session_lap_summaries",
    "get_update_status",
    "has_at_least_one_complete_lap",
    "ingest_ibt_file",
    "install_downloaded_update",
    "preview_ibt_math_formula",
    "refresh_stale_sessions_timing",
    "start_update_download",
    "sync_telemetry_library",
]
