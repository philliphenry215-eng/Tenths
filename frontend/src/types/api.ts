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
  recorded_at?: string | null;
  is_starred?: boolean;
  driver_note?: string;
  session_context?: "solo_practice" | "qualifying" | "race";
  car_path: string;
  car_name: string;
  has_physics_profile?: boolean;
  track_name: string;
  track_display_name: string;
  track_temp_c: number | null;
  air_temp_c?: number | null;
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
  front_arb_attached?: boolean | null;
  rear_arb_attached?: boolean | null;
  lf_collar_mm?: number | null;
  rf_collar_mm?: number | null;
  lr_collar_mm?: number | null;
  rr_collar_mm?: number | null;
  cross_weight_pct?: number | null;
  nose_weight_pct?: number | null;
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
  priors?: {
    min_legal_static_rh_mm?: number;
    lr_rh_sensor_offset_mm?: number;
    discipline?: string;
    [key: string]: unknown;
  };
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

export interface WeatherSummary {
  has_heading_map: boolean;
  air_temp_c: number | null;
  track_temp_c: number | null;
  air_density_kg_m3: number;
  density_delta_vs_isa_pct: number;
  air_pressure_pa: number | null;
  relative_humidity_pct: number | null;
  wind_vel_mps: number;
  wind_dir_deg: number;
  wind_compass: string;
  hs_avg_headwind_mps: number;
  peak_tailwind_mps: number;
  peak_tailwind_pct: number | null;
  peak_headwind_mps: number;
  peak_headwind_pct: number | null;
  peak_crosswind_mps: number;
  wind_impact_summary: string;
}

export interface WeatherOverride {
  air_temp_c?: number;
  air_pressure_pa?: number;
  relative_humidity_pct?: number;
  wind_vel_mps?: number;
  wind_dir_deg?: number;
}

export interface AeroTelemetryMeasured {
  weather: WeatherSummary;
  measured_cl_a_front_m2: number | null;
  measured_cl_a_rear_m2: number | null;
  measured_cl_a_total_m2: number | null;
  measured_aero_bal_pct: number | null;
  measured_cd_a_m2: number | null;
  measured_l_over_d: number | null;
  aero_stall_detected: boolean;
  draft_suspected: boolean;
}

export interface AeroForcesSummary {
  ref_speed_kph: number;
  cl_a_front_base_m2: number;
  cl_a_rear_base_m2: number;
  cl_a_total_base_m2: number;
  cd_a_base_m2: number;
  l_over_d_base: number;
  cl_a_front_sim_m2: number;
  cl_a_rear_sim_m2: number;
  cl_a_total_sim_m2: number;
  cd_a_sim_m2: number;
  l_over_d_sim: number;
  df_front_base_n: number;
  df_rear_base_n: number;
  df_total_base_n: number;
  drag_base_n: number;
  df_front_sim_n: number;
  df_rear_sim_n: number;
  df_total_sim_n: number;
  drag_sim_n: number;
  delta_df_total_n: number;
  delta_drag_n: number;
  delta_drag_pct: number;
  delta_top_speed_kph: number;
  est_straight_dt_sec: number;
  est_corner_dt_sec: number;
  est_net_aero_dt_sec: number;
  tradeoff_headline: string;
  base_weather: WeatherSummary;
  sim_weather: WeatherSummary;
  weather_overridden: boolean;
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
  aero_forces?: AeroForcesSummary;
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
  aero_telemetry?: AeroTelemetryMeasured | null;
  stint_analysis: StintAnalysis;
  experiments: SpeedExperiment[];
  health_checks: HealthCheckItem[];
  recommendations: SetupRecommendation[];
  combined_target_values: Record<string, number>;
  debrief: SessionDebrief | null;
  available_compare_sessions: CompareCandidateSession[];
  corners: CornerDiagnosticItem[];
  transfer_memory: TrackTransferMemory;
  watch_metric_alerts?: WatchMetricEval[];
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
  is_math?: boolean;
  is_builtin?: boolean;
}

export interface IbtMathChannel {
  id: number | null;
  channel_key: string;
  name: string;
  formula: string;
  unit: string;
  description: string;
  scope_type: IbtLayoutScopeType;
  scope_value: string;
  is_math: boolean;
  is_builtin: boolean;
  is_discrete?: boolean;
  dependencies: string[];
  missing_deps: string[];
  available: boolean;
  watch_enabled: boolean;
  alert_op: "lt" | "gt" | null;
  alert_threshold: number | null;
  alert_label: string | null;
}

export interface IbtMathFunctionDoc {
  name: string;
  syntax: string;
  desc: string;
}

export interface IbtMathPreviewResponse {
  valid: boolean;
  error: string | null;
  missing_channels: string[];
  dependencies: string[];
  unit: string;
  min: number | null;
  max: number | null;
  mean: number | null;
  preview_values: number[];
}

export interface WatchMetricCornerStat {
  corner_number: number;
  short_label: string;
  label: string;
  start_pct: number;
  end_pct: number;
  mean: number;
  min: number;
  max: number;
}

export interface WatchMetricAlertZone {
  start_pct: number;
  end_pct: number;
  peak_value: number;
  location_label: string;
}

export interface WatchMetricEval {
  channel_key: string;
  name: string;
  unit: string;
  description: string;
  is_builtin: boolean;
  min: number;
  mean: number;
  max: number;
  p05: number;
  p95: number;
  alert_op: "lt" | "gt" | null;
  alert_threshold: number | null;
  alert_label: string | null;
  alert_triggered: boolean;
  alert_pct_of_lap: number;
  alert_peak_value: number | null;
  alert_zones: WatchMetricAlertZone[];
  alert_summary: string | null;
  corners: WatchMetricCornerStat[];
}

export interface WatchMetricOverlayDiff {
  channel_key: string;
  name: string;
  unit: string;
  base_mean: number;
  comp_mean: number;
  delta_mean: number;
  base_min: number;
  comp_min: number;
  base_max: number;
  comp_max: number;
  base_alert_triggered: boolean;
  comp_alert_triggered: boolean;
}

export interface IbtSetupSection {
  id: string;
  group: string;
  title: string;
  items: Array<{ key: string; label: string; value: string }>;
}

export type IbtLayoutScopeType = "default" | "car_group" | "car";
export type IbtLayoutMode = "channels" | "overlay";

export interface IbtLayoutPanel {
  id: string;
  title?: string | null;
  channels: string[];
}

export interface IbtPreset {
  id: string;
  label: string;
  channels: string[];
  panels?: IbtLayoutPanel[];
}

export interface IbtSavedLayout {
  id: number;
  name: string;
  scope_type: IbtLayoutScopeType;
  scope_value: string;
  panels: IbtLayoutPanel[];
  is_default_for_scope: boolean;
  created_at: string;
  updated_at: string;
}

export interface IbtActiveLayout {
  mode: IbtLayoutMode;
  scope_type: IbtLayoutScopeType;
  scope_value: string;
  layout_id: number | null;
  panels: IbtLayoutPanel[];
  updated_at: string;
  source?: "sticky" | "scope_default";
}

export interface IbtOverviewResponse {
  session: {
    id: number;
    file_name: string;
    car_path: string;
    car_name: string;
    car_group?: string;
    car_group_label?: string;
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
  aero_telemetry?: AeroTelemetryMeasured | null;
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
  presets: IbtPreset[];
  saved_layouts?: IbtSavedLayout[];
  active_layouts?: {
    channels: IbtActiveLayout | null;
    overlay: IbtActiveLayout | null;
  };
  math_channels?: IbtMathChannel[];
  math_functions?: IbtMathFunctionDoc[];
  watch_metrics?: WatchMetricEval[];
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
  is_math?: boolean;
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
  watch_metric_diffs?: WatchMetricOverlayDiff[];
}

export interface ActiveLapSelection {
  session_id: number;
  lap_number: number;
}

export interface SessionLapsResponse {
  session_id: number;
  best_clean_lap_number: number | null;
  best_clean_lap_time_sec: number | null;
  laps: IbtLapRow[];
}

export interface TrackMapCorner {
  corner_number: number;
  short_label: string;
  label: string;
  start_pct: number;
  end_pct: number;
  x: number;
  y: number;
}

export interface TrackMapData {
  source: "gps" | "dead_reckoning" | string;
  dist_pct: number[];
  x: number[];
  y: number[];
  speed_mps: number[];
  corners: TrackMapCorner[];
}

export interface MultiOverlayCorner {
  corner_number: number;
  short_label: string;
  label: string;
  start_pct: number;
  end_pct: number;
}

export interface MultiOverlayLapEntry {
  slot: number;
  session_id: number;
  lap_number: number;
  file_name: string;
  setup_name: string | null;
  car_name: string;
  track_display_name: string;
  track_length_km: number | null;
  track_temp_c: number | null;
  recorded_at?: string | null;
  duration_sec: number;
  is_reference: boolean;
  total_delta_sec: number;
  time_delta_sec: number[];
  elapsed_sec: number[];
  channels: Record<string, IbtChannelSeries>;
}

export interface MultiOverlaySetupDiffGroup {
  compare_session_id: number;
  compare_file_name: string;
  compare_setup_name: string | null;
  diffs: Array<{
    key: string;
    label: string;
    base_value: string;
    comp_value: string;
  }>;
}

export interface MultiOverlayResponse {
  x_axis_mode: "distance" | "time";
  ref_index: number;
  lap_dist_pct: number[];
  lap_dist_m: number[] | null;
  corners: MultiOverlayCorner[];
  track_map: TrackMapData | null;
  laps: MultiOverlayLapEntry[];
  setup_diff_groups: MultiOverlaySetupDiffGroup[];
  watch_metrics?: WatchMetricEval[];
}

export interface SetupBlueprintCompareValue {
  session_id: number;
  setup_name: string | null;
  file_name: string;
  value: string;
  changed: boolean;
}

export interface SetupBlueprintItem {
  key: string;
  label: string;
  value: string;
  is_volatile: boolean;
  any_changed: boolean;
  compare_values: SetupBlueprintCompareValue[];
}

export interface SetupBlueprintGroup {
  title: string;
  items: SetupBlueprintItem[];
}

export interface SetupBlueprintCornerTemps {
  temps_c: [number, number, number];
  labels: [string, string, string];
}

export interface SetupBlueprintZone {
  groups: SetupBlueprintGroup[];
  tire_temps: SetupBlueprintCornerTemps | null;
}

export type SetupBlueprintZoneKey =
  | "front"
  | "left_front"
  | "right_front"
  | "center"
  | "left_rear"
  | "right_rear"
  | "rear"
  | "other";

export interface SetupBlueprintResponse {
  session: {
    id: number;
    file_name: string;
    setup_name: string | null;
    car_path: string;
    car_name: string;
    track_display_name: string;
    recorded_at?: string | null;
  };
  compare_sessions: Array<{
    id: number;
    file_name: string;
    setup_name: string | null;
    recorded_at?: string | null;
  }>;
  changed_count: number;
  center_highlights: Array<{ label: string; value: string }>;
  zones: Record<SetupBlueprintZoneKey, SetupBlueprintZone>;
}

export interface LibrarySyncResponse {
  imported_count: number;
  imported_files: string[];
  skipped_incomplete_count: number;
  total_sessions: number;
  auto_calibrated: Array<{
    car_path: string;
    track_name: string | null;
    accepted: boolean;
    pair_count: number;
    summary: string;
  }>;
  watched_folders: string[];
}

export interface CrewPastSetupItem {
  session_id: number;
  label: string;
  date_label: string;
  best_lap_time_sec: number | null;
  clean_lap_count: number;
  total_lap_count: number;
  setup_name: string | null;
  outcome_tag: "fastest" | "clean" | "incident_or_slow";
}

export interface CrewTrackOption {
  track_name: string;
  track_display_name: string;
  session_count: number;
  best_session_id: number;
  best_lap_time_sec: number | null;
  latest_session_id: number;
  latest_lap_time_sec: number | null;
  calibration: CalibrationInfo;
  latest_weather: {
    air_temp_c: number | null;
    track_temp_c: number | null;
    air_density_kg_m3: number;
    wind_vel_mps: number;
    wind_dir_deg: number;
  };
  past_setups: CrewPastSetupItem[];
}

export interface CrewCarOption {
  car_path: string;
  car_name: string;
  has_physics_profile: boolean;
  session_count: number;
  calibration: CalibrationInfo;
  tracks: CrewTrackOption[];
}

export interface CrewContextResponse {
  total_sessions: number;
  cars: CrewCarOption[];
}

export interface CrewBriefRequest {
  car_path: string;
  track_name: string;
  run_mode: RunMode;
  starting_strategy: "fastest" | "latest" | "specific";
  base_session_id?: number;
  weather_override?: WeatherOverride | null;
  driver_prompt?: string | null;
}

export interface CrewProposal {
  id: string;
  priority: number;
  kind: "driver_request" | "push_winner" | "fix_leak" | "explore_frontier" | "teach_model";
  goal_tag: "Qualifying Peak" | "Race Long-Run" | "Both" | "Calibrate Tenths";
  title: string;
  clicks_summary: string;
  changes: RecommendationChangeItem[];
  target_values: Record<string, number>;
  why_proposing: string;
  suggested_test_run: string;
  boundary_warning: string;
  telemetry_proof: string[];
  if_faster_next?: string | null;
  if_slower_pivot?: string | null;
}

export interface ChiefInsightItem {
  category: "hardware" | "shocks" | "platform" | "memory" | "weather";
  severity: "info" | "opportunity" | "watch";
  title: string;
  detail: string;
}

export interface ChiefBriefing {
  situation_read: string;
  pace_progression?: string | null;
  unprompted_insights: ChiefInsightItem[];
}

export interface EarnedSetupMove {
  outcome: "proven_win" | "crossed_limit" | "fast_early_fades_late";
  summary: string;
  detail: string;
  from_session_id: number;
  to_session_id: number;
  run_bucket?: "qualifying" | "race";
  pace_delta_sec?: number | null;
  is_hard_limit?: boolean;
}

export interface RunLedgerItem {
  session_id: number;
  date_label: string;
  setup_name: string | null;
  best_lap_time_sec: number | null;
  clean_laps: number;
  total_laps: number;
  spin_laps: number;
  run_bucket?: "qualifying" | "race" | "incident";
  track_temp_c?: number | null;
  outcome:
    | "baseline"
    | "proven_win"
    | "crossed_limit"
    | "fast_early_fades_late"
    | "different_conditions"
    | "mixed";
  changes_from_prev: string[];
  lesson: string;
}

export interface EarnedMemory {
  car_path: string;
  car_name: string;
  track_name: string;
  total_runs_on_track: number;
  total_runs_in_car: number;
  auto_calibration: CalibrationInfo;
  car_global_calibration: CalibrationInfo;
  observed_bounds: Record<string, ObservedBound>;
  proven_wins: EarnedSetupMove[];
  proven_limits: EarnedSetupMove[];
  run_ledger: RunLedgerItem[];
  other_real_tracks: Array<{
    track_name: string;
    track_display_name: string;
    track_archetype: string;
    best_lap_time_sec: number | null;
    session_count: number;
    best_setup: Record<string, unknown>;
  }>;
  cross_track_status: string;
}

export interface TrackTypeProfile {
  track_type: "superspeedway" | "short_oval" | "intermediate_oval" | "road_course";
  label: string;
  full_throttle_pct: number;
  brake_pct: number;
  min_speed_mph: number;
  max_speed_mph: number;
  mean_speed_mph: number;
  speed_spread_mph: number;
  left_turn_share: number;
  track_length_km?: number | null;
}

export interface ShockHistogramBins {
  avg_reb_in_s: number;
  avg_bump_in_s: number;
  hi_reb_pct: number;
  lo_reb_pct: number;
  lo_bump_pct: number;
  hi_bump_pct: number;
  total_hi_pct: number;
  ls_imbalance_pct: number;
  hs_imbalance_pct: number;
  hs_shoulder_ratio: number;
  bin_centers_in_s: number[];
  pct_by_bin: number[];
}

export interface ShockCornerReport {
  corner: "lf" | "rf" | "lr" | "rr";
  label: string;
  status: string;
  finding: string;
  suggested_clicks: Record<string, number>;
  settings: {
    ls_comp?: number | null;
    hs_comp?: number | null;
    hs_comp_slope?: number | null;
    ls_reb?: number | null;
    hs_reb?: number | null;
    hs_reb_slope?: number | null;
  };
  histogram: ShockHistogramBins;
}

export interface ShockAnalysisSummary {
  source: string;
  transition_velocity_in_s: number;
  surface_class: "smooth" | "moderate" | "bumpy";
  surface_label: string;
  mean_hi_pct: number;
  corners: ShockCornerReport[];
  top_recommendations: Array<{
    severity: number;
    corner: string;
    label: string;
    status: string;
    finding: string;
    suggested_clicks: Record<string, number>;
  }>;
}

export interface ChassisCornerSnapshot {
  corner: "lf" | "rf" | "lr" | "rr";
  label: string;
  collar_mm?: number | null;
  static_rh_mm?: number | null;
  static_rh_is_estimated?: boolean;
  rub_block_offset_applied_mm?: number;
  hs_avg_rh_mm?: number | null;
  min_rh_mm?: number | null;
  spring_n_mm?: number | null;
  corner_weight_n?: number | null;
  static_spring_comp_mm?: number | null;
  mean_shock_comp_mm?: number | null;
  max_shock_comp_mm?: number | null;
  peak_wheel_travel_mm?: number | null;
  static_camber_deg?: number | null;
  camber_gain_at_peak_deg?: number | null;
  est_dynamic_camber_deg?: number | null;
}

export interface ChassisSnapshot {
  discipline: string;
  track_profile: TrackTypeProfile;
  static_garage: {
    lf_rh_mm: number;
    rf_rh_mm: number;
    lr_rh_mm: number;
    rr_rh_mm: number;
    lr_static_rh_is_estimated?: boolean;
    cross_weight_pct?: number | null;
    nose_weight_pct?: number | null;
    front_arb_attached?: boolean | null;
    rear_arb_attached?: boolean | null;
  };
  corners: ChassisCornerSnapshot[];
  collar_coupling_model: {
    source: string;
    pair_count: number;
    jacobian: Record<string, number[]>;
    ride_height_rmse_mm?: number | null;
    cross_weight_rmse_pct?: number | null;
  };
  inferred_increments: {
    session_count: number;
    knobs: Array<{
      yaml_key: string;
      label: string;
      unit: string;
      unique_count: number;
      min_observed: number;
      max_observed: number;
      inferred_step?: number | null;
    }>;
  };
  shock_analysis?: ShockAnalysisSummary | null;
}

export interface CrewBriefResponse {
  car_path: string;
  car_name: string;
  track_name: string;
  track_display_name: string;
  is_new_track: boolean;
  has_physics_profile: boolean;
  run_mode: RunMode;
  starting_session: {
    session_id: number;
    date_label: string;
    setup_name: string | null;
    best_lap_number: number;
    best_lap_time_sec: number | null;
    fuel_avg_l: number | null;
    track_temp_c: number | null;
  };
  headline_brief: string;
  chief_briefing?: ChiefBriefing | null;
  proposals: CrewProposal[];
  weather_impact?: AeroForcesSummary;
  stint_analysis: StintAnalysis;
  chassis_snapshot?: ChassisSnapshot | null;
  earned_memory: EarnedMemory;
  baseline_setup: CanonicalGT3Setup;
  parameter_specs: SetupParameterSpec[];
}

export interface JarvisAskRequest {
  car_path: string;
  track_name: string;
  question: string;
  run_mode: RunMode;
  starting_strategy: "fastest" | "latest" | "specific";
  base_session_id?: number;
  weather_override?: WeatherOverride | null;
}

export interface JarvisMetricRow {
  label: string;
  before: string;
  after?: string | null;
  delta?: string | null;
  note?: string | null;
}

export type JarvisIntent =
  | "what_if_simulation"
  | "goal_solver"
  | "find_speed"
  | "shock_query"
  | "camber_spring_query"
  | "height_query"
  | "memory_history"
  | "weather_query"
  | "driver_feel";

export interface JarvisAnswerResponse {
  question: string;
  intent: JarvisIntent;
  intent_label: string;
  headline: string;
  summary_bullets: string[];
  metrics: JarvisMetricRow[];
  memory_warnings: string[];
  garage_changes: GarageChangeItem[];
  clicks_summary?: string | null;
  target_values?: Record<string, number> | null;
  session_id: number;
  lap_number: number;
  track_type: string;
  calibration_badge: string;
  follow_up_prompts: string[];
}

export type ThemeId = "S4SGoldBlue" | "StealthDark" | "S4SGoldBlueLight";
export type StartingTabId = "speed" | "setup" | "reader" | "doe";
export type FontScale = 0.9 | 1 | 1.15 | 1.3 | 1.45;

export interface UserSettings {
  units: "metric" | "standard";
  theme: ThemeId;
  font_scale: FontScale;
  high_contrast: boolean;
  default_tab: StartingTabId;
  show_experimental_tabs?: boolean;
}

export interface UserSettingsResponse {
  settings: UserSettings;
  has_saved_settings: boolean;
}

export type DoeObjective = "lap_time" | "top_speed";
export type DoeConfidenceTier = "high" | "moderate" | "underdetermined" | "insufficient_data";

export interface DoeKnobInfo {
  key: string;
  label: string;
  unit: string;
  group: string;
  step: number;
  base_value: number;
  min_observed: number;
  max_observed: number;
  min_bound: number;
  max_bound: number;
  unique_count: number;
  tested: boolean;
  incidental_only: boolean;
  priority_score: number;
}

export interface DoeKnobEffect {
  key: string;
  label: string;
  unit: string;
  group: string;
  step: number;
  min_observed: number;
  max_observed: number;
  span_effect: number;
  effect_per_step: number;
  impact_pct: number;
  direction_label: string;
  favorable_effect: number;
}

export interface DoeChangeItem {
  key: string;
  label: string;
  unit: string;
  step: number;
  from_value: number;
  to_value: number;
  delta_value: number;
}

export interface DoeTechLimitRange {
  min?: number | null;
  max?: number | null;
}

export interface DoeTechRulesScope {
  car_path: string;
  track_name: string;
  knob_limits: Record<string, DoeTechLimitRange>;
  output_limits: Record<string, DoeTechLimitRange>;
  updated_at: string;
}

export interface DoeTechRulesState {
  car_path: string;
  track_name: string;
  car_default: DoeTechRulesScope;
  track_override: DoeTechRulesScope | null;
  effective: {
    knob_limits: Record<string, DoeTechLimitRange>;
    output_limits: Record<string, DoeTechLimitRange>;
  };
  has_rules: boolean;
}

export interface DoeCandidateSetup {
  rank: number;
  predicted_metric: number;
  predicted_delta: number;
  uncertainty_std: number;
  expected_improvement: number;
  is_extrapolated: boolean;
  tech_legal?: boolean;
  tech_violations?: string[];
  predicted_outputs?: Record<string, number>;
  nearest_run_name?: string | null;
  knobs_different_from_nearest?: number | null;
  changes: DoeChangeItem[];
  target_values: Record<string, number>;
}

export interface DoeRunPoint {
  session_id: number;
  file_name: string | null;
  setup_name: string | null;
  recorded_at?: string | null;
  lap_time_sec: number | null;
  max_speed_kph: number | null;
  track_temp_c: number | null;
  included: boolean;
  exclusion_reason: string | null;
  predicted_metric: number | null;
  residual: number | null;
}

export interface DoeStudyFactor {
  key: string;
  label: string;
  unit: string;
  step: number;
  base_value: number;
  low_value: number;
  high_value: number;
}

export interface DoeMatrixRow {
  run_number: number;
  levels: Record<string, "LOW" | "HIGH">;
  target_values: Record<string, number>;
  changes_from_base: DoeChangeItem[];
  status?: "completed" | "pending" | "failed_tech";
  failed_tech_reason?: string | null;
  tech_status?: "legal" | "repaired" | "risk";
  tech_notes?: string[];
  predicted_outputs?: Record<string, number>;
  is_replacement_for?: number | null;
  matched_session_id?: number | null;
  matched_file_name?: string | null;
  matched_metric?: number | null;
  matched_delta?: number | null;
}

export interface DoeStudy {
  id: number;
  name: string;
  car_path: string;
  track_name: string;
  objective: DoeObjective;
  base_session_id: number | null;
  factors: DoeStudyFactor[];
  matrix: DoeMatrixRow[];
  completed_count?: number;
  total_runs?: number;
  created_at: string;
  updated_at: string;
}

export interface DoeAnalyzeRequest {
  car_path: string;
  track_name: string;
  objective: DoeObjective;
  temp_tolerance_c: number | null;
  exclude_session_ids: number[];
  selected_knob_keys?: string[] | null;
  ignore_incidental_drift?: boolean;
  allow_extrapolation_steps?: number;
}

export interface DoeAnalyzeResponse {
  car_path: string;
  car_name: string;
  track_name: string;
  track_display_name: string;
  objective: DoeObjective;
  metric_unit: string;
  base_session_id: number;
  base_metric: number;
  included_run_count: number;
  active_knob_count: number;
  active_knob_keys: string[];
  confidence_tier: DoeConfidenceTier;
  confidence_summary: string;
  loo_rmse: number | null;
  loo_r2: number | null;
  knob_effects: DoeKnobEffect[];
  formulated_setups: DoeCandidateSetup[];
  next_adaptive_runs: DoeCandidateSetup[];
  knob_catalog: DoeKnobInfo[];
  auto_pick_untested_keys: string[];
  run_table: DoeRunPoint[];
  saved_studies: DoeStudy[];
  tech_rules?: DoeTechRulesState;
  observed_output_envelope?: Record<string, { min: number; max: number; count: number }>;
  base_static_outputs?: Record<string, number>;
}

export interface DoeMatrixRequest {
  car_path: string;
  track_name: string;
  name?: string | null;
  objective: DoeObjective;
  factors: Array<{
    key: string;
    low_value?: number | null;
    high_value?: number | null;
  }>;
  save_study?: boolean;
  auto_repair_tech?: boolean;
}

export type CornerKey = "lf" | "rf" | "lr" | "rr";

export interface TwinAccuracyMetric {
  n: number;
  loo_r2: number;
  loo_rmse: number;
  unit: string;
  group: "static" | "dynamic_hs" | "dynamic_min";
}

export interface TwinTrackSummary {
  track_name: string;
  track_display_name: string;
  track_length_km: number | null;
  run_count: number;
  dynamic_count: number;
  best_lap_time_sec: number | null;
  max_speed_mps: number | null;
  similarity_pct?: number;
}

export interface TwinSessionOption {
  id: number;
  file_name: string | null;
  setup_name: string | null;
  recorded_at?: string | null;
  imported_at?: string | null;
  track_name: string | null;
  track_display_name: string | null;
  track_length_km: number | null;
  track_temp_c: number | null;
  best_clean_lap_number: number | null;
  best_clean_lap_time_sec: number | null;
  best_lap_max_speed_mps: number | null;
  best_lap_min_speed_mps: number | null;
  clean_lap_count: number | null;
  is_starred: boolean;
  static_outputs: Record<string, number>;
  hs_avg_lf_mm: number | null;
  hs_avg_rf_mm: number | null;
  hs_avg_lr_mm: number | null;
  hs_avg_rr_mm: number | null;
  min_lf_mm: number | null;
  min_rf_mm: number | null;
  min_lr_mm: number | null;
  min_rr_mm: number | null;
}

export interface TwinKnobSpec {
  key: string;
  leaf: string;
  label: string;
  unit: string;
  group: string;
  zone: SetupBlueprintZoneKey;
  priority_score: number;
  step: number;
  min_bound: number;
  max_bound: number;
  car_min_observed: number;
  car_max_observed: number;
  car_unique_count: number;
}

export interface CarTwinSummaryResponse {
  car_path: string;
  car_name: string;
  discipline: "gt3" | "nascar_nextgen" | string;
  total_runs: number;
  dynamic_runs: number;
  track_count: number;
  tracks: TwinTrackSummary[];
  similar_tracks: TwinTrackSummary[];
  model_accuracy: Record<string, TwinAccuracyMetric>;
  sessions: TwinSessionOption[];
  baseline_session_id: number | null;
  baseline_setup_name: string | null;
  baseline_knobs: Record<string, number>;
  knob_specs: Record<string, TwinKnobSpec>;
  tech_rules: DoeTechRulesState;
}

export interface EngineeringSimulateRequest {
  car_path: string;
  baseline_session_id: number;
  target_knobs: Record<string, number>;
  target_speed_mps?: number | null;
  lap_number?: number | null;
}

export interface EngineeringCornerPrediction {
  corner: CornerKey;
  label: string;
  static_rh_base_mm: number;
  static_rh_sim_mm: number;
  static_rh_delta_mm: number;
  hs_avg_rh_base_mm: number;
  hs_avg_rh_sim_mm: number;
  hs_avg_rh_delta_mm: number;
  min_rh_base_mm: number;
  min_rh_sim_mm: number;
  min_rh_delta_mm: number;
  dynamic_drop_base_mm: number;
  dynamic_drop_sim_mm: number;
  static_camber_base_deg: number;
  static_camber_sim_deg: number;
  dynamic_camber_base_deg: number;
  dynamic_camber_sim_deg: number;
  dynamic_camber_delta_deg: number;
  shock_margin_mm: number;
  shock_margin_label: string;
  shock_margin_mode?: "bump_stop" | "floor";
  shock_hi_pct_base: number | null;
  shock_hs_imb_pct_base: number | null;
  hs_rmse_mm?: number | null;
  min_rmse_mm?: number | null;
}

export interface EngineeringTireOmiPrediction {
  corner: CornerKey;
  label: string;
  base_omi_c: number[];
  sim_omi_c: number[];
  outer_c: number;
  middle_c: number;
  inner_c: number;
  spread_i_minus_o_c: number;
  crown_c: number;
  status: string;
  has_measured_baseline: boolean;
}

export interface EngineeringSimulateResponse {
  car_path: string;
  baseline_session_id: number;
  baseline_setup_name: string | null;
  track_name: string | null;
  track_display_name: string | null;
  track_type: string;
  confidence_mode: "car_wide_twin" | "physics_fallback" | string;
  training_runs: number;
  training_tracks: number;
  tech_compliance: {
    is_legal: boolean;
    violations: string[];
    predicted_outputs: Record<string, number>;
  };
  platform: {
    cross_weight_base_pct: number;
    cross_weight_sim_pct: number;
    cross_weight_delta_pct: number;
    cross_weight_rmse_pct?: number | null;
    front_hs_base_mm: number;
    front_hs_sim_mm: number;
    rear_hs_base_mm: number;
    rear_hs_sim_mm: number;
    dynamic_rake_base_mm: number;
    dynamic_rake_sim_mm: number;
    dynamic_rake_delta_mm: number;
    splitter_min_base_mm: number;
    splitter_min_sim_mm: number;
  };
  corners: Record<CornerKey, EngineeringCornerPrediction>;
  balance: {
    lltd_front_base_pct: number;
    lltd_front_sim_pct: number;
    lltd_delta_pct: number;
    baseline_mid_us_deg: number | null;
    entry_delta_us_deg: number;
    mid_delta_us_deg: number;
    exit_delta_us_deg: number;
    overall_feel: string;
    steering_load_delta_pct: number;
  };
  aero: {
    aero_balance_base_pct: number;
    aero_balance_sim_pct: number;
    aero_balance_delta_pct: number;
    downforce_base_n: number;
    downforce_sim_n: number;
    downforce_delta_pct: number;
    drag_delta_pct: number;
    top_speed_base_kph: number;
    top_speed_sim_kph: number;
    top_speed_delta_kph: number;
    ld_ratio_base: number;
    ld_ratio_sim: number;
  };
  tire_omi: Record<CornerKey, EngineeringTireOmiPrediction>;
  changes: Array<{
    key: string;
    label: string;
    unit: string;
    zone: SetupBlueprintZoneKey;
    baseline_value: number;
    target_value: number;
    delta_value: number;
    delta_clicks: number | null;
  }>;
  changed_count: number;
}

export interface AbDebriefDiffItem {
  key: string;
  label: string;
  group: string;
  zone: SetupBlueprintZoneKey;
  unit: string;
  value_a: number;
  value_b: number;
  delta: number;
  delta_clicks: number | null;
}

export interface AbDebriefCornerScore {
  corner: CornerKey;
  label: string;
  static_rh_a_mm: number | null;
  static_rh_b_mm: number | null;
  hs_avg_a_mm: number | null;
  hs_avg_b_mm: number | null;
  hs_avg_delta_mm: number | null;
  min_rh_a_mm: number | null;
  min_rh_b_mm: number | null;
  min_rh_delta_mm: number | null;
  camber_a_deg: number | null;
  camber_b_deg: number | null;
  omi_a_c: number[] | null;
  omi_b_c: number[] | null;
  shock_hi_a_pct: number | null;
  shock_hi_b_pct: number | null;
}

export interface AbDebriefCornerComparison {
  short_label: string;
  label: string;
  start_pct: number;
  end_pct: number;
  min_speed_a_kph: number;
  min_speed_b_kph: number;
  min_speed_delta_kph: number;
  exit_speed_a_kph: number;
  exit_speed_b_kph: number;
  exit_speed_delta_kph: number;
  lat_g_a: number;
  lat_g_b: number;
  lat_g_delta: number;
  understeer_a_deg: number;
  understeer_b_deg: number;
  understeer_delta_deg: number;
}

export interface AbDebriefSessionMeta {
  id: number;
  file_name: string | null;
  setup_name: string | null;
  recorded_at?: string | null;
  track_name: string | null;
  track_display_name: string | null;
  track_temp_c: number | null;
  best_lap_number: number | null;
  best_lap_time_sec: number | null;
  max_speed_kph: number | null;
  cross_weight_pct: number | null;
  bottoming_pct: number | null;
}

export interface AbDebriefResponse {
  car_path: string;
  same_track: boolean;
  session_a: AbDebriefSessionMeta;
  session_b: AbDebriefSessionMeta;
  summary: {
    lap_time_delta_sec: number | null;
    top_speed_delta_kph: number | null;
    track_temp_delta_c: number | null;
    diff_count: number;
    verdict: string;
  };
  setup_diffs: AbDebriefDiffItem[];
  corner_scorecard: Record<CornerKey, AbDebriefCornerScore>;
  corner_comparisons: AbDebriefCornerComparison[];
  what_improved: string[];
  what_hurt: string[];
  base_knobs: Record<string, number>;
  mod_knobs: Record<string, number>;
}

export type HybridSubsystemKey = "aero_platform" | "mechanical_alignment" | "shocks" | "tires";

export interface EngineeringPillarWinner {
  id: string;
  title: string;
  subsystem: HybridSubsystemKey;
  subsystem_label: string;
  winner_session_id: number;
  winner_setup_name: string;
  winner_lap_time_sec: number;
  proof: string;
  is_same_as_base: boolean;
}

export interface EngineeringHybridConcept {
  id: string;
  title: string;
  rationale: string;
  base_session_id: number;
  base_setup_name: string;
  donor_summary: string[];
  target_knobs: Record<string, number>;
  changes: EngineeringSimulateResponse["changes"];
  changed_count: number;
  retrim_note: string | null;
  twin_preview: {
    is_legal: boolean;
    violations: string[];
    cross_weight_sim_pct: number;
    cross_weight_delta_pct: number;
    dynamic_rake_sim_mm: number;
    top_speed_delta_kph: number;
    overall_feel: string;
    lf_hs_mm: number;
    rf_hs_mm: number;
    rr_hs_mm: number;
  };
}

export interface EngineeringSynthRunItem {
  session_id: number;
  setup_name: string;
  lap_time_sec: number;
  max_speed_kph: number | null;
  min_speed_kph: number | null;
  shock_hi_pct: number | null;
  omi_score: number | null;
  base_knobs: Record<string, number>;
  subsystems: Record<HybridSubsystemKey, Record<string, number>>;
}

export interface EngineeringSynthesizeResponse {
  car_path: string;
  track_name: string;
  run_count: number;
  clean_run_count: number;
  base_session_id?: number;
  base_setup_name?: string;
  pillars: EngineeringPillarWinner[];
  hybrids: EngineeringHybridConcept[];
  runs_catalog: EngineeringSynthRunItem[];
}

export interface ShockCornerHistogram {
  sign_version?: number;
  avg_reb_in_s: number;
  avg_bump_in_s: number;
  hi_reb_pct: number;
  lo_reb_pct: number;
  lo_bump_pct: number;
  hi_bump_pct: number;
  total_hi_pct: number;
  ls_imbalance_pct: number;
  hs_imbalance_pct: number;
  hs_shoulder_ratio: number;
  bin_centers_in_s: number[];
  pct_by_bin: number[];
}

export interface ShockAnalysisCorner {
  corner: "lf" | "rf" | "lr" | "rr" | string;
  label: string;
  status: string;
  finding: string;
  suggested_clicks: Record<string, number>;
  settings: {
    ls_comp: number | null;
    hs_comp: number | null;
    hs_comp_slope: number | null;
    ls_reb: number | null;
    hs_reb: number | null;
    hs_reb_slope: number | null;
  };
  histogram: ShockCornerHistogram;
}

export interface MultiLapShockSlot {
  slot: number;
  session_id: number;
  lap_number: number;
  duration_sec: number | null;
  is_clean: boolean;
  file_name: string | null;
  setup_name: string | null;
  session_context: "solo_practice" | "qualifying" | "race" | string;
  car_path: string | null;
  car_name: string | null;
  track_name: string | null;
  track_display_name: string | null;
  histograms: {
    source: string;
    sign_version?: number;
    corners: Record<string, ShockCornerHistogram>;
  } | null;
  analysis: {
    source: string;
    transition_velocity_in_s: number;
    surface_class: string;
    surface_label: string;
    mean_hi_pct: number;
    corners: ShockAnalysisCorner[];
    top_recommendations: Array<{
      severity: number;
      corner: string;
      label: string;
      status: string;
      finding: string;
      suggested_clicks: Record<string, number>;
    }>;
  } | null;
}

export interface MultiShockResponse {
  laps: MultiLapShockSlot[];
  transition_velocity_in_s: number;
  sign_version: number;
}

export interface EngineerStintPrefs {
  car_path: string;
  track_name: string;
  mode: "qualifying" | "long_run";
  qual_laps: number;
  long_run_laps: number;
  is_default?: boolean;
  updated_at?: string;
}

export interface LeanEngineerChangeItem {
  key: string;
  label: string;
  unit: string;
  from_val: number;
  to_val: number;
  delta: number;
}

export interface LeanEngineerMove {
  id: string;
  priority: string;
  category: string;
  title: string;
  why: string;
  expected_feel: string;
  changes: LeanEngineerChangeItem[];
  target_knobs: Record<string, number>;
  twin_verdict: {
    est_lap_delta_sec?: number | null;
    est_top_speed_delta_mph?: number | null;
    balance_shift?: string | null;
    mid_delta_us_deg?: number | null;
    exit_delta_us_deg?: number | null;
    cross_weight_delta_pct?: number | null;
    dynamic_rake_delta_mm?: number | null;
    confidence?: string | null;
    tech_pass?: boolean;
    violations?: string[];
  };
}

export interface LeanEngineerBriefResponse {
  car_path: string;
  car_name: string;
  track_name: string;
  track_display_name: string;
  baseline_session: {
    id: number;
    file_name: string;
    setup_name: string;
    session_context: "solo_practice" | "qualifying" | "race" | string;
    best_lap_sec: number | null;
    clean_lap_count: number;
    total_lap_count: number;
  };
  stint_prefs: EngineerStintPrefs & {
    active_mode: "qualifying" | "long_run";
    target_laps: number;
  };
  run_audit: {
    total_runs: number;
    unique_setup_count: number;
    duplicate_run_count: number;
    valid_clean_run_count: number;
    spin_abort_count: number;
    spin_abort_runs: Array<{
      session_id: number;
      file_name: string;
      setup_name: string;
      clean_laps: number;
      total_laps: number;
      abort_lap: number | null;
      reason: string;
    }>;
  };
  unique_setups: Array<{
    index: number;
    setup_name: string;
    best_session_id: number;
    best_lap_sec: number | null;
    run_count: number;
    session_ids: number[];
    clean_laps_total: number;
    has_spin_aborts: boolean;
    diff_count_vs_best: number;
    diff_knobs_sample: string[];
  }>;
  telemetry_findings: {
    shock_priority: {
      surface_label: string | null;
      mean_hi_pct: number | null;
      skewed_count: number;
      skewed_corners: Array<{
        corner: string;
        label: string;
        status: string;
        finding: string;
        histogram: ShockCornerHistogram;
        suggested_clicks: Record<string, number>;
      }>;
      corners: ShockAnalysisCorner[];
    };
    handling_chain: {
      pattern: string;
      headline: string;
      detail: string;
      entry_us_deg: number;
      mid_us_deg: number;
      exit_us_deg: number;
      exit_countersteer_pct: number;
      mid_steer_deg: number;
    };
    stint_projection: {
      observed_clean_laps: number;
      target_laps: number;
      mode: "qualifying" | "long_run";
      fade_sec: number;
      fade_sec_per_lap: number;
      early_avg_sec: number | null;
      late_avg_sec: number | null;
      projected_end_lap_sec: number | null;
      projected_fade_sec: number | null;
      balance_shift_label: string;
      summary: string;
    };
    aero_targets: {
      hs_front_rh_mm: number | null;
      hs_rear_rh_mm: number | null;
      hs_rake_mm: number | null;
      min_front_rh_mm: number | null;
      bottoming_pct: number;
      max_speed_mph: number | null;
      min_speed_mph: number | null;
      gear_character: string | null;
      verdict: string;
    };
  };
  recommended_moves: LeanEngineerMove[];
  tech_rules_summary?: {
    active_knob_limit_count: number;
    active_output_limit_count: number;
    total_active_count: number;
    has_track_override: boolean;
  };
  cross_track_playbook: {
    current_track_signature: {
      track_class?: string;
      track_class_label?: string;
      track_length_km?: number;
      turn_count?: number;
      corner_symmetry_pct?: number;
      min_speed_mph?: number;
      max_speed_mph?: number;
      speed_drop_pct?: number;
      surface_roughness_pct?: number;
      gear_character?: string;
      full_throttle_pct?: number;
      heavy_braking_pct?: number;
      peak_lat_g?: number;
    };
    min_match_threshold_pct?: number;
    sparse_notice?: string | null;
    matches: CrossTrackPlaybookMatch[];
    other_tracks?: CrossTrackPlaybookMatch[];
  };
  practice_vs_race: {
    has_comparison: boolean;
    solo_practice: {
      session_id: number;
      setup_name: string;
      best_lap_sec: number;
      max_speed_mph: number | null;
      min_speed_mph: number | null;
      hs_front_rh_mm: number | null;
      hs_rear_rh_mm: number | null;
      run_count: number;
    } | null;
    qualifying: {
      session_id: number;
      setup_name: string;
      best_lap_sec: number;
      max_speed_mph: number | null;
      min_speed_mph: number | null;
      hs_front_rh_mm: number | null;
      hs_rear_rh_mm: number | null;
      run_count: number;
    } | null;
    race: {
      session_id: number;
      setup_name: string;
      best_lap_sec: number;
      max_speed_mph: number | null;
      min_speed_mph: number | null;
      hs_front_rh_mm: number | null;
      hs_rear_rh_mm: number | null;
      run_count: number;
    } | null;
    verdict: string | null;
  };
  test_plan: {
    mode: "diagnostic_seeded" | "surrogate_active";
    headline: string;
    seeded_factors: Array<{
      key: string;
      label: string;
      unit: string;
      baseline_val: number | null;
    }>;
    guided_runs: Array<{
      run_number: number;
      label: string;
      focus: string;
      changes: LeanEngineerChangeItem[];
      est_lap_delta_sec: number | null;
      tech_pass: boolean;
    }>;
    surrogate_analysis: DoeAnalyzeResponse | null;
  };
}

export interface CrossTrackPhilosophySnapshot {
  setup_name: string | null;
  cross_weight_pct: number | null;
  front_spring_avg_n_mm: number | null;
  rear_spring_avg_n_mm: number | null;
  front_arb_arm: number | null;
  rear_arb_arm: number | null;
  hs_front_rh_mm: number | null;
  hs_rear_rh_mm: number | null;
  hs_rake_mm: number | null;
  front_ls_reb_avg: number | null;
  front_ls_comp_avg: number | null;
  rear_ls_reb_avg: number | null;
  rear_ls_comp_avg: number | null;
}

export interface CrossTrackPlaybookMatch {
  track_name: string;
  track_display_name: string;
  track_class?: string;
  track_class_label?: string;
  same_class?: boolean;
  similarity_pct: number;
  track_length_km?: number;
  turn_count: number;
  corner_symmetry_pct?: number;
  min_speed_mph: number;
  max_speed_mph: number;
  speed_drop_pct?: number;
  surface_roughness_pct?: number;
  gear_character: string;
  full_throttle_pct: number;
  heavy_braking_pct: number;
  unique_setups: number;
  match_reasons: string[];
  proven_takeaways: string[];
  philosophy_compare?: {
    current: CrossTrackPhilosophySnapshot;
    sister: CrossTrackPhilosophySnapshot;
  } | null;
  seed_changes?: LeanEngineerChangeItem[];
  seed_target_knobs?: Record<string, number>;
  seed_verdict?: LeanEngineerMove["twin_verdict"];
}

export interface UpdateCheckResponse {
  status: "ok" | "offline" | "error";
  current_version: string;
  latest_version: string;
  update_available: boolean;
  release_name: string | null;
  release_notes: string;
  published_at: string | null;
  release_url: string;
  installer_name: string | null;
  installer_url: string | null;
  installer_size_bytes: number | null;
  checksum_url: string | null;
  is_installed_exe: boolean;
  error: string | null;
}

export interface UpdateDownloadStatus {
  state: "idle" | "downloading" | "verifying" | "ready" | "installing" | "error";
  version: string | null;
  downloaded_bytes: number;
  total_bytes: number;
  progress_pct: number;
  sha256: string | null;
  checksum_verified: boolean;
  downloaded_path: string | null;
  error: string | null;
}

export interface UpdateInstallResponse {
  launched: boolean;
  exiting: boolean;
  installer_path: string;
}
