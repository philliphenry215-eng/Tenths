import {
  Check,
  Compass,
  Download,
  ExternalLink,
  Eye,
  Palette,
  RefreshCw,
  RotateCcw,
  Ruler,
  Settings,
  FileSpreadsheet,
} from "lucide-react";
import type { UpdateCheckResponse, UpdateDownloadStatus, UserSettings } from "../types/api";
import {
  FONT_SCALE_OPTIONS,
  STARTING_TAB_OPTIONS,
  THEME_OPTIONS,
} from "../utils/settings";
import { APP_VERSION } from "../utils/version";
import {
  formatLengthMm,
  formatSetupParam,
  formatSpeedKph,
  formatTempC,
} from "../utils/units";

interface SettingsViewProps {
  settings: UserSettings;
  saving: boolean;
  saveNotice: string | null;
  updateInfo?: UpdateCheckResponse | null;
  updateStatus?: UpdateDownloadStatus | null;
  checkingUpdate?: boolean;
  onCheckUpdates?: () => void;
  onDownloadAndInstall?: () => void;
  onUpdate: (patch: Partial<UserSettings>) => void;
  onReset: () => void;
}

export function SettingsView({
  settings,
  saving,
  saveNotice,
  updateInfo = null,
  updateStatus = null,
  checkingUpdate = false,
  onCheckUpdates,
  onDownloadAndInstall,
  onUpdate,
  onReset,
}: SettingsViewProps) {
  const isStandard = settings.units === "standard";

  return (
    <div className="settings-stack">
      {/* Header Card */}
      <section className="card">
        <div className="card-header" style={{ marginBottom: "0.35rem" }}>
          <h2 className="card-title">
            <Settings size={18} /> Settings &amp; Display Preferences
          </h2>
          <div style={{ display: "flex", alignItems: "center", gap: "0.6rem", flexWrap: "wrap" }}>
            <span className="badge badge-neutral num">v{APP_VERSION}</span>
            <span className={`badge ${saving ? "badge-amber" : "badge-green"}`}>
              {saving ? "Saving..." : saveNotice ?? "Saved on this PC"}
            </span>
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              onClick={onReset}
              title="Restore default Metric, 100% Normal text, and Gold & Blue theme"
            >
              <RotateCcw size={14} /> Reset to Defaults
            </button>
          </div>
        </div>
        <p className="settings-card-desc">
          Your choices here are saved permanently in Tenths on your computer, so you will not get reset back to Metric
          or default text sizes when you reopen the app or switch browsers.
        </p>
      </section>

      <div className="settings-grid">
        {/* Card 1: Measurement Units */}
        <section className="card settings-card" aria-labelledby="settings-units-title">
          <div className="card-header" style={{ marginBottom: 0 }}>
            <h3 id="settings-units-title" className="card-title" style={{ fontSize: "1.1rem" }}>
              <Ruler size={17} /> Measurement Units
            </h3>
            <span className="badge badge-neutral">
              {isStandard ? "Standard US Active" : "Metric Active"}
            </span>
          </div>
          <p className="settings-card-desc">
            Choose which units Tenths uses across Telemetry charts, Shock Histograms, 4-Corner Setup Pad, and
            recommendations.
          </p>

          <div className="settings-choice-grid" role="radiogroup" aria-labelledby="settings-units-title">
            <button
              type="button"
              role="radio"
              aria-checked={isStandard}
              className="settings-choice-btn"
              onClick={() => onUpdate({ units: "standard" })}
            >
              <span className="settings-choice-title">
                <span>Standard US</span>
                {isStandard && <Check size={16} color="var(--accent-primary)" />}
              </span>
              <span className="settings-choice-sub">in, lbs/in, mph, °F, gal, psi, ft-lbs</span>
            </button>

            <button
              type="button"
              role="radio"
              aria-checked={!isStandard}
              className="settings-choice-btn"
              onClick={() => onUpdate({ units: "metric" })}
            >
              <span className="settings-choice-title">
                <span>Metric (SI)</span>
                {!isStandard && <Check size={16} color="var(--accent-primary)" />}
              </span>
              <span className="settings-choice-sub">mm, N/mm, km/h, °C, L, kPa, Nm</span>
            </button>
          </div>

          <div className="settings-preview-box">
            <div className="kpi-label">Live Unit Preview</div>
            <div className="settings-example-grid">
              <div className="settings-example-item">
                <span className="settings-example-label">Front Ride Height</span>
                <span className="settings-example-val num">{formatLengthMm(51.4, settings.units)}</span>
              </div>
              <div className="settings-example-item">
                <span className="settings-example-label">Front Spring</span>
                <span className="settings-example-val num">
                  {formatSetupParam(175, "N/mm", 5, settings.units)}
                </span>
              </div>
              <div className="settings-example-item">
                <span className="settings-example-label">Top Speed</span>
                <span className="settings-example-val num">{formatSpeedKph(268, settings.units)}</span>
              </div>
              <div className="settings-example-item">
                <span className="settings-example-label">Track Temp</span>
                <span className="settings-example-val num">{formatTempC(34.5, settings.units)}</span>
              </div>
            </div>
          </div>
        </section>

        {/* Card 2: Text Size & Readability */}
        <section className="card settings-card" aria-labelledby="settings-readability-title">
          <div className="card-header" style={{ marginBottom: 0 }}>
            <h3 id="settings-readability-title" className="card-title" style={{ fontSize: "1.1rem" }}>
              <Eye size={17} /> Text Size &amp; Eyesight Comfort
            </h3>
            <span className="badge badge-neutral num">
              {Math.round(settings.font_scale * 100)}% Scale
            </span>
          </div>
          <p className="settings-card-desc">
            Make every label, garage click number, table, and chart axis larger across the entire app so it is easy to
            read from a sim rig or without straining your eyes.
          </p>

          <div className="settings-scale-grid" role="radiogroup" aria-label="Text size preset">
            {FONT_SCALE_OPTIONS.map((opt) => {
              const selected = Math.abs(settings.font_scale - opt.value) < 0.001;
              return (
                <button
                  key={opt.value}
                  type="button"
                  role="radio"
                  aria-checked={selected}
                  className="settings-choice-btn"
                  title={opt.description}
                  onClick={() => onUpdate({ font_scale: opt.value })}
                >
                  <span className="settings-choice-title">
                    <span>{opt.label}</span>
                    {selected && <Check size={15} color="var(--accent-primary)" />}
                  </span>
                  <span className="settings-choice-sub num">{opt.percent}</span>
                </button>
              );
            })}
          </div>

          <div className="settings-toggle-row">
            <div style={{ flex: "1 1 220px" }}>
              <div style={{ fontWeight: 600 }}>High-Contrast Text &amp; Borders</div>
              <div className="settings-choice-sub">
                Brightens subtle gray helper labels and sharpens card, button, and chart borders.
              </div>
            </div>
            <button
              type="button"
              role="switch"
              aria-checked={settings.high_contrast}
              className="settings-switch"
              onClick={() => onUpdate({ high_contrast: !settings.high_contrast })}
            >
              {settings.high_contrast ? "High Contrast: ON" : "High Contrast: OFF"}
            </button>
          </div>

          <div className="settings-preview-box">
            <div className="kpi-label">Live Readability Check</div>
            <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", gap: "0.5rem" }}>
              <div>
                <div style={{ fontWeight: 600 }}>Front ARB Blades: +1 click stiffer</div>
                <div className="settings-choice-sub">
                  Calms mid-corner oversteer without hurting straight-line speed.
                </div>
              </div>
              <span className="badge badge-amber num">+0.14s Gain</span>
            </div>
          </div>
        </section>
      </div>

      {/* Card 3: Appearance (Theme) */}
      <section className="card settings-card" aria-labelledby="settings-theme-title">
        <div className="card-header" style={{ marginBottom: 0 }}>
          <h3 id="settings-theme-title" className="card-title" style={{ fontSize: "1.1rem" }}>
            <Palette size={17} /> Color Theme
          </h3>
        </div>
        <p className="settings-card-desc">
          Pick the color scheme that feels easiest on your eyes in your racing room.
        </p>

        <div className="settings-theme-grid" role="radiogroup" aria-labelledby="settings-theme-title">
          {THEME_OPTIONS.map((t) => {
            const selected = settings.theme === t.id;
            return (
              <button
                key={t.id}
                type="button"
                role="radio"
                aria-checked={selected}
                className="settings-theme-card"
                onClick={() => onUpdate({ theme: t.id })}
              >
                <div className="settings-choice-title">
                  <span>{t.label}</span>
                  {selected && <Check size={16} color="var(--accent-primary)" />}
                </div>
                <div className="settings-swatches" aria-hidden="true">
                  <span className="settings-swatch" style={{ background: t.swatches.canvas }} title="Canvas" />
                  <span className="settings-swatch" style={{ background: t.swatches.panel }} title="Panel" />
                  <span className="settings-swatch" style={{ background: t.swatches.accent }} title="Primary Accent" />
                  <span className="settings-swatch" style={{ background: t.swatches.secondary }} title="Secondary Accent" />
                </div>
                <span className="settings-choice-sub">{t.description}</span>
              </button>
            );
          })}
        </div>
      </section>

      {/* Card 4: Default Starting View */}
      <section className="card settings-card" aria-labelledby="settings-startup-title">
        <div className="card-header" style={{ marginBottom: 0 }}>
          <h3 id="settings-startup-title" className="card-title" style={{ fontSize: "1.1rem" }}>
            Startup View
          </h3>
        </div>

        <p className="settings-card-desc">
          Choose which workspace Tenths opens to automatically whenever you launch the app.
        </p>

        <div className="settings-choice-grid" role="radiogroup" aria-labelledby="settings-startup-title">
          {STARTING_TAB_OPTIONS.map((tabOpt) => {
            const selected = settings.default_tab === tabOpt.id;
            return (
              <button
                key={tabOpt.id}
                type="button"
                role="radio"
                aria-checked={selected}
                className="settings-choice-btn"
                onClick={() => onUpdate({ default_tab: tabOpt.id })}
              >
                <span className="settings-choice-title">
                  <span style={{ display: "inline-flex", alignItems: "center", gap: "0.4rem" }}>
                    {tabOpt.id === "reader" && <FileSpreadsheet size={15} />}
                    {tabOpt.id === "doe" && <Compass size={15} />}
                    {tabOpt.label}
                  </span>
                  {selected && <Check size={16} color="var(--accent-primary)" />}
                </span>
                <span className="settings-choice-sub">{tabOpt.description}</span>
              </button>
            );
          })}
        </div>
      </section>

      {/* Card 5: Updates & Version */}
      <section className="card settings-card" aria-labelledby="settings-updates-title">
        <div className="card-header" style={{ marginBottom: 0 }}>
          <h3 id="settings-updates-title" className="card-title" style={{ fontSize: "1.1rem" }}>
            Updates &amp; Version
          </h3>
          <span
            className={`badge num ${
              updateInfo?.update_available
                ? "badge-amber"
                : updateInfo?.status === "offline"
                ? "badge-neutral"
                : "badge-green"
            }`}
          >
            {updateInfo?.update_available
              ? `v${updateInfo.latest_version} Available`
              : updateInfo?.status === "offline"
              ? "Offline"
              : `Up to Date (v${updateInfo?.current_version ?? APP_VERSION})`}
          </span>
        </div>

        <p className="settings-card-desc">
          Tenths updates itself from GitHub Releases while keeping all your imported <code>.ibt</code> laps, setups,
          and Tech Limits safely untouched.
        </p>

        <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "0.55rem" }}>
          {onCheckUpdates && (
            <button
              type="button"
              className="btn btn-sm"
              disabled={checkingUpdate}
              onClick={onCheckUpdates}
            >
              <RefreshCw size={13} className={checkingUpdate ? "spin" : undefined} />{" "}
              {checkingUpdate ? "Checking GitHub..." : "Check for Updates"}
            </button>
          )}

          {updateInfo?.update_available && onDownloadAndInstall && (
            <button
              type="button"
              className="btn btn-sm btn-primary"
              disabled={
                updateStatus?.state === "downloading" ||
                updateStatus?.state === "verifying" ||
                updateStatus?.state === "installing"
              }
              onClick={onDownloadAndInstall}
            >
              <Download size={13} />{" "}
              {updateStatus?.state === "downloading"
                ? `Downloading ${updateStatus.progress_pct.toFixed(0)}%...`
                : updateStatus?.state === "verifying"
                ? "Verifying SHA-256..."
                : updateStatus?.state === "installing"
                ? "Installing & Restarting..."
                : `Download & Install v${updateInfo.latest_version}`}
            </button>
          )}

          <a
            className="btn btn-sm"
            href={updateInfo?.release_url || "https://github.com/philliphenry215-eng/Tenths/releases"}
            target="_blank"
            rel="noreferrer"
          >
            <ExternalLink size={13} /> View Releases
          </a>
        </div>

        {(updateStatus?.state === "downloading" || updateStatus?.state === "verifying") && (
          <div className="update-progress-track" style={{ marginTop: "0.55rem" }}>
            <div
              className="update-progress-fill"
              style={{ width: `${Math.max(4, updateStatus.progress_pct)}%` }}
            />
          </div>
        )}

        {updateStatus?.state === "error" && updateStatus.error && (
          <div className="alert-box alert-red" style={{ marginTop: "0.55rem", marginBottom: 0 }}>
            {updateStatus.error}
          </div>
        )}

        {updateInfo?.update_available && updateInfo.release_notes && (
          <pre className="update-notes-box" style={{ marginTop: "0.55rem" }}>
            {updateInfo.release_notes}
          </pre>
        )}
      </section>
    </div>
  );
}
