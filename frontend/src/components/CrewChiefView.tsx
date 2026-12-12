import * as echarts from "echarts";
import {
  ArrowRight,
  BrainCircuit,
  CheckCircle2,
  Compass,
  Flame,
  Gauge,
  MessageSquare,
  Send,
  ShieldAlert,
  Sparkles,
  Thermometer,
  Timer,
  TrendingUp,
  Wind,
  XCircle,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { askJarvisApi, fetchCrewBrief } from "../api/client";
import type { ThemeId } from "../App";
import type {
  CrewBriefResponse,
  CrewContextResponse,
  CrewProposal,
  JarvisAnswerResponse,
  RunMode,
  ShockCornerReport,
  StintLapPoint,
  WeatherOverride,
} from "../types/api";
import {
  convertSpeedMps,
  formatFuelL,
  formatLapTime,
  formatLengthMm,
  formatSetupParam,
  formatShockVelInS,
  formatSpeedKph,
  formatTempC,
  localizeUnitsText,
  type UnitSystem,
} from "../utils/units";

interface CrewChiefViewProps {
  context: CrewContextResponse | null;
  units: UnitSystem;
  theme: ThemeId;
  fontScale?: number;
  highContrast?: boolean;
  syncing: boolean;
  onSyncNow: () => Promise<void>;
  onUploadFile: (file: File) => Promise<void>;
  onPreviewInSetup: (
    sessionId: number,
    lapNumber: number,
    targetValues: Record<string, number>,
    weatherOverride: WeatherOverride | null
  ) => void;
  onOpenIbtReader: (sessionId: number) => void;
}

const RUN_MODE_KEY = "tenths-run-mode";

function readStoredRunMode(): RunMode {
  try {
    const val = localStorage.getItem(RUN_MODE_KEY);
    if (val === "qualifying" || val === "race") return val;
  } catch {
    // ignore storage errors
  }
  return "race";
}

function compassFromDeg(deg: number): string {
  const dirs = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"];
  const idx = Math.round((((deg % 360) + 360) % 360) / 22.5) % 16;
  return dirs[idx];
}

function proposalBadge(kind: CrewProposal["kind"]): { label: string; cls: string } {
  if (kind === "driver_request") return { label: "For What You Felt", cls: "badge-amber" };
  if (kind === "push_winner") return { label: "Keep Pushing Win", cls: "badge-green" };
  if (kind === "fix_leak") return { label: "Fix Speed Leak", cls: "badge-red" };
  if (kind === "teach_model") return { label: "Help Tenths Learn", cls: "badge-green" };
  return { label: "Explore Speed Limit", cls: "badge-blue" };
}

const NEXTGEN_JARVIS_CHIPS: ReadonlyArray<{ label: string; prompt: string }> = [
  { label: "+100 lbs RF Spring & +2 LF Collar", prompt: "What happens to my dynamic RF height and camber if I go +100 lbs on RF spring and +2 clicks on LF collar?" },
  { label: "Find 0.05s Here", prompt: "How do I find 0.05s here?" },
  { label: "Camber Gain & Springs", prompt: "What is my static spring compression and dynamic camber gain?" },
  { label: "Read My Shocks", prompt: "Read my shock histograms and tell me what to adjust" },
  { label: "Take Out Wedge", prompt: "Take out wedge without changing front height" },
  { label: "Why Last Run Slower?", prompt: "Why was my last run slower?" },
];

const GT3_JARVIS_CHIPS: ReadonlyArray<{ label: string; prompt: string }> = [
  { label: "-1° Rear Wing What-If", prompt: "What if -1 deg rear wing?" },
  { label: "Find Speed Here", prompt: "How do I find more speed here?" },
  { label: "Static vs Dynamic", prompt: "Compare my static vs dynamic ride heights" },
  { label: "Tight Mid-Corner", prompt: "Car feels tight in mid-corner and won't rotate" },
  { label: "Loose on Exit", prompt: "Car gets loose on throttle exit" },
  { label: "Long-Run Fade", prompt: "Tires fade and overheat late in a long race run" },
];

export function CrewChiefView({
  context,
  units,
  theme,
  fontScale = 1,
  highContrast = false,
  syncing,
  onSyncNow,
  onUploadFile,
  onPreviewInSetup,
  onOpenIbtReader,
}: CrewChiefViewProps) {
  const [selectedCarPath, setSelectedCarPath] = useState<string>("");
  const [selectedTrackName, setSelectedTrackName] = useState<string>("");
  const [customTrackInput, setCustomTrackInput] = useState<string>("");
  const [runMode, setRunMode] = useState<RunMode>(readStoredRunMode);
  const [startingStrategy, setStartingStrategy] = useState<"fastest" | "latest" | "specific">("fastest");
  const [specificSessionId, setSpecificSessionId] = useState<number | undefined>(undefined);
  const [weatherOverride, setWeatherOverride] = useState<WeatherOverride | null>(null);
  const [promptDraft, setPromptDraft] = useState<string>("");
  const [activePrompt, setActivePrompt] = useState<string>("");
  const [activeSubTab, setActiveSubTab] = useState<"tests" | "chassis" | "memory" | "stint">("tests");
  const [showWeatherPanel, setShowWeatherPanel] = useState<boolean>(false);
  const [brief, setBrief] = useState<CrewBriefResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [jarvisAnswer, setJarvisAnswer] = useState<JarvisAnswerResponse | null>(null);
  const [jarvisLoading, setJarvisLoading] = useState<boolean>(false);
  const [jarvisError, setJarvisError] = useState<string | null>(null);

  const subTabRefs = useRef<Record<"tests" | "chassis" | "memory" | "stint", HTMLButtonElement | null>>({
    tests: null,
    chassis: null,
    memory: null,
    stint: null,
  });

  const handleSubTabKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const order: Array<"tests" | "chassis" | "memory" | "stint"> = ["tests", "chassis", "memory", "stint"];
    const idx = order.indexOf(activeSubTab);
    let nextIdx = idx;
    if (e.key === "ArrowRight") nextIdx = (idx + 1) % order.length;
    else if (e.key === "ArrowLeft") nextIdx = (idx - 1 + order.length) % order.length;
    else if (e.key === "Home") nextIdx = 0;
    else if (e.key === "End") nextIdx = order.length - 1;
    else return;
    e.preventDefault();
    const targetTab = order[nextIdx];
    setActiveSubTab(targetTab);
    subTabRefs.current[targetTab]?.focus();
  };

  useEffect(() => {
    try {
      localStorage.setItem(RUN_MODE_KEY, runMode);
    } catch {
      // ignore storage errors
    }
  }, [runMode]);

  const cars = context?.cars ?? [];
  const activeCar = useMemo(
    () => cars.find((c) => c.car_path === selectedCarPath) ?? cars[0] ?? null,
    [cars, selectedCarPath]
  );

  // Sync default car/track whenever context populates
  useEffect(() => {
    if (!activeCar) return;
    if (selectedCarPath !== activeCar.car_path) {
      setSelectedCarPath(activeCar.car_path);
    }
    if (
      selectedTrackName !== "__new__" &&
      !activeCar.tracks.some((t) => t.track_name === selectedTrackName) &&
      activeCar.tracks.length > 0
    ) {
      setSelectedTrackName(activeCar.tracks[0].track_name);
      setWeatherOverride(null);
    }
  }, [activeCar, selectedCarPath, selectedTrackName]);

  const activeTrack = useMemo(() => {
    if (!activeCar || selectedTrackName === "__new__") return null;
    return activeCar.tracks.find((t) => t.track_name === selectedTrackName) ?? activeCar.tracks[0] ?? null;
  }, [activeCar, selectedTrackName]);

  const resolvedTrackQuery =
    selectedTrackName === "__new__"
      ? customTrackInput.trim() || "Upcoming Track"
      : activeTrack?.track_name ?? "";

  // Clear stale Jarvis Q&A when switching car, track, mode, or baseline session
  useEffect(() => {
    setJarvisAnswer(null);
    setJarvisError(null);
  }, [activeCar?.car_path, resolvedTrackQuery, runMode, startingStrategy, specificSessionId]);

  const askJarvis = async (questionText: string) => {
    const q = questionText.trim();
    if (!q || !activeCar || !resolvedTrackQuery) return;
    setPromptDraft(q);
    setJarvisLoading(true);
    setJarvisError(null);
    try {
      const res = await askJarvisApi({
        car_path: activeCar.car_path,
        track_name: resolvedTrackQuery,
        question: q,
        run_mode: runMode,
        starting_strategy: startingStrategy,
        base_session_id: startingStrategy === "specific" ? specificSessionId : undefined,
        weather_override: weatherOverride,
      });
      setJarvisAnswer(res);
      if (res.intent === "driver_feel") {
        setActivePrompt(q);
      } else if (activePrompt) {
        setActivePrompt("");
      }
    } catch (err: unknown) {
      setJarvisError(err instanceof Error ? err.message : "Failed to run Crew Chief physics calculation.");
    } finally {
      setJarvisLoading(false);
    }
  };

  // Fetch Crew Chief Brief whenever selections, weather, or prompt change
  useEffect(() => {
    if (!activeCar || !resolvedTrackQuery) {
      setBrief(null);
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    void fetchCrewBrief(
      {
        car_path: activeCar.car_path,
        track_name: resolvedTrackQuery,
        run_mode: runMode,
        starting_strategy: startingStrategy,
        base_session_id: startingStrategy === "specific" ? specificSessionId : undefined,
        weather_override: weatherOverride,
        driver_prompt: activePrompt || null,
      },
      controller.signal
    )
      .then((res) => {
        if (!controller.signal.aborted) {
          setBrief(res);
          setError(null);
        }
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted || (err as { name?: string })?.name === "AbortError") return;
        setError(err instanceof Error ? err.message : "Failed to generate Crew Chief brief.");
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [
    activeCar,
    resolvedTrackQuery,
    runMode,
    startingStrategy,
    specificSessionId,
    weatherOverride,
    activePrompt,
    context?.total_sessions,
  ]);

  if (!context || context.cars.length === 0) {
    return (
      <div className="card">
        <div className="card-header">
          <h2 className="card-title">
            <Flame size={18} style={{ color: "var(--accent)" }} /> Crew Chief Ready
          </h2>
          <button
            type="button"
            className="btn btn-primary"
            disabled={syncing}
            onClick={() => void onSyncNow()}
          >
            {syncing ? "Scanning Telemetry..." : "Scan iRacing Folder"}
          </button>
        </div>
        <p style={{ margin: "0 0 0.75rem", color: "var(--text-muted)", fontSize: "0.9rem" }}>
          Tenths automatically learns from every <code>.ibt</code> run in your iRacing telemetry folder with at
          least 1 complete lap (good runs and bad runs alike). Drop telemetry files into{" "}
          <code>Documents\iRacing\telemetry</code> or upload one below to start building track memory.
        </p>
        <label className="btn btn-sm" style={{ cursor: "pointer" }}>
          Upload .ibt File
          <input
            type="file"
            accept=".ibt"
            style={{ display: "none" }}
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) void onUploadFile(f);
            }}
          />
        </label>
      </div>
    );
  }

  const baseWeather = activeTrack?.latest_weather ?? {
    air_temp_c: 20,
    track_temp_c: 25,
    air_density_kg_m3: 1.2,
    wind_vel_mps: 0,
    wind_dir_deg: 0,
  };
  const activeAirTempC = weatherOverride?.air_temp_c ?? baseWeather.air_temp_c ?? 20;
  const activeWindMps = weatherOverride?.wind_vel_mps ?? baseWeather.wind_vel_mps ?? 0;
  const activeWindDeg = weatherOverride?.wind_dir_deg ?? baseWeather.wind_dir_deg ?? 0;
  const speedUnit = units === "standard" ? "mph" : "km/h";
  const displayTempInput =
    units === "standard" ? Math.round((activeAirTempC * 9) / 5 + 32) : Math.round(activeAirTempC);
  const displayWindInput =
    units === "standard" ? Number((activeWindMps * 2.236936).toFixed(1)) : Number((activeWindMps * 3.6).toFixed(1));

  const updateWeather = (patch: Partial<WeatherOverride>) => {
    setWeatherOverride({
      air_temp_c: weatherOverride?.air_temp_c ?? baseWeather.air_temp_c ?? 20,
      wind_vel_mps: weatherOverride?.wind_vel_mps ?? baseWeather.wind_vel_mps ?? 0,
      wind_dir_deg: weatherOverride?.wind_dir_deg ?? baseWeather.wind_dir_deg ?? 0,
      ...patch,
    });
  };

  const topProposal = brief?.proposals[0] ?? null;
  const isNextGen = brief?.chassis_snapshot?.discipline === "nascar_nextgen" || (activeCar?.car_path.startsWith("stockcars") ?? false);
  const quickAskChips = isNextGen ? NEXTGEN_JARVIS_CHIPS : GT3_JARVIS_CHIPS;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "0.85rem" }}>
      {/* Row 1: Compact 1-Row Motorsport Command Strip */}
      <section className="cmd-strip" aria-label="Session Context Filters">
        <div className="cmd-strip-left">
          <label className="cmd-pill-select">
            <span className="cmd-pill-select-label">Car</span>
            <select
              aria-label="Select Car"
              value={activeCar?.car_path ?? ""}
              onChange={(e) => {
                setSelectedCarPath(e.target.value);
                setSelectedTrackName("");
                setWeatherOverride(null);
              }}
            >
              {cars.map((c) => (
                <option key={c.car_path} value={c.car_path}>
                  {c.car_name} ({c.session_count})
                </option>
              ))}
            </select>
          </label>

          <label className="cmd-pill-select">
            <span className="cmd-pill-select-label">Track</span>
            <select
              aria-label="Select Track"
              value={selectedTrackName === "__new__" ? "__new__" : activeTrack?.track_name ?? ""}
              onChange={(e) => {
                setSelectedTrackName(e.target.value);
                setStartingStrategy("fastest");
                setWeatherOverride(null);
              }}
            >
              {(activeCar?.tracks ?? []).map((t) => (
                <option key={t.track_name} value={t.track_name}>
                  {t.track_display_name}
                  {t.best_lap_time_sec ? ` (${formatLapTime(t.best_lap_time_sec)})` : ` (${t.session_count})`}
                </option>
              ))}
              <option value="__new__">+ New / Upcoming Track...</option>
            </select>
          </label>

          {selectedTrackName === "__new__" && (
            <input
              type="text"
              className="ibt-search-input"
              style={{ margin: 0, width: "185px" }}
              placeholder="Track name (e.g. Kansas)"
              value={customTrackInput}
              onChange={(e) => setCustomTrackInput(e.target.value)}
            />
          )}

          <label className="cmd-pill-select">
            <span className="cmd-pill-select-label">Base</span>
            <select
              aria-label="Starting Setup"
              value={
                startingStrategy === "specific" && specificSessionId != null
                  ? `s:${specificSessionId}`
                  : startingStrategy
              }
              onChange={(e) => {
                const v = e.target.value;
                if (v === "fastest" || v === "latest") {
                  setStartingStrategy(v);
                } else if (v.startsWith("s:")) {
                  setStartingStrategy("specific");
                  setSpecificSessionId(Number(v.slice(2)));
                }
              }}
            >
              <option value="fastest">Fastest ({formatLapTime(activeTrack?.best_lap_time_sec)})</option>
              <option value="latest">Latest ({formatLapTime(activeTrack?.latest_lap_time_sec)})</option>
              {(activeTrack?.past_setups ?? []).map((p) => (
                <option key={p.session_id} value={`s:${p.session_id}`}>
                  {p.label}
                </option>
              ))}
            </select>
          </label>

          <button
            type="button"
            className="btn btn-sm num"
            aria-expanded={showWeatherPanel}
            onClick={() => setShowWeatherPanel((prev) => !prev)}
            style={weatherOverride ? { borderColor: "var(--accent-primary)", color: "var(--badge-amber-text)" } : undefined}
          >
            <Thermometer size={13} /> {formatTempC(activeAirTempC, units, { decimals: 0 })} ·{" "}
            {convertSpeedMps(activeWindMps, units)} {speedUnit} {compassFromDeg(activeWindDeg)}{" "}
            {showWeatherPanel ? "▴" : "▾"}
          </button>

          {brief && (
            <>
              {brief.chassis_snapshot?.track_profile && (
                <span className="badge badge-neutral" style={{ fontSize: "0.73rem" }}>
                  {brief.chassis_snapshot.track_profile.label}
                  {brief.chassis_snapshot.track_profile.track_type === "superspeedway"
                    ? ` · ${brief.chassis_snapshot.track_profile.full_throttle_pct.toFixed(0)}% WOT`
                    : ""}
                </span>
              )}
              <span
                className={`badge ${brief.earned_memory.auto_calibration.status === "uncalibrated" ? "badge-blue" : "badge-green"}`}
                style={{ fontSize: "0.73rem" }}
              >
                <BrainCircuit size={12} />{" "}
                {localizeUnitsText(brief.earned_memory.auto_calibration.badge, units)}
              </span>
            </>
          )}
        </div>

        <div className="mode-toggle" role="group" aria-label="Session goal mode">
          <button
            type="button"
            className="mode-toggle-btn"
            aria-pressed={runMode === "qualifying"}
            onClick={() => setRunMode("qualifying")}
          >
            <Timer size={14} /> Qualifying (2-Lap Peak)
          </button>
          <button
            type="button"
            className="mode-toggle-btn"
            aria-pressed={runMode === "race"}
            onClick={() => setRunMode("race")}
          >
            <Gauge size={14} /> Race (Long-Run Pace)
          </button>
        </div>
      </section>

      {showWeatherPanel && (
        <div className="cmd-weather-drawer" aria-label="Today's Weather & Wind Forecast">
          <label style={{ display: "flex", flexDirection: "column", gap: "0.25rem", fontSize: "0.78rem" }}>
            <span className="kpi-label">
              Air Temp ({units === "standard" ? "°F" : "°C"}):{" "}
              <strong className="num">{formatTempC(activeAirTempC, units, { decimals: 0 })}</strong>
            </span>
            <input
              type="range"
              min={units === "standard" ? 35 : 2}
              max={units === "standard" ? 110 : 43}
              step={1}
              value={displayTempInput}
              onChange={(e) => {
                const v = Number(e.target.value);
                const c = units === "standard" ? ((v - 32) * 5) / 9 : v;
                updateWeather({ air_temp_c: Number(c.toFixed(1)) });
              }}
            />
          </label>

          <label style={{ display: "flex", flexDirection: "column", gap: "0.25rem", fontSize: "0.78rem" }}>
            <span className="kpi-label">
              Wind Speed ({speedUnit}):{" "}
              <strong className="num">
                {convertSpeedMps(activeWindMps, units)} {speedUnit}
              </strong>
            </span>
            <input
              type="range"
              min={0}
              max={units === "standard" ? 25 : 40}
              step={0.5}
              value={displayWindInput}
              onChange={(e) => {
                const v = Number(e.target.value);
                const mps = units === "standard" ? v / 2.236936 : v / 3.6;
                updateWeather({ wind_vel_mps: Number(mps.toFixed(2)) });
              }}
            />
          </label>

          <label style={{ display: "flex", flexDirection: "column", gap: "0.25rem", fontSize: "0.78rem" }}>
            <span className="kpi-label">
              Wind From ({Math.round(activeWindDeg)}° {compassFromDeg(activeWindDeg)})
            </span>
            <input
              type="range"
              min={0}
              max={355}
              step={5}
              value={Math.round(activeWindDeg)}
              onChange={(e) => updateWeather({ wind_dir_deg: Number(e.target.value) })}
            />
          </label>

          <div style={{ display: "flex", gap: "0.45rem", justifyContent: "flex-end" }}>
            {weatherOverride && (
              <button type="button" className="btn btn-sm" onClick={() => setWeatherOverride(null)}>
                Reset Weather
              </button>
            )}
            <button type="button" className="btn btn-sm" onClick={() => setShowWeatherPanel(false)}>
              Done
            </button>
          </div>
        </div>
      )}

      {/* Row 2: Split Action Bar (Driver Feel Prompt Left + Active Priority #1 Ticket Right) */}
      <div className="cmd-action-grid">
        <section className="card" style={{ padding: "13px 15px" }} aria-label="Ask Crew Chief">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void askJarvis(promptDraft);
            }}
            style={{ display: "flex", flexWrap: "wrap", gap: "0.5rem", alignItems: "center" }}
          >
            <MessageSquare size={16} style={{ color: "var(--accent)", flexShrink: 0 }} />
            <input
              type="text"
              className="crew-prompt-input"
              style={{ padding: "7px 10px" }}
              placeholder={
                isNextGen
                  ? "Ask Crew Chief: '+100 lbs RF spring & +2 clicks LF collar' or 'How do I find 0.05s?'"
                  : "Ask Crew Chief: 'What if -1° rear wing?' or 'Tight mid-corner, find speed'..."
              }
              value={promptDraft}
              onChange={(e) => setPromptDraft(e.target.value)}
            />
            <button type="submit" className="btn btn-primary btn-sm" disabled={jarvisLoading || !promptDraft.trim()}>
              <Send size={13} /> {jarvisLoading ? "Calculating..." : "Ask Crew Chief"}
            </button>
            {(promptDraft || jarvisAnswer || activePrompt) && (
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => {
                  setPromptDraft("");
                  setActivePrompt("");
                  setJarvisAnswer(null);
                  setJarvisError(null);
                }}
              >
                Clear
              </button>
            )}
          </form>

          <div style={{ display: "flex", flexWrap: "wrap", gap: "0.35rem", marginTop: "0.5rem" }}>
            {quickAskChips.map((chip) => {
              const isSelected = jarvisAnswer?.question === chip.prompt || activePrompt === chip.prompt;
              return (
                <button
                  key={chip.label}
                  type="button"
                  className={`pill-btn ${isSelected ? "active" : ""}`}
                  style={{ padding: "3px 9px", fontSize: "0.74rem" }}
                  onClick={() => {
                    if (isSelected) {
                      setPromptDraft("");
                      setActivePrompt("");
                      setJarvisAnswer(null);
                      setJarvisError(null);
                    } else {
                      void askJarvis(chip.prompt);
                    }
                  }}
                >
                  {chip.label}
                </button>
              );
            })}
          </div>
        </section>

        <section className="cmd-ticket-card" aria-label="Next Call Click Ticket">
          {loading && !brief ? (
            <span style={{ fontSize: "0.86rem", color: "var(--text-muted)" }}>
              Thinking through your logged runs &amp; weather...
            </span>
          ) : brief && !brief.has_physics_profile ? (
            <>
              <div style={{ minWidth: "200px", flex: "1 1 220px" }}>
                <div className="kpi-label" style={{ marginBottom: "0.2rem" }}>
                  Telemetry Absorbed ({brief.car_name})
                </div>
                <div style={{ fontSize: "0.85rem", fontWeight: 600 }}>
                  Exact laps &amp; setup sheet ready in IBT Reader
                </div>
              </div>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() => onOpenIbtReader(brief.starting_session.session_id)}
              >
                Open IBT Reader <ArrowRight size={14} />
              </button>
            </>
          ) : brief && topProposal ? (
            <>
              <div style={{ minWidth: "210px", flex: "1 1 240px", display: "flex", flexDirection: "column", gap: "0.3rem" }}>
                <div style={{ display: "flex", alignItems: "center", gap: "0.45rem", flexWrap: "wrap" }}>
                  <span className={`badge ${proposalBadge(topProposal.kind).cls}`}>
                    #1 · {proposalBadge(topProposal.kind).label}
                  </span>
                  <span style={{ fontSize: "0.82rem", fontWeight: 700 }}>{topProposal.title}</span>
                </div>
                <div className="num" style={{ fontSize: "0.94rem", fontWeight: 700, color: "var(--accent)" }}>
                  {localizeUnitsText(topProposal.clicks_summary, units)}
                </div>
                <div style={{ fontSize: "0.76rem", color: "var(--text-muted)" }}>
                  Stop if: {localizeUnitsText(topProposal.boundary_warning, units)}
                </div>
              </div>
              <button
                type="button"
                className="btn btn-primary"
                style={{ flexShrink: 0 }}
                onClick={() =>
                  onPreviewInSetup(
                    brief.starting_session.session_id,
                    brief.starting_session.best_lap_number,
                    topProposal.target_values,
                    weatherOverride
                  )
                }
              >
                Preview in Test Setup <ArrowRight size={14} />
              </button>
            </>
          ) : brief ? (
            <div style={{ display: "flex", alignItems: "center", gap: "0.55rem", fontSize: "0.86rem" }}>
              <Sparkles size={16} style={{ color: "var(--accent)", flexShrink: 0 }} />
              <span>{localizeUnitsText(brief.headline_brief, units)}</span>
            </div>
          ) : null}
        </section>
      </div>

      {error && <div className="alert-box alert-red">{error}</div>}
      {jarvisError && <div className="alert-box alert-red">{jarvisError}</div>}

      {/* Crew Chief Calculated Response Card */}
      {(jarvisLoading || jarvisAnswer) && (
        <section className="jarvis-answer-card" aria-label="Crew Chief Engineering Response">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: "0.6rem" }}>
            <div style={{ display: "flex", flexWrap: "wrap", gap: "0.45rem", alignItems: "center" }}>
              <span className="badge badge-amber">
                <Sparkles size={12} /> Crew Chief · {jarvisAnswer?.intent_label ?? "Calculating"}
              </span>
              {jarvisAnswer && (
                <span className="badge badge-neutral" style={{ fontSize: "0.71rem" }}>
                  {localizeUnitsText(jarvisAnswer.calibration_badge, units)}
                </span>
              )}
            </div>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => {
                setJarvisAnswer(null);
                setJarvisError(null);
              }}
            >
              Dismiss
            </button>
          </div>

          {jarvisLoading && !jarvisAnswer ? (
            <div style={{ fontSize: "0.86rem", color: "var(--text-muted)" }}>
              Running live physics, perch coupling, camber gain &amp; earned memory checks...
            </div>
          ) : jarvisAnswer ? (
            <>
              <div style={{ fontSize: "0.96rem", fontWeight: 700, lineHeight: 1.4 }}>
                {localizeUnitsText(jarvisAnswer.headline, units)}
              </div>

              {jarvisAnswer.clicks_summary && (
                <div className="eng-clicks-pill num" style={{ alignSelf: "flex-start" }}>
                  {localizeUnitsText(jarvisAnswer.clicks_summary, units)}
                </div>
              )}

              {jarvisAnswer.memory_warnings.length > 0 && (
                <div className="alert-box alert-amber" style={{ margin: 0, fontSize: "0.8rem" }}>
                  {jarvisAnswer.memory_warnings.map((w, i) => (
                    <div key={i}>
                      <ShieldAlert size={13} style={{ verticalAlign: "middle", marginRight: "5px" }} />
                      {localizeUnitsText(w, units)}
                    </div>
                  ))}
                </div>
              )}

              {jarvisAnswer.summary_bullets.length > 0 && (
                <ul style={{ margin: 0, paddingLeft: "1.15rem", fontSize: "0.82rem", color: "var(--text-muted)", lineHeight: 1.48 }}>
                  {jarvisAnswer.summary_bullets.map((b, i) => (
                    <li key={i}>{localizeUnitsText(b, units)}</li>
                  ))}
                </ul>
              )}

              {jarvisAnswer.metrics.length > 0 && (
                <div className="table-wrapper">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th scope="col">Calculated Metric</th>
                        <th scope="col">Baseline</th>
                        <th scope="col">Simulated / Value</th>
                        <th scope="col">Delta</th>
                        <th scope="col">Notes</th>
                      </tr>
                    </thead>
                    <tbody>
                      {jarvisAnswer.metrics.map((m, idx) => (
                        <tr key={idx}>
                          <th scope="row">{m.label}</th>
                          <td className="num">{localizeUnitsText(m.before, units)}</td>
                          <td className="num">{m.after ? localizeUnitsText(m.after, units) : "—"}</td>
                          <td className="num" style={{ fontWeight: 700, color: "var(--accent)" }}>
                            {m.delta ? localizeUnitsText(m.delta, units) : "—"}
                          </td>
                          <td style={{ fontSize: "0.76rem", color: "var(--text-muted)" }}>
                            {m.note ? localizeUnitsText(m.note, units) : "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: "0.6rem" }}>
                <div style={{ display: "flex", flexWrap: "wrap", gap: "0.35rem" }}>
                  {jarvisAnswer.follow_up_prompts.map((fq) => (
                    <button
                      key={fq}
                      type="button"
                      className="pill-btn"
                      style={{ padding: "3px 9px", fontSize: "0.73rem" }}
                      onClick={() => void askJarvis(fq)}
                    >
                      {fq}
                    </button>
                  ))}
                </div>
                {jarvisAnswer.target_values && (
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    onClick={() =>
                      onPreviewInSetup(
                        jarvisAnswer.session_id,
                        jarvisAnswer.lap_number,
                        jarvisAnswer.target_values!,
                        weatherOverride
                      )
                    }
                  >
                    Load in Test Setup <ArrowRight size={14} />
                  </button>
                )}
              </div>
            </>
          ) : null}
        </section>
      )}

      {/* Row 3: Zero-Scroll Sub-Tabbed Workspace */}
      {brief && (
        <section className="cmd-workspace" aria-label="Crew Chief Workspace">
          <div className="cmd-subtabs">
            <div
              className="cmd-subtab-list"
              role="tablist"
              aria-label="Crew Chief Views"
              onKeyDown={handleSubTabKeyDown}
            >
              <button
                ref={(el) => {
                  subTabRefs.current.tests = el;
                }}
                type="button"
                role="tab"
                id="cmd-tab-tests"
                aria-selected={activeSubTab === "tests"}
                aria-controls="cmd-panel-tests"
                tabIndex={activeSubTab === "tests" ? 0 : -1}
                className="cmd-subtab-btn"
                onClick={() => setActiveSubTab("tests")}
              >
                Next Tests ({brief.proposals.length})
              </button>
              <button
                ref={(el) => {
                  subTabRefs.current.chassis = el;
                }}
                type="button"
                role="tab"
                id="cmd-tab-chassis"
                aria-selected={activeSubTab === "chassis"}
                aria-controls="cmd-panel-chassis"
                tabIndex={activeSubTab === "chassis" ? 0 : -1}
                className="cmd-subtab-btn"
                onClick={() => setActiveSubTab("chassis")}
              >
                Chassis &amp; Shocks
              </button>
              <button
                ref={(el) => {
                  subTabRefs.current.memory = el;
                }}
                type="button"
                role="tab"
                id="cmd-tab-memory"
                aria-selected={activeSubTab === "memory"}
                aria-controls="cmd-panel-memory"
                tabIndex={activeSubTab === "memory" ? 0 : -1}
                className="cmd-subtab-btn"
                onClick={() => setActiveSubTab("memory")}
              >
                Earned Memory ({brief.earned_memory.proven_wins.length}W / {brief.earned_memory.proven_limits.length}L)
              </button>
              <button
                ref={(el) => {
                  subTabRefs.current.stint = el;
                }}
                type="button"
                role="tab"
                id="cmd-tab-stint"
                aria-selected={activeSubTab === "stint"}
                aria-controls="cmd-panel-stint"
                tabIndex={activeSubTab === "stint" ? 0 : -1}
                className="cmd-subtab-btn"
                onClick={() => setActiveSubTab("stint")}
              >
                Stint &amp; Weather
              </button>
            </div>

            <div className="num" style={{ fontSize: "0.76rem", color: "var(--text-muted)", padding: "6px 0" }}>
              Start: <strong>{formatLapTime(brief.starting_session.best_lap_time_sec)}</strong>
              {brief.starting_session.fuel_avg_l != null &&
                ` · Fuel ${formatFuelL(brief.starting_session.fuel_avg_l, units)}`}
              {brief.starting_session.setup_name && ` · ${brief.starting_session.setup_name}`}
            </div>
          </div>

          {/* Sub-Panel 1: Next Tests */}
          <div
            role="tabpanel"
            id="cmd-panel-tests"
            aria-labelledby="cmd-tab-tests"
            hidden={activeSubTab !== "tests"}
            className="cmd-subpanel"
          >
            {!brief.has_physics_profile ? (
              <p style={{ margin: 0, fontSize: "0.86rem", color: "var(--text-muted)" }}>
                Tenths absorbed your {brief.car_name} runs automatically for exact iRacing/MoTeC lap times,
                channels, overlays, and full setup sheets inside <strong>IBT Reader</strong>. Virtual click simulation
                for this car class is coming next.
              </p>
            ) : (
              <>
                {brief.chief_briefing && (
                  <div className="chief-brief-card" aria-label="Chief's Forward Read">
                    <div className="chief-brief-head">
                      <span className="badge badge-amber" style={{ fontSize: "0.73rem" }}>
                        <BrainCircuit size={12} /> Chief&apos;s Forward Read
                      </span>
                      {brief.chief_briefing.pace_progression && (
                        <span className="badge badge-neutral num" style={{ fontSize: "0.72rem" }}>
                          {brief.chief_briefing.pace_progression}
                        </span>
                      )}
                    </div>
                    <p style={{ margin: 0, fontSize: "0.86rem", lineHeight: 1.5, fontWeight: 500 }}>
                      {localizeUnitsText(brief.chief_briefing.situation_read, units)}
                    </p>
                    {brief.chief_briefing.unprompted_insights.length > 0 && (
                      <div className="chief-insight-grid">
                        {brief.chief_briefing.unprompted_insights.map((ins, i) => {
                          const sevBadge =
                            ins.severity === "watch"
                              ? "badge-amber"
                              : ins.severity === "opportunity"
                                ? "badge-blue"
                                : "badge-neutral";
                          return (
                            <div key={`${ins.category}-${i}`} className={`chief-insight-item sev-${ins.severity}`}>
                              <div style={{ display: "flex", alignItems: "center", gap: "0.4rem", flexWrap: "wrap" }}>
                                <span className={`badge ${sevBadge}`} style={{ fontSize: "0.68rem" }}>
                                  {ins.severity === "watch"
                                    ? "Watch"
                                    : ins.severity === "opportunity"
                                      ? "Opportunity"
                                      : "Note"}
                                </span>
                                <span style={{ fontSize: "0.79rem", fontWeight: 700 }}>
                                  {localizeUnitsText(ins.title, units)}
                                </span>
                              </div>
                              <div style={{ fontSize: "0.76rem", color: "var(--text-muted)", lineHeight: 1.42 }}>
                                {localizeUnitsText(ins.detail, units)}
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>
                )}

                {brief.proposals.length === 0 ? (
                  <div className="verdict-banner" style={{ margin: 0 }}>
                    <Sparkles size={17} style={{ color: "var(--accent)", flexShrink: 0 }} />
                    <span>{localizeUnitsText(brief.headline_brief, units)}</span>
                  </div>
                ) : (
                  <div className="eng-rec-grid">
                    {brief.proposals.map((prop) => {
                      const b = proposalBadge(prop.kind);
                      return (
                        <article key={prop.id} className="eng-card eng-rec-card">
                          <header className="eng-card-head" style={{ justifyContent: "space-between" }}>
                            <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap" }}>
                              <span className={`badge ${b.cls}`}>{b.label}</span>
                              <span className="badge badge-neutral">{prop.goal_tag}</span>
                            </div>
                            <span className="num" style={{ fontSize: "0.74rem", color: "var(--text-soft)" }}>
                              #{prop.priority}
                            </span>
                          </header>

                          <div className="eng-card-body">
                            <h4 className="eng-card-title" style={{ marginBottom: "0.45rem" }}>
                              {prop.title}
                            </h4>
                            <div className="eng-clicks-pill num">
                              {localizeUnitsText(prop.clicks_summary, units)}
                            </div>

                            <p style={{ margin: "0.5rem 0 0", fontSize: "0.83rem", lineHeight: 1.48 }}>
                              {localizeUnitsText(prop.why_proposing, units)}
                            </p>

                            <div
                              style={{
                                marginTop: "0.5rem",
                                fontSize: "0.78rem",
                                color: "var(--badge-blue-text)",
                                fontWeight: 600,
                              }}
                            >
                              Suggested Run: {prop.suggested_test_run}
                            </div>

                            <div className="exp-boundary-box">
                              <strong style={{ display: "inline-flex", alignItems: "center", gap: "4px" }}>
                                <ShieldAlert size={13} /> Stop / back off if:
                              </strong>{" "}
                              {localizeUnitsText(prop.boundary_warning, units)}
                            </div>

                            {(prop.if_faster_next || prop.if_slower_pivot) && (
                              <div className="prop-branch-box">
                                {prop.if_faster_next && (
                                  <div className="prop-branch-row">
                                    <span className="prop-branch-tag-fast">If Faster →</span>
                                    {localizeUnitsText(prop.if_faster_next, units)}
                                  </div>
                                )}
                                {prop.if_slower_pivot && (
                                  <div className="prop-branch-row">
                                    <span className="prop-branch-tag-slow">If Slower →</span>
                                    {localizeUnitsText(prop.if_slower_pivot, units)}
                                  </div>
                                )}
                              </div>
                            )}
                          </div>

                          <footer className="eng-card-foot">
                            <button
                              type="button"
                              className="btn btn-primary btn-sm"
                              onClick={() =>
                                onPreviewInSetup(
                                  brief.starting_session.session_id,
                                  brief.starting_session.best_lap_number,
                                  prop.target_values,
                                  weatherOverride
                                )
                              }
                            >
                              Preview in Test Setup <ArrowRight size={14} />
                            </button>
                          </footer>
                        </article>
                      );
                    })}
                  </div>
                )}
              </>
            )}
          </div>

          {/* Sub-Panel 2: Static vs Dynamic Chassis, Camber Gain & 60Hz Shock Histograms */}
          <div
            role="tabpanel"
            id="cmd-panel-chassis"
            aria-labelledby="cmd-tab-chassis"
            hidden={activeSubTab !== "chassis"}
            className="cmd-subpanel"
          >
            {brief.chassis_snapshot ? (
              <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
                {/* Static vs Dynamic 4-Corner Chassis Table */}
                <div className="eng-list-box" style={{ background: "var(--bg-extreme)" }}>
                  <div
                    style={{
                      display: "flex",
                      flexWrap: "wrap",
                      justifyContent: "space-between",
                      alignItems: "center",
                      gap: "0.5rem",
                      marginBottom: "0.55rem",
                    }}
                  >
                    <div className="kpi-label" style={{ margin: 0 }}>
                      4-Corner Static (Garage) vs. Dynamic (On-Track) Platform &amp; Camber Gain
                    </div>
                    <div style={{ display: "flex", flexWrap: "wrap", gap: "0.35rem" }}>
                      {brief.chassis_snapshot.static_garage.cross_weight_pct != null && (
                        <span className="badge badge-neutral num">
                          Cross Weight: {brief.chassis_snapshot.static_garage.cross_weight_pct.toFixed(1)}%
                        </span>
                      )}
                      {brief.chassis_snapshot.static_garage.nose_weight_pct != null && (
                        <span className="badge badge-neutral num">
                          Nose: {brief.chassis_snapshot.static_garage.nose_weight_pct.toFixed(1)}%
                        </span>
                      )}
                      {brief.chassis_snapshot.static_garage.front_arb_attached != null && (
                        <span
                          className={`badge ${
                            brief.chassis_snapshot.static_garage.front_arb_attached ? "badge-neutral" : "badge-amber"
                          }`}
                        >
                          Front ARB: {brief.chassis_snapshot.static_garage.front_arb_attached ? "Attached" : "Detached"}
                        </span>
                      )}
                      {brief.chassis_snapshot.static_garage.rear_arb_attached != null && (
                        <span
                          className={`badge ${
                            brief.chassis_snapshot.static_garage.rear_arb_attached ? "badge-neutral" : "badge-amber"
                          }`}
                        >
                          Rear ARB: {brief.chassis_snapshot.static_garage.rear_arb_attached ? "Attached" : "Detached"}
                        </span>
                      )}
                    </div>
                  </div>

                  <div className="table-wrapper">
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th scope="col">Corner</th>
                          <th scope="col">Shock Collar (Input)</th>
                          <th scope="col">Static RH (Garage)</th>
                          <th scope="col">Dynamic Avg RH</th>
                          <th scope="col">Min On-Track RH</th>
                          <th scope="col">Spring (Static Comp)</th>
                          <th scope="col">Camber (Static → Peak)</th>
                        </tr>
                      </thead>
                      <tbody>
                        {brief.chassis_snapshot.corners.map((c) => (
                          <tr key={c.corner}>
                            <th scope="row">{c.label}</th>
                            <td className="num">
                              {c.collar_mm != null ? formatLengthMm(c.collar_mm, units) : "—"}
                            </td>
                            <td className="num">
                              {c.static_rh_mm != null ? formatLengthMm(c.static_rh_mm, units) : "—"}
                              {c.static_rh_is_estimated && (
                                <span style={{ fontSize: "0.68rem", color: "var(--text-muted)", marginLeft: "4px" }}>
                                  (Est. -0.5&quot;)
                                </span>
                              )}
                              {!c.static_rh_is_estimated && (c.rub_block_offset_applied_mm ?? 0) < 0 && (
                                <span style={{ fontSize: "0.68rem", color: "var(--text-muted)", marginLeft: "4px" }}>
                                  (-0.5&quot; adj)
                                </span>
                              )}
                            </td>
                            <td className="num">
                              {c.hs_avg_rh_mm != null ? formatLengthMm(c.hs_avg_rh_mm, units) : "—"}
                            </td>
                            <td className="num">
                              {c.min_rh_mm != null ? formatLengthMm(c.min_rh_mm, units) : "—"}
                            </td>
                            <td className="num">
                              {c.spring_n_mm != null
                                ? formatSetupParam(c.spring_n_mm, "N/mm", 8.75, units)
                                : "—"}
                              {c.static_spring_comp_mm != null && (
                                <span style={{ fontSize: "0.7rem", color: "var(--text-muted)", marginLeft: "4px" }}>
                                  ({formatLengthMm(c.static_spring_comp_mm, units)})
                                </span>
                              )}
                            </td>
                            <td className="num">
                              {c.static_camber_deg != null ? `${c.static_camber_deg > 0 ? "+" : ""}${c.static_camber_deg.toFixed(1)}°` : "—"}
                              {c.est_dynamic_camber_deg != null && (
                                <span style={{ color: "var(--accent)", marginLeft: "4px" }}>
                                  → {c.est_dynamic_camber_deg > 0 ? "+" : ""}{c.est_dynamic_camber_deg.toFixed(2)}°
                                </span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>

                {/* 4-Corner iRacing Shock Histograms */}
                {brief.chassis_snapshot.shock_analysis && (
                  <div className="eng-list-box" style={{ background: "var(--bg-extreme)" }}>
                    <div
                      style={{
                        display: "flex",
                        flexWrap: "wrap",
                        justifyContent: "space-between",
                        alignItems: "center",
                        gap: "0.5rem",
                        marginBottom: "0.65rem",
                      }}
                    >
                      <div>
                        <div className="kpi-label" style={{ margin: 0 }}>
                          iRacing Shock Histograms (Rebound &lt; 0 &lt; Compression · 1.5 in/s LS/HS Split)
                        </div>
                        <div style={{ fontSize: "0.75rem", color: "var(--text-muted)", marginTop: "2px" }}>
                          Center darkened bars = Low-Speed driver inputs (&lt;1.5 in/s) · Outer bars = High-Speed track bumps (&gt;1.5 in/s)
                        </div>
                      </div>
                      <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap" }}>
                        <span className="badge badge-blue">{brief.chassis_snapshot.shock_analysis.surface_label}</span>
                        <span className="badge badge-neutral num">
                          Avg HS: {brief.chassis_snapshot.shock_analysis.mean_hi_pct.toFixed(1)}%
                        </span>
                      </div>
                    </div>

                    <div className="chassis-shock-grid">
                      {brief.chassis_snapshot.shock_analysis.corners.map((cornerReport) => (
                        <ShockHistogramCard
                          key={cornerReport.corner}
                          report={cornerReport}
                          units={units}
                          theme={theme}
                          visible={activeSubTab === "chassis"}
                          fontScale={fontScale}
                          highContrast={highContrast}
                        />
                      ))}
                    </div>
                  </div>
                )}

                {/* Auto-Learned Perch Jacobian & Inferred Increments */}
                <div className="cmd-info-grid">
                  <div className="eng-list-box" style={{ background: "var(--bg-extreme)" }}>
                    <div className="kpi-label" style={{ marginBottom: "0.35rem" }}>
                      Auto-Learned Collar Coupling Model ({brief.chassis_snapshot.collar_coupling_model.pair_count} real pairs)
                    </div>
                    <p style={{ margin: 0, fontSize: "0.8rem", color: "var(--text-muted)", lineHeight: 1.45 }}>
                      {brief.chassis_snapshot.collar_coupling_model.source === "empirical_fitted"
                        ? `Fitted from ${brief.chassis_snapshot.collar_coupling_model.pair_count} same-spring Shock Collar tests in your telemetry library (RH RMSE ${brief.chassis_snapshot.collar_coupling_model.ride_height_rmse_mm ?? "—"} mm, Cross Weight RMSE ${brief.chassis_snapshot.collar_coupling_model.cross_weight_rmse_pct ?? "—"}%).`
                        : "Using empirically calibrated Next Gen baseline perch sensitivities until 6+ same-spring collar deltas are logged."}
                    </p>
                  </div>

                  <div className="eng-list-box" style={{ background: "var(--bg-extreme)" }}>
                    <div className="kpi-label" style={{ marginBottom: "0.35rem" }}>
                      Inferred iRacing Garage Steps ({brief.chassis_snapshot.inferred_increments.session_count} sessions scanned)
                    </div>
                    <div style={{ display: "flex", flexWrap: "wrap", gap: "0.35rem" }}>
                      {brief.chassis_snapshot.inferred_increments.knobs
                        .filter((k) => k.inferred_step != null)
                        .slice(0, 6)
                        .map((k) => (
                          <span key={k.yaml_key} className="badge badge-neutral num" style={{ fontSize: "0.71rem" }}>
                            {k.label}: {localizeUnitsText(`${k.inferred_step} ${k.unit}`, units)} step
                          </span>
                        ))}
                    </div>
                  </div>
                </div>
              </div>
            ) : (
              <p style={{ margin: 0, fontSize: "0.85rem", color: "var(--text-muted)" }}>
                Detailed 4-corner chassis &amp; shock histogram analytics appear once a lap with suspension channels loads.
              </p>
            )}
          </div>

          {/* Sub-Panel 3: Earned Memory (Wins, Limits & Run Ledger) */}
          <div
            role="tabpanel"
            id="cmd-panel-memory"
            aria-labelledby="cmd-tab-memory"
            hidden={activeSubTab !== "memory"}
            className="cmd-subpanel"
          >
            <div className="eng-debrief-cols" style={{ marginBottom: "0.9rem" }}>
              <div className="eng-list-box eng-list-good">
                <div className="kpi-label" style={{ display: "inline-flex", alignItems: "center", gap: "5px" }}>
                  <CheckCircle2 size={13} /> Proven Wins ({brief.earned_memory.proven_wins.length})
                </div>
                {brief.earned_memory.proven_wins.length === 0 ? (
                  <p style={{ margin: "0.4rem 0 0", fontSize: "0.8rem", color: "var(--text-muted)" }}>
                    No proven faster setup changes on this track yet — run one of the tests in Next Tests and Tenths
                    grades it automatically.
                  </p>
                ) : (
                  <ul>
                    {brief.earned_memory.proven_wins.map((w, idx) => (
                      <li key={idx}>
                        <strong>{localizeUnitsText(w.summary, units)}:</strong>{" "}
                        {localizeUnitsText(w.detail, units)}
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              <div className="eng-list-box eng-list-warn">
                <div className="kpi-label" style={{ display: "inline-flex", alignItems: "center", gap: "5px" }}>
                  <XCircle size={13} /> Proven Limits Crossed ({brief.earned_memory.proven_limits.length})
                </div>
                {brief.earned_memory.proven_limits.length === 0 ? (
                  <p style={{ margin: "0.4rem 0 0", fontSize: "0.8rem", color: "var(--text-muted)" }}>
                    No crossed limits logged yet — slow runs, late Race fades, and spins are remembered automatically.
                  </p>
                ) : (
                  <ul>
                    {brief.earned_memory.proven_limits.map((lim, idx) => (
                      <li key={idx}>
                        <strong>{localizeUnitsText(lim.summary, units)}:</strong>{" "}
                        {localizeUnitsText(lim.detail, units)}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>

            <div className="kpi-label" style={{ marginBottom: "0.4rem" }}>
              Full Run History Absorbed ({brief.earned_memory.run_ledger.length} run
              {brief.earned_memory.run_ledger.length === 1 ? "" : "s"})
            </div>
            <div className="table-wrapper">
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">Run</th>
                    <th scope="col">Best Clean</th>
                    <th scope="col">Laps</th>
                    <th scope="col">Result</th>
                    <th scope="col">Changes / Lesson</th>
                  </tr>
                </thead>
                <tbody>
                  {brief.earned_memory.run_ledger.map((r) => (
                    <tr key={r.session_id}>
                      <th scope="row" className="num">
                        {r.date_label}
                      </th>
                      <td className="num">{formatLapTime(r.best_lap_time_sec)}</td>
                      <td className="num">
                        {r.clean_laps}/{r.total_laps}
                        {r.spin_laps > 0 ? ` (${r.spin_laps} spin)` : ""}
                      </td>
                      <td>
                        <span
                          className={`badge ${
                            r.outcome === "proven_win"
                              ? "badge-green"
                              : r.outcome === "crossed_limit"
                              ? "badge-red"
                              : r.outcome === "fast_early_fades_late"
                              ? "badge-amber"
                              : "badge-neutral"
                          }`}
                        >
                          {r.outcome === "proven_win"
                            ? "Proven Win"
                            : r.outcome === "crossed_limit"
                            ? "Crossed Limit"
                            : r.outcome === "fast_early_fades_late"
                            ? "Fast Early, Fades Late"
                            : r.outcome === "different_conditions"
                            ? "Not Graded (Temp)"
                            : r.outcome === "baseline"
                            ? "Baseline"
                            : "Soft / Neutral"}
                        </span>
                        {r.run_bucket && (
                          <span
                            style={{
                              display: "block",
                              marginTop: "2px",
                              fontSize: "0.7rem",
                              color: "var(--text-soft)",
                              textTransform: "uppercase",
                            }}
                          >
                            {r.run_bucket === "race" ? "Race Stint" : r.run_bucket === "qualifying" ? "Short / Q" : "Incident"}
                          </span>
                        )}
                      </td>
                      <td>
                        {r.changes_from_prev.length > 0 && (
                          <div style={{ fontWeight: 600, fontSize: "0.78rem" }}>
                            {localizeUnitsText(r.changes_from_prev.join(" • "), units)}
                          </div>
                        )}
                        <div style={{ fontSize: "0.77rem", color: "var(--text-muted)" }}>
                          {localizeUnitsText(r.lesson, units)}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* Sub-Panel 3: Stint Pace, Weather & Cross-Track Memory */}
          <div
            role="tabpanel"
            id="cmd-panel-stint"
            aria-labelledby="cmd-tab-stint"
            hidden={activeSubTab !== "stint"}
            className="cmd-subpanel"
          >
            <div className="cmd-info-grid">
              <div className="eng-list-box" style={{ background: "var(--bg-extreme)" }}>
                <div className="kpi-label" style={{ marginBottom: "0.35rem" }}>
                  <TrendingUp size={13} style={{ verticalAlign: "middle", marginRight: "4px" }} />
                  Baseline Stint Trend ({brief.stint_analysis.pace_trend_label})
                </div>
                {brief.stint_analysis.laps.length >= 2 ? (
                  <StintPaceMiniChart
                    laps={brief.stint_analysis.laps}
                    theme={theme}
                    fontScale={fontScale}
                    highContrast={highContrast}
                  />
                ) : (
                  <p style={{ margin: "0.4rem 0", fontSize: "0.82rem", color: "var(--text-muted)" }}>
                    Single-lap baseline recorded — run 2+ clean laps to chart stint lap pace and late fade.
                  </p>
                )}
                <div style={{ fontSize: "0.78rem", color: "var(--text-muted)", marginTop: "0.35rem" }}>
                  {localizeUnitsText(brief.stint_analysis.balance_drift_label, units)} ·{" "}
                  {localizeUnitsText(brief.stint_analysis.tire_snapshot_summary, units)}
                </div>
              </div>

              <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
                {brief.weather_impact && (
                  <div className="eng-list-box" style={{ background: "var(--bg-extreme)" }}>
                    <div className="kpi-label" style={{ marginBottom: "0.35rem" }}>
                      <Wind size={13} style={{ verticalAlign: "middle", marginRight: "4px" }} />
                      Weather, Air Density &amp; Wind Impact
                    </div>
                    <div style={{ display: "flex", flexWrap: "wrap", gap: "0.4rem", marginBottom: "0.4rem" }}>
                      <span className="badge badge-neutral num">
                        Air {brief.weather_impact.sim_weather.air_density_kg_m3.toFixed(3)} kg/m³
                      </span>
                      {brief.weather_impact.weather_overridden && (
                        <span className="badge badge-amber num">
                          Forecast Speed:{" "}
                          {formatSpeedKph(brief.weather_impact.delta_top_speed_kph, units, {
                            signed: true,
                            decimals: 1,
                          })}{" "}
                          ({brief.weather_impact.est_net_aero_dt_sec > 0 ? "+" : ""}
                          {brief.weather_impact.est_net_aero_dt_sec.toFixed(2)}s est.)
                        </span>
                      )}
                    </div>
                    <p style={{ margin: 0, fontSize: "0.81rem", color: "var(--text-muted)" }}>
                      {localizeUnitsText(brief.weather_impact.sim_weather.wind_impact_summary, units)}
                    </p>
                  </div>
                )}

                <div className="eng-list-box" style={{ background: "var(--bg-extreme)" }}>
                  <div className="kpi-label" style={{ marginBottom: "0.35rem" }}>
                    <Compass size={13} style={{ verticalAlign: "middle", marginRight: "4px" }} />
                    Cross-Track Library Memory
                  </div>
                  <p style={{ margin: 0, fontSize: "0.81rem", color: "var(--text-muted)" }}>
                    {brief.earned_memory.cross_track_status}
                  </p>
                </div>
              </div>
            </div>
          </div>
        </section>
      )}
    </div>
  );
}

function StintPaceMiniChart({
  laps,
  theme,
  fontScale = 1,
  highContrast = false,
}: {
  laps: StintLapPoint[];
  theme: ThemeId;
  fontScale?: number;
  highContrast?: boolean;
}) {
  const hostRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!hostRef.current) return;
    const chart = echarts.init(hostRef.current);
    const isLight = theme === "S4SGoldBlueLight";
    const textCol = isLight
      ? highContrast
        ? "#1E293B"
        : "#475569"
      : highContrast
      ? "#CBD5E1"
      : "#94A3B8";
    const gridCol = isLight
      ? highContrast
        ? "#94A3B8"
        : "#D4DCE8"
      : highContrast
      ? "#3B465E"
      : "#222938";
    const goldCol = isLight ? "#D48E0C" : "#FFD440";
    const fs = (base: number) => Math.round(base * fontScale * 10) / 10;
    const padScale = Math.max(1, fontScale);

    const xLabels = laps.map((l) => `Lap ${l.lap_number}`);
    const rawVals = laps.map((l) => l.duration_sec);
    const minY = Math.floor((Math.min(...rawVals) - 0.25) * 10) / 10;
    const maxY = Math.ceil((Math.max(...rawVals) + 0.25) * 10) / 10;

    chart.setOption({
      backgroundColor: "transparent",
      tooltip: {
        trigger: "axis",
        textStyle: { fontSize: fs(12) },
        formatter: (params: unknown) => {
          const list = Array.isArray(params) ? params : [];
          if (!list.length) return "";
          const title = (list[0] as { axisValueLabel?: string }).axisValueLabel ?? "";
          const lines = list.map((p) => {
            const item = p as { seriesName: string; value: number; marker: string };
            return `${item.marker} ${item.seriesName}: <strong>${formatLapTime(item.value)}</strong>`;
          });
          return `${title}<br/>${lines.join("<br/>")}`;
        },
      },
      legend: { top: 0, right: 8, textStyle: { color: textCol, fontSize: fs(11) } },
      grid: {
        left: Math.round(62 * padScale),
        right: Math.round(18 * padScale),
        top: Math.round(28 * padScale),
        bottom: Math.round(26 * padScale),
      },
      xAxis: {
        type: "category",
        data: xLabels,
        axisLabel: { color: textCol, fontSize: fs(11) },
        axisLine: { lineStyle: { color: gridCol } },
      },
      yAxis: {
        type: "value",
        min: minY,
        max: maxY,
        axisLabel: { color: textCol, fontSize: fs(11), formatter: (v: number) => formatLapTime(v) },
        splitLine: { lineStyle: { color: gridCol, type: "dashed" } },
      },
      series: [
        {
          name: "Actual Lap Time",
          type: "line",
          smooth: 0.15,
          symbolSize: 7,
          data: rawVals,
          lineStyle: { color: goldCol, width: 2.5 },
          itemStyle: { color: goldCol },
        },
      ],
    });

    const onResize = () => chart.resize();
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      chart.dispose();
    };
  }, [laps, theme, fontScale, highContrast]);

  return <div ref={hostRef} style={{ width: "100%", height: "185px" }} />;
}

function ShockHistogramCard({
  report,
  units,
  theme,
  visible,
  fontScale = 1,
  highContrast = false,
}: {
  report: ShockCornerReport;
  units: UnitSystem;
  theme: ThemeId;
  visible: boolean;
  fontScale?: number;
  highContrast?: boolean;
}) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const hist = report.histogram;

  useEffect(() => {
    if (!visible || !hostRef.current) return;
    const chart = echarts.init(hostRef.current);
    const isLight = theme === "S4SGoldBlueLight";
    const textCol = isLight ? (highContrast ? "#1E293B" : "#475569") : highContrast ? "#CBD5E1" : "#94A3B8";
    const gridCol = isLight ? (highContrast ? "#94A3B8" : "#D4DCE8") : highContrast ? "#3B465E" : "#222938";

    const paletteMap: Record<ShockCornerReport["corner"], [string, string]> = {
      lf: ["#D97706", "#FBBF24"],
      rf: ["#0891B2", "#38BDF8"],
      lr: ["#15803D", "#4ADE80"],
      rr: ["#DC2626", "#F87171"],
    };
    const [lsColor, hsColor] = paletteMap[report.corner];
    const fs = (base: number) => Math.round(base * fontScale * 10) / 10;

    const barData = hist.pct_by_bin.map((pct, idx) => {
      const center = hist.bin_centers_in_s[idx] ?? 0;
      const isLowSpeed = Math.abs(center) < 1.5;
      return {
        value: pct,
        itemStyle: {
          color: isLowSpeed ? lsColor : hsColor,
          opacity: isLowSpeed ? 0.96 : 0.62,
        },
      };
    });

    chart.setOption({
      backgroundColor: "transparent",
      tooltip: {
        trigger: "axis",
        textStyle: { fontSize: fs(11) },
        formatter: (params: unknown) => {
          const list = Array.isArray(params) ? params : [];
          if (!list.length) return "";
          const first = list[0] as { dataIndex: number; value: number };
          const c = hist.bin_centers_in_s[first.dataIndex] ?? 0;
          const zone = c < 0 ? "Rebound" : "Bump";
          const regime = Math.abs(c) < 1.5 ? "Low-Speed" : "High-Speed";
          return `${zone} (${regime}) @ ${formatShockVelInS(Math.abs(c), units)}: <strong>${first.value.toFixed(1)}%</strong>`;
        },
      },
      grid: { left: 32, right: 10, top: 10, bottom: 22 },
      xAxis: {
        type: "category",
        data: hist.bin_centers_in_s.map((v) => v.toFixed(1)),
        axisLabel: {
          color: textCol,
          fontSize: fs(9.5),
          interval: 3,
          formatter: (v: string) => `${Number(v) > 0 ? "+" : ""}${Number(v).toFixed(0)}`,
        },
        axisLine: { lineStyle: { color: gridCol } },
      },
      yAxis: {
        type: "value",
        axisLabel: { color: textCol, fontSize: fs(9.5), formatter: "{value}%" },
        splitLine: { lineStyle: { color: gridCol, type: "dashed" } },
      },
      series: [
        {
          type: "bar",
          barWidth: "88%",
          data: barData,
        },
      ],
    });

    chart.resize();
    const onResize = () => chart.resize();
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      chart.dispose();
    };
  }, [hist, report.corner, theme, units, visible, fontScale, highContrast]);

  const statusCls =
    report.status === "balanced"
      ? "badge-green"
      : report.status === "aero_tiedown"
      ? "badge-blue"
      : "badge-amber";

  return (
    <div className="shock-hist-card">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.4rem" }}>
        <strong style={{ fontSize: "0.84rem" }}>{report.label}</strong>
        <span className={`badge ${statusCls}`} style={{ fontSize: "0.68rem" }}>
          {report.status.replace(/_/g, " ")}
        </span>
      </div>

      <div className="shock-stat-strip num">
        <div>
          <span className="shock-stat-side">REBOUND</span> AVG {formatShockVelInS(hist.avg_reb_in_s, units)} · HI{" "}
          {hist.hi_reb_pct.toFixed(1)}% · LO {hist.lo_reb_pct.toFixed(1)}%
        </div>
        <div>
          <span className="shock-stat-side">BUMP</span> LO {hist.lo_bump_pct.toFixed(1)}% · HI{" "}
          {hist.hi_bump_pct.toFixed(1)}% · AVG {formatShockVelInS(hist.avg_bump_in_s, units)}
        </div>
      </div>

      <div ref={hostRef} style={{ width: "100%", height: "135px" }} />

      {report.settings.ls_comp != null && (
        <div className="num" style={{ fontSize: "0.71rem", color: "var(--text-muted)" }}>
          Comp LS/HS/Slope: {report.settings.ls_comp}/{report.settings.hs_comp}/{report.settings.hs_comp_slope} · Reb LS/HS/Slope:{" "}
          {report.settings.ls_reb}/{report.settings.hs_reb}/{report.settings.hs_reb_slope}
        </div>
      )}

      <p style={{ margin: "0.25rem 0 0", fontSize: "0.76rem", color: "var(--text-muted)", lineHeight: 1.4 }}>
        {localizeUnitsText(report.finding, units)}
      </p>
    </div>
  );
}
