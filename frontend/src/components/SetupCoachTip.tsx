import { useEffect, useId, useRef } from "react";
import type { SetupParameterSpec } from "../types/api";
import { syncPopoverAria } from "../utils/popoverSetup";
import { localizeUnitsText, type UnitSystem } from "../utils/units";

interface SetupCoachTipProps {
  spec: SetupParameterSpec;
  units: UnitSystem;
}

export function SetupCoachTip({ spec, units }: SetupCoachTipProps) {
  const rawId = useId();
  const tipId = `coach-${rawId.replace(/[^a-zA-Z0-9_-]/g, "")}`;
  const wrapRef = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    if (wrapRef.current) {
      syncPopoverAria(wrapRef.current);
    }
  }, [tipId]);

  const triggerAttrs = {
    popovertarget: tipId,
    popovertargetaction: "show",
    interestfor: tipId,
  } as Record<string, unknown>;

  const popoverAttrs = {
    popover: "hint",
  } as Record<string, unknown>;

  return (
    <span ref={wrapRef} className="inline-coach-wrap">
      <button
        type="button"
        className="coach-trigger"
        aria-label={`Setup Coach for ${spec.label}`}
        {...triggerAttrs}
      >
        ?
      </button>
      <div id={tipId} className="coach-popover" role="tooltip" {...popoverAttrs}>
        <h4>{spec.label} — Setup Coach</h4>
        <p>{localizeUnitsText(spec.plain_english, units)}</p>
        <p>
          <strong>+ Click:</strong> {localizeUnitsText(spec.plus_effect, units)}
        </p>
        <p>
          <strong>− Click:</strong> {localizeUnitsText(spec.minus_effect, units)}
        </p>
        <p className="coach-tip">
          <strong>Tip:</strong> {localizeUnitsText(spec.beginner_tip, units)}
        </p>
      </div>
    </span>
  );
}
