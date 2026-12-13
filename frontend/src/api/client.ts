import type {
  AbDebriefResponse,
  ActiveLapSelection,
  BaselineResponse,
  CalibrateRunResponse,
  CalibrationStatusResponse,
  CarTwinSummaryResponse,
  CompareResponse,
  CrewBriefRequest,
  CrewBriefResponse,
  CrewContextResponse,
  DoeAnalyzeRequest,
  DoeAnalyzeResponse,
  DoeMatrixRequest,
  DoeStudy,
  DoeTechLimitRange,
  DoeTechRulesState,
  EngineeringSimulateRequest,
  EngineeringSimulateResponse,
  EngineeringSynthesizeResponse,
  EngineerReportResponse,
  EngineerStintPrefs,
  IbtActiveLayout,
  IbtLapChannelsResponse,
  IbtLayoutMode,
  IbtLayoutPanel,
  IbtLayoutScopeType,
  IbtMathChannel,
  IbtMathFunctionDoc,
  IbtMathPreviewResponse,
  IbtOverlayResponse,
  IbtOverviewResponse,
  IbtSavedLayout,
  JarvisAnswerResponse,
  JarvisAskRequest,
  LeanEngineerBriefResponse,
  LibrarySyncResponse,
  LocalIbtFile,
  MultiOverlayResponse,
  MultiShockResponse,
  RunMode,
  SessionLapsResponse,
  SessionListItem,
  SetupBlueprintResponse,
  SimulateResponse,
  UpdateCheckResponse,
  UpdateDownloadStatus,
  UpdateInstallResponse,
  UserSettings,
  UserSettingsResponse,
  WatchMetricEval,
  WeatherOverride,
} from "../types/api";

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  let resp: Response;
  try {
    resp = await fetch(url, init);
  } catch (err: unknown) {
    if (init?.signal?.aborted || (err as { name?: string })?.name === "AbortError") {
      throw err;
    }
    throw new Error(
      "Could not reach Tenths backend server. Try closing and reopening Tenths."
    );
  }
  if (!resp.ok) {
    let message = `Request failed (${resp.status})`;
    try {
      const payload = (await resp.json()) as { detail?: string };
      if (payload.detail) message = payload.detail;
    } catch {
      // ignore non-JSON error body
    }
    throw new Error(message);
  }
  return (await resp.json()) as T;
}

export async function fetchLocalFiles(): Promise<{
  folder: string;
  watched_folders?: string[];
  files: LocalIbtFile[];
}> {
  return requestJson("/api/local-files");
}

export async function fetchSessions(): Promise<SessionListItem[]> {
  const data = await requestJson<{ sessions: SessionListItem[] }>("/api/sessions");
  return data.sessions;
}

export async function importSessionByPath(
  filePath: string,
  forceReimport = false
): Promise<{ session_id: number; file_name: string; already_existed: boolean }> {
  return requestJson("/api/sessions/import", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ file_path: filePath, force_reimport: forceReimport }),
  });
}

export async function uploadSessionFile(
  file: File
): Promise<{ session_id: number; file_name: string; already_existed: boolean }> {
  const form = new FormData();
  form.append("file", file);
  return requestJson("/api/sessions/upload", {
    method: "POST",
    body: form,
  });
}

export async function fetchBaseline(sessionId: number, lapNumber?: number): Promise<BaselineResponse> {
  const qs = lapNumber != null ? `?lap_number=${encodeURIComponent(lapNumber)}` : "";
  return requestJson(`/api/sessions/${sessionId}/baseline${qs}`);
}

export async function runSimulationApi(
  payload: {
    session_id: number;
    lap_number?: number;
    target_values?: Record<string, number>;
    click_deltas?: Record<string, number>;
    use_calibration?: boolean;
    weather_override?: WeatherOverride | null;
  },
  signal?: AbortSignal
): Promise<SimulateResponse> {
  return requestJson("/api/simulate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal,
  });
}

export async function compareSessionsApi(
  baseId: number,
  modId: number,
  matchFuel = true
): Promise<CompareResponse> {
  return requestJson(
    `/api/sessions/compare?base_id=${baseId}&mod_id=${modId}&match_fuel=${matchFuel}`
  );
}

export async function fetchCalibrationStatus(
  carPath: string,
  trackName?: string
): Promise<CalibrationStatusResponse> {
  const qs = trackName ? `?track_name=${encodeURIComponent(trackName)}` : "";
  return requestJson(`/api/calibration/${encodeURIComponent(carPath)}${qs}`);
}

export async function runCalibrationApi(
  carPath: string,
  trackName?: string
): Promise<CalibrateRunResponse> {
  return requestJson("/api/calibrate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ car_path: carPath, track_name: trackName ?? null }),
  });
}

export async function fetchEngineerReport(
  sessionId: number,
  options?: {
    lapNumber?: number;
    compareSessionId?: number;
    targetArchetype?: string;
    runMode?: RunMode;
  },
  signal?: AbortSignal
): Promise<EngineerReportResponse> {
  const params = new URLSearchParams();
  if (options?.lapNumber != null) params.set("lap_number", String(options.lapNumber));
  if (options?.compareSessionId != null) params.set("compare_session_id", String(options.compareSessionId));
  if (options?.targetArchetype) params.set("target_archetype", options.targetArchetype);
  if (options?.runMode) params.set("run_mode", options.runMode);
  const qs = params.toString();
  return requestJson(`/api/sessions/${sessionId}/engineer${qs ? `?${qs}` : ""}`, { signal });
}

export async function fetchIbtOverview(
  sessionId: number,
  signal?: AbortSignal
): Promise<IbtOverviewResponse> {
  return requestJson(`/api/sessions/${sessionId}/ibt/overview`, { signal });
}

export async function fetchIbtChannels(
  sessionId: number,
  lapNumber: number,
  channels: string[],
  signal?: AbortSignal,
  points = 1500
): Promise<IbtLapChannelsResponse> {
  const params = new URLSearchParams({
    lap_number: String(lapNumber),
    channels: channels.join(","),
    points: String(points),
  });
  return requestJson(`/api/sessions/${sessionId}/ibt/channels?${params.toString()}`, { signal });
}

export async function fetchIbtOverlay(
  baseSessionId: number,
  baseLap: number,
  compSessionId: number,
  compLap: number,
  channels: string[],
  signal?: AbortSignal
): Promise<IbtOverlayResponse> {
  const params = new URLSearchParams({
    base_session_id: String(baseSessionId),
    base_lap: String(baseLap),
    comp_session_id: String(compSessionId),
    comp_lap: String(compLap),
    channels: channels.join(","),
  });
  return requestJson(`/api/ibt/overlay?${params.toString()}`, { signal });
}

export async function fetchSessionLaps(
  sessionId: number,
  signal?: AbortSignal
): Promise<SessionLapsResponse> {
  return requestJson(`/api/sessions/${sessionId}/laps`, { signal });
}

export async function patchSessionMeta(
  sessionId: number,
  patch: {
    is_starred?: boolean;
    driver_note?: string;
    session_context?: "solo_practice" | "qualifying" | "race";
  }
): Promise<{ session: SessionListItem }> {
  return requestJson(`/api/sessions/${sessionId}/meta`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
}

export async function fetchMultiLapOverlay(
  payload: {
    laps: ActiveLapSelection[];
    ref_index: number;
    channels: string[];
    points?: number;
    x_axis_mode?: "distance" | "time";
  },
  signal?: AbortSignal
): Promise<MultiOverlayResponse> {
  return requestJson("/api/ibt/multi-overlay", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal,
  });
}

export async function fetchSetupBlueprint(
  sessionId: number,
  compareSessionIds: number[] = [],
  signal?: AbortSignal
): Promise<SetupBlueprintResponse> {
  const params = new URLSearchParams();
  if (compareSessionIds.length > 0) {
    params.set("compare_session_ids", compareSessionIds.join(","));
  }
  const qs = params.toString();
  return requestJson(`/api/sessions/${sessionId}/setup-blueprint${qs ? `?${qs}` : ""}`, { signal });
}

export async function syncLibraryApi(signal?: AbortSignal): Promise<LibrarySyncResponse> {
  return requestJson("/api/library/sync", {
    method: "POST",
    signal,
  });
}

export async function fetchCrewContext(signal?: AbortSignal): Promise<CrewContextResponse> {
  return requestJson("/api/crew/context", { signal });
}

export async function fetchCrewBrief(
  payload: CrewBriefRequest,
  signal?: AbortSignal
): Promise<CrewBriefResponse> {
  return requestJson("/api/crew/brief", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal,
  });
}

export async function askJarvisApi(
  payload: JarvisAskRequest,
  signal?: AbortSignal
): Promise<JarvisAnswerResponse> {
  return requestJson("/api/crew/ask", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal,
  });
}

export async function fetchUserSettings(signal?: AbortSignal): Promise<UserSettingsResponse> {
  return requestJson("/api/settings", { signal });
}

export async function updateUserSettings(
  patch: Partial<UserSettings>
): Promise<UserSettingsResponse> {
  return requestJson("/api/settings", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
}

export async function fetchIbtLayouts(
  carPath?: string,
  carGroup?: string,
  signal?: AbortSignal
): Promise<{
  layouts: IbtSavedLayout[];
  active_channels: IbtActiveLayout | null;
  active_overlay: IbtActiveLayout | null;
}> {
  const params = new URLSearchParams();
  if (carPath) params.set("car_path", carPath);
  if (carGroup) params.set("car_group", carGroup);
  const qs = params.toString();
  return requestJson(`/api/ibt/layouts${qs ? `?${qs}` : ""}`, { signal });
}

export async function createIbtLayout(payload: {
  name: string;
  scope_type: IbtLayoutScopeType;
  scope_value: string;
  panels: IbtLayoutPanel[];
  is_default_for_scope?: boolean;
  active_mode?: IbtLayoutMode;
}): Promise<{ layout: IbtSavedLayout }> {
  return requestJson("/api/ibt/layouts", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function updateIbtLayout(
  layoutId: number,
  payload: {
    name?: string;
    scope_type?: IbtLayoutScopeType;
    scope_value?: string;
    panels?: IbtLayoutPanel[];
    is_default_for_scope?: boolean;
  }
): Promise<{ layout: IbtSavedLayout }> {
  return requestJson(`/api/ibt/layouts/${layoutId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function deleteIbtLayout(
  layoutId: number
): Promise<{ deleted: boolean; layout_id: number }> {
  return requestJson(`/api/ibt/layouts/${layoutId}`, {
    method: "DELETE",
  });
}

export async function saveActiveIbtLayout(payload: {
  mode: IbtLayoutMode;
  scope_type: IbtLayoutScopeType;
  scope_value: string;
  layout_id?: number | null;
  panels: IbtLayoutPanel[];
}): Promise<{ active: IbtActiveLayout }> {
  return requestJson("/api/ibt/layouts/active", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function clearActiveIbtLayout(
  mode: IbtLayoutMode,
  scopeType: IbtLayoutScopeType,
  scopeValue: string
): Promise<{ cleared: boolean }> {
  const params = new URLSearchParams({
    mode,
    scope_type: scopeType,
    scope_value: scopeValue,
  });
  return requestJson(`/api/ibt/layouts/active?${params.toString()}`, {
    method: "DELETE",
  });
}

export async function fetchIbtMathChannels(
  carPath?: string,
  carGroup?: string,
  signal?: AbortSignal
): Promise<{
  builtin: IbtMathChannel[];
  custom: IbtMathChannel[];
  functions: IbtMathFunctionDoc[];
}> {
  const params = new URLSearchParams();
  if (carPath) params.set("car_path", carPath);
  if (carGroup) params.set("car_group", carGroup);
  const qs = params.toString();
  return requestJson(`/api/ibt/math${qs ? `?${qs}` : ""}`, { signal });
}

export async function createIbtMathChannel(payload: {
  name: string;
  formula: string;
  unit: string;
  description: string;
  scope_type: IbtLayoutScopeType;
  scope_value: string;
  watch_enabled?: boolean;
  alert_op?: "lt" | "gt" | null;
  alert_threshold?: number | null;
  alert_label?: string | null;
}): Promise<{ math_channel: IbtMathChannel }> {
  return requestJson("/api/ibt/math", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function updateIbtMathChannel(
  mathId: number,
  payload: {
    name?: string;
    formula?: string;
    unit?: string;
    description?: string;
    scope_type?: IbtLayoutScopeType;
    scope_value?: string;
    watch_enabled?: boolean;
    alert_op?: "lt" | "gt" | null;
    alert_threshold?: number | null;
    alert_label?: string | null;
    clear_alert?: boolean;
  }
): Promise<{ math_channel: IbtMathChannel }> {
  return requestJson(`/api/ibt/math/${mathId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function deleteIbtMathChannel(
  mathId: number
): Promise<{ deleted: boolean; math_id: number }> {
  return requestJson(`/api/ibt/math/${mathId}`, {
    method: "DELETE",
  });
}

export async function updateBuiltinMathPref(
  channelKey: string,
  payload: {
    watch_enabled: boolean;
    alert_op?: "lt" | "gt" | null;
    alert_threshold?: number | null;
    alert_label?: string | null;
  }
): Promise<{ pref: Record<string, unknown> }> {
  return requestJson(`/api/ibt/math/builtin/${encodeURIComponent(channelKey)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function previewIbtMathFormula(
  sessionId: number,
  payload: { lap_number?: number | null; formula: string; unit?: string },
  signal?: AbortSignal
): Promise<IbtMathPreviewResponse> {
  return requestJson(`/api/sessions/${sessionId}/ibt/math/preview`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal,
  });
}

export async function fetchIbtWatchMetrics(
  sessionId: number,
  lapNumber?: number | null,
  signal?: AbortSignal
): Promise<{ session_id: number; lap_number: number | null; metrics: WatchMetricEval[] }> {
  const qs = lapNumber != null ? `?lap_number=${encodeURIComponent(lapNumber)}` : "";
  return requestJson(`/api/sessions/${sessionId}/ibt/watch-metrics${qs}`, { signal });
}

export async function analyzeDoeApi(
  payload: DoeAnalyzeRequest,
  signal?: AbortSignal
): Promise<DoeAnalyzeResponse> {
  return requestJson("/api/doe/analyze", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal,
  });
}

export async function generateDoeMatrixApi(
  payload: DoeMatrixRequest
): Promise<{ study: DoeStudy }> {
  return requestJson("/api/doe/matrix/generate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function deleteDoeStudyApi(
  studyId: number
): Promise<{ deleted: boolean; study_id: number }> {
  return requestJson(`/api/doe/studies/${studyId}`, {
    method: "DELETE",
  });
}

export async function markDoeRowFailedTechApi(
  studyId: number,
  runNumber: number,
  reason?: string
): Promise<{ study: DoeStudy }> {
  return requestJson(`/api/doe/studies/${studyId}/rows/${runNumber}/fail-tech`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ reason: reason ?? null }),
  });
}

export async function fetchDoeTechRulesApi(
  carPath: string,
  trackName?: string | null,
  signal?: AbortSignal
): Promise<{
  tech_rules: DoeTechRulesState;
  observed_output_envelope: Record<string, { min: number; max: number }>;
}> {
  const qs = new URLSearchParams({ car_path: carPath });
  if (trackName) qs.set("track_name", trackName);
  return requestJson(`/api/doe/tech-rules?${qs.toString()}`, { signal });
}

export async function saveDoeTechRulesApi(payload: {
  car_path: string;
  track_name: string;
  knob_limits: Record<string, DoeTechLimitRange>;
  output_limits: Record<string, DoeTechLimitRange>;
}): Promise<{ tech_rules: DoeTechRulesState }> {
  return requestJson("/api/doe/tech-rules", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function deleteDoeTechRulesApi(
  carPath: string,
  trackName: string
): Promise<{ deleted: boolean }> {
  const qs = new URLSearchParams({ car_path: carPath, track_name: trackName });
  return requestJson(`/api/doe/tech-rules?${qs.toString()}`, {
    method: "DELETE",
  });
}

export async function fetchCarTwinSummary(
  carPath: string,
  trackName?: string | null,
  baselineSessionId?: number | null,
  signal?: AbortSignal
): Promise<CarTwinSummaryResponse> {
  const qs = new URLSearchParams({ car_path: carPath });
  if (trackName) qs.set("track_name", trackName);
  if (baselineSessionId != null) qs.set("baseline_session_id", String(baselineSessionId));
  return requestJson(`/api/engineering/twin-summary?${qs.toString()}`, { signal });
}

export async function simulateEngineeringSetup(
  payload: EngineeringSimulateRequest,
  signal?: AbortSignal
): Promise<EngineeringSimulateResponse> {
  return requestJson("/api/engineering/simulate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal,
  });
}

export async function fetchAbDebrief(
  sessionAId: number,
  sessionBId: number,
  signal?: AbortSignal
): Promise<AbDebriefResponse> {
  const qs = new URLSearchParams({
    session_a_id: String(sessionAId),
    session_b_id: String(sessionBId),
  });
  return requestJson(`/api/engineering/debrief?${qs.toString()}`, { signal });
}

export async function fetchEngineeringSynthesis(
  carPath: string,
  trackName: string,
  objective: "lap_time" | "top_speed" = "lap_time",
  signal?: AbortSignal
): Promise<EngineeringSynthesizeResponse> {
  const qs = new URLSearchParams({
    car_path: carPath,
    track_name: trackName,
    objective,
  });
  return requestJson(`/api/engineering/synthesize?${qs.toString()}`, { signal });
}

export async function fetchMultiLapShocks(
  laps: ActiveLapSelection[],
  signal?: AbortSignal
): Promise<MultiShockResponse> {
  return requestJson("/api/ibt/shocks", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ laps }),
    signal,
  });
}

export async function fetchLeanEngineerBrief(
  carPath: string,
  trackName: string,
  opts?: {
    baselineSessionId?: number | null;
    mode?: "qualifying" | "long_run";
    signal?: AbortSignal;
  }
): Promise<LeanEngineerBriefResponse> {
  const qs = new URLSearchParams({ car_path: carPath, track_name: trackName });
  if (opts?.baselineSessionId != null) {
    qs.set("baseline_session_id", String(opts.baselineSessionId));
  }
  if (opts?.mode) {
    qs.set("mode", opts.mode);
  }
  return requestJson(`/api/engineer/brief?${qs.toString()}`, { signal: opts?.signal });
}

export async function saveEngineerStintPrefs(payload: {
  car_path: string;
  track_name: string;
  mode: "qualifying" | "long_run";
  qual_laps: number;
  long_run_laps: number;
}): Promise<EngineerStintPrefs> {
  return requestJson("/api/engineer/stint-prefs", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function checkForUpdatesApi(
  force = false,
  signal?: AbortSignal
): Promise<UpdateCheckResponse> {
  const qs = new URLSearchParams({ force: force ? "true" : "false" });
  return requestJson(`/api/updates/check?${qs.toString()}`, { signal });
}

export async function startUpdateDownloadApi(): Promise<UpdateDownloadStatus> {
  return requestJson("/api/updates/download", { method: "POST" });
}

export async function fetchUpdateStatusApi(
  signal?: AbortSignal
): Promise<UpdateDownloadStatus> {
  return requestJson("/api/updates/status", { signal });
}

export async function installUpdateApi(): Promise<UpdateInstallResponse> {
  return requestJson("/api/updates/install", { method: "POST" });
}
