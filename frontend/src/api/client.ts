import type {
  BaselineResponse,
  CalibrateRunResponse,
  CalibrationStatusResponse,
  CompareResponse,
  EngineerReportResponse,
  IbtLapChannelsResponse,
  IbtOverlayResponse,
  IbtOverviewResponse,
  LocalIbtFile,
  RunMode,
  SessionListItem,
  SimulateResponse,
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
  signal?: AbortSignal
): Promise<IbtLapChannelsResponse> {
  const params = new URLSearchParams({
    lap_number: String(lapNumber),
    channels: channels.join(","),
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
