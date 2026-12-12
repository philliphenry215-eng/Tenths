import type {
  IbtLayoutMode,
  IbtLayoutPanel,
  IbtLayoutScopeType,
  IbtPreset,
} from "../types/api";

export const MAX_PANELS = 8;
export const MAX_CHANNELS_PER_PANEL = 6;
export const MAX_TOTAL_CHANNELS = 16;

function makePanelId(prefix = "strip"): string {
  return `${prefix}-${Math.random().toString(36).slice(2, 8)}`;
}

export function flattenPanelChannels(panels: IbtLayoutPanel[]): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const p of panels) {
    for (const ch of p.channels) {
      if (!seen.has(ch)) {
        seen.add(ch);
        out.push(ch);
      }
    }
  }
  return out.slice(0, MAX_TOTAL_CHANNELS);
}

export function autoPanelTitle(panel: IbtLayoutPanel): string {
  if (panel.title && panel.title.trim()) return panel.title.trim();
  if (panel.channels.length === 0) return "Empty Strip";
  if (panel.channels.length <= 2) return panel.channels.join(" + ");
  return `${panel.channels.slice(0, 2).join(" + ")} +${panel.channels.length - 2}`;
}

export function normalizePanels(panels: IbtLayoutPanel[]): IbtLayoutPanel[] {
  const usedGlobal = new Set<string>();
  const next: IbtLayoutPanel[] = [];
  for (const raw of panels) {
    if (next.length >= MAX_PANELS) break;
    const panelSeen = new Set<string>();
    const channels: string[] = [];
    for (const c of raw.channels) {
      const ch = c.trim();
      if (!ch || panelSeen.has(ch)) continue;
      if (!usedGlobal.has(ch) && usedGlobal.size >= MAX_TOTAL_CHANNELS) continue;
      panelSeen.add(ch);
      usedGlobal.add(ch);
      channels.push(ch);
      if (channels.length >= MAX_CHANNELS_PER_PANEL) break;
    }
    if (channels.length === 0) continue;
    next.push({
      id: raw.id || makePanelId(),
      title: raw.title ?? null,
      channels,
    });
  }
  return next;
}

export function reorderPanels(
  panels: IbtLayoutPanel[],
  fromIndex: number,
  toIndex: number
): IbtLayoutPanel[] {
  if (
    fromIndex < 0 ||
    fromIndex >= panels.length ||
    toIndex < 0 ||
    toIndex >= panels.length ||
    fromIndex === toIndex
  ) {
    return panels;
  }
  const copy = [...panels];
  const [moved] = copy.splice(fromIndex, 1);
  copy.splice(toIndex, 0, moved);
  return copy;
}

export function moveChannelToPanel(
  panels: IbtLayoutPanel[],
  fromPanelIdx: number,
  channelName: string,
  toPanelIdx: number
): IbtLayoutPanel[] {
  if (fromPanelIdx === toPanelIdx) return panels;
  if (!panels[fromPanelIdx] || !panels[toPanelIdx]) return panels;
  if (panels[toPanelIdx].channels.includes(channelName)) return panels;
  if (panels[toPanelIdx].channels.length >= MAX_CHANNELS_PER_PANEL) return panels;

  const updated = panels.map((p, idx) => {
    if (idx === fromPanelIdx) {
      return { ...p, title: null, channels: p.channels.filter((c) => c !== channelName) };
    }
    if (idx === toPanelIdx) {
      return { ...p, title: null, channels: [...p.channels, channelName] };
    }
    return p;
  });
  return normalizePanels(updated);
}

export function splitChannelToNewPanel(
  panels: IbtLayoutPanel[],
  fromPanelIdx: number,
  channelName: string
): IbtLayoutPanel[] {
  const source = panels[fromPanelIdx];
  if (!source || source.channels.length <= 1 || panels.length >= MAX_PANELS) {
    return panels;
  }
  const copy: IbtLayoutPanel[] = [];
  panels.forEach((p, idx) => {
    if (idx === fromPanelIdx) {
      copy.push({
        ...p,
        title: null,
        channels: p.channels.filter((c) => c !== channelName),
      });
      copy.push({
        id: makePanelId(),
        title: null,
        channels: [channelName],
      });
    } else {
      copy.push(p);
    }
  });
  return normalizePanels(copy);
}

export function mergeChannelIntoAdjacentPanel(
  panels: IbtLayoutPanel[],
  fromPanelIdx: number,
  channelName: string,
  direction: "up" | "down"
): IbtLayoutPanel[] {
  const targetIdx = direction === "up" ? fromPanelIdx - 1 : fromPanelIdx + 1;
  return moveChannelToPanel(panels, fromPanelIdx, channelName, targetIdx);
}

export function addChannelToPanels(
  panels: IbtLayoutPanel[],
  channelName: string,
  targetPanelIdx: number | null
): IbtLayoutPanel[] {
  const unique = new Set(flattenPanelChannels(panels));
  if (!unique.has(channelName) && unique.size >= MAX_TOTAL_CHANNELS) {
    return panels;
  }

  if (targetPanelIdx != null && panels[targetPanelIdx]) {
    const target = panels[targetPanelIdx];
    if (target.channels.includes(channelName)) return panels;
    if (target.channels.length < MAX_CHANNELS_PER_PANEL) {
      return panels.map((p, idx) =>
        idx === targetPanelIdx
          ? { ...p, title: null, channels: [...p.channels, channelName] }
          : p
      );
    }
  }

  if (panels.length < MAX_PANELS) {
    return [
      ...panels,
      {
        id: makePanelId(),
        title: null,
        channels: [channelName],
      },
    ];
  }

  // At max panels: append into last panel that has room
  const fallbackIdx = panels.findIndex(
    (p) => !p.channels.includes(channelName) && p.channels.length < MAX_CHANNELS_PER_PANEL
  );
  if (fallbackIdx >= 0) {
    return panels.map((p, idx) =>
      idx === fallbackIdx
        ? { ...p, title: null, channels: [...p.channels, channelName] }
        : p
    );
  }
  return panels;
}

export function removeChannelFromPanels(
  panels: IbtLayoutPanel[],
  panelIdx: number,
  channelName: string
): IbtLayoutPanel[] {
  const totalInstances = panels.reduce(
    (acc, p) => acc + p.channels.filter((c) => c === channelName).length,
    0
  );
  const totalUnique = flattenPanelChannels(panels).length;
  if (totalUnique <= 1 && totalInstances <= 1) {
    return panels;
  }
  const next = panels.map((p, idx) =>
    idx === panelIdx
      ? { ...p, title: null, channels: p.channels.filter((c) => c !== channelName) }
      : p
  );
  return normalizePanels(next);
}

export function removeChannelEverywhere(
  panels: IbtLayoutPanel[],
  channelName: string
): IbtLayoutPanel[] {
  const totalUnique = flattenPanelChannels(panels).length;
  if (totalUnique <= 1) return panels;
  const next = panels.map((p) => ({
    ...p,
    title: p.channels.includes(channelName) ? null : p.title,
    channels: p.channels.filter((c) => c !== channelName),
  }));
  const normalized = normalizePanels(next);
  return normalized.length > 0 ? normalized : panels;
}

export function defaultPanelsForMode(
  mode: IbtLayoutMode,
  presets: IbtPreset[]
): IbtLayoutPanel[] {
  if (mode === "channels") {
    const first = presets[0];
    if (first?.panels && first.panels.length > 0) {
      return first.panels.map((p, idx) => ({
        id: p.id || `preset-${idx + 1}`,
        title: p.title ?? null,
        channels: [...p.channels],
      }));
    }
    return [
      { id: "speed", title: "Speed", channels: ["Speed"] },
      { id: "pedals", title: "Throttle & Brake", channels: ["Throttle", "Brake"] },
      { id: "steer", title: "Steering", channels: ["SteeringWheelAngle"] },
    ];
  }
  return [
    { id: "speed", title: "Speed", channels: ["Speed"] },
    { id: "pedals", title: "Throttle & Brake", channels: ["Throttle", "Brake"] },
  ];
}

export function panelsEqual(a: IbtLayoutPanel[], b: IbtLayoutPanel[]): boolean {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) {
    if (a[i].channels.length !== b[i].channels.length) return false;
    for (let j = 0; j < a[i].channels.length; j++) {
      if (a[i].channels[j] !== b[i].channels[j]) return false;
    }
  }
  return true;
}

export function scopeBadgeLabel(
  scopeType: IbtLayoutScopeType,
  scopeValue: string,
  carGroupLabel?: string,
  carName?: string
): string {
  if (scopeType === "default") return "All Cars";
  if (scopeType === "car_group") return carGroupLabel || scopeValue || "Car Group";
  return carName || scopeValue || "This Car";
}
