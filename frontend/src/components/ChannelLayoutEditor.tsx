import {
  ArrowDown,
  ArrowUp,
  ArrowUpRight,
  BookmarkPlus,
  Check,
  GripVertical,
  Layers,
  Pencil,
  Plus,
  RotateCcw,
  Save,
  Trash2,
  X,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
} from "react";
import type {
  IbtLayoutMode,
  IbtLayoutPanel,
  IbtLayoutScopeType,
  IbtPreset,
  IbtSavedLayout,
} from "../types/api";
import {
  MAX_CHANNELS_PER_PANEL,
  MAX_PANELS,
  autoPanelTitle,
  flattenPanelChannels,
  mergeChannelIntoAdjacentPanel,
  moveChannelToPanel,
  removeChannelFromPanels,
  reorderPanels,
  scopeBadgeLabel,
  splitChannelToNewPanel,
} from "../utils/ibtLayouts";

interface ChannelLayoutEditorProps {
  mode: IbtLayoutMode;
  panels: IbtLayoutPanel[];
  onChangePanels: (next: IbtLayoutPanel[]) => void;
  presets: IbtPreset[];
  savedLayouts: IbtSavedLayout[];
  activeLayoutId: number | null;
  onSelectPreset: (preset: IbtPreset) => void;
  onSelectSavedLayout: (layout: IbtSavedLayout) => void;
  onSaveNewLayout: (payload: {
    name: string;
    scopeType: IbtLayoutScopeType;
    scopeValue: string;
    isDefaultForScope: boolean;
  }) => Promise<void>;
  onUpdateSavedLayout: (
    layoutId: number,
    payload: {
      name?: string;
      scopeType?: IbtLayoutScopeType;
      scopeValue?: string;
      panels?: IbtLayoutPanel[];
      isDefaultForScope?: boolean;
    }
  ) => Promise<void>;
  onDeleteSavedLayout: (layoutId: number) => Promise<void>;
  stickScopeType: IbtLayoutScopeType;
  onChangeStickScopeType: (scopeType: IbtLayoutScopeType) => void;
  stickySourceScopeType: IbtLayoutScopeType | null;
  onClearScopeOverride: () => Promise<void>;
  saveStatus: "idle" | "saving" | "saved" | "error";
  carPath: string;
  carName: string;
  carGroup: string;
  carGroupLabel: string;
  availableChannelNames: Set<string>;
  targetPanelIndex: number | null;
  onChangeTargetPanelIndex: (idx: number | null) => void;
  palette: string[];
}

interface ActiveStripDrag {
  pointerId: number;
  fromIndex: number;
  startY: number;
  startScrollTop: number;
  dropIndex: number;
  handleEl: HTMLElement;
}

interface ActivePillDrag {
  pointerId: number;
  fromPanelIdx: number;
  channelName: string;
  startX: number;
  startY: number;
  currentX: number;
  currentY: number;
  hoverPanelIdx: number | null;
  hoverNewStrip: boolean;
  handleEl: HTMLElement;
}

export function ChannelLayoutEditor({
  mode,
  panels,
  onChangePanels,
  presets,
  savedLayouts,
  activeLayoutId,
  onSelectPreset,
  onSelectSavedLayout,
  onSaveNewLayout,
  onUpdateSavedLayout,
  onDeleteSavedLayout,
  stickScopeType,
  onChangeStickScopeType,
  stickySourceScopeType,
  onClearScopeOverride,
  saveStatus,
  carPath,
  carName,
  carGroup,
  carGroupLabel,
  availableChannelNames,
  targetPanelIndex,
  onChangeTargetPanelIndex,
  palette,
}: ChannelLayoutEditorProps) {
  const listRef = useRef<HTMLDivElement | null>(null);
  const rowRefs = useRef<Map<string, HTMLDivElement>>(new Map());
  const prevRectsRef = useRef<Map<string, DOMRect> | null>(null);
  const lastMovedIdRef = useRef<string | null>(null);
  const announcementTimerRef = useRef<number | null>(null);

  const [announcement, setAnnouncement] = useState<string>("");
  const [stripDrag, setStripDrag] = useState<ActiveStripDrag | null>(null);
  const [stripDragOffsetY, setStripDragOffsetY] = useState<number>(0);
  const [pillDrag, setPillDrag] = useState<ActivePillDrag | null>(null);

  // Dialog state
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const dialogTitleId = useId();
  const [dialogMode, setDialogMode] = useState<"create" | "edit">("create");
  const [editingLayoutId, setEditingLayoutId] = useState<number | null>(null);
  const [formName, setFormName] = useState<string>("");
  const [formScopeType, setFormScopeType] = useState<IbtLayoutScopeType>("default");
  const [formIsDefault, setFormIsDefault] = useState<boolean>(false);
  const [formBusy, setFormBusy] = useState<boolean>(false);
  const [formError, setFormError] = useState<string | null>(null);

  const flatChannels = useMemo(() => flattenPanelChannels(panels), [panels]);
  const activeSaved = useMemo(
    () => savedLayouts.find((l) => l.id === activeLayoutId) ?? null,
    [savedLayouts, activeLayoutId]
  );

  const channelColorMap = useMemo(() => {
    const map = new Map<string, string>();
    let idx = 0;
    for (const p of panels) {
      for (const ch of p.channels) {
        if (!map.has(ch)) {
          map.set(ch, palette[idx % palette.length]);
          idx++;
        }
      }
    }
    return map;
  }, [panels, palette]);

  const announce = useCallback((msg: string) => {
    if (announcementTimerRef.current != null) {
      window.clearTimeout(announcementTimerRef.current);
    }
    setAnnouncement("");
    announcementTimerRef.current = window.setTimeout(() => {
      setAnnouncement(msg);
    }, 60);
  }, []);

  useEffect(() => {
    return () => {
      if (announcementTimerRef.current != null) {
        window.clearTimeout(announcementTimerRef.current);
      }
      document.documentElement.classList.remove("tenths-dragging");
    };
  }, []);

  // FLIP animation after panel reorder commits
  useLayoutEffect(() => {
    const prevRects = prevRectsRef.current;
    if (!prevRects) return;
    prevRectsRef.current = null;

    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const movedId = lastMovedIdRef.current;
    lastMovedIdRef.current = null;

    if (movedId) {
      const movedEl = rowRefs.current.get(movedId);
      movedEl?.scrollIntoView({ block: "nearest", inline: "nearest" });
    }

    if (reducedMotion) return;

    rowRefs.current.forEach((el, id) => {
      const prev = prevRects.get(id);
      if (!prev) return;
      el.getAnimations().forEach((a) => a.finish());
      const next = el.getBoundingClientRect();
      const dx = prev.left - next.left;
      const dy = prev.top - next.top;
      if (Math.abs(dx) < 0.5 && Math.abs(dy) < 0.5) return;
      el.animate(
        [{ transform: `translate(${dx}px, ${dy}px)` }, { transform: "translate(0, 0)" }],
        { duration: 170, easing: "cubic-bezier(0.2, 0.8, 0.2, 1)" }
      );
    });
  }, [panels]);

  const captureRowRects = useCallback(() => {
    const map = new Map<string, DOMRect>();
    rowRefs.current.forEach((el, id) => {
      el.getAnimations().forEach((a) => a.finish());
      map.set(id, el.getBoundingClientRect());
    });
    prevRectsRef.current = map;
  }, []);

  const updateDropMarker = useCallback(
    (fromIdx: number, dropIdx: number) => {
      const listEl = listRef.current;
      if (!listEl) return;
      if (dropIdx === fromIdx || dropIdx === fromIdx + 1) {
        listEl.removeAttribute("data-drop");
        listEl.style.removeProperty("--drop-x");
        listEl.style.removeProperty("--drop-y");
        listEl.style.removeProperty("--drop-w");
        listEl.style.removeProperty("--drop-h");
        return;
      }
      const rows = panels
        .map((p) => rowRefs.current.get(p.id))
        .filter((el): el is HTMLDivElement => Boolean(el));
      if (rows.length === 0) return;

      let markerY = 0;
      let refRect = rows[0].getBoundingClientRect();
      if (dropIdx === 0) {
        refRect = rows[0].getBoundingClientRect();
        markerY = refRect.top - 4;
      } else if (dropIdx >= rows.length) {
        refRect = rows[rows.length - 1].getBoundingClientRect();
        markerY = refRect.bottom + 4;
      } else {
        const prevR = rows[dropIdx - 1].getBoundingClientRect();
        const nextR = rows[dropIdx].getBoundingClientRect();
        refRect = nextR;
        markerY = (prevR.bottom + nextR.top) / 2;
      }
      listEl.setAttribute("data-drop", "1");
      listEl.style.setProperty("--drop-x", `${refRect.left}px`);
      listEl.style.setProperty("--drop-y", `${markerY}px`);
      listEl.style.setProperty("--drop-w", `${refRect.width}px`);
      listEl.style.setProperty("--drop-h", "2px");
    },
    [panels]
  );

  const clearDropMarker = useCallback(() => {
    const listEl = listRef.current;
    if (!listEl) return;
    listEl.removeAttribute("data-drop");
    listEl.style.removeProperty("--drop-x");
    listEl.style.removeProperty("--drop-y");
    listEl.style.removeProperty("--drop-w");
    listEl.style.removeProperty("--drop-h");
  }, []);

  const computeDropIndex = useCallback(
    (clientY: number): number => {
      const listEl = listRef.current;
      if (!listEl) return 0;
      const listRect = listEl.getBoundingClientRect();
      const pointerYInList =
        Math.max(listRect.top, Math.min(listRect.bottom, clientY)) -
        listRect.top -
        listEl.clientTop +
        listEl.scrollTop;

      for (let i = 0; i < panels.length; i++) {
        const row = rowRefs.current.get(panels[i].id);
        if (!row) continue;
        const mid = row.offsetTop + row.offsetHeight / 2;
        if (pointerYInList < mid) return i;
      }
      return panels.length;
    },
    [panels]
  );

  // Strip drag lifecycle
  useEffect(() => {
    if (!stripDrag) return;
    document.documentElement.classList.add("tenths-dragging");

    const finishDrag = (commit: boolean, finalDropIdx?: number) => {
      document.documentElement.classList.remove("tenths-dragging");
      clearDropMarker();
      setStripDragOffsetY(0);
      const dragInfo = stripDrag;
      setStripDrag(null);
      try {
        if (dragInfo.handleEl.hasPointerCapture(dragInfo.pointerId)) {
          dragInfo.handleEl.releasePointerCapture(dragInfo.pointerId);
        }
      } catch {
        // ignore release error
      }

      if (!commit) {
        announce("Reorder cancelled.");
        return;
      }
      const rawDrop = finalDropIdx ?? dragInfo.dropIndex;
      const targetIdx = rawDrop > dragInfo.fromIndex ? rawDrop - 1 : rawDrop;
      if (targetIdx !== dragInfo.fromIndex && targetIdx >= 0 && targetIdx < panels.length) {
        captureRowRects();
        lastMovedIdRef.current = panels[dragInfo.fromIndex]?.id ?? null;
        const movedTitle = autoPanelTitle(panels[dragInfo.fromIndex]);
        onChangePanels(reorderPanels(panels, dragInfo.fromIndex, targetIdx));
        announce(`Moved ${movedTitle} to strip ${targetIdx + 1} of ${panels.length}.`);
      }
    };

    const onPointerMove = (e: PointerEvent) => {
      if (e.pointerId !== stripDrag.pointerId) return;
      const listEl = listRef.current;
      const scrollDelta = listEl ? listEl.scrollTop - stripDrag.startScrollTop : 0;
      setStripDragOffsetY(e.clientY - stripDrag.startY + scrollDelta);
      const nextDrop = computeDropIndex(e.clientY);
      setStripDrag((prev) => (prev ? { ...prev, dropIndex: nextDrop } : prev));
      updateDropMarker(stripDrag.fromIndex, nextDrop);
    };

    const onPointerUp = (e: PointerEvent) => {
      if (e.pointerId !== stripDrag.pointerId) return;
      const nextDrop = computeDropIndex(e.clientY);
      finishDrag(true, nextDrop);
    };

    const onPointerCancel = (e: PointerEvent) => {
      if (e.pointerId !== stripDrag.pointerId) return;
      finishDrag(false);
    };

    const onLostCapture = (e: Event) => {
      const pe = e as PointerEvent;
      if (pe.pointerId != null && pe.pointerId !== stripDrag.pointerId) return;
      finishDrag(false);
    };

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        finishDrag(false);
      }
    };

    const handleEl = stripDrag.handleEl;
    document.addEventListener("pointermove", onPointerMove);
    document.addEventListener("pointerup", onPointerUp);
    document.addEventListener("pointercancel", onPointerCancel);
    document.addEventListener("keydown", onKeyDown);
    handleEl.addEventListener("lostpointercapture", onLostCapture);
    return () => {
      document.removeEventListener("pointermove", onPointerMove);
      document.removeEventListener("pointerup", onPointerUp);
      document.removeEventListener("pointercancel", onPointerCancel);
      document.removeEventListener("keydown", onKeyDown);
      handleEl.removeEventListener("lostpointercapture", onLostCapture);
      document.documentElement.classList.remove("tenths-dragging");
      clearDropMarker();
    };
  }, [
    stripDrag,
    panels,
    computeDropIndex,
    updateDropMarker,
    clearDropMarker,
    captureRowRects,
    onChangePanels,
    announce,
  ]);

  // Channel pill cross-strip drag lifecycle
  useEffect(() => {
    if (!pillDrag) return;
    document.documentElement.classList.add("tenths-dragging");

    const hitTestTarget = (
      x: number,
      y: number
    ): { hoverPanelIdx: number | null; hoverNewStrip: boolean } => {
      const el = document.elementFromPoint(x, y);
      if (!el) return { hoverPanelIdx: null, hoverNewStrip: false };
      const newZone = el.closest("[data-strip-new]");
      if (newZone) {
        return { hoverPanelIdx: null, hoverNewStrip: true };
      }
      const rowZone = el.closest("[data-strip-drop-idx]");
      if (rowZone) {
        const idxAttr = rowZone.getAttribute("data-strip-drop-idx");
        const parsed = idxAttr != null ? Number(idxAttr) : NaN;
        if (Number.isInteger(parsed)) {
          return { hoverPanelIdx: parsed, hoverNewStrip: false };
        }
      }
      return { hoverPanelIdx: null, hoverNewStrip: false };
    };

    const finishPillDrag = (commit: boolean, x: number, y: number) => {
      document.documentElement.classList.remove("tenths-dragging");
      const dragInfo = pillDrag;
      setPillDrag(null);
      try {
        if (dragInfo.handleEl.hasPointerCapture(dragInfo.pointerId)) {
          dragInfo.handleEl.releasePointerCapture(dragInfo.pointerId);
        }
      } catch {
        // ignore
      }
      if (!commit) {
        announce("Channel move cancelled.");
        return;
      }
      const { hoverPanelIdx, hoverNewStrip } = hitTestTarget(x, y);
      if (hoverNewStrip && panels.length < MAX_PANELS) {
        const next = splitChannelToNewPanel(panels, dragInfo.fromPanelIdx, dragInfo.channelName);
        if (next !== panels) {
          onChangePanels(next);
          announce(`Split ${dragInfo.channelName} into its own strip.`);
        }
      } else if (hoverPanelIdx != null && hoverPanelIdx !== dragInfo.fromPanelIdx) {
        const next = moveChannelToPanel(
          panels,
          dragInfo.fromPanelIdx,
          dragInfo.channelName,
          hoverPanelIdx
        );
        if (next !== panels) {
          onChangePanels(next);
          announce(`Moved ${dragInfo.channelName} into strip ${hoverPanelIdx + 1}.`);
        }
      }
    };

    const onPointerMove = (e: PointerEvent) => {
      if (e.pointerId !== pillDrag.pointerId) return;
      const hit = hitTestTarget(e.clientX, e.clientY);
      setPillDrag((prev) =>
        prev
          ? {
              ...prev,
              currentX: e.clientX,
              currentY: e.clientY,
              hoverPanelIdx: hit.hoverPanelIdx,
              hoverNewStrip: hit.hoverNewStrip,
            }
          : prev
      );
    };

    const onPointerUp = (e: PointerEvent) => {
      if (e.pointerId !== pillDrag.pointerId) return;
      finishPillDrag(true, e.clientX, e.clientY);
    };

    const onPointerCancel = (e: PointerEvent) => {
      if (e.pointerId !== pillDrag.pointerId) return;
      finishPillDrag(false, e.clientX, e.clientY);
    };

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        finishPillDrag(false, pillDrag.currentX, pillDrag.currentY);
      }
    };

    const handleEl = pillDrag.handleEl;
    document.addEventListener("pointermove", onPointerMove);
    document.addEventListener("pointerup", onPointerUp);
    document.addEventListener("pointercancel", onPointerCancel);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointermove", onPointerMove);
      document.removeEventListener("pointerup", onPointerUp);
      document.removeEventListener("pointercancel", onPointerCancel);
      document.removeEventListener("keydown", onKeyDown);
      document.documentElement.classList.remove("tenths-dragging");
      try {
        if (handleEl.hasPointerCapture(pillDrag.pointerId)) {
          handleEl.releasePointerCapture(pillDrag.pointerId);
        }
      } catch {
        // ignore
      }
    };
  }, [pillDrag, panels, onChangePanels, announce]);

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

  const openSaveDialog = (kind: "create" | "edit", existing?: IbtSavedLayout) => {
    setFormError(null);
    if (kind === "edit" && existing) {
      setDialogMode("edit");
      setEditingLayoutId(existing.id);
      setFormName(existing.name);
      setFormScopeType(existing.scope_type);
      setFormIsDefault(existing.is_default_for_scope);
    } else {
      setDialogMode("create");
      setEditingLayoutId(null);
      setFormName("");
      setFormScopeType(stickScopeType);
      setFormIsDefault(false);
    }
    dialogRef.current?.showModal();
  };

  const defaultFallbackName =
    formScopeType === "default"
      ? "Default View"
      : formScopeType === "car_group"
      ? `${carGroupLabel} Default`
      : `${carName} Default`;
  const nameOptional = formScopeType === "default" || formIsDefault;

  const handleDialogSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = formName.trim();
    if (!trimmed && !nameOptional) {
      setFormError("Please enter a name for this view.");
      return;
    }
    const resolvedName = trimmed || defaultFallbackName;
    const resolvedDefault = formIsDefault || (!trimmed && formScopeType === "default");
    const scopeValue =
      formScopeType === "default" ? "" : formScopeType === "car_group" ? carGroup : carPath;

    setFormBusy(true);
    setFormError(null);
    try {
      if (dialogMode === "edit" && editingLayoutId != null) {
        await onUpdateSavedLayout(editingLayoutId, {
          name: resolvedName,
          scopeType: formScopeType,
          scopeValue,
          isDefaultForScope: resolvedDefault,
        });
      } else {
        await onSaveNewLayout({
          name: resolvedName,
          scopeType: formScopeType,
          scopeValue,
          isDefaultForScope: resolvedDefault,
        });
      }
      dialogRef.current?.close();
    } catch (err: unknown) {
      setFormError(err instanceof Error ? err.message : "Could not save view.");
    } finally {
      setFormBusy(false);
    }
  };

  const handleMoveStripButton = (
    idx: number,
    direction: "up" | "down",
    e: React.MouseEvent<HTMLButtonElement>
  ) => {
    const nextIdx = direction === "up" ? idx - 1 : idx + 1;
    if (nextIdx < 0 || nextIdx >= panels.length) return;
    const btn = e.currentTarget;
    captureRowRects();
    lastMovedIdRef.current = panels[idx].id;
    const movedTitle = autoPanelTitle(panels[idx]);
    onChangePanels(reorderPanels(panels, idx, nextIdx));
    announce(`Moved ${movedTitle} to strip ${nextIdx + 1} of ${panels.length}.`);
    requestAnimationFrame(() => {
      btn.focus({ preventScroll: true });
    });
  };

  const handleStartStripDrag = (
    idx: number,
    e: ReactPointerEvent<HTMLButtonElement>
  ) => {
    if (e.button !== 0 || panels.length < 2) return;
    e.preventDefault();
    const handleEl = e.currentTarget;
    handleEl.setPointerCapture(e.pointerId);
    setStripDragOffsetY(0);
    setStripDrag({
      pointerId: e.pointerId,
      fromIndex: idx,
      startY: e.clientY,
      startScrollTop: listRef.current?.scrollTop ?? 0,
      dropIndex: idx,
      handleEl,
    });
  };

  const handleStartPillDrag = (
    fromPanelIdx: number,
    channelName: string,
    e: ReactPointerEvent<HTMLSpanElement>
  ) => {
    if (e.button !== 0) return;
    e.preventDefault();
    const handleEl = e.currentTarget;
    handleEl.setPointerCapture(e.pointerId);
    setPillDrag({
      pointerId: e.pointerId,
      fromPanelIdx,
      channelName,
      startX: e.clientX,
      startY: e.clientY,
      currentX: e.clientX,
      currentY: e.clientY,
      hoverPanelIdx: null,
      hoverNewStrip: false,
      handleEl,
    });
  };

  const canAddNewStrip = panels.length < MAX_PANELS;

  return (
    <div className="ibt-layout-bar">
      {/* Row 1: Quick Presets + Saved Views + Stick Scope & Save actions */}
      <div className="ibt-layout-toolbar">
        <div className="ibt-layout-presets">
          {presets.length > 0 && (
            <div className="ibt-pill-row">
              <span className="kpi-label" style={{ marginRight: "4px" }}>
                Presets:
              </span>
              {presets.map((pr) => (
                <button
                  key={pr.id}
                  type="button"
                  className="btn btn-sm"
                  style={{ fontSize: "0.73rem", padding: "4px 8px" }}
                  onClick={() => onSelectPreset(pr)}
                >
                  {pr.label}
                </button>
              ))}
            </div>
          )}

          <div className="ibt-pill-row">
            <span className="kpi-label" style={{ marginRight: "4px" }}>
              My Views:
            </span>
            {savedLayouts.length === 0 ? (
              <span style={{ fontSize: "0.74rem", color: "var(--text-soft)" }}>
                None saved yet — arrange strips below &amp; click Save As
              </span>
            ) : (
              savedLayouts.map((layout) => {
                const isActive = layout.id === activeLayoutId;
                return (
                  <div
                    key={layout.id}
                    className={`ibt-saved-view-chip ${isActive ? "active" : ""}`}
                  >
                    <button
                      type="button"
                      className="ibt-saved-view-btn"
                      onClick={() => onSelectSavedLayout(layout)}
                      title={`Load "${layout.name}" (${scopeBadgeLabel(
                        layout.scope_type,
                        layout.scope_value,
                        carGroupLabel,
                        carName
                      )})`}
                    >
                      <span>{layout.name}</span>
                      <span className="ibt-scope-tag">
                        {scopeBadgeLabel(
                          layout.scope_type,
                          layout.scope_value,
                          carGroupLabel,
                          carName
                        )}
                      </span>
                    </button>
                    <button
                      type="button"
                      className="ibt-icon-btn"
                      aria-label={`Edit ${layout.name}`}
                      title="Edit view name or scope"
                      onClick={() => openSaveDialog("edit", layout)}
                    >
                      <Pencil size={11} />
                    </button>
                    <button
                      type="button"
                      className="ibt-icon-btn"
                      aria-label={`Delete ${layout.name}`}
                      title="Delete saved view"
                      onClick={() => void onDeleteSavedLayout(layout.id)}
                    >
                      <Trash2 size={11} />
                    </button>
                  </div>
                );
              })
            )}
          </div>
        </div>

        <div className="ibt-layout-actions">
          <label className="cmd-pill-select" style={{ padding: "3px 8px" }}>
            <span className="cmd-pill-select-label">Auto-stick to:</span>
            <select
              aria-label={`Auto-stick scope for ${mode}`}
              value={stickScopeType}
              onChange={(e) =>
                onChangeStickScopeType(e.target.value as IbtLayoutScopeType)
              }
            >
              <option value="default">Default (All Cars)</option>
              <option value="car_group">{carGroupLabel} (Group)</option>
              <option value="car">{carName} (This Car)</option>
            </select>
          </label>

          {stickySourceScopeType && stickySourceScopeType !== "default" && (
            <button
              type="button"
              className="btn btn-sm"
              style={{ fontSize: "0.73rem" }}
              title="Clear this car/group override and inherit the parent layout"
              onClick={() => void onClearScopeOverride()}
            >
              <RotateCcw size={12} /> Revert
            </button>
          )}

          {activeSaved && (
            <button
              type="button"
              className="btn btn-sm"
              style={{ fontSize: "0.73rem" }}
              onClick={() => void onUpdateSavedLayout(activeSaved.id, { panels })}
              title={`Overwrite "${activeSaved.name}" with current strips`}
            >
              <Save size={12} /> Update
            </button>
          )}

          <button
            type="button"
            className="btn btn-sm btn-primary"
            style={{ fontSize: "0.73rem" }}
            onClick={() => openSaveDialog("create")}
          >
            <BookmarkPlus size={12} /> Save As…
          </button>

          <span className="ibt-save-status" aria-live="polite">
            {saveStatus === "saving" && "Saving…"}
            {saveStatus === "saved" && (
              <>
                <Check size={12} /> Saved
              </>
            )}
            {saveStatus === "error" && "Save error"}
          </span>
        </div>
      </div>

      {/* Row 2: Interactive Graph Strips Organizer */}
      <div className="ibt-strip-header-row">
        <span className="kpi-label" style={{ display: "inline-flex", alignItems: "center", gap: "5px" }}>
          <Layers size={12} /> Graph Strips ({panels.length}/{MAX_PANELS} strips • {flatChannels.length}/16 channels)
        </span>
        <span style={{ fontSize: "0.72rem", color: "var(--text-soft)" }}>
          Drag <span className="mono">⋮⋮</span> to reorder strips • Drag channels across strips to group or split
        </span>
      </div>

      <div ref={listRef} className="ibt-strip-list">
        {panels.map((panel, idx) => {
          const isBeingDragged = stripDrag?.fromIndex === idx;
          const isPillDropTarget =
            pillDrag != null &&
            pillDrag.fromPanelIdx !== idx &&
            pillDrag.hoverPanelIdx === idx &&
            panel.channels.length < MAX_CHANNELS_PER_PANEL;
          const isTargetedForAdd = targetPanelIndex === idx;

          return (
            <div
              key={panel.id}
              ref={(el) => {
                if (el) rowRefs.current.set(panel.id, el);
                else rowRefs.current.delete(panel.id);
              }}
              data-strip-drop-idx={idx}
              className={`ibt-strip-row ${isBeingDragged ? "is-lifted" : ""} ${
                isPillDropTarget ? "is-drop-target" : ""
              } ${isTargetedForAdd ? "is-add-target" : ""}`}
              style={
                isBeingDragged
                  ? { transform: `translateY(${stripDragOffsetY}px)` }
                  : undefined
              }
            >
              <div className="ibt-strip-controls">
                <button
                  type="button"
                  className="ibt-drag-handle"
                  aria-label={`Reorder strip ${idx + 1}: ${autoPanelTitle(panel)}`}
                  title="Drag to reorder strip"
                  disabled={panels.length < 2}
                  onPointerDown={(e) => handleStartStripDrag(idx, e)}
                >
                  <GripVertical size={14} />
                </button>
                <span className="ibt-strip-index num">#{idx + 1}</span>
                <button
                  type="button"
                  className="ibt-icon-btn"
                  aria-label={`Move strip ${idx + 1} up`}
                  title="Move strip up"
                  disabled={idx === 0}
                  onClick={(e) => handleMoveStripButton(idx, "up", e)}
                >
                  <ArrowUp size={12} />
                </button>
                <button
                  type="button"
                  className="ibt-icon-btn"
                  aria-label={`Move strip ${idx + 1} down`}
                  title="Move strip down"
                  disabled={idx === panels.length - 1}
                  onClick={(e) => handleMoveStripButton(idx, "down", e)}
                >
                  <ArrowDown size={12} />
                </button>
              </div>

              <div className="ibt-strip-channels">
                {panel.channels.map((ch) => {
                  const inFile = availableChannelNames.has(ch);
                  const color = channelColorMap.get(ch) ?? "var(--accent-primary)";
                  const canMergeUp =
                    idx > 0 &&
                    panels[idx - 1].channels.length < MAX_CHANNELS_PER_PANEL &&
                    !panels[idx - 1].channels.includes(ch);
                  const canSplit = panel.channels.length > 1 && canAddNewStrip;
                  const canRemove = flatChannels.length > 1 || panels.length > 1;

                  return (
                    <div
                      key={ch}
                      className={`ibt-channel-pill ${!inFile ? "is-missing" : ""} ${
                        pillDrag?.channelName === ch && pillDrag.fromPanelIdx === idx
                          ? "is-pill-dragging"
                          : ""
                      }`}
                      title={
                        inFile
                          ? `${ch} — drag to another strip to combine or split`
                          : `${ch} is not recorded in this .ibt file (kept in your layout)`
                      }
                    >
                      <span
                        className="ibt-pill-grab"
                        onPointerDown={(e) => handleStartPillDrag(idx, ch, e)}
                        title="Drag channel to another strip"
                      >
                        <span
                          className="ibt-channel-dot"
                          style={{ backgroundColor: color }}
                        />
                        <span className="mono">{ch}</span>
                        {!inFile && <span className="ibt-missing-tag">not in file</span>}
                      </span>

                      {canMergeUp && (
                        <button
                          type="button"
                          className="ibt-icon-btn"
                          aria-label={`Combine ${ch} into strip ${idx}`}
                          title={`Combine ${ch} into strip #${idx}`}
                          onClick={() => {
                            const next = mergeChannelIntoAdjacentPanel(panels, idx, ch, "up");
                            onChangePanels(next);
                            announce(`Combined ${ch} into strip ${idx}.`);
                          }}
                        >
                          <ArrowUp size={11} />
                        </button>
                      )}

                      {canSplit && (
                        <button
                          type="button"
                          className="ibt-icon-btn"
                          aria-label={`Split ${ch} into its own strip`}
                          title="Split into its own strip"
                          onClick={() => {
                            const next = splitChannelToNewPanel(panels, idx, ch);
                            onChangePanels(next);
                            announce(`Split ${ch} into a separate strip.`);
                          }}
                        >
                          <ArrowUpRight size={11} />
                        </button>
                      )}

                      {canRemove && (
                        <button
                          type="button"
                          className="ibt-icon-btn"
                          aria-label={`Remove ${ch} from strip ${idx + 1}`}
                          title={`Remove ${ch}`}
                          onClick={() => {
                            const next = removeChannelFromPanels(panels, idx, ch);
                            onChangePanels(next);
                            announce(`Removed ${ch}.`);
                          }}
                        >
                          <X size={11} />
                        </button>
                      )}
                    </div>
                  );
                })}
              </div>

              <button
                type="button"
                className={`ibt-target-btn ${isTargetedForAdd ? "active" : ""}`}
                aria-pressed={isTargetedForAdd}
                title={
                  isTargetedForAdd
                    ? "Clicking a channel adds to this strip (click again to add as new strip)"
                    : "Click so newly picked channels group into this strip"
                }
                onClick={() =>
                  onChangeTargetPanelIndex(isTargetedForAdd ? null : idx)
                }
              >
                <Plus size={11} /> {isTargetedForAdd ? "Adding here" : "Group here"}
              </button>
            </div>
          );
        })}

        {pillDrag && canAddNewStrip && (
          <div
            data-strip-new="1"
            className={`ibt-drop-new-strip ${pillDrag.hoverNewStrip ? "is-hover" : ""}`}
          >
            + Drop {pillDrag.channelName} here to split into a new strip
          </div>
        )}
      </div>

      {/* Floating drag preview chip for channel pill cross-strip drag */}
      {pillDrag && (
        <div
          className="ibt-pill-ghost"
          style={{
            left: `${pillDrag.currentX + 10}px`,
            top: `${pillDrag.currentY + 10}px`,
          }}
        >
          <span className="mono">{pillDrag.channelName}</span>
        </div>
      )}

      <div className="sr-only" aria-live="polite" aria-atomic="true">
        {announcement}
      </div>

      {/* Native <dialog> modal for saving/editing named views */}
      <dialog
        ref={dialogRef}
        className="tenths-dialog"
        aria-labelledby={dialogTitleId}
        {...({ closedby: "any" } as Record<string, string>)}
      >
        <h1 id={dialogTitleId} className="tenths-dialog-title">
          {dialogMode === "edit" ? "Edit Saved Telemetry View" : "Save Custom Telemetry View"}
        </h1>
        <form onSubmit={(e) => void handleDialogSubmit(e)} className="tenths-dialog-form">
          <label className="tenths-dialog-field">
            <span className="kpi-label">
              View Name {nameOptional ? <span style={{ fontWeight: 400, opacity: 0.75 }}>(optional for default)</span> : null}
            </span>
            <input
              type="text"
              className="ibt-search-input"
              style={{ marginBottom: 0 }}
              placeholder={
                nameOptional
                  ? `Optional — will save as "${defaultFallbackName}"`
                  : "e.g., GT3 Braking & Rake, Oval Stagger Check"
              }
              value={formName}
              onChange={(e) => {
                setFormName(e.target.value);
                if (formError) setFormError(null);
              }}
              autoFocus
              maxLength={60}
            />
          </label>

          <div className="tenths-dialog-field">
            <span className="kpi-label">Save To Scope</span>
            <div className="tenths-scope-options">
              <label className="tenths-radio-row">
                <input
                  type="radio"
                  name="layout-scope"
                  value="default"
                  checked={formScopeType === "default"}
                  onChange={() => {
                    setFormScopeType("default");
                    if (formError) setFormError(null);
                  }}
                />
                <span>
                  <strong>Default (All Cars)</strong> — available in every car &amp; session
                </span>
              </label>
              <label className="tenths-radio-row">
                <input
                  type="radio"
                  name="layout-scope"
                  value="car_group"
                  checked={formScopeType === "car_group"}
                  onChange={() => {
                    setFormScopeType("car_group");
                    if (formError) setFormError(null);
                  }}
                />
                <span>
                  <strong>{carGroupLabel} (Car Group)</strong> — shared across {carGroupLabel} cars
                </span>
              </label>
              <label className="tenths-radio-row">
                <input
                  type="radio"
                  name="layout-scope"
                  value="car"
                  checked={formScopeType === "car"}
                  onChange={() => {
                    setFormScopeType("car");
                    if (formError) setFormError(null);
                  }}
                />
                <span>
                  <strong>{carName} (This Car Only)</strong>
                </span>
              </label>
            </div>
          </div>

          <label className="tenths-checkbox-row">
            <input
              type="checkbox"
              checked={formIsDefault}
              onChange={(e) => {
                setFormIsDefault(e.target.checked);
                if (formError) setFormError(null);
              }}
            />
            <span>Make this the default starting view for this scope</span>
          </label>

          {formError && <div className="alert-box alert-red">{formError}</div>}

          <div className="tenths-dialog-actions">
            <button
              type="button"
              className="btn"
              onClick={() => dialogRef.current?.close()}
              disabled={formBusy}
            >
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={formBusy}>
              {formBusy ? "Saving…" : dialogMode === "edit" ? "Save Changes" : "Save View"}
            </button>
          </div>
        </form>
      </dialog>
    </div>
  );
}
