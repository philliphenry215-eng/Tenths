import {
  Activity,
  AlertTriangle,
  Bell,
  Calculator,
  Check,
  Eye,
  Pencil,
  Play,
  Plus,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import {
  createIbtMathChannel,
  deleteIbtMathChannel,
  previewIbtMathFormula,
  updateBuiltinMathPref,
  updateIbtMathChannel,
} from "../api/client";
import type {
  IbtChannelMeta,
  IbtLayoutScopeType,
  IbtMathChannel,
  IbtMathFunctionDoc,
  IbtMathPreviewResponse,
} from "../types/api";
import { scopeBadgeLabel } from "../utils/ibtLayouts";
import { convertMathScalarForDisplay, formatChannelValue, type UnitSystem } from "../utils/units";

interface MathChannelModalProps {
  open: boolean;
  onClose: () => void;
  sessionId: number;
  activeLapNumber: number | null;
  carPath: string;
  carName: string;
  carGroup: string;
  carGroupLabel: string;
  mathChannels: IbtMathChannel[];
  mathFunctions: IbtMathFunctionDoc[];
  rawCatalog: IbtChannelMeta[];
  units: UnitSystem;
  onPlotChannel: (channelKey: string) => void;
  onMathChanged: () => Promise<void> | void;
}

const PRESET_UNITS = ["mm", "mm/s", "G", "deg", "deg/s", "%", "km/h", "flag", ""];

const QUICK_MATH_OPERATORS: Array<{ label: string; insert: string; tip: string }> = [
  { label: "avg(a, b)", insert: "avg(, )", tip: "Average of channels" },
  { label: "smooth(x, 0.12)", insert: "smooth(, 0.12)", tip: "Smooth noisy signal" },
  { label: "rate(x)", insert: "rate()", tip: "Rate of change per second" },
  { label: "if(cond, a, b)", insert: "if(, , )", tip: "Conditional rule" },
  { label: "sqrt(x)", insert: "sqrt()", tip: "Square root" },
  { label: "abs(x)", insert: "abs()", tip: "Absolute value" },
  { label: "clamp(x, lo, hi)", insert: "clamp(, 0, 1)", tip: "Clamp to range" },
  { label: "deg(x)", insert: "deg()", tip: "Radians to degrees" },
  { label: "+", insert: " + ", tip: "Add" },
  { label: "-", insert: " - ", tip: "Subtract" },
  { label: "*", insert: " * ", tip: "Multiply" },
  { label: "/", insert: " / ", tip: "Divide" },
];

export function MathChannelModal({
  open,
  onClose,
  sessionId,
  activeLapNumber,
  carPath,
  carName,
  carGroup,
  carGroupLabel,
  mathChannels,
  mathFunctions,
  rawCatalog,
  units,
  onPlotChannel,
  onMathChanged,
}: MathChannelModalProps) {
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const formulaRef = useRef<HTMLTextAreaElement | null>(null);
  const titleId = useId();

  const [tab, setTab] = useState<"builtin" | "builder">("builtin");
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  // Built-in alert editor inline state
  const [editingBuiltinKey, setEditingBuiltinKey] = useState<string | null>(null);
  const [builtinAlertOp, setBuiltinAlertOp] = useState<"none" | "lt" | "gt">("none");
  const [builtinAlertThresh, setBuiltinAlertThresh] = useState<string>("0");
  const [builtinAlertLabel, setBuiltinAlertLabel] = useState<string>("");

  // Custom Math Builder form state
  const [editingId, setEditingId] = useState<number | null>(null);
  const [name, setName] = useState<string>("");
  const [unit, setUnit] = useState<string>("mm");
  const [customUnitText, setCustomUnitText] = useState<string>("");
  const [description, setDescription] = useState<string>("");
  const [formula, setFormula] = useState<string>("avg(LFrideHeight, RFrideHeight) * 1000");
  const [scopeType, setScopeType] = useState<IbtLayoutScopeType>("default");
  const [watchEnabled, setWatchEnabled] = useState<boolean>(true);
  const [alertOp, setAlertOp] = useState<"none" | "lt" | "gt">("none");
  const [alertThresh, setAlertThresh] = useState<string>("5");
  const [alertLabel, setAlertLabel] = useState<string>("");

  const [channelFilter, setChannelFilter] = useState<string>("");
  const [preview, setPreview] = useState<IbtMathPreviewResponse | null>(null);
  const [previewLoading, setPreviewLoading] = useState<boolean>(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [savingForm, setSavingForm] = useState<boolean>(false);

  const builtinChannels = useMemo(
    () => mathChannels.filter((m) => m.is_builtin),
    [mathChannels]
  );
  const customChannels = useMemo(
    () => mathChannels.filter((m) => !m.is_builtin),
    [mathChannels]
  );
  const rawOnlyChannels = useMemo(
    () => rawCatalog.filter((c) => !c.is_math),
    [rawCatalog]
  );

  const filteredRawChips = useMemo(() => {
    const q = channelFilter.trim().toLowerCase();
    const list = q
      ? rawOnlyChannels.filter(
          (c) =>
            c.name.toLowerCase().includes(q) || c.desc.toLowerCase().includes(q)
        )
      : rawOnlyChannels;
    return list.slice(0, 36);
  }, [rawOnlyChannels, channelFilter]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      setStatusMsg(null);
      setFormError(null);
      dialog.showModal();
    } else if (!open && dialog.open) {
      dialog.close();
    }
  }, [open]);

  // Fallback for closedby="any" on browsers lacking HTMLDialogElement.prototype.closedBy
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog || "closedBy" in HTMLDialogElement.prototype) return;
    let pressedOutside = false;
    const outside = (e: PointerEvent) => {
      const r = dialog.getBoundingClientRect();
      return (
        e.clientX < r.left ||
        e.clientX > r.right ||
        e.clientY < r.top ||
        e.clientY > r.bottom
      );
    };
    const onDown = (e: PointerEvent) => {
      if (dialog.open) pressedOutside = outside(e);
    };
    const onUp = (e: PointerEvent) => {
      if (dialog.open && pressedOutside && outside(e)) dialog.close();
      pressedOutside = false;
    };
    dialog.addEventListener("pointerdown", onDown);
    dialog.addEventListener("pointerup", onUp);
    return () => {
      dialog.removeEventListener("pointerdown", onDown);
      dialog.removeEventListener("pointerup", onUp);
    };
  }, []);

  const effectiveUnit = unit === "__custom__" ? customUnitText.trim() : unit;

  // Debounced live preview when Builder tab is open
  useEffect(() => {
    if (!open || tab !== "builder") return;
    const trimmed = formula.trim();
    if (!trimmed) {
      setPreview(null);
      return;
    }
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      setPreviewLoading(true);
      void previewIbtMathFormula(
        sessionId,
        { lap_number: activeLapNumber, formula: trimmed, unit: effectiveUnit },
        controller.signal
      )
        .then((res) => {
          if (!controller.signal.aborted) setPreview(res);
        })
        .catch(() => {
          // ignore abort
        })
        .finally(() => {
          if (!controller.signal.aborted) setPreviewLoading(false);
        });
    }, 380);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [open, tab, formula, effectiveUnit, sessionId, activeLapNumber]);

  const runManualPreview = () => {
    if (!formula.trim()) return;
    setPreviewLoading(true);
    void previewIbtMathFormula(sessionId, {
      lap_number: activeLapNumber,
      formula: formula.trim(),
      unit: effectiveUnit,
    })
      .then((res) => setPreview(res))
      .finally(() => setPreviewLoading(false));
  };

  const insertTokenIntoFormula = (token: string) => {
    const el = formulaRef.current;
    if (!el) {
      setFormula((prev) => `${prev}${prev.endsWith(" ") || !prev ? "" : " "}${token}`);
      return;
    }
    const start = el.selectionStart ?? formula.length;
    const end = el.selectionEnd ?? formula.length;
    const next = formula.slice(0, start) + token + formula.slice(end);
    setFormula(next);
    requestAnimationFrame(() => {
      el.focus();
      const caret = token.includes("()")
        ? start + token.indexOf("()") + 1
        : token.includes("(,")
        ? start + token.indexOf("(,") + 1
        : start + token.length;
      el.setSelectionRange(caret, caret);
    });
  };

  const resetBuilderForm = () => {
    setEditingId(null);
    setName("");
    setUnit("mm");
    setCustomUnitText("");
    setDescription("");
    setFormula("");
    setScopeType("default");
    setWatchEnabled(true);
    setAlertOp("none");
    setAlertThresh("5");
    setAlertLabel("");
    setFormError(null);
  };

  const loadCustomForEdit = (ch: IbtMathChannel) => {
    setTab("builder");
    setEditingId(ch.id);
    setName(ch.name);
    if (PRESET_UNITS.includes(ch.unit)) {
      setUnit(ch.unit);
      setCustomUnitText("");
    } else {
      setUnit("__custom__");
      setCustomUnitText(ch.unit);
    }
    setDescription(ch.description);
    setFormula(ch.formula);
    setScopeType(ch.scope_type);
    setWatchEnabled(ch.watch_enabled);
    setAlertOp(ch.alert_op ?? "none");
    setAlertThresh(ch.alert_threshold != null ? String(ch.alert_threshold) : "0");
    setAlertLabel(ch.alert_label ?? "");
    setFormError(null);
  };

  const handleToggleBuiltinWatch = async (ch: IbtMathChannel) => {
    setBusyKey(ch.channel_key);
    try {
      await updateBuiltinMathPref(ch.channel_key, {
        watch_enabled: !ch.watch_enabled,
        alert_op: ch.alert_op,
        alert_threshold: ch.alert_threshold,
        alert_label: ch.alert_label,
      });
      await onMathChanged();
    } finally {
      setBusyKey(null);
    }
  };

  const handleWatchRecommended = async () => {
    const recKeys = ["Math_AeroRake", "Math_CombinedG", "Math_OversteerIndex"];
    setBusyKey("recommended");
    try {
      for (const k of recKeys) {
        const item = builtinChannels.find((b) => b.channel_key === k);
        if (item && item.available && !item.watch_enabled) {
          await updateBuiltinMathPref(k, {
            watch_enabled: true,
            alert_op: item.alert_op,
            alert_threshold: item.alert_threshold,
            alert_label: item.alert_label,
          });
        }
      }
      await onMathChanged();
      setStatusMsg("Enabled Watch Metrics for Aero Rake, Combined G, and Oversteer Index.");
    } finally {
      setBusyKey(null);
    }
  };

  const handleSaveBuiltinAlert = async (ch: IbtMathChannel) => {
    const parsedThresh = Number(builtinAlertThresh);
    if (builtinAlertOp !== "none" && !Number.isFinite(parsedThresh)) {
      return;
    }
    setBusyKey(ch.channel_key);
    try {
      await updateBuiltinMathPref(ch.channel_key, {
        watch_enabled: builtinAlertOp !== "none" ? true : ch.watch_enabled,
        alert_op: builtinAlertOp === "none" ? null : builtinAlertOp,
        alert_threshold: builtinAlertOp === "none" ? null : parsedThresh,
        alert_label: builtinAlertLabel.trim() || null,
      });
      setEditingBuiltinKey(null);
      await onMathChanged();
    } finally {
      setBusyKey(null);
    }
  };

  const handleSaveCustom = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) {
      setFormError("Please give your custom math channel a name.");
      return;
    }
    if (!formula.trim()) {
      setFormError("Please enter a formula.");
      return;
    }
    const parsedThresh = Number(alertThresh);
    if (alertOp !== "none" && !Number.isFinite(parsedThresh)) {
      setFormError("Please enter a valid number for the alert threshold.");
      return;
    }

    const scopeValue =
      scopeType === "default" ? "" : scopeType === "car_group" ? carGroup : carPath;

    setSavingForm(true);
    setFormError(null);
    try {
      if (editingId != null) {
        await updateIbtMathChannel(editingId, {
          name: name.trim(),
          formula: formula.trim(),
          unit: effectiveUnit,
          description: description.trim(),
          scope_type: scopeType,
          scope_value: scopeValue,
          watch_enabled: watchEnabled,
          alert_op: alertOp === "none" ? null : alertOp,
          alert_threshold: alertOp === "none" ? null : parsedThresh,
          alert_label: alertOp === "none" ? null : alertLabel.trim() || null,
          clear_alert: alertOp === "none",
        });
        setStatusMsg(`Updated "${name.trim()}".`);
      } else {
        await createIbtMathChannel({
          name: name.trim(),
          formula: formula.trim(),
          unit: effectiveUnit,
          description: description.trim(),
          scope_type: scopeType,
          scope_value: scopeValue,
          watch_enabled: watchEnabled,
          alert_op: alertOp === "none" ? null : alertOp,
          alert_threshold: alertOp === "none" ? null : parsedThresh,
          alert_label: alertOp === "none" ? null : alertLabel.trim() || null,
        });
        setStatusMsg(`Saved "${name.trim()}" to your math channels.`);
      }
      await onMathChanged();
      resetBuilderForm();
    } catch (err: unknown) {
      setFormError(err instanceof Error ? err.message : "Could not save math channel.");
    } finally {
      setSavingForm(false);
    }
  };

  const handleDeleteCustom = async (ch: IbtMathChannel) => {
    if (ch.id == null) return;
    setBusyKey(ch.channel_key);
    try {
      await deleteIbtMathChannel(ch.id);
      if (editingId === ch.id) resetBuilderForm();
      await onMathChanged();
    } finally {
      setBusyKey(null);
    }
  };

  const sparklinePath = useMemo(() => {
    if (!preview?.valid || preview.preview_values.length < 2) return "";
    const vals = preview.preview_values;
    const minV = Math.min(...vals);
    const maxV = Math.max(...vals);
    const span = maxV - minV || 1;
    const w = 280;
    const h = 48;
    return vals
      .map((v, i) => {
        const x = (i / (vals.length - 1)) * w;
        const y = h - 4 - ((v - minV) / span) * (h - 8);
        return `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");
  }, [preview]);

  return (
    <dialog
      ref={dialogRef}
      className="tenths-dialog math-dialog"
      aria-labelledby={titleId}
      onClose={onClose}
      {...({ closedby: "any" } as Record<string, string>)}
    >
      <div className="math-dialog-header">
        <div>
          <h1 id={titleId} className="tenths-dialog-title" style={{ marginBottom: "2px", display: "flex", alignItems: "center", gap: "8px" }}>
            <Calculator size={18} style={{ color: "var(--accent)" }} /> Racing Math Pack &amp; Watch Metrics
          </h1>
          <p style={{ margin: 0, fontSize: "0.78rem", color: "var(--text-muted)" }}>
            Plot calculated channels at full 60Hz, create custom formulas, and star metrics to track corner-by-corner alerts.
          </p>
        </div>
        <button
          type="button"
          className="ibt-icon-btn"
          aria-label="Close Math & Watch dialog"
          onClick={() => dialogRef.current?.close()}
        >
          <X size={16} />
        </button>
      </div>

      <div className="math-dialog-tabs">
        <div className="pill-group">
          <button
            type="button"
            className={`pill-btn ${tab === "builtin" ? "active" : ""}`}
            onClick={() => setTab("builtin")}
          >
            Built-In Racing Math ({builtinChannels.length})
          </button>
          <button
            type="button"
            className={`pill-btn ${tab === "builder" ? "active" : ""}`}
            onClick={() => setTab("builder")}
          >
            Custom Math Builder ({customChannels.length})
          </button>
        </div>

        {tab === "builtin" && (
          <button
            type="button"
            className="btn btn-sm"
            disabled={busyKey === "recommended"}
            onClick={() => void handleWatchRecommended()}
          >
            <Sparkles size={13} /> Watch Recommended
          </button>
        )}
      </div>

      {statusMsg && (
        <div className="alert-box alert-green" style={{ marginBottom: "0.65rem", fontSize: "0.78rem" }}>
          {statusMsg}
        </div>
      )}

      {/* Tab 1: Built-In Racing Math Pack */}
      {tab === "builtin" && (
        <div className="math-builtin-list scroller">
          {builtinChannels.map((ch) => {
            const isEditingAlert = editingBuiltinKey === ch.channel_key;
            return (
              <div
                key={ch.channel_key}
                className={`math-item-card ${!ch.available ? "is-unavailable" : ""}`}
              >
                <div className="math-item-main">
                  <div style={{ display: "flex", alignItems: "center", gap: "6px", flexWrap: "wrap" }}>
                    <strong style={{ fontSize: "0.86rem" }}>{ch.name}</strong>
                    <span className="ibt-scope-tag mono">{ch.channel_key}</span>
                    {ch.unit && <span className="badge badge-neutral">{ch.unit}</span>}
                    {ch.watch_enabled && (
                      <span className="badge badge-blue">
                        <Eye size={10} /> Watched
                      </span>
                    )}
                    {ch.alert_op && ch.alert_threshold != null && (
                      <span className="badge badge-amber">
                        <Bell size={10} /> Alert {ch.alert_op === "lt" ? "<" : ">"} {ch.alert_threshold} {ch.unit}
                      </span>
                    )}
                    {!ch.available && (
                      <span className="badge badge-red">
                        Needs {ch.missing_deps.join(", ")}
                      </span>
                    )}
                  </div>
                  <p style={{ margin: "3px 0", fontSize: "0.78rem", color: "var(--text-muted)" }}>
                    {ch.description}
                  </p>
                  <code style={{ fontSize: "0.72rem", color: "var(--text-soft)" }}>{ch.formula}</code>
                </div>

                <div className="math-item-actions">
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={!ch.available}
                    onClick={() => {
                      onPlotChannel(ch.channel_key);
                      setStatusMsg(`Added ${ch.name} to your graph strips.`);
                    }}
                  >
                    <Activity size={12} /> Plot
                  </button>
                  <button
                    type="button"
                    className={`btn btn-sm ${ch.watch_enabled ? "btn-primary" : ""}`}
                    disabled={busyKey === ch.channel_key}
                    onClick={() => void handleToggleBuiltinWatch(ch)}
                  >
                    <Eye size={12} /> {ch.watch_enabled ? "Watching" : "Watch"}
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => {
                      if (isEditingAlert) {
                        setEditingBuiltinKey(null);
                      } else {
                        setEditingBuiltinKey(ch.channel_key);
                        setBuiltinAlertOp(ch.alert_op ?? "none");
                        setBuiltinAlertThresh(
                          ch.alert_threshold != null ? String(ch.alert_threshold) : "0"
                        );
                        setBuiltinAlertLabel(ch.alert_label ?? "");
                      }
                    }}
                  >
                    <Bell size={12} /> Alert
                  </button>
                </div>

                {isEditingAlert && (
                  <div className="math-inline-alert-row">
                    <select
                      className="select-pill"
                      value={builtinAlertOp}
                      onChange={(e) => setBuiltinAlertOp(e.target.value as "none" | "lt" | "gt")}
                    >
                      <option value="none">Alert Off</option>
                      <option value="lt">Flag when Below (&lt;)</option>
                      <option value="gt">Flag when Above (&gt;)</option>
                    </select>
                    {builtinAlertOp !== "none" && (
                      <>
                        <input
                          type="number"
                          step="any"
                          className="ibt-search-input"
                          style={{ marginBottom: 0, width: "95px" }}
                          value={builtinAlertThresh}
                          onChange={(e) => setBuiltinAlertThresh(e.target.value)}
                          placeholder="Threshold"
                        />
                        <span style={{ fontSize: "0.76rem", color: "var(--text-muted)" }}>
                          {ch.unit}
                        </span>
                        <input
                          type="text"
                          className="ibt-search-input"
                          style={{ marginBottom: 0, flex: "1 1 160px" }}
                          value={builtinAlertLabel}
                          onChange={(e) => setBuiltinAlertLabel(e.target.value)}
                          placeholder="Optional alert label (e.g. Splitter near stall)"
                        />
                      </>
                    )}
                    <button
                      type="button"
                      className="btn btn-sm btn-primary"
                      disabled={busyKey === ch.channel_key}
                      onClick={() => void handleSaveBuiltinAlert(ch)}
                    >
                      <Check size={12} /> Save Rule
                    </button>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* Tab 2: Custom Math Builder */}
      {tab === "builder" && (
        <div className="math-builder-wrap scroller">
          {customChannels.length > 0 && (
            <div style={{ marginBottom: "0.85rem" }}>
              <div className="kpi-label" style={{ marginBottom: "0.35rem" }}>
                Your Saved Custom Math Channels
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: "6px" }}>
                {customChannels.map((ch) => (
                  <div key={ch.channel_key} className="math-item-card">
                    <div className="math-item-main">
                      <div style={{ display: "flex", alignItems: "center", gap: "6px", flexWrap: "wrap" }}>
                        <strong style={{ fontSize: "0.84rem" }}>{ch.name}</strong>
                        <span className="ibt-scope-tag">
                          {scopeBadgeLabel(ch.scope_type, ch.scope_value, carGroupLabel, carName)}
                        </span>
                        {ch.unit && <span className="badge badge-neutral">{ch.unit}</span>}
                        {ch.watch_enabled && (
                          <span className="badge badge-blue">
                            <Eye size={10} /> Watched
                          </span>
                        )}
                      </div>
                      <code style={{ fontSize: "0.72rem", color: "var(--text-soft)" }}>
                        {ch.formula}
                      </code>
                    </div>
                    <div className="math-item-actions">
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={!ch.available}
                        onClick={() => {
                          onPlotChannel(ch.channel_key);
                          setStatusMsg(`Added ${ch.name} to your graph strips.`);
                        }}
                      >
                        <Activity size={12} /> Plot
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => loadCustomForEdit(ch)}
                      >
                        <Pencil size={12} /> Edit
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={busyKey === ch.channel_key}
                        onClick={() => void handleDeleteCustom(ch)}
                      >
                        <Trash2 size={12} />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          <form onSubmit={(e) => void handleSaveCustom(e)} className="math-builder-form">
            <div className="math-builder-header">
              <span className="kpi-label">
                {editingId != null ? "Edit Custom Math Channel" : "Create New Math Channel"}
              </span>
              {editingId != null && (
                <button type="button" className="btn btn-sm" onClick={resetBuilderForm}>
                  <Plus size={12} /> New Channel Instead
                </button>
              )}
            </div>

            <div className="math-builder-grid">
              <label className="tenths-dialog-field">
                <span className="kpi-label">Channel Name</span>
                <input
                  type="text"
                  className="ibt-search-input"
                  style={{ marginBottom: 0 }}
                  placeholder="e.g., High-Speed Rake, Front Brake Bias Load"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  maxLength={60}
                />
              </label>

              <label className="tenths-dialog-field">
                <span className="kpi-label">Output Unit</span>
                <div style={{ display: "flex", gap: "6px" }}>
                  <select
                    className="select-pill"
                    style={{ flex: 1 }}
                    value={unit}
                    onChange={(e) => setUnit(e.target.value)}
                  >
                    <option value="mm">mm (Ride Height / Travel)</option>
                    <option value="mm/s">mm/s (Shock Speed)</option>
                    <option value="G">G (Acceleration)</option>
                    <option value="deg">deg (Angle)</option>
                    <option value="deg/s">deg/s (Yaw / Rate)</option>
                    <option value="%">% (Percentage)</option>
                    <option value="km/h">km/h (Speed)</option>
                    <option value="flag">flag (0 or 1 Event)</option>
                    <option value="">Unitless</option>
                    <option value="__custom__">Custom unit...</option>
                  </select>
                  {unit === "__custom__" && (
                    <input
                      type="text"
                      className="ibt-search-input"
                      style={{ marginBottom: 0, width: "90px" }}
                      value={customUnitText}
                      onChange={(e) => setCustomUnitText(e.target.value)}
                      placeholder="unit"
                      maxLength={16}
                    />
                  )}
                </div>
              </label>

              <label className="tenths-dialog-field">
                <span className="kpi-label">Save To Scope</span>
                <select
                  className="select-pill"
                  value={scopeType}
                  onChange={(e) => setScopeType(e.target.value as IbtLayoutScopeType)}
                >
                  <option value="default">Default (All Cars)</option>
                  <option value="car_group">{carGroupLabel} (Car Group)</option>
                  <option value="car">{carName} (This Car Only)</option>
                </select>
              </label>
            </div>

            <label className="tenths-dialog-field">
              <span className="kpi-label">Plain-English Description (Optional)</span>
              <input
                type="text"
                className="ibt-search-input"
                style={{ marginBottom: 0 }}
                placeholder="What does this calculation tell you?"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                maxLength={180}
              />
            </label>

            <div className="tenths-dialog-field">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "8px" }}>
                <span className="kpi-label">Formula (Evaluated at Full 60Hz)</span>
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={runManualPreview}
                  disabled={!formula.trim() || previewLoading}
                >
                  <Play size={11} /> Test Formula
                </button>
              </div>
              <textarea
                ref={formulaRef}
                className="math-formula-input mono"
                rows={3}
                value={formula}
                onChange={(e) => setFormula(e.target.value)}
                placeholder="e.g. smooth((LRrideHeight - LFrideHeight) * 1000, 0.10)"
              />
            </div>

            {/* Click-to-insert functions & channel chips */}
            <div className="math-insert-section">
              <div className="kpi-label" style={{ marginBottom: "4px", fontSize: "0.68rem" }}>
                Click to Insert Math Functions &amp; Operators:
              </div>
              <div className="math-helper-chips">
                {QUICK_MATH_OPERATORS.map((op) => (
                  <button
                    key={op.label}
                    type="button"
                    className="btn btn-sm"
                    style={{ fontSize: "0.71rem", padding: "3px 7px" }}
                    title={op.tip}
                    onClick={() => insertTokenIntoFormula(op.insert)}
                  >
                    <span className="mono">{op.label}</span>
                  </button>
                ))}
              </div>
            </div>

            <div className="math-insert-section">
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", marginBottom: "4px" }}>
                <span className="kpi-label" style={{ fontSize: "0.68rem" }}>
                  Click to Insert .ibt Channel ({rawOnlyChannels.length} available):
                </span>
                <input
                  type="search"
                  className="ibt-search-input"
                  style={{ marginBottom: 0, maxWidth: "220px", padding: "3px 8px", fontSize: "0.74rem" }}
                  placeholder="Filter channels..."
                  value={channelFilter}
                  onChange={(e) => setChannelFilter(e.target.value)}
                />
              </div>
              <div className="math-helper-chips" style={{ maxHeight: "76px", overflowY: "auto" }}>
                {filteredRawChips.map((c) => (
                  <button
                    key={c.name}
                    type="button"
                    className="pill-btn"
                    style={{ fontSize: "0.71rem", padding: "2px 7px" }}
                    title={`${c.desc} (${c.unit})`}
                    onClick={() => insertTokenIntoFormula(c.name)}
                  >
                    <span className="mono">{c.name}</span>
                  </button>
                ))}
              </div>
            </div>

            {/* Live Preview Box */}
            <div className="math-preview-box">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "8px" }}>
                <span className="kpi-label">
                  Live Preview (Lap {activeLapNumber ?? "Best"})
                </span>
                {previewLoading && (
                  <span style={{ fontSize: "0.73rem", color: "var(--accent)" }}>Calculating…</span>
                )}
              </div>

              {preview && !preview.valid && (
                <div style={{ fontSize: "0.78rem", color: "var(--badge-red-text)", display: "flex", alignItems: "center", gap: "6px" }}>
                  <AlertTriangle size={14} /> {preview.error}
                </div>
              )}

              {preview && preview.valid && (
                <div className="math-preview-valid">
                  <div className="math-preview-stats num">
                    {(() => {
                      const dMin = convertMathScalarForDisplay(preview.min ?? 0, effectiveUnit, units);
                      const dMean = convertMathScalarForDisplay(preview.mean ?? 0, effectiveUnit, units);
                      const dMax = convertMathScalarForDisplay(preview.max ?? 0, effectiveUnit, units);
                      return (
                        <>
                          <span>Min: <strong>{formatChannelValue(dMin.value, dMin.unit)}</strong></span>
                          <span>Avg: <strong>{formatChannelValue(dMean.value, dMean.unit)}</strong></span>
                          <span>Max: <strong>{formatChannelValue(dMax.value, dMax.unit)}</strong></span>
                        </>
                      );
                    })()}
                  </div>
                  {sparklinePath && (
                    <svg viewBox="0 0 280 48" className="math-sparkline" aria-hidden="true">
                      <path
                        d={sparklinePath}
                        fill="none"
                        stroke="var(--accent-primary)"
                        strokeWidth="2"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      />
                    </svg>
                  )}
                </div>
              )}
            </div>

            {/* Watch Metric & Optional Alert Rule */}
            <div className="math-watch-config">
              <label className="tenths-checkbox-row">
                <input
                  type="checkbox"
                  checked={watchEnabled}
                  onChange={(e) => setWatchEnabled(e.target.checked)}
                />
                <span>
                  <strong>Watch Metric:</strong> Track lap stats, corner-by-corner values, and 2-lap comparisons
                </span>
              </label>

              {watchEnabled && (
                <div className="math-inline-alert-row">
                  <span style={{ fontSize: "0.76rem", color: "var(--text-muted)" }}>
                    Alert rule:
                  </span>
                  <select
                    className="select-pill"
                    value={alertOp}
                    onChange={(e) => setAlertOp(e.target.value as "none" | "lt" | "gt")}
                  >
                    <option value="none">No Alert</option>
                    <option value="lt">Flag when Below (&lt;)</option>
                    <option value="gt">Flag when Above (&gt;)</option>
                  </select>
                  {alertOp !== "none" && (
                    <>
                      <input
                        type="number"
                        step="any"
                        className="ibt-search-input"
                        style={{ marginBottom: 0, width: "90px" }}
                        value={alertThresh}
                        onChange={(e) => setAlertThresh(e.target.value)}
                      />
                      <span style={{ fontSize: "0.76rem", color: "var(--text-muted)" }}>
                        {effectiveUnit || "(raw)"}
                      </span>
                      <input
                        type="text"
                        className="ibt-search-input"
                        style={{ marginBottom: 0, flex: "1 1 160px" }}
                        value={alertLabel}
                        onChange={(e) => setAlertLabel(e.target.value)}
                        placeholder="Alert text (optional)"
                      />
                    </>
                  )}
                </div>
              )}
            </div>

            {mathFunctions.length > 0 && (
              <details className="eng-details">
                <summary className="eng-summary" style={{ fontSize: "0.76rem" }}>
                  Formula Function Reference ({mathFunctions.length} helpers)
                </summary>
                <div className="eng-details-body" style={{ paddingTop: "0.45rem", fontSize: "0.75rem" }}>
                  {mathFunctions.map((fn) => (
                    <div key={fn.name} style={{ display: "flex", gap: "8px", padding: "2px 0" }}>
                      <code style={{ minWidth: "145px", color: "var(--accent)" }}>{fn.name}</code>
                      <span style={{ color: "var(--text-muted)" }}>{fn.desc}</span>
                    </div>
                  ))}
                </div>
              </details>
            )}

            {formError && <div className="alert-box alert-red">{formError}</div>}

            <div className="tenths-dialog-actions">
              <button
                type="button"
                className="btn"
                onClick={() => dialogRef.current?.close()}
                disabled={savingForm}
              >
                Close
              </button>
              <button type="submit" className="btn btn-primary" disabled={savingForm}>
                {savingForm
                  ? "Saving…"
                  : editingId != null
                  ? "Update Math Channel"
                  : "Save Math Channel"}
              </button>
            </div>
          </form>
        </div>
      )}
    </dialog>
  );
}
