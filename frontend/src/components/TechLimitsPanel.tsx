import { RotateCcw, Search, ShieldCheck, Trash2 } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  deleteDoeTechRulesApi,
  fetchDoeTechRulesApi,
  saveDoeTechRulesApi,
} from "../api/client";
import type { DoeTechLimitRange, DoeTechRulesState, TwinKnobSpec } from "../types/api";
import { formatSetupParam, type UnitSystem } from "../utils/units";

interface TechLimitsPanelProps {
  carPath: string;
  carName: string;
  trackName: string;
  trackDisplayName: string;
  knobSpecs: Record<string, TwinKnobSpec>;
  baselineKnobs: Record<string, number>;
  units: UnitSystem;
  onRulesSaved: () => void;
}

const OUTPUT_RULE_META: ReadonlyArray<{ key: string; label: string; unit: string }> = [
  { key: "lf_rh_mm", label: "LF Static Ride Height", unit: "mm" },
  { key: "rf_rh_mm", label: "RF Static Ride Height", unit: "mm" },
  { key: "lr_rh_mm", label: "LR Static Ride Height", unit: "mm" },
  { key: "rr_rh_mm", label: "RR Static Ride Height", unit: "mm" },
  { key: "cross_weight_pct", label: "Cross Weight", unit: "%" },
];

function siToDisplayStr(siVal: number | null | undefined, metricUnit: string, units: UnitSystem): string {
  if (siVal == null || !Number.isFinite(siVal)) return "";
  if (units === "standard") {
    if (metricUnit === "mm") return (siVal / 25.4).toFixed(3);
    if (metricUnit === "kPa") return (siVal * 0.14503774).toFixed(1);
    if (metricUnit === "N/mm") return String(Math.round(siVal * 5.71014716));
    if (metricUnit === "Nm") return String(Math.round(siVal * 0.73756215));
  }
  return metricUnit === "mm" || metricUnit === "deg" || metricUnit === "%"
    ? String(Number(siVal.toFixed(2)))
    : String(Number(siVal.toFixed(1)));
}

function displayStrToSi(raw: string, metricUnit: string, units: UnitSystem): number | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const num = Number(trimmed);
  if (!Number.isFinite(num)) return null;
  if (units === "standard") {
    if (metricUnit === "mm") return Number((num * 25.4).toFixed(4));
    if (metricUnit === "kPa") return Number((num / 0.14503774).toFixed(3));
    if (metricUnit === "N/mm") return Number((num / 5.71014716).toFixed(3));
    if (metricUnit === "Nm") return Number((num / 0.73756215).toFixed(3));
  }
  return Number(num.toFixed(4));
}

function displayUnit(metricUnit: string, units: UnitSystem): string {
  if (units === "standard") {
    if (metricUnit === "mm") return "in";
    if (metricUnit === "kPa") return "psi";
    if (metricUnit === "N/mm") return "lbs/in";
    if (metricUnit === "Nm") return "ft-lb";
  }
  return metricUnit || "clicks";
}

export function TechLimitsPanel({
  carPath,
  carName,
  trackName,
  trackDisplayName,
  knobSpecs,
  baselineKnobs,
  units,
  onRulesSaved,
}: TechLimitsPanelProps) {
  const [scope, setScope] = useState<"car" | "track">("track");
  const [techRules, setTechRules] = useState<DoeTechRulesState | null>(null);
  const [obsEnvelope, setObsEnvelope] = useState<Record<string, { min: number; max: number }>>({});
  const [loading, setLoading] = useState<boolean>(false);
  const [saving, setSaving] = useState<boolean>(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [search, setSearch] = useState<string>("");

  const [outputDrafts, setOutputDrafts] = useState<Record<string, { min: string; max: string }>>({});
  const [knobDrafts, setKnobDrafts] = useState<Record<string, { min: string; max: string }>>({});

  const loadRules = useCallback(
    async (signal?: AbortSignal) => {
      if (!carPath) return;
      setLoading(true);
      try {
        const res = await fetchDoeTechRulesApi(carPath, trackName, signal);
        if (signal?.aborted) return;
        setTechRules(res.tech_rules);
        setObsEnvelope(res.observed_output_envelope || {});
      } catch {
        /* ignore aborted rules fetch */
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [carPath, trackName]
  );

  useEffect(() => {
    const ctrl = new AbortController();
    void loadRules(ctrl.signal);
    return () => ctrl.abort();
  }, [loadRules]);

  const sortedKnobs = useMemo(() => {
    return Object.values(knobSpecs)
      .filter((sp) => sp.key in baselineKnobs)
      .sort((a, b) => a.group.localeCompare(b.group) || a.label.localeCompare(b.label));
  }, [knobSpecs, baselineKnobs]);

  // Sync drafts whenever scope, rules, or unit system changes
  useEffect(() => {
    const src = scope === "car" ? techRules?.car_default : techRules?.track_override;
    const oDrafts: Record<string, { min: string; max: string }> = {};
    for (const meta of OUTPUT_RULE_META) {
      const rng = src?.output_limits?.[meta.key];
      oDrafts[meta.key] = {
        min: siToDisplayStr(rng?.min, meta.unit, units),
        max: siToDisplayStr(rng?.max, meta.unit, units),
      };
    }
    const kDrafts: Record<string, { min: string; max: string }> = {};
    for (const sp of sortedKnobs) {
      const rng = src?.knob_limits?.[sp.key];
      kDrafts[sp.key] = {
        min: siToDisplayStr(rng?.min, sp.unit, units),
        max: siToDisplayStr(rng?.max, sp.unit, units),
      };
    }
    setOutputDrafts(oDrafts);
    setKnobDrafts(kDrafts);
  }, [techRules, scope, units, sortedKnobs]);

  const handlePrefillObserved = () => {
    const nextOut: Record<string, { min: string; max: string }> = {};
    for (const meta of OUTPUT_RULE_META) {
      const env = obsEnvelope[meta.key];
      nextOut[meta.key] = {
        min: env ? siToDisplayStr(env.min, meta.unit, units) : "",
        max: env ? siToDisplayStr(env.max, meta.unit, units) : "",
      };
    }
    const nextKnobs: Record<string, { min: string; max: string }> = {};
    for (const sp of sortedKnobs) {
      nextKnobs[sp.key] = {
        min: siToDisplayStr(sp.car_min_observed ?? sp.min_bound, sp.unit, units),
        max: siToDisplayStr(sp.car_max_observed ?? sp.max_bound, sp.unit, units),
      };
    }
    setOutputDrafts(nextOut);
    setKnobDrafts(nextKnobs);
    setNotice("Pre-filled from your observed .ibt runs — edit any Min/Max box, then click Save Tech Limits.");
  };

  const handleSave = async () => {
    setSaving(true);
    setNotice(null);
    try {
      const outputLimits: Record<string, DoeTechLimitRange> = {};
      for (const meta of OUTPUT_RULE_META) {
        const d = outputDrafts[meta.key];
        if (!d) continue;
        const mn = displayStrToSi(d.min, meta.unit, units);
        const mx = displayStrToSi(d.max, meta.unit, units);
        if (mn != null || mx != null) {
          outputLimits[meta.key] = { min: mn, max: mx };
        }
      }
      const knobLimits: Record<string, DoeTechLimitRange> = {};
      for (const sp of sortedKnobs) {
        const d = knobDrafts[sp.key];
        if (!d) continue;
        const mn = displayStrToSi(d.min, sp.unit, units);
        const mx = displayStrToSi(d.max, sp.unit, units);
        if (mn != null || mx != null) {
          knobLimits[sp.key] = { min: mn, max: mx };
        }
      }
      await saveDoeTechRulesApi({
        car_path: carPath,
        track_name: scope === "car" ? "" : trackName,
        knob_limits: knobLimits,
        output_limits: outputLimits,
      });
      await loadRules();
      onRulesSaved();
      setNotice("Saved! Next Move, 4-Corner Setup Pad, Cross-Track Seeds, and Test Plan now obey these limits.");
    } catch (err: unknown) {
      setNotice(err instanceof Error ? err.message : "Failed to save Tech Limits.");
    } finally {
      setSaving(false);
    }
  };

  const handleClear = async () => {
    setSaving(true);
    setNotice(null);
    try {
      await deleteDoeTechRulesApi(carPath, scope === "car" ? "" : trackName);
      await loadRules();
      onRulesSaved();
      setNotice(`Cleared saved custom limits for ${scope === "car" ? "Car Default" : trackDisplayName}. Built-in garage bounds remain active.`);
    } catch (err: unknown) {
      setNotice(err instanceof Error ? err.message : "Failed to clear Tech Limits.");
    } finally {
      setSaving(false);
    }
  };

  const filteredGroups = useMemo(() => {
    const q = search.trim().toLowerCase();
    const groups = new Map<string, TwinKnobSpec[]>();
    for (const sp of sortedKnobs) {
      if (q && !sp.label.toLowerCase().includes(q) && !sp.key.toLowerCase().includes(q) && !sp.group.toLowerCase().includes(q)) {
        continue;
      }
      const list = groups.get(sp.group) ?? [];
      list.push(sp);
      groups.set(sp.group, list);
    }
    return Array.from(groups.entries());
  }, [sortedKnobs, search]);

  const activeKnobCount = Object.keys(techRules?.effective?.knob_limits ?? {}).length;
  const activeOutCount = Object.keys(techRules?.effective?.output_limits ?? {}).length;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "0.9rem" }}>
      <section className="card">
        <div className="card-header" style={{ marginBottom: "0.45rem" }}>
          <div>
            <h3 className="card-title" style={{ margin: 0, fontSize: "1.02rem" }}>
              <ShieldCheck size={17} style={{ color: "var(--accent)" }} /> Tech Limits &amp; Hard Garage Bounds —{" "}
              {carName}
            </h3>
            <div style={{ fontSize: "0.78rem", color: "var(--text-muted)", marginTop: "0.2rem" }}>
              Set hard Min / Max walls per car or per track so Tenths never suggests clicks outside garage stops or
              inspection rules.
            </div>
          </div>
          <span className="badge badge-blue num">
            {activeKnobCount + activeOutCount} Active Custom Rule{activeKnobCount + activeOutCount === 1 ? "" : "s"}
          </span>
        </div>

        <div className="tech-limits-toolbar">
          <div className="mode-toggle" role="group" aria-label="Tech Rule Scope">
            <button
              type="button"
              className={`mode-btn ${scope === "car" ? "active" : ""}`}
              onClick={() => setScope("car")}
            >
              Car Default (All Tracks)
            </button>
            <button
              type="button"
              className={`mode-btn ${scope === "track" ? "active" : ""}`}
              onClick={() => setScope("track")}
            >
              This Track ({trackDisplayName})
            </button>
          </div>

          <div style={{ display: "flex", flexWrap: "wrap", gap: "0.45rem", alignItems: "center" }}>
            <button type="button" className="btn btn-sm" onClick={handlePrefillObserved} disabled={loading || saving}>
              <RotateCcw size={13} /> Pre-Fill Observed Legal
            </button>
            <button type="button" className="btn btn-sm" onClick={() => void handleClear()} disabled={loading || saving}>
              <Trash2 size={13} /> Clear Scope
            </button>
            <button
              type="button"
              className="btn btn-sm btn-primary"
              onClick={() => void handleSave()}
              disabled={loading || saving}
            >
              <ShieldCheck size={13} /> {saving ? "Saving..." : "Save Tech Limits"}
            </button>
          </div>
        </div>

        {notice && (
          <div className="alert-box alert-blue" style={{ marginTop: "0.65rem", marginBottom: 0 }}>
            {notice}
          </div>
        )}
      </section>

      {/* Static Inspection Heights & Cross Weight */}
      <section className="card">
        <div className="card-header" style={{ marginBottom: "0.5rem" }}>
          <h4 className="card-title" style={{ margin: 0, fontSize: "0.94rem" }}>
            Static Tech Inspection Targets (Ride Heights &amp; Cross Weight)
          </h4>
        </div>
        <div className="table-wrapper">
          <table className="data-table">
            <thead>
              <tr>
                <th>Measurement</th>
                <th>Observed Legal Range</th>
                <th>Min Allowed</th>
                <th>Max Allowed</th>
              </tr>
            </thead>
            <tbody>
              {OUTPUT_RULE_META.map((meta) => {
                const env = obsEnvelope[meta.key];
                const d = outputDrafts[meta.key] ?? { min: "", max: "" };
                const u = displayUnit(meta.unit, units);
                return (
                  <tr key={meta.key}>
                    <td>
                      <strong>{meta.label}</strong> <span style={{ color: "var(--text-muted)" }}>({u})</span>
                    </td>
                    <td className="num">
                      {env
                        ? `${siToDisplayStr(env.min, meta.unit, units)} – ${siToDisplayStr(env.max, meta.unit, units)} ${u}`
                        : "—"}
                    </td>
                    <td>
                      <input
                        type="text"
                        className="tech-limit-input num"
                        placeholder="No min"
                        value={d.min}
                        onChange={(e) =>
                          setOutputDrafts((prev) => ({
                            ...prev,
                            [meta.key]: { ...d, min: e.target.value },
                          }))
                        }
                      />
                    </td>
                    <td>
                      <input
                        type="text"
                        className="tech-limit-input num"
                        placeholder="No max"
                        value={d.max}
                        onChange={(e) =>
                          setOutputDrafts((prev) => ({
                            ...prev,
                            [meta.key]: { ...d, max: e.target.value },
                          }))
                        }
                      />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      {/* Editable Per-Knob Garage Bounds */}
      <section className="card">
        <div className="card-header" style={{ marginBottom: "0.5rem" }}>
          <h4 className="card-title" style={{ margin: 0, fontSize: "0.94rem" }}>
            Garage Knob Limits ({sortedKnobs.length} knobs)
          </h4>
          <label className="tech-search-box">
            <Search size={13} />
            <input
              type="text"
              placeholder="Filter ARB, Spring, Camber, Shock..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </label>
        </div>

        <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
          {filteredGroups.map(([grpName, items]) => (
            <div key={grpName}>
              <div className="tech-group-label">{grpName}</div>
              <div className="table-wrapper">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Setup Knob</th>
                      <th>Baseline</th>
                      <th>Active Garage Bounds</th>
                      <th>Custom Min</th>
                      <th>Custom Max</th>
                    </tr>
                  </thead>
                  <tbody>
                    {items.map((sp) => {
                      const d = knobDrafts[sp.key] ?? { min: "", max: "" };
                      const u = displayUnit(sp.unit, units);
                      return (
                        <tr key={sp.key}>
                          <td>
                            <strong>{sp.label}</strong>
                            <div style={{ fontSize: "0.7rem", color: "var(--text-muted)" }}>{sp.key}</div>
                          </td>
                          <td className="num">
                            {formatSetupParam(baselineKnobs[sp.key], sp.unit, sp.step, units)}
                          </td>
                          <td className="num">
                            {siToDisplayStr(sp.min_bound, sp.unit, units)} –{" "}
                            {siToDisplayStr(sp.max_bound, sp.unit, units)} {u}
                          </td>
                          <td>
                            <input
                              type="text"
                              className="tech-limit-input num"
                              placeholder={siToDisplayStr(sp.min_bound, sp.unit, units)}
                              value={d.min}
                              onChange={(e) =>
                                setKnobDrafts((prev) => ({
                                  ...prev,
                                  [sp.key]: { ...d, min: e.target.value },
                                }))
                              }
                            />
                          </td>
                          <td>
                            <input
                              type="text"
                              className="tech-limit-input num"
                              placeholder={siToDisplayStr(sp.max_bound, sp.unit, units)}
                              value={d.max}
                              onChange={(e) =>
                                setKnobDrafts((prev) => ({
                                  ...prev,
                                  [sp.key]: { ...d, max: e.target.value },
                                }))
                              }
                            />
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
