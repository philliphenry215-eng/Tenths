import { Calculator, SlidersHorizontal, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import type { IbtChannelMeta, IbtLayoutPanel, MultiOverlayLapEntry } from "../types/api";
import { convertIbtChannelForDisplay, formatChannelValue, type UnitSystem } from "../utils/units";

interface ChannelsDrawerProps {
  open: boolean;
  onClose: () => void;
  catalog: IbtChannelMeta[];
  panels: IbtLayoutPanel[];
  chosenChannels: string[];
  targetPanelIdx: number | null;
  refLap: MultiOverlayLapEntry | null;
  cursorIdx: number | null;
  units: UnitSystem;
  onToggleChannel: (channelName: string) => void;
  onOpenMathModal: () => void;
}

export function ChannelsDrawer({
  open,
  onClose,
  catalog,
  panels,
  chosenChannels,
  targetPanelIdx,
  refLap,
  cursorIdx,
  units,
  onToggleChannel,
  onOpenMathModal,
}: ChannelsDrawerProps) {
  const [search, setSearch] = useState<string>("");

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  const groupedCatalog = useMemo(() => {
    const q = search.trim().toLowerCase();
    const map = new Map<string, IbtChannelMeta[]>();
    for (const ch of catalog) {
      if (q && !ch.name.toLowerCase().includes(q) && !ch.desc.toLowerCase().includes(q)) {
        continue;
      }
      const list = map.get(ch.category) ?? [];
      list.push(ch);
      map.set(ch.category, list);
    }
    return Array.from(map.entries());
  }, [catalog, search]);

  const liveReadoutByChannel = useMemo(() => {
    const out = new Map<string, string>();
    if (!refLap || cursorIdx == null) return out;
    for (const chName of chosenChannels) {
      const s = refLap.channels[chName];
      if (!s || cursorIdx >= s.values.length) continue;
      const disp = convertIbtChannelForDisplay(s.name, s.unit, [s.values[cursorIdx]], units);
      out.set(chName, formatChannelValue(disp.values[0], disp.unit));
    }
    return out;
  }, [refLap, cursorIdx, chosenChannels, units]);

  if (!open) return null;

  return (
    <div
      className="drawer-backdrop"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <aside className="drawer-panel channels-drawer" aria-label="Telemetry Channels Picker">
        <div className="drawer-head">
          <div>
            <h2 className="card-title" style={{ fontSize: "1rem", margin: 0 }}>
              <SlidersHorizontal size={16} /> Channels &amp; Math ({catalog.length})
            </h2>
            <p style={{ margin: "2px 0 0", fontSize: "0.74rem", color: "var(--text-muted)" }}>
              {chosenChannels.length}/16 active
              {targetPanelIdx != null && panels[targetPanelIdx]
                ? ` • Clicking adds to Strip #${targetPanelIdx + 1}`
                : " • Click any channel to add or remove it"}
            </p>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: "0.45rem" }}>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => {
                onClose();
                onOpenMathModal();
              }}
            >
              <Calculator size={13} /> Math &amp; Watch
            </button>
            <button type="button" className="ibt-icon-btn" onClick={onClose} aria-label="Close channels drawer">
              <X size={16} />
            </button>
          </div>
        </div>

        <div style={{ padding: "12px 16px 8px", borderBottom: "1px solid var(--border-divider)" }}>
          <input
            type="search"
            className="ibt-search-input"
            style={{ marginBottom: 0 }}
            placeholder={`Search ${catalog.length} channels or descriptions...`}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            autoFocus
          />
        </div>

        <div className="drawer-body scroller">
          {groupedCatalog.length === 0 ? (
            <div style={{ color: "var(--text-muted)", fontSize: "0.82rem" }}>
              No channels matched &ldquo;{search}&rdquo;.
            </div>
          ) : (
            groupedCatalog.map(([category, items]) => (
              <div key={category} style={{ marginBottom: "0.9rem" }}>
                <div className="kpi-label" style={{ marginBottom: "0.3rem", fontSize: "0.7rem" }}>
                  {category} ({items.length})
                </div>
                <div className="channels-drawer-grid">
                  {items.map((ch) => {
                    const isSel = chosenChannels.includes(ch.name);
                    const liveVal = liveReadoutByChannel.get(ch.name);
                    return (
                      <button
                        key={ch.name}
                        type="button"
                        className={`ibt-channel-chip ${isSel ? "selected" : ""}`}
                        title={ch.desc}
                        onClick={() => onToggleChannel(ch.name)}
                      >
                        <span className="mono" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                          {ch.name}
                        </span>
                        <span className="num" style={{ fontSize: "0.7rem", color: isSel ? "var(--accent-primary)" : "var(--text-soft)", flexShrink: 0 }}>
                          {liveVal ?? ch.unit}
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>
            ))
          )}
        </div>
      </aside>
    </div>
  );
}
