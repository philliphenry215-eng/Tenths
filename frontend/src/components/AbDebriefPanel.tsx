import { useEffect, useMemo, useState } from "react";
import { ArrowLeftRight, CheckSquare, Compass, ExternalLink, TrendingDown, TrendingUp } from "lucide-react";
import { fetchAbDebrief } from "../api/client";
import type { AbDebriefResponse, CornerKey, TwinKnobSpec, TwinSessionOption } from "../types/api";
import {
  formatLapTime,
  formatLengthMm,
  formatSetupParam,
  formatSpeedKph,
  formatTempC,
  localizeUnitsText,
  type UnitSystem,
} from "../utils/units";

interface AbDebriefPanelProps {
  sessions: TwinSessionOption[];
  knobSpecs: Record<string, TwinKnobSpec>;
  syncedSessionIds: number[];
  units: UnitSystem;
  onDesignFromSetup: (
    baseSessionId: number,
    targetKnobs: Record<string, number>,
    draftLabel?: string,
    donorSummary?: string[]
  ) => void;
  onOpenInTelemetry?: (sessionIds: number[]) => void;
}

const CORNERS: CornerKey[] = ["lf", "rf", "lr", "rr"];

export function AbDebriefPanel({
  sessions,
  knobSpecs,
  syncedSessionIds,
  units,
  onDesignFromSetup,
  onOpenInTelemetry,
}: AbDebriefPanelProps) {
  const [sessionAId, setSessionAId] = useState<number>(0);
  const [sessionBId, setSessionBId] = useState<number>(0);
  const [data, setData] = useState<AbDebriefResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [checkedDiffKeys, setCheckedDiffKeys] = useState<string[]>([]);

  // Initialize A & B cleanly from Telemetry checked runs or the 2 newest runs
  useEffect(() => {
    if (sessions.length === 0) return;
    const validIds = new Set(sessions.map((s) => s.id));
    const syncedValid = syncedSessionIds.filter((id) => validIds.has(id));
    if (syncedValid.length >= 2) {
      setSessionAId(syncedValid[0]);
      setSessionBId(syncedValid[1]);
      return;
    }
    if (!validIds.has(sessionAId) || !validIds.has(sessionBId)) {
      const first = syncedValid[0] ?? sessions[0]?.id ?? 0;
      const second = sessions.find((s) => s.id !== first)?.id ?? first;
      setSessionAId(first);
      setSessionBId(second);
    }
  }, [sessions, syncedSessionIds]);

  useEffect(() => {
    if (!sessionAId || !sessionBId) return;
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    void fetchAbDebrief(sessionAId, sessionBId, controller.signal)
      .then((res) => {
        if (!controller.signal.aborted) {
          setData(res);
          setCheckedDiffKeys(res.setup_diffs.map((d) => d.key));
          setError(null);
        }
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted || (err as { name?: string })?.name === "AbortError") return;
        setError(err instanceof Error ? err.message : "Failed to load A/B Setup Debrief.");
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [sessionAId, sessionBId]);

  const diffsByZone = useMemo(() => {
    const groups = new Map<string, AbDebriefResponse["setup_diffs"]>();
    for (const d of data?.setup_diffs ?? []) {
      const z = d.zone.replace("_", " ").toUpperCase();
      const arr = groups.get(z) ?? [];
      arr.push(d);
      groups.set(z, arr);
    }
    return Array.from(groups.entries());
  }, [data]);

  if (sessions.length === 0) {
    return (
      <div className="card">
        <p style={{ margin: 0, color: "var(--text-muted)" }}>
          Import at least two runs to compare setups side by side.
        </p>
      </div>
    );
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "0.9rem" }}>
      {/* Run A & B Picker */}
      <section className="cmd-strip" aria-label="Select Setups A and B">
        <div className="cmd-strip-left" style={{ flexWrap: "wrap", gap: "0.55rem" }}>
          <label className="cmd-pill-select">
            <span className="cmd-pill-select-label">Setup A (Base)</span>
            <select
              aria-label="Select Setup A"
              value={sessionAId}
              onChange={(e) => setSessionAId(Number(e.target.value))}
            >
              {sessions.map((s) => (
                <option key={s.id} value={s.id}>
                  {(s.setup_name || s.file_name || `Run ${s.id}`) +
                    (s.best_clean_lap_time_sec ? ` · ${formatLapTime(s.best_clean_lap_time_sec)}` : "") +
                    (s.track_display_name ? ` (${s.track_display_name})` : "")}
                </option>
              ))}
            </select>
          </label>

          <button
            type="button"
            className="btn btn-sm"
            title="Swap Setup A and Setup B"
            onClick={() => {
              setSessionAId(sessionBId);
              setSessionBId(sessionAId);
            }}
          >
            <ArrowLeftRight size={14} /> Swap
          </button>

          <label className="cmd-pill-select">
            <span className="cmd-pill-select-label">Setup B (Compare)</span>
            <select
              aria-label="Select Setup B"
              value={sessionBId}
              onChange={(e) => setSessionBId(Number(e.target.value))}
            >
              {sessions.map((s) => (
                <option key={s.id} value={s.id}>
                  {(s.setup_name || s.file_name || `Run ${s.id}`) +
                    (s.best_clean_lap_time_sec ? ` · ${formatLapTime(s.best_clean_lap_time_sec)}` : "") +
                    (s.track_display_name ? ` (${s.track_display_name})` : "")}
                </option>
              ))}
            </select>
          </label>
        </div>

        {onOpenInTelemetry && sessionAId > 0 && (
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => onOpenInTelemetry([sessionAId, sessionBId].filter((id) => id > 0))}
          >
            <ExternalLink size={13} /> Inspect Traces in Telemetry
          </button>
        )}
      </section>

      {error && <div className="alert-box alert-red">{error}</div>}
      {loading && !data && <div className="card">Comparing setup clicks, ride heights, and corner traces...</div>}

      {data && (
        <>
          {/* Verdict Banner */}
          <section className="card" style={{ display: "flex", flexDirection: "column", gap: "0.65rem" }}>
            <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", gap: "0.6rem" }}>
              <div style={{ fontWeight: 700, fontSize: "1rem" }}>{data.summary.verdict}</div>
              <div style={{ display: "flex", flexWrap: "wrap", gap: "0.4rem" }}>
                {data.summary.lap_time_delta_sec != null && (
                  <span
                    className={`badge num ${data.summary.lap_time_delta_sec <= -0.02 ? "badge-green" : data.summary.lap_time_delta_sec >= 0.02 ? "badge-amber" : "badge-neutral"}`}
                  >
                    Lap Δ {data.summary.lap_time_delta_sec > 0 ? "+" : ""}
                    {data.summary.lap_time_delta_sec.toFixed(3)}s
                  </span>
                )}
                {data.summary.top_speed_delta_kph != null && (
                  <span className="badge badge-blue num">
                    Top Speed Δ {data.summary.top_speed_delta_kph > 0 ? "+" : ""}
                    {formatSpeedKph(data.summary.top_speed_delta_kph, units, { decimals: 1 })}
                  </span>
                )}
                {data.summary.track_temp_delta_c != null && (
                  <span className="badge badge-neutral num">
                    Track Temp Δ {data.summary.track_temp_delta_c > 0 ? "+" : ""}
                    {units === "standard"
                      ? `${((data.summary.track_temp_delta_c * 9) / 5).toFixed(1)}°F`
                      : `${data.summary.track_temp_delta_c.toFixed(1)}°C`}
                  </span>
                )}
              </div>
            </div>

            <div className="eng-debrief-two-col">
              <div className="eng-callout eng-callout-good">
                <div style={{ fontWeight: 700, fontSize: "0.82rem", marginBottom: "0.3rem", display: "flex", alignItems: "center", gap: "0.35rem" }}>
                  <TrendingUp size={14} /> What Worked Better in B
                </div>
                <ul style={{ margin: 0, paddingLeft: "1.1rem", fontSize: "0.8rem", display: "grid", gap: "0.2rem" }}>
                  {data.what_improved.map((txt, idx) => (
                    <li key={idx}>{localizeUnitsText(txt, units)}</li>
                  ))}
                </ul>
              </div>
              <div className="eng-callout eng-callout-warn">
                <div style={{ fontWeight: 700, fontSize: "0.82rem", marginBottom: "0.3rem", display: "flex", alignItems: "center", gap: "0.35rem" }}>
                  <TrendingDown size={14} /> Trade-Offs &amp; Risks
                </div>
                <ul style={{ margin: 0, paddingLeft: "1.1rem", fontSize: "0.8rem", display: "grid", gap: "0.2rem" }}>
                  {data.what_hurt.map((txt, idx) => (
                    <li key={idx}>{localizeUnitsText(txt, units)}</li>
                  ))}
                </ul>
              </div>
            </div>
          </section>

          {/* Setup Differences & Formulate Next Run */}
          <section className="card" aria-label="Setup Differences and Designer Hand-off">
            <div className="card-header" style={{ marginBottom: "0.55rem", flexWrap: "wrap", gap: "0.5rem" }}>
              <h3 className="card-title" style={{ margin: 0, fontSize: "0.95rem" }}>
                <CheckSquare size={16} style={{ color: "var(--accent)" }} /> Setup Click Differences ({data.setup_diffs.length})
              </h3>
              <div style={{ display: "flex", flexWrap: "wrap", gap: "0.4rem" }}>
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() =>
                    onDesignFromSetup(data.session_a.id, data.base_knobs, `A/B Base: ${data.session_a.setup_name}`)
                  }
                >
                  <Compass size={13} /> Design From A
                </button>
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() =>
                    onDesignFromSetup(data.session_b.id, data.mod_knobs, `A/B Compare: ${data.session_b.setup_name}`)
                  }
                >
                  <Compass size={13} /> Design From B
                </button>
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  disabled={checkedDiffKeys.length === 0}
                  onClick={() => {
                    const merged = { ...data.base_knobs };
                    for (const k of checkedDiffKeys) {
                      if (k in data.mod_knobs) merged[k] = data.mod_knobs[k];
                    }
                    onDesignFromSetup(
                      data.session_a.id,
                      merged,
                      `A/B Hybrid (${checkedDiffKeys.length} grafted changes)`,
                      [
                        `Base: ${data.session_a.setup_name}`,
                        `+ ${checkedDiffKeys.length} checked change(s) from ${data.session_b.setup_name}`,
                      ]
                    );
                  }}
                >
                  Design From A + {checkedDiffKeys.length} Checked B Changes
                </button>
              </div>
            </div>

            {diffsByZone.length === 0 ? (
              <p style={{ margin: 0, fontSize: "0.85rem", color: "var(--text-muted)" }}>
                Setup A and Setup B have identical numeric garage clicks.
              </p>
            ) : (
              <div className="table-wrapper">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th scope="col">Keep</th>
                      <th scope="col">Zone</th>
                      <th scope="col">Knob</th>
                      <th scope="col">Setup A</th>
                      <th scope="col">Setup B</th>
                      <th scope="col">Click Δ</th>
                    </tr>
                  </thead>
                  <tbody>
                    {diffsByZone.flatMap(([zoneLabel, items]) =>
                      items.map((d) => {
                        const step = knobSpecs[d.key]?.step ?? 1;
                        const checked = checkedDiffKeys.includes(d.key);
                        return (
                          <tr key={d.key}>
                            <td>
                              <input
                                type="checkbox"
                                aria-label={`Include ${d.label}`}
                                checked={checked}
                                onChange={() =>
                                  setCheckedDiffKeys((prev) =>
                                    prev.includes(d.key) ? prev.filter((x) => x !== d.key) : [...prev, d.key]
                                  )
                                }
                              />
                            </td>
                            <td style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>{zoneLabel}</td>
                            <th scope="row">{d.label}</th>
                            <td className="num">{formatSetupParam(d.value_a, d.unit, step, units)}</td>
                            <td className="num" style={{ fontWeight: 700, color: "var(--accent)" }}>
                              {formatSetupParam(d.value_b, d.unit, step, units)}
                            </td>
                            <td className="num">
                              {formatSetupParam(d.delta, d.unit, step, units, { signed: true })}
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {/* 4-Corner Scorecard (Platform + Tire OMI + Shocks) */}
          <section className="eng-scorecard-grid" aria-label="4-Corner A vs B Telemetry Scorecard">
            {CORNERS.map((cKey) => {
              const sc = data.corner_scorecard[cKey];
              if (!sc) return null;
              return (
                <article key={cKey} className="card" style={{ display: "flex", flexDirection: "column", gap: "0.4rem" }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                    <strong style={{ fontSize: "0.88rem" }}>{sc.label}</strong>
                    {sc.hs_avg_delta_mm != null && (
                      <span className="badge badge-neutral num" style={{ fontSize: "0.68rem" }}>
                        HS Δ {formatLengthMm(sc.hs_avg_delta_mm, units, { signed: true })}
                      </span>
                    )}
                  </div>
                  <div className="eng-score-rows num">
                    <div>
                      <span>Static RH:</span>{" "}
                      <strong>
                        {sc.static_rh_a_mm != null ? formatLengthMm(sc.static_rh_a_mm, units) : "—"} →{" "}
                        {sc.static_rh_b_mm != null ? formatLengthMm(sc.static_rh_b_mm, units) : "—"}
                      </strong>
                    </div>
                    <div>
                      <span>HS Avg RH:</span>{" "}
                      <strong>
                        {sc.hs_avg_a_mm != null ? formatLengthMm(sc.hs_avg_a_mm, units) : "—"} →{" "}
                        {sc.hs_avg_b_mm != null ? formatLengthMm(sc.hs_avg_b_mm, units) : "—"}
                      </strong>
                    </div>
                    <div>
                      <span>Min Floor RH:</span>{" "}
                      <strong>
                        {sc.min_rh_a_mm != null ? formatLengthMm(sc.min_rh_a_mm, units) : "—"} →{" "}
                        {sc.min_rh_b_mm != null ? formatLengthMm(sc.min_rh_b_mm, units) : "—"}
                      </strong>
                    </div>
                    {sc.omi_a_c && sc.omi_b_c && (
                      <div>
                        <span>O-M-I (B):</span>{" "}
                        <strong>
                          {sc.omi_b_c.map((t) => formatTempC(t, units, { decimals: 0 })).join(" / ")}
                        </strong>
                      </div>
                    )}
                    {(sc.shock_hi_a_pct != null || sc.shock_hi_b_pct != null) && (
                      <div>
                        <span>Shock HS%:</span>{" "}
                        <strong>
                          {sc.shock_hi_a_pct?.toFixed(1) ?? "—"}% → {sc.shock_hi_b_pct?.toFixed(1) ?? "—"}%
                        </strong>
                      </div>
                    )}
                  </div>
                </article>
              );
            })}
          </section>

          {/* Corner-by-Corner Telemetry Table */}
          {data.corner_comparisons.length > 0 && (
            <section className="card" aria-label="Corner by Corner Comparison">
              <h3 className="card-title" style={{ marginBottom: "0.5rem", fontSize: "0.95rem" }}>
                Corner-by-Corner Comparison (Setup A vs Setup B)
              </h3>
              <div className="table-wrapper">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th scope="col">Corner</th>
                      <th scope="col">Min Speed A</th>
                      <th scope="col">Min Speed B</th>
                      <th scope="col">Apex Δ</th>
                      <th scope="col">Exit Δ</th>
                      <th scope="col">Avg Lat G Δ</th>
                      <th scope="col">Understeer Δ</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.corner_comparisons.map((cc) => (
                      <tr key={cc.short_label}>
                        <th scope="row">{cc.label}</th>
                        <td className="num">{formatSpeedKph(cc.min_speed_a_kph, units, { decimals: 1 })}</td>
                        <td className="num">{formatSpeedKph(cc.min_speed_b_kph, units, { decimals: 1 })}</td>
                        <td
                          className={`num ${cc.min_speed_delta_kph >= 0.5 ? "txt-green" : cc.min_speed_delta_kph <= -0.5 ? "txt-amber" : ""}`}
                        >
                          {cc.min_speed_delta_kph > 0 ? "+" : ""}
                          {formatSpeedKph(cc.min_speed_delta_kph, units, { decimals: 1 })}
                        </td>
                        <td className="num">
                          {cc.exit_speed_delta_kph > 0 ? "+" : ""}
                          {formatSpeedKph(cc.exit_speed_delta_kph, units, { decimals: 1 })}
                        </td>
                        <td className="num">
                          {cc.lat_g_delta > 0 ? "+" : ""}
                          {cc.lat_g_delta.toFixed(2)} G
                        </td>
                        <td className="num">
                          {cc.understeer_delta_deg > 0 ? "+" : ""}
                          {cc.understeer_delta_deg.toFixed(2)}°
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}
        </>
      )}
    </div>
  );
}
