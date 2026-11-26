export interface LocalIbtFile {
  file_name: string;
  file_path: string;
  size_mb: number;
  already_imported: boolean;
  session_id: number | null;
  source_folder?: string;
  modified_epoch?: number;
  is_ready?: boolean;
}

export interface SessionListItem {
  id: number;
  file_name: string;
  imported_at: string;
  car_path: string;
  car_name: string;
  has_physics_profile?: boolean;
  track_name: string;
  track_display_name: string;
  track_temp_c: number | null;
  setup_name: string | null;
  setup_modified: boolean | null;
  best_clean_lap_number: number | null;
  best_clean_lap_time_sec: number | null;
  clean_lap_count: number;
  total_lap_count: number;
}

export interface LapSummaryItem {
  id: number;
  session_id: number;
  lap_number: number;
  row_count: number;
  duration_sec: number;
  is_clean: boolean;
  is_official_lap?: boolean;
  off_track_samples?: number;
  timing_source?: "iracing_official" | "sf_interpolated" | "tick_span" | string;
  exclusion_reason: string | null;
  min_dist_pct: number;
  max_dist_pct: number;
  pit_samples: number;
  fuel_start_l: number | null;
  fuel_end_l: number | null;
  fuel_avg_l: number | null;
  min_speed_mps: number;
  max_speed_mps: number;
  live_brake_bias_pct: number | null;
  ride_height_source: string;
  hs_avg_lf_mm: number | null;
  hs_avg_rf_mm: number | null;
  hs_avg_lr_mm: number | null;
  hs_avg_rr_mm: number | null;
  hs_avg_cfsr_mm: number | null;
  min_lf_mm: number | null;
  min_rf_mm: number | null;
  min_lr_mm: number | null;
  min_rr_mm: number | null;
  min_cfsr_mm: number | null;
  bottoming_pct: number | null;
}

export interface SetupParameterSpec {
  key: string;
  label: string;
  category: string;
  unit: string;
  step: number;
  min_val: number;
  max_val: number;
  bounds_verified: boolean;
  plain_english: string;
  plus_effect: string;
  minus_effect: string;
  beginner_tip: string;
}

export interface CanonicalGT3Setup {
  car_path: string;
  car_name: string;
  setup_name: string | null;
  setup_modified: boolean | null;
  front_rh_mm: number;
  rear_rh_mm: number;
  lf_rh_mm: number;
  rf_rh_mm: number;
  lr_rh_mm: number;
  rr_rh_mm: number;
  center_splitter_rh_mm: number | null;
  static_rake_mm: number;
  rear_wing_deg: number;
  front_spring_n_mm: number;
  rear_spring_n_mm: number;
  front_bump_gap_mm: number;
  rear_bump_gap_mm: number;
  front_arb_blades: number;
  rear_arb_blades: number;
  yaml_brake_bias_pct: number;
  effective_brake_bias_pct: number;
  brake_bias_source: "live_telemetry" | "yaml_garage";
  brake_bias_override_delta_pct: number;
  diff_preload_nm: number;
  iracing_front_downforce_pct: number | null;
  [key: string]: unknown;
}

export interface ObservedBound {
  min_observed: number;
  max_observed: number;
  session_count: number;
}

export interface CalibrationInfo {
  status: string;
  badge: string;
  car_path?: string;
  track_name?: string | null;
  version?: number;
  sample_pair_count: number;
  multipliers: Record<string, number>;
  ride_height_rmse_mm: number | null;
  balance_rmse_deg: number | null;
  created_at?: string;
  notes?: string | null;
}

export interface BaselineResponse {
  session: {
    id: number;
    file_name: string;
    car_path: string;
    car_name: string;
    has_physics_profile?: boolean;
    track_name: string;
    track_display_name: string;
    track_length_km: number | null;
    track_temp_c: number | null;
    air_temp_c: number | null;
    setup_name: string | null;
    setup_modified: boolean | null;
  };
  canonical_setup: CanonicalGT3Setup;
  live_override_notes: string[];
  laps: LapSummaryItem[];
  selected_lap: LapSummaryItem;
  profile: Record<string, number[]>;
  parameter_specs: SetupParameterSpec[];
  observed_bounds: Record<string, ObservedBound>;
  calibration: CalibrationInfo;
}

export interface GarageChangeItem {
  key: string;
  label: string;
  category: string;
  unit: string;
  from_value: number;
  to_value: number;
  delta_value: number;
  delta_clicks: number | null;
  instruction: string;
  plain_english_effect: string;
  beginner_tip: string;
  tech_status: "verified_from_your_data" | "check_tech_in_garage" | "likely_fails_tech";
}

export interface PhaseBalanceSummary {
  phase: string;
  sample_count: number;
  baseline_us_deg: number;
  simulated_us_deg: number;
  delta_us_deg: number;
  shift_label: string;
  feel_strength: string;
}

export interface CornerImpactItem {
  corner_number: number;
  label: string;
  short_label: string;
  direction: "Left" | "Right" | "Chicane";
  speed_class: "Slow" | "Medium" | "Fast";
  start_pct: number;
  end_pct: number;
  zoom_start_pct: number;
  zoom_end_pct: number;
  min_speed_kph: number;
  max_speed_kph: number;
  peak_lat_g: number;
  d_front_rh_mm: number;
  d_rear_rh_mm: number;
  min_rr_base_mm: number;
  min_rr_sim_mm: number;
  min_splitter_base_mm: number;
  min_splitter_sim_mm: number;
  base_us_deg: number;
  sim_us_deg: number;
  delta_us_deg: number;
  shift_label: string;
  feel_strength: string;
  driver_takeaway: string;
}

export interface BottomingZone {
  start_pct: number;
  end_pct: number;
  min_rh_mm: number;
  location_label: string;
}

export interface SimulateResponse {
  session_id: number;
  lap_number: number;
  live_override_notes: string[];
  calibration: CalibrationInfo;
  overall_verdict: string;
  baseline_setup: CanonicalGT3Setup;
  target_setup: CanonicalGT3Setup;
  race_engineer_summary: string[];
  garage_change_sheet: {
    changes: GarageChangeItem[];
    tech_reminders: string[];
  };
  corners: CornerImpactItem[];
  aero_summary: {
    hs_avg_lf_base_mm: number;
    hs_avg_rf_base_mm: number;
    hs_avg_lr_base_mm: number;
    hs_avg_rr_base_mm: number;
    hs_avg_cfsr_base_mm: number;
    hs_avg_lf_sim_mm: number;
    hs_avg_rf_sim_mm: number;
    hs_avg_lr_sim_mm: number;
    hs_avg_rr_sim_mm: number;
    hs_avg_cfsr_sim_mm: number;
    min_lf_base_mm: number;
    min_rf_base_mm: number;
    min_lr_base_mm: number;
    min_rr_base_mm: number;
    min_cfsr_base_mm: number;
    min_lf_sim_mm: number;
    min_rf_sim_mm: number;
    min_lr_sim_mm: number;
    min_rr_sim_mm: number;
    min_cfsr_sim_mm: number;
    bottoming_pct_base: number;
    bottoming_pct_sim: number;
    splitter_stall_pct_base: number;
    splitter_stall_pct_sim: number;
    mean_d_aero_bal_pct: number;
    hs_d_aero_bal_pct: number;
    bottoming_zones_sim: BottomingZone[];
    splitter_zones_sim: BottomingZone[];
  };
  balance_summary: {
    lltd_front_base: number;
    lltd_front_sim: number;
    d_lltd_front: number;
    phases: Record<string, PhaseBalanceSummary>;
  };
  traces: {
    lap_dist_pct: number[];
    speed_mps: number[];
    phase_labels: string[];
    lf_rh_base_mm: number[];
    rf_rh_base_mm: number[];
    lr_rh_base_mm: number[];
    rr_rh_base_mm: number[];
    cfsr_rh_base_mm: number[];
    lf_rh_sim_mm: number[];
    rf_rh_sim_mm: number[];
    lr_rh_sim_mm: number[];
    rr_rh_sim_mm: number[];
    cfsr_rh_sim_mm: number[];
    rake_base_mm: number[];
    rake_sim_mm: number[];
    d_aero_bal_pct: number[];
    us_base_deg: number[];
    us_sim_deg: number[];
    d_us_deg: number[];
  };
}

export interface SetupDiffItem {
  key: string;
  label: string;
  category: string;
  unit: string;
  baseline_value: number;
  modified_value: number;
  delta_value: number;
  delta_clicks: number | null;
  direction: "increased" | "decreased";
  plain_english_effect: string;
  beginner_tip: string;
}

export interface CompareResponse {
  selection_mode: string;
  baseline: {
    session_id: number;
    file_name: string;
    lap: LapSummaryItem;
    setup: CanonicalGT3Setup;
  };
  modified: {
    session_id: number;
    file_name: string;
    lap: LapSummaryItem;
    setup: CanonicalGT3Setup;
  };
  live_override_notes: string[];
  v1_setup_diffs: SetupDiffItem[];
  v2_context_diffs: Array<{
    key: string;
    label: string;
    unit: string;
    baseline: number;
    modified: number;
    delta: number;
    note: string;
  }>;
  telemetry_deltas: Record<string, number | null>;
  rsi_pair_eligibility: {
    eligible_for_rsi_calibration: boolean;
    same_car: boolean;
    same_track: boolean;
    both_laps_clean: boolean;
    v1_setup_changes_count: number;
    track_temp_delta_c: number | null;
    fuel_delta_l: number | null;
    reasons: string[];
  };
}

export interface CalibrationStatusResponse {
  car_path: string;
  track_name: string | null;
  active: CalibrationInfo;
  car_global: CalibrationInfo;
  observed_bounds: Record<string, ObservedBound>;
  profile_history: Array<{
    id: number;
    car_path: string;
    track_name: string | null;
    version: number;
    is_active: boolean;
    sample_pair_count: number;
    multipliers: Record<string, number>;
    ride_height_rmse_mm: number | null;
    balance_rmse_deg: number | null;
    created_at: string;
    notes: string | null;
  }>;
  audits: Array<{
    id: number;
    car_path: string;
    track_name: string;
    base_session_id: number;
    target_session_id: number;
    calibration_version: number;
    pred_rh_rmse_before_mm: number | null;
    pred_rh_rmse_after_mm: number | null;
    accepted: boolean;
    rejection_reason: string | null;
    created_at: string;
  }>;
}

export interface CalibrateRunResponse {
  car_path: string;
  track_name: string | null;
  accepted: boolean;
  rejection_reason: string | null;
  pair_count: number;
  rh_rmse_before_mm: number;
  rh_rmse_after_mm: number;
  us_rmse_before_deg: number;
  us_rmse_after_deg: number;
  before_multipliers: Record<string, number>;
  learned_multipliers: Record<string, number>;
  summary: string;
}

export type HealthCheckStatus = "optimized" | "watch" | "action";

export interface HealthCheckItem {
  key: string;
  title: string;
  status: HealthCheckStatus;
  headline: string;
  metric_value: string;
  target_range: string;
  explanation: string;
  evidence: string[];
  affected_corners: string[];
}

export interface RecommendationChangeItem {
  key: string;
  label: string;
  unit: string;
  from_value: number;
  to_value: number;
  delta_value: number;
  delta_clicks: number | null;
}

export interface SetupRecommendation {
  id: string;
  priority: number;
  title: string;
  clicks_summary: string;
  changes: RecommendationChangeItem[];
  target_values: Record<string, number>;
  why_plain_english: string;
  telemetry_proof: string[];
  expected_tradeoff: string;
}

export interface CornerDiagnosticItem {
  corner_number: number;
  label: string;
  short_label: string;
  direction: "Left" | "Right" | "Chicane";
  speed_class: "Slow" | "Medium" | "Fast";
  start_pct: number;
  end_pct: number;
  min_speed_kph: number;
  base_us_deg: number;
  rear_bump_stop_pct: number;
  min_splitter_mm: number;
  countersteer_bins: number;
  steer_activity_deg_s: number;
  dt_delta_sec: number | null;
  min_speed_delta_kph: number | null;
  exit_speed_delta_kph: number | null;
  us_delta_deg: number | null;
  countersteer_delta: number | null;
  rear_bs_delta_pct: number | null;
  steer_activity_delta: number | null;
  braking_start_delta_pct: number | null;
  abs_delta_pct: number | null;
}

export interface DebriefSetupChange {
  key: string;
  label: string;
  unit: string;
  from_value: number;
  to_value: number;
  delta_value: number;
  delta_clicks?: number | null;
}

export interface SessionDebrief {
  compare_session_id: number;
  compare_file_name: string;
  compare_lap_number: number;
  active_lap_time_sec: number;
  compare_lap_time_sec: number;
  lap_time_delta_sec: number;
  fuel_delta_l: number | null;
  fuel_adjusted_delta_sec: number | null;
  track_temp_delta_c: number | null;
  v1_setup_changes: DebriefSetupChange[];
  v2_context_changes: DebriefSetupChange[];
  setup_vs_driver_verdict: string;
  what_improved: string[];
  side_effects: string[];
  corner_comparisons: CornerDiagnosticItem[];
}

export interface TrackMatchItem {
  track_name: string;
  track_display_name: string;
  track_archetype: string;
  similarity_pct: number;
  best_lap_time_sec: number | null;
  session_count: number;
  transfers_well: string[];
  re_tune_on_arrival: string[];
  best_setup_snapshot: Record<string, unknown>;
}

export interface TargetArchetypeOption {
  id: string;
  label: string;
  description: string;
  similarity_to_current_pct: number;
  transfers_directly: string[];
  re_tune_on_arrival: string[];
}

export interface TrackTransferMemory {
  car_path: string;
  car_name: string;
  current_fingerprint: {
    track_name: string;
    track_display_name: string;
    track_length_km: number | null;
    track_archetype: string;
    metrics: Record<string, number>;
  };
  car_global_calibration: CalibrationInfo;
  learned_global_lessons: string[];
  observed_bounds: Record<string, ObservedBound>;
  saved_track_matches: TrackMatchItem[];
  selected_target_archetype: string;
  target_archetype_options: TargetArchetypeOption[];
}

export interface CompareCandidateSession {
  id: number;
  file_name: string;
  best_clean_lap_time_sec: number | null;
  setup_name: string | null;
}

export type RunMode = "qualifying" | "race";

export interface StintLapPoint {
  stint_lap_index: number;
  lap_number: number;
  duration_sec: number;
  fuel_avg_l: number | null;
  fuel_adjusted_sec: number;
  mean_us_deg: number;
  countersteer_bins: number;
  steer_activity_deg_s: number;
}

export interface StintAnalysis {
  clean_lap_count: number;
  run_classification: "short_run" | "medium_stint" | "long_stint";
  pace_trend_label: string;
  pace_delta_early_vs_late_sec: number | null;
  balance_drift_label: string;
  balance_drift_us_deg: number | null;
  countersteer_drift_bins: number | null;
  short_vs_long_summary: string;
  tire_snapshot_summary: string;
  laps: StintLapPoint[];
}

export interface SpeedExperiment {
  id: string;
  priority: number;
  kind: "fix_leak" | "push_boundary";
  goal_tag: "Qualifying Peak" | "Race Long-Run" | "Both";
  title: string;
  clicks_summary: string;
  changes: RecommendationChangeItem[];
  target_values: Record<string, number>;
  why_faster: string;
  boundary_warning: string;
  telemetry_proof: string[];
  envelope_note: string | null;
}

export interface EngineerReportResponse {
  run_mode: RunMode;
  has_physics_profile: boolean;
  session: {
    id: number;
    file_name: string;
    car_path: string;
    car_name: string;
    has_physics_profile?: boolean;
    track_name: string;
    track_display_name: string;
    track_length_km: number | null;
    track_temp_c: number | null;
    setup_name: string | null;
    best_clean_lap_number: number | null;
    best_clean_lap_time_sec: number | null;
  };
  selected_lap: LapSummaryItem;
  spin_incident_laps: number[];
  headline_verdict: string;
  calibration: CalibrationInfo;
  stint_analysis: StintAnalysis;
  experiments: SpeedExperiment[];
  health_checks: HealthCheckItem[];
  recommendations: SetupRecommendation[];
  combined_target_values: Record<string, number>;
  debrief: SessionDebrief | null;
  available_compare_sessions: CompareCandidateSession[];
  corners: CornerDiagnosticItem[];
  transfer_memory: TrackTransferMemory;
}

export interface IbtLapRow {
  lap_number: number;
  duration_sec: number;
  delta_to_best_sec: number | null;
  is_clean: boolean;
  is_official_lap: boolean;
  off_track_samples: number;
  timing_source: string;
  status_label: string;
  exclusion_reason: string | null;
  fuel_start_l: number | null;
  fuel_end_l: number | null;
  fuel_avg_l: number | null;
  fuel_used_l: number | null;
  min_speed_mps: number;
  max_speed_mps: number;
  live_brake_bias_pct: number | null;
}

export interface IbtChannelMeta {
  name: string;
  unit: string;
  desc: string;
  category: string;
}

export interface IbtSetupSection {
  id: string;
  group: string;
  title: string;
  items: Array<{ key: string; label: string; value: string }>;
}

export interface IbtOverviewResponse {
  session: {
    id: number;
    file_name: string;
    car_path: string;
    car_name: string;
    has_physics_profile: boolean;
    track_name: string;
    track_display_name: string;
    track_length_km: number | null;
    track_temp_c: number | null;
    air_temp_c: number | null;
    setup_name: string | null;
    best_clean_lap_number: number | null;
    best_clean_lap_time_sec: number | null;
  };
  file_meta: {
    file_name: string;
    file_available_on_disk: boolean;
    tick_rate: number;
    record_count: number;
    variable_count: number;
  };
  laps: IbtLapRow[];
  stint_dropoff: Array<{
    stint_lap_index: number;
    lap_number: number;
    duration_sec: number;
    fuel_adjusted_sec: number;
    delta_from_lap1_sec: number;
    fuel_avg_l: number | null;
    max_speed_mps: number;
  }>;
  presets: Array<{ id: string; label: string; channels: string[] }>;
  channels_catalog: IbtChannelMeta[];
  setup_sections: IbtSetupSection[];
}

export interface IbtChannelSeries {
  name: string;
  unit: string;
  desc: string;
  values: number[];
  min: number;
  max: number;
  mean: number;
}

export interface IbtLapChannelsResponse {
  session_id: number;
  lap_number: number;
  duration_sec: number;
  lap_dist_pct: number[];
  elapsed_sec: number[];
  channels: Record<string, IbtChannelSeries>;
}

export interface IbtOverlayResponse {
  lap_dist_pct: number[];
  time_delta_sec: number[];
  total_delta_sec: number;
  base: {
    session_id: number;
    file_name: string;
    car_name: string;
    track_display_name: string;
    lap_number: number;
    duration_sec: number;
    channels: Record<string, IbtChannelSeries>;
  };
  comp: {
    session_id: number;
    file_name: string;
    car_name: string;
    track_display_name: string;
    lap_number: number;
    duration_sec: number;
    channels: Record<string, IbtChannelSeries>;
  };
  setup_diffs: Array<{
    key: string;
    label: string;
    base_value: string;
    comp_value: string;
  }>;
}
