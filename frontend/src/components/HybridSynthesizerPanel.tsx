import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, CheckCircle2, Compass, Layers, ShieldCheck, Sparkles } from "lucide-react";
import { fetchEngineeringSynthesis } from "../api/client";
import type {
  EngineeringHybridConcept,
  EngineeringSynthesizeResponse,
  HybridSubsystemKey,
  TwinKnobSpec,
} from "../types/api";
import {
  formatLapTime,
  formatLengthMm,
  formatSetupParam,
  formatSpeedKph,
  localizeUnitsText,
  type UnitSystem,
} from "../utils/units";

interface HybridSynthesizerPanelProps {
  carPath: string;
  trackName: string;
  objective?: "lap_time" | "top_speed";
  knobSpecs: Record<string, TwinKnobSpec>;
  units: UnitSystem;
  refreshKey?: number;
  onLoadHybridInDesigner: (
    targetKnobs: Record<string, number>,
    baseSessionId: number,
    draftLabel: string,
    donorSummary: string[]
  ) => void;
}

const SUBSYSTEM_ROWS: ReadonlyArray<{ key: HybridSubsystemKey; label: string }> = [
  { key: "aero_platform", label: "Aero & Ride Heights (Perches / Wing)" },
  { key: "mechanical_alignment", label: "Springs, ARBs & Alignment" },
  { key: "shocks", label: "Shocks & Damping" },
  { key: "tires", label: "Tire Cold Pressures" },
];

export function HybridSynthesizerPanel({
  carPath,
  trackName,
  objective = "lap_time",
  knobSpecs,
  units,
  refreshKey = 0,
  onLoadHybridInDesigner,
}: HybridSynthesizerPanelProps) {
  const [data, setData] = useState<EngineeringSynthesizeResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  // Interactive Custom Subsystem Mixer state
  const [mixerOpen, setMixerOpen] = useState<boolean>(false);
  const [mixerBaseId, setMixerBaseId] = useState<number>(0);
  const [mixerDonors, setMixerDonors] = useState<Record<HybridSubsystemKey, number>>({
    aero_platform: 0,
    mechanical_alignment: 0,
    shocks: 0,
    tires: 0,
  });

  useEffect(() => {
    if (!carPath || !trackName) {
      setData(null);
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    void fetchEngineeringSynthesis(carPath, trackName, objective, controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return;
        setData(res);
        const defBase = res.base_session_id ?? res.runs_catalog[0]?.session_id ?? 0;
        const pMap = new Map(res.pillars.map((p) => [p.subsystem, p.winner_session_id]));
        setMixerBaseId(defBase);
        setMixerDonors({
          aero_platform: pMap.get("aero_platform") ?? defBase,
          mechanical_alignment: pMap.get("mechanical_alignment") ?? defBase,
          shocks: pMap.get("shocks") ?? defBase,
          tires: pMap.get("tires") ?? defBase,
        });
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted || (err as { name?: string })?.name === "AbortError") return;
        setError(err instanceof Error ? err.message : "Failed to synthesize cross-setup hybrids.");
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [carPath, trackName, objective, refreshKey]);

  const runsById = useMemo(() => {
    const m = new Map<number, EngineeringSynthesizeResponse["runs_catalog"][number]>();
    for (const r of data?.runs_catalog ?? []) m.set(r.session_id, r);
    return m;
  }, [data]);

  const handleLoadHybrid = (h: EngineeringHybridConcept) => {
    onLoadHybridInDesigner(h.target_knobs, h.base_session_id, h.title, h.donor_summary);
  };

  const handleMixAndLoad = () => {
    const baseRun = runsById.get(mixerBaseId);
    if (!baseRun) return;
    const merged: Record<string, number> = { ...baseRun.base_knobs };
    const summary: string[] = [`Base Chassis: ${baseRun.setup_name}`];
    for (const row of SUBSYSTEM_ROWS) {
      const donorId = mixerDonors[row.key];
      const donor = runsById.get(donorId);
      if (!donor || donor.session_id === baseRun.session_id) continue;
      let count = 0;
      for (const [k, v] of Object.entries(donor.subsystems[row.key] ?? {})) {
        if (k in merged && Math.abs(v - merged[k]) > 1e-4) {
          merged[k] = v;
          count++;
        }
      }
      if (count > 0) {
        summary.push(`+ ${row.label} (${count}) from ${donor.setup_name}`);
      }
    }
    onLoadHybridInDesigner(
      merged,
      baseRun.session_id,
      summary.length > 1 ? `Custom Hybrid (${summary.length - 1} borrowed subsystems)` : baseRun.setup_name,
      summary
    );
  };

  if (loading && !data) {
    return (
      <section className="card">
        <div style={{ fontSize: "0.86rem", color: "var(--text-muted)" }}>
          Evaluating what works best on each setup across your runs...
        </div>
      </section>
    );
  }
  if (error) {
    return <div className="alert-box alert-red">{error}</div>;
  }
  if (!data || data.clean_run_count < 2) {
    return null;
  }

  return (
    <section className="card eng-synth-card" aria-label="Cross-Setup Engineering Hybrid Synthesizer">
      <div className="card-header" style={{ marginBottom: "0.55rem", flexWrap: "wrap", gap: "0.5rem" }}>
        <div>
          <h2 className="card-title" style={{ margin: 0, fontSize: "1.02rem" }}>
            <Sparkles size={17} style={{ color: "var(--accent)" }} /> Cross-Setup Engineering Synthesizer
          </h2>
          <p style={{ margin: "0.2rem 0 0", fontSize: "0.8rem", color: "var(--text-muted)" }}>
            Instead of copying one whole file, Tenths measures what works best on each car/setup and grafts winning
            subsystems together—then pre-checks the hybrid on your Car-Wide Digital Twin.
          </p>
        </div>
        <button
          type="button"
          className="btn btn-sm"
          aria-expanded={mixerOpen}
          onClick={() => setMixerOpen((v) => !v)}
        >
          <Layers size={14} /> {mixerOpen ? "Hide Custom Mixer" : "Custom Subsystem Mixer"}
        </button>
      </div>

      {/* 4 Telemetry Pillar Cards */}
      {data.pillars.length > 0 && (
        <div className="eng-pillars-grid">
          {data.pillars.map((p) => (
            <article key={p.id} className="eng-pillar-tile">
              <div className="eng-pillar-kicker">{p.title}</div>
              <div className="eng-pillar-winner" title={p.winner_setup_name}>
                {p.winner_setup_name}
              </div>
              <div className="eng-pillar-proof num">{localizeUnitsText(p.proof, units)}</div>
              <div className="eng-pillar-foot">
                <span className="badge badge-neutral" style={{ fontSize: "0.66rem" }}>
                  {p.subsystem_label}
                </span>
                <span className="num" style={{ fontSize: "0.7rem", color: "var(--text-muted)" }}>
                  {formatLapTime(p.winner_lap_time_sec)}
                </span>
              </div>
            </article>
          ))}
        </div>
      )}

      {/* Custom Subsystem Mixer */}
      {mixerOpen && data.runs_catalog.length > 0 && (
        <div className="eng-mixer-box">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem", flexWrap: "wrap", marginBottom: "0.5rem" }}>
            <strong style={{ fontSize: "0.86rem" }}>Custom Subsystem Mixer (Pick Any Piece From Any Run)</strong>
            <button type="button" className="btn btn-primary btn-sm" onClick={handleMixAndLoad}>
              <Compass size={13} /> Combine &amp; Open in 4-Corner Designer
            </button>
          </div>
          <div className="eng-mixer-grid">
            <label className="eng-mixer-field">
              <span>Base Chassis (Starting Point)</span>
              <select value={mixerBaseId} onChange={(e) => setMixerBaseId(Number(e.target.value))}>
                {data.runs_catalog.map((r) => (
                  <option key={r.session_id} value={r.session_id}>
                    {r.setup_name} · {formatLapTime(r.lap_time_sec)}
                  </option>
                ))}
              </select>
            </label>
            {SUBSYSTEM_ROWS.map((row) => (
              <label key={row.key} className="eng-mixer-field">
                <span>{row.label}</span>
                <select
                  value={mixerDonors[row.key]}
                  onChange={(e) =>
                    setMixerDonors((prev) => ({ ...prev, [row.key]: Number(e.target.value) }))
                  }
                >
                  {data.runs_catalog.map((r) => (
                    <option key={r.session_id} value={r.session_id}>
                      {r.setup_name} · {formatLapTime(r.lap_time_sec)}
                    </option>
                  ))}
                </select>
              </label>
            ))}
          </div>
        </div>
      )}

      {/* Auto-Synthesized Twin-Verified Hybrids */}
      {data.hybrids.length === 0 ? (
        <div className="alert-box alert-blue" style={{ marginTop: "0.55rem", marginBottom: 0 }}>
          All clean runs on this track already share the same underlying setup package, or use the Custom Subsystem
          Mixer above to explore new combinations.
        </div>
      ) : (
        <div className="eng-hybrids-grid">
          {data.hybrids.map((h) => (
            <article key={h.id} className="eng-hybrid-card">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: "0.5rem", flexWrap: "wrap" }}>
                <div>
                  <h3 style={{ margin: 0, fontSize: "0.94rem", fontWeight: 700 }}>{h.title}</h3>
                  <p style={{ margin: "0.2rem 0 0", fontSize: "0.78rem", color: "var(--text-muted)" }}>
                    {h.rationale}
                  </p>
                </div>
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  onClick={() => handleLoadHybrid(h)}
                >
                  <Compass size={13} /> Load Hybrid in 4-Corner Designer
                </button>
              </div>

              <div style={{ display: "flex", flexWrap: "wrap", gap: "0.35rem" }}>
                {h.donor_summary.map((line, i) => (
                  <span key={i} className={`badge ${i === 0 ? "badge-neutral" : "badge-blue"}`} style={{ fontSize: "0.7rem" }}>
                    {line}
                  </span>
                ))}
              </div>

              {/* Twin Pre-Check Strip */}
              <div className="eng-hybrid-preview num">
                <span className={`badge ${h.twin_preview.is_legal ? "badge-green" : "badge-red"}`} style={{ fontSize: "0.69rem" }}>
                  {h.twin_preview.is_legal ? <ShieldCheck size={12} /> : <AlertTriangle size={12} />}
                  {h.twin_preview.is_legal ? "Twin Pre-Check: Tech Legal" : "Needs Perch Trim"}
                </span>
                <span>
                  CW {h.twin_preview.cross_weight_sim_pct.toFixed(2)}% (
                  {h.twin_preview.cross_weight_delta_pct >= 0 ? "+" : ""}
                  {h.twin_preview.cross_weight_delta_pct.toFixed(2)}%)
                </span>
                <span>
                  Speed Δ{" "}
                  {h.twin_preview.top_speed_delta_kph >= 0 ? "+" : ""}
                  {formatSpeedKph(h.twin_preview.top_speed_delta_kph, units, { decimals: 1 })}
                </span>
                <span>
                  HS LF {formatLengthMm(h.twin_preview.lf_hs_mm, units)} · RF{" "}
                  {formatLengthMm(h.twin_preview.rf_hs_mm, units)}
                </span>
                <span>{h.twin_preview.overall_feel}</span>
              </div>

              {h.retrim_note && (
                <div style={{ fontSize: "0.75rem", color: "var(--status-amber)", display: "flex", alignItems: "center", gap: "0.35rem" }}>
                  <CheckCircle2 size={13} /> {localizeUnitsText(h.retrim_note, units)}
                </div>
              )}

              <div style={{ display: "flex", flexWrap: "wrap", gap: "0.35rem" }}>
                {h.changes.slice(0, 8).map((ch) => {
                  const step = knobSpecs[ch.key]?.step ?? 1;
                  return (
                    <span key={ch.key} className="badge badge-neutral num" style={{ fontSize: "0.69rem" }}>
                      {ch.label}: {formatSetupParam(ch.baseline_value, ch.unit, step, units)} →{" "}
                      {formatSetupParam(ch.target_value, ch.unit, step, units)}
                    </span>
                  );
                })}
                {h.changes.length > 8 && (
                  <span className="badge badge-neutral num" style={{ fontSize: "0.69rem" }}>
                    +{h.changes.length - 8} more in Designer
                  </span>
                )}
              </div>
            </article>
          ))}
        </div>
      )}
    </section>
  );
}
