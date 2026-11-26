import { FolderOpen, Upload, CheckCircle2, FilePlus2, X } from "lucide-react";
import { useState, type DragEvent } from "react";
import type { LocalIbtFile } from "../types/api";

interface SessionImportPanelProps {
  localFiles: LocalIbtFile[];
  watchedFolders?: string[];
  autoWatch?: boolean;
  onToggleAutoWatch?: (enabled: boolean) => void;
  busy: boolean;
  onImportPath: (filePath: string) => Promise<void>;
  onUploadFile: (file: File) => Promise<void>;
  onClose?: () => void;
}

export function SessionImportPanel({
  localFiles,
  watchedFolders = [],
  autoWatch = true,
  onToggleAutoWatch,
  busy,
  onImportPath,
  onUploadFile,
  onClose,
}: SessionImportPanelProps) {
  const [manualPath, setManualPath] = useState("");
  const [dragging, setDragging] = useState(false);

  const visibleFiles = localFiles.slice(0, 20);
  const hiddenCount = Math.max(0, localFiles.length - visibleFiles.length);

  const handleDrop = async (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragging(false);
    const file = e.dataTransfer.files?.[0];
    if (file) {
      await onUploadFile(file);
    }
  };

  return (
    <section className="import-drawer no-print" aria-label="Load iRacing .ibt telemetry">
      <div className="card-header">
        <div>
          <h2 className="card-title">
            <FolderOpen size={17} /> Load iRacing <code>.ibt</code> Telemetry File
          </h2>
          {watchedFolders.length > 0 && (
            <div style={{ fontSize: "0.75rem", color: "var(--text-muted)", marginTop: "0.2rem" }}>
              Watching {watchedFolders.length} folder(s):{" "}
              <span className="num">{watchedFolders.join(" • ")}</span>
            </div>
          )}
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: "0.65rem", flexWrap: "wrap" }}>
          {onToggleAutoWatch && (
            <label
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: "0.4rem",
                fontSize: "0.78rem",
                color: "var(--text-primary)",
                background: "var(--bg-inset)",
                border: "1px solid var(--border-subtle)",
                borderRadius: "8px",
                padding: "0.3rem 0.6rem",
                cursor: "pointer",
              }}
            >
              <input
                type="checkbox"
                checked={autoWatch}
                onChange={(e) => onToggleAutoWatch(e.target.checked)}
              />
              Auto-load new stints when you exit iRacing
            </label>
          )}
          {onClose && (
            <button type="button" className="btn btn-ghost btn-sm" onClick={onClose} aria-label="Close import panel">
              <X size={15} /> Close
            </button>
          )}
        </div>
      </div>

      <div className="import-grid">
        <div>
          <div className="kpi-label">Recent Recordings (Newest First)</div>
          {visibleFiles.length === 0 ? (
            <p style={{ fontSize: "0.82rem", color: "var(--text-muted)", marginTop: "0.45rem" }}>
              Drop <code>.ibt</code> files into <code>Telemetry Files</code> or save laps in iRacing to see them here with 1 click.
            </p>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: "0.45rem", marginTop: "0.45rem" }}>
              {visibleFiles.map((lf) => (
                <div
                  key={lf.file_path}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: "0.5rem",
                    background: "var(--bg-inset)",
                    border: "1px solid var(--border-subtle)",
                    borderRadius: "8px",
                    padding: "0.45rem 0.65rem",
                    fontSize: "0.8rem",
                  }}
                >
                  <div style={{ minWidth: 0 }}>
                    <div style={{ fontWeight: 600, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {lf.file_name}
                    </div>
                    <div style={{ color: "var(--text-soft)", fontSize: "0.73rem" }}>
                      <span className="num">{lf.size_mb.toFixed(1)} MB</span>
                      {lf.source_folder ? ` • ${lf.source_folder}` : ""}
                      {lf.is_ready === false
                        ? " • Writing from iRacing..."
                        : lf.already_imported
                        ? " • Already loaded"
                        : " • Ready to import"}
                    </div>
                  </div>
                  <button
                    type="button"
                    className={`btn btn-sm ${lf.already_imported ? "btn-ghost" : "btn-primary"}`}
                    disabled={busy || lf.is_ready === false}
                    onClick={() => void onImportPath(lf.file_path)}
                  >
                    {lf.already_imported ? (
                      <>
                        <CheckCircle2 size={14} /> Open
                      </>
                    ) : (
                      <>
                        <FilePlus2 size={14} /> Load
                      </>
                    )}
                  </button>
                </div>
              ))}
              {hiddenCount > 0 && (
                <div style={{ fontSize: "0.74rem", color: "var(--text-muted)", paddingTop: "0.15rem" }}>
                  +{hiddenCount} older recording(s) omitted — drag &amp; drop or paste path to load older stints.
                </div>
              )}
            </div>
          )}
        </div>

        <div>
          <div className="kpi-label">Upload from Documents\iRacing\telemetry\</div>
          <div
            className={`dropzone ${dragging ? "dragging" : ""}`}
            style={{ marginTop: "0.45rem" }}
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => void handleDrop(e)}
          >
            <Upload size={20} style={{ color: "var(--accent)", marginBottom: "0.25rem" }} />
            <div style={{ fontSize: "0.83rem", fontWeight: 600 }}>
              Drag &amp; drop an <code>.ibt</code> file here
            </div>
            <div style={{ fontSize: "0.74rem", color: "var(--text-muted)", margin: "0.2rem 0 0.55rem" }}>
              Your baseline garage setup &amp; 60Hz telemetry are read automatically
            </div>
            <label className="btn btn-sm" style={{ display: "inline-flex" }}>
              Browse Computer
              <input
                type="file"
                accept=".ibt"
                hidden
                disabled={busy}
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) void onUploadFile(f);
                  e.target.value = "";
                }}
              />
            </label>
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (manualPath.trim()) {
                void onImportPath(manualPath.trim());
              }
            }}
            style={{ display: "flex", gap: "0.45rem", marginTop: "0.6rem" }}
          >
            <input
              type="text"
              className="select-pill"
              style={{ flex: 1, minWidth: 0 }}
              placeholder="Or paste Windows path (C:\Users\...\lap.ibt)"
              value={manualPath}
              onChange={(e) => setManualPath(e.target.value)}
            />
            <button type="submit" className="btn btn-sm" disabled={busy || !manualPath.trim()}>
              Import
            </button>
          </form>
        </div>
      </div>
    </section>
  );
}
