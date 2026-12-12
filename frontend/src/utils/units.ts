/** Unit system conversion & formatting utilities (internal physics stay SI/Metric; UI toggles Metric <-> Standard US). */

export type UnitSystem = "metric" | "standard";

const STORAGE_KEY = "tenths-units";

const MM_PER_INCH = 25.4;
const N_MM_TO_LBS_IN = 5.71014716;
const KPH_TO_MPH = 0.62137119;
const MPS_TO_MPH = 2.23693629;
const L_TO_GAL = 0.26417205;
const NM_TO_FT_LBS = 0.73756215;
const KPA_TO_PSI = 0.14503774;
const KM_TO_MI = 0.62137119;
const N_TO_LBS = 0.22480894;
const PA_TO_INHG = 0.0002952998;

export function readStoredUnits(): UnitSystem {
  try {
    const val = localStorage.getItem(STORAGE_KEY);
    if (val === "metric" || val === "standard") {
      return val;
    }
  } catch {
    // ignore storage access errors
  }
  return "metric";
}

export function saveStoredUnits(units: UnitSystem): void {
  try {
    localStorage.setItem(STORAGE_KEY, units);
  } catch {
    // ignore storage access errors
  }
}

function fmtNum(val: number, decimals: number, signed = false): string {
  const factor = 10 ** decimals;
  const rounded = Math.round(val * factor) / factor;
  const clean = Object.is(rounded, -0) || Math.abs(rounded) < 0.5 / factor ? 0 : rounded;
  const absStr = Math.abs(clean).toFixed(decimals);
  if (clean < 0) return `-${absStr}`;
  if (signed) return `+${absStr}`;
  return absStr;
}

export function formatLapTime(sec: number | null | undefined): string {
  if (sec == null || !Number.isFinite(sec) || sec <= 0) return "—";
  const mins = Math.floor(sec / 60);
  const rem = sec - mins * 60;
  return mins > 0 ? `${mins}:${rem.toFixed(3).padStart(6, "0")}` : `${rem.toFixed(3)}s`;
}

export function convertIbtChannelForDisplay(
  channelName: string,
  rawUnit: string,
  values: number[],
  units: UnitSystem
): { unit: string; values: number[] } {
  const low = channelName.toLowerCase();
  const u = (rawUnit || "").trim();
  const isMathChannel = channelName.startsWith("Math_") || channelName.startsWith("Custom_");

  // Explicit math & display units first so e.g. Math_AeroRake ("mm") isn't multiplied by 1000
  if (u === "flag") {
    return {
      unit: "flag",
      values: values.map((v) => Math.round(v)),
    };
  }
  if (u === "mm") {
    const factor = units === "standard" ? 1 / MM_PER_INCH : 1;
    const dec = units === "standard" ? 4 : 3;
    return {
      unit: units === "standard" ? "in" : "mm",
      values: values.map((v) => Number((v * factor).toFixed(dec))),
    };
  }
  if (u === "mm/s") {
    const factor = units === "standard" ? 1 / MM_PER_INCH : 1;
    const dec = units === "standard" ? 3 : 2;
    return {
      unit: units === "standard" ? "in/s" : "mm/s",
      values: values.map((v) => Number((v * factor).toFixed(dec))),
    };
  }
  if (u === "G") {
    return {
      unit: "G",
      values: values.map((v) => Number(v.toFixed(3))),
    };
  }
  if (u === "deg" || u === "deg/s") {
    return {
      unit: u,
      values: values.map((v) => Number(v.toFixed(2))),
    };
  }
  if (u === "km/h") {
    const factor = units === "standard" ? KPH_TO_MPH : 1;
    return {
      unit: units === "standard" ? "mph" : "km/h",
      values: values.map((v) => Number((v * factor).toFixed(2))),
    };
  }

  if (u === "m/s" || (!isMathChannel && low === "speed")) {
    const factor = units === "standard" ? MPS_TO_MPH : 3.6;
    return {
      unit: units === "standard" ? "mph" : "km/h",
      values: values.map((v) => Number((v * factor).toFixed(2))),
    };
  }
  if (u === "m" || (!isMathChannel && (low.includes("rideheight") || low.includes("shockdefl")))) {
    const factor = units === "standard" ? 1000 / MM_PER_INCH : 1000;
    const dec = units === "standard" ? 4 : 3;
    return {
      unit: units === "standard" ? "in" : "mm",
      values: values.map((v) => Number((v * factor).toFixed(dec))),
    };
  }
  if (u === "m/s^2" || (!isMathChannel && low.includes("accel"))) {
    return {
      unit: "G",
      values: values.map((v) => Number((v / 9.80665).toFixed(3))),
    };
  }
  if (u === "rad" || (!isMathChannel && (low === "steeringwheelangle" || low === "yaw" || low === "pitch" || low === "roll"))) {
    return {
      unit: "deg",
      values: values.map((v) => Number(((v * 180) / Math.PI).toFixed(2))),
    };
  }
  if (u === "rad/s" || (!isMathChannel && low.includes("rate"))) {
    return {
      unit: "deg/s",
      values: values.map((v) => Number(((v * 180) / Math.PI).toFixed(2))),
    };
  }
  if (low === "throttle" || low === "brake" || low === "clutch") {
    return {
      unit: "%",
      values: values.map((v) => Number((v * 100).toFixed(2))),
    };
  }
  if (u === "%") {
    const maxAbs = values.reduce((m, v) => Math.max(m, Math.abs(v)), 0);
    const scale = isMathChannel || maxAbs > 1.5 ? 1 : 100;
    return {
      unit: "%",
      values: values.map((v) => Number((v * scale).toFixed(2))),
    };
  }
  if (u === "C" || u === "°C") {
    return {
      unit: units === "standard" ? "°F" : "°C",
      values: values.map((v) => Number((units === "standard" ? (v * 9) / 5 + 32 : v).toFixed(2))),
    };
  }
  if (u === "l" || u === "L" || (!isMathChannel && low === "fuellevel")) {
    return {
      unit: units === "standard" ? "gal" : "L",
      values: values.map((v) => Number((units === "standard" ? v * L_TO_GAL : v).toFixed(3))),
    };
  }
  if (u === "kPa" || (!isMathChannel && low.includes("pressure"))) {
    return {
      unit: units === "standard" ? "psi" : "kPa",
      values: values.map((v) => Number((units === "standard" ? v * KPA_TO_PSI : v).toFixed(2))),
    };
  }
  if (u === "N*m" || u === "Nm") {
    return {
      unit: units === "standard" ? "ft-lbs" : "Nm",
      values: values.map((v) => Number((units === "standard" ? v * NM_TO_FT_LBS : v).toFixed(2))),
    };
  }
  return { unit: u, values: values.map((v) => Number(v.toFixed(4))) };
}

export function convertMathScalarForDisplay(
  val: number,
  rawUnit: string,
  units: UnitSystem
): { value: number; unit: string } {
  const u = (rawUnit || "").trim();
  if (u === "mm") {
    return units === "standard"
      ? { value: Number((val / MM_PER_INCH).toFixed(3)), unit: "in" }
      : { value: Number(val.toFixed(2)), unit: "mm" };
  }
  if (u === "mm/s") {
    return units === "standard"
      ? { value: Number((val / MM_PER_INCH).toFixed(2)), unit: "in/s" }
      : { value: Number(val.toFixed(1)), unit: "mm/s" };
  }
  if (u === "km/h") {
    return units === "standard"
      ? { value: Number((val * KPH_TO_MPH).toFixed(1)), unit: "mph" }
      : { value: Number(val.toFixed(1)), unit: "km/h" };
  }
  if (u === "G" || u === "deg" || u === "deg/s" || u === "%") {
    return { value: Number(val.toFixed(2)), unit: u };
  }
  if (u === "flag") {
    return { value: Number(val.toFixed(2)), unit: "" };
  }
  return { value: Number(val.toFixed(3)), unit: u };
}

export function formatChannelValue(val: number, unit: string): string {
  if (!Number.isFinite(val)) return "—";
  if (unit === "flag") return val >= 0.5 ? "1 (Active)" : "0";
  const dec = unit === "in" ? 3 : unit === "mm" || unit === "G" || unit === "deg" ? 2 : 1;
  const formatted = val.toFixed(dec);
  return unit ? `${formatted} ${unit}` : formatted;
}

export function displayUnitLabel(metricUnit: string, units: UnitSystem): string {
  if (units === "metric") return metricUnit;
  switch (metricUnit) {
    case "mm":
      return "in";
    case "N/mm":
      return "lbs/in";
    case "km/h":
      return "mph";
    case "°C":
      return "°F";
    case "L":
      return "gal";
    case "Nm":
      return "ft-lbs";
    case "kPa":
      return "psi";
    case "km":
      return "mi";
    default:
      return metricUnit;
  }
}

export function convertLengthMm(mm: number, units: UnitSystem): number {
  if (units === "standard") {
    return Number((mm / MM_PER_INCH).toFixed(3));
  }
  return Number(mm.toFixed(2));
}

export function formatLengthMm(
  mm: number,
  units: UnitSystem,
  options?: { signed?: boolean; metricDecimals?: number; withUnit?: boolean }
): string {
  const signed = options?.signed ?? false;
  const withUnit = options?.withUnit ?? true;
  if (units === "standard") {
    const numStr = fmtNum(mm / MM_PER_INCH, 3, signed);
    return withUnit ? `${numStr} in` : numStr;
  }
  const decimals = options?.metricDecimals ?? 1;
  const numStr = fmtNum(mm, decimals, signed);
  return withUnit ? `${numStr} mm` : numStr;
}

export function convertSpeedMps(mps: number, units: UnitSystem): number {
  const factor = units === "standard" ? MPS_TO_MPH : 3.6;
  return Number((mps * factor).toFixed(1));
}

export function convertSpeedKph(kph: number, units: UnitSystem): number {
  return units === "standard" ? Number((kph * KPH_TO_MPH).toFixed(1)) : Number(kph.toFixed(1));
}

export function formatSpeedKph(
  kph: number,
  units: UnitSystem,
  options?: { signed?: boolean; decimals?: number; withUnit?: boolean }
): string {
  const signed = options?.signed ?? false;
  const decimals = options?.decimals ?? 0;
  const withUnit = options?.withUnit ?? true;
  const val = units === "standard" ? kph * KPH_TO_MPH : kph;
  const numStr = fmtNum(val, decimals, signed);
  const unitStr = units === "standard" ? "mph" : "km/h";
  return withUnit ? `${numStr} ${unitStr}` : numStr;
}

export function formatShockVelInS(valInS: number, units: UnitSystem): string {
  if (units === "standard") {
    return `${valInS.toFixed(2)} in/s`;
  }
  return `${(valInS * MM_PER_INCH).toFixed(1)} mm/s`;
}

export function formatTempC(
  c: number,
  units: UnitSystem,
  options?: { decimals?: number; withUnit?: boolean }
): string {
  const decimals = options?.decimals ?? 1;
  const withUnit = options?.withUnit ?? true;
  const val = units === "standard" ? (c * 9) / 5 + 32 : c;
  const numStr = fmtNum(val, decimals, false);
  const unitStr = units === "standard" ? "°F" : "°C";
  return withUnit ? `${numStr}${unitStr}` : numStr;
}

export function formatTempDeltaC(
  dc: number,
  units: UnitSystem,
  options?: { decimals?: number; withUnit?: boolean }
): string {
  const decimals = options?.decimals ?? 1;
  const withUnit = options?.withUnit ?? true;
  const val = units === "standard" ? (dc * 9) / 5 : dc;
  const numStr = fmtNum(val, decimals, true);
  const unitStr = units === "standard" ? "°F" : "°C";
  return withUnit ? `${numStr}${unitStr}` : numStr;
}

export function formatFuelL(
  liters: number,
  units: UnitSystem,
  options?: { signed?: boolean; decimals?: number; withUnit?: boolean }
): string {
  const signed = options?.signed ?? false;
  const decimals = options?.decimals ?? 1;
  const withUnit = options?.withUnit ?? true;
  const val = units === "standard" ? liters * L_TO_GAL : liters;
  const numStr = fmtNum(val, decimals, signed);
  const unitStr = units === "standard" ? "gal" : "L";
  return withUnit ? `${numStr} ${unitStr}` : numStr;
}

export function formatForceN(
  newtons: number,
  units: UnitSystem,
  options?: { signed?: boolean; decimals?: number; withUnit?: boolean }
): string {
  const signed = options?.signed ?? false;
  const decimals = options?.decimals ?? 0;
  const withUnit = options?.withUnit ?? true;
  const val = units === "standard" ? newtons * N_TO_LBS : newtons;
  const numStr = fmtNum(val, decimals, signed);
  const unitStr = units === "standard" ? "lbs" : "N";
  return withUnit ? `${numStr} ${unitStr}` : numStr;
}

export function formatBaroPa(pa: number, units: UnitSystem): string {
  if (units === "standard") {
    return `${(pa * PA_TO_INHG).toFixed(2)} inHg`;
  }
  return `${(pa / 100).toFixed(1)} hPa`;
}

export function formatSetupParam(
  value: number,
  metricUnit: string,
  step: number,
  units: UnitSystem,
  options?: { signed?: boolean; withUnit?: boolean }
): string {
  const signed = options?.signed ?? false;
  const withUnit = options?.withUnit ?? true;
  const unitLabel = displayUnitLabel(metricUnit, units);

  let converted = value;
  let decimals = step < 1 ? 1 : 0;

  if (units === "standard") {
    if (metricUnit === "mm") {
      converted = value / MM_PER_INCH;
      decimals = 3;
    } else if (metricUnit === "N/mm") {
      converted = value * N_MM_TO_LBS_IN;
      decimals = 0;
    } else if (metricUnit === "Nm") {
      converted = value * NM_TO_FT_LBS;
      decimals = 0;
    } else if (metricUnit === "kPa") {
      converted = value * KPA_TO_PSI;
      decimals = 1;
    }
  }

  const numStr = fmtNum(converted, decimals, signed);
  if (!withUnit) return numStr;
  return unitLabel === "%" ? `${numStr}%` : `${numStr} ${unitLabel}`;
}

const KEY_UNIT_META: Record<string, { unit: string; step: number }> = {
  front_rh_mm: { unit: "mm", step: 0.1 },
  rear_rh_mm: { unit: "mm", step: 0.1 },
  lf_collar_mm: { unit: "mm", step: 1.0 },
  rf_collar_mm: { unit: "mm", step: 1.0 },
  lr_collar_mm: { unit: "mm", step: 1.0 },
  rr_collar_mm: { unit: "mm", step: 1.0 },
  cross_weight_pct: { unit: "%", step: 0.1 },
  front_bump_gap_mm: { unit: "mm", step: 1.0 },
  rear_bump_gap_mm: { unit: "mm", step: 1.0 },
  front_spring_n_mm: { unit: "N/mm", step: 5.0 },
  rear_spring_n_mm: { unit: "N/mm", step: 5.0 },
  lf_spring_n_mm: { unit: "N/mm", step: 8.75 },
  rf_spring_n_mm: { unit: "N/mm", step: 8.75 },
  lr_spring_n_mm: { unit: "N/mm", step: 8.75 },
  rr_spring_n_mm: { unit: "N/mm", step: 8.75 },
  rear_wing_deg: { unit: "deg", step: 1.0 },
  front_arb_blades: { unit: "clicks", step: 1.0 },
  rear_arb_blades: { unit: "clicks", step: 1.0 },
  effective_brake_bias_pct: { unit: "%", step: 0.1 },
  diff_preload_nm: { unit: "Nm", step: 5.0 },
  front_toe_mm: { unit: "mm", step: 0.1 },
  lr_toe_mm: { unit: "mm", step: 0.1 },
  rr_toe_mm: { unit: "mm", step: 0.1 },
  lf_ls_comp: { unit: "clicks", step: 1.0 },
  lf_hs_comp: { unit: "clicks", step: 1.0 },
  lf_hs_comp_slope: { unit: "clicks", step: 1.0 },
  lf_ls_reb: { unit: "clicks", step: 1.0 },
  lf_hs_reb: { unit: "clicks", step: 1.0 },
  lf_hs_reb_slope: { unit: "clicks", step: 1.0 },
  rf_ls_comp: { unit: "clicks", step: 1.0 },
  rf_hs_comp: { unit: "clicks", step: 1.0 },
  rf_hs_comp_slope: { unit: "clicks", step: 1.0 },
  rf_ls_reb: { unit: "clicks", step: 1.0 },
  rf_hs_reb: { unit: "clicks", step: 1.0 },
  rf_hs_reb_slope: { unit: "clicks", step: 1.0 },
  lr_ls_comp: { unit: "clicks", step: 1.0 },
  lr_hs_comp: { unit: "clicks", step: 1.0 },
  lr_hs_comp_slope: { unit: "clicks", step: 1.0 },
  lr_ls_reb: { unit: "clicks", step: 1.0 },
  lr_hs_reb: { unit: "clicks", step: 1.0 },
  lr_hs_reb_slope: { unit: "clicks", step: 1.0 },
  rr_ls_comp: { unit: "clicks", step: 1.0 },
  rr_hs_comp: { unit: "clicks", step: 1.0 },
  rr_hs_comp_slope: { unit: "clicks", step: 1.0 },
  rr_ls_reb: { unit: "clicks", step: 1.0 },
  rr_hs_reb: { unit: "clicks", step: 1.0 },
  rr_hs_reb_slope: { unit: "clicks", step: 1.0 },
};

export function formatSetupParamByKey(
  value: number,
  key: string,
  units: UnitSystem,
  options?: { signed?: boolean; withUnit?: boolean }
): string {
  const meta = KEY_UNIT_META[key];
  if (!meta) {
    return fmtNum(value, Math.abs(value - Math.round(value)) > 0.05 ? 1 : 0, options?.signed ?? false);
  }
  return formatSetupParam(value, meta.unit, meta.step, units, options);
}

/**
 * Convert backend plain-English diagnostic sentences & badges from Metric to Standard US units.
 * Returns original text untouched when units === "metric".
 */
export function localizeUnitsText(text: string, units: UnitSystem): string {
  if (units === "metric" || !text) return text;

  let out = text;

  // 1. Fuel sensitivity per liter
  out = out.replace(/~?\s*0\.025\s*s\/L\b/gi, "~0.095s/gal");

  // 2. Spring rates (N/mm): pairs (150/195 N/mm), arrows (165 -> 180 N/mm), singles (180 N/mm)
  out = out.replace(
    /([-+]?\d+(?:\.\d+)?)\s*\/\s*([-+]?\d+(?:\.\d+)?)\s*N\/mm\b/g,
    (_, a, b) =>
      `${fmtNum(Number(a) * N_MM_TO_LBS_IN, 0, a.startsWith("+"))}/${fmtNum(
        Number(b) * N_MM_TO_LBS_IN,
        0,
        b.startsWith("+")
      )} lbs/in`
  );
  out = out.replace(
    /([-+]?\d+(?:\.\d+)?)\s*(→|->|to|–|-)\s*([-+]?\d+(?:\.\d+)?)\s*N\/mm\b/g,
    (_, a, sep, b) =>
      `${fmtNum(Number(a) * N_MM_TO_LBS_IN, 0, a.startsWith("+"))} ${sep} ${fmtNum(
        Number(b) * N_MM_TO_LBS_IN,
        0,
        b.startsWith("+")
      )} lbs/in`
  );
  out = out.replace(/([-+]?\d+(?:\.\d+)?)\s*N\/mm\b/g, (_, a) => {
    return `${fmtNum(Number(a) * N_MM_TO_LBS_IN, 0, a.startsWith("+"))} lbs/in`;
  });

  // 3. Curb bump severity metric (mm/step)
  out = out.replace(/([-+]?\d+(?:\.\d+)?)\s*mm\/step\b/g, (_, a) => {
    return `${fmtNum(Number(a) / MM_PER_INCH, 2, a.startsWith("+"))} in/step`;
  });

  // 4. Lengths (mm): ± tolerances, arrow/range pairs, slash pairs, single values
  out = out.replace(/±\s*(\d+(?:\.\d+)?)\s*mm\b/g, (_, a) => {
    return `±${fmtNum(Number(a) / MM_PER_INCH, 3)} in`;
  });
  out = out.replace(
    /([+-]?\d+(?:\.\d+)?)\s*(→|->|to|–)\s*([+-]?\d+(?:\.\d+)?)\s*mm\b/g,
    (_, a, sep, b) => {
      const space = sep === "–" ? "" : " ";
      return `${fmtNum(Number(a) / MM_PER_INCH, 3, a.startsWith("+"))}${space}${sep}${space}${fmtNum(
        Number(b) / MM_PER_INCH,
        3,
        b.startsWith("+")
      )} in`;
    }
  );
  out = out.replace(
    /([+-]?\d+(?:\.\d+)?)\s*\/\s*([+-]?\d+(?:\.\d+)?)\s*mm\b/g,
    (_, a, b) =>
      `${fmtNum(Number(a) / MM_PER_INCH, 3, a.startsWith("+"))}/${fmtNum(
        Number(b) / MM_PER_INCH,
        3,
        b.startsWith("+")
      )} in`
  );
  out = out.replace(/(?<![\d-])(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*mm\b/g, (_, a, b) => {
    return `${fmtNum(Number(a) / MM_PER_INCH, 3)}-${fmtNum(Number(b) / MM_PER_INCH, 3)} in`;
  });
  out = out.replace(/([+-]?\d+(?:\.\d+)?)\s*mm\b/g, (_, a) => {
    return `${fmtNum(Number(a) / MM_PER_INCH, 3, a.startsWith("+"))} in`;
  });

  // 5. Speeds (km/h): ranges, threshold+, singles
  out = out.replace(/(\d+(?:\.\d+)?)\s*(–|-|to)\s*(\d+(?:\.\d+)?)\s*km\/h\b/g, (_, a, sep, b) => {
    const dec = a.includes(".") || b.includes(".") ? 1 : 0;
    const space = sep === "–" ? "" : " ";
    return `${fmtNum(Number(a) * KPH_TO_MPH, dec)}${space}${sep}${space}${fmtNum(
      Number(b) * KPH_TO_MPH,
      dec
    )} mph`;
  });
  out = out.replace(/(\d+(?:\.\d+)?)\+\s*km\/h\b/g, (_, a) => {
    const dec = a.includes(".") ? 1 : 0;
    return `${fmtNum(Number(a) * KPH_TO_MPH, dec)}+ mph`;
  });
  out = out.replace(/([+-]?\d+(?:\.\d+)?)\s*km\/h\b/g, (_, a) => {
    const dec = a.includes(".") && !a.endsWith(".0") ? 1 : 0;
    return `${fmtNum(Number(a) * KPH_TO_MPH, dec, a.startsWith("+"))} mph`;
  });

  // 6. Torque (Nm)
  out = out.replace(/([+-]?\d+(?:\.\d+)?)\s*(→|->|to)\s*([+-]?\d+(?:\.\d+)?)\s*Nm\b/g, (_, a, sep, b) => {
    return `${fmtNum(Number(a) * NM_TO_FT_LBS, 0, a.startsWith("+"))} ${sep} ${fmtNum(
      Number(b) * NM_TO_FT_LBS,
      0,
      b.startsWith("+")
    )} ft-lbs`;
  });
  out = out.replace(/([+-]?\d+(?:\.\d+)?)\s*Nm\b/g, (_, a) => {
    return `${fmtNum(Number(a) * NM_TO_FT_LBS, 0, a.startsWith("+"))} ft-lbs`;
  });

  // 7. Pressure (kPa)
  out = out.replace(/(\d+(?:\.\d+)?)\s*kPa\b/gi, (_, a) => {
    return `${fmtNum(Number(a) * KPA_TO_PSI, 1)} psi`;
  });

  // 8. Temperatures (°C): delta phrases / limits / signed deltas first, then absolute temps
  out = out.replace(
    /(changed by\s*)([+-]?\d+(?:\.\d+)?)\s*°C/gi,
    (_, lead, a) => `${lead}${fmtNum((Number(a) * 9) / 5, 1, a.startsWith("+"))}°F`
  );
  out = out.replace(/(>[ ]*)(\d+(?:\.\d+)?)\s*°C/g, (_, op, a) => {
    return `${op}${fmtNum((Number(a) * 9) / 5, 0)}°F`;
  });
  out = out.replace(/(\+\d+(?:\.\d+)?)\s*°C/g, (_, a) => {
    return `${fmtNum((Number(a) * 9) / 5, 1, true)}°F`;
  });
  out = out.replace(
    /(-?\d+(?:\.\d+)?)\s*°C\s*\/\s*(-?\d+(?:\.\d+)?)\s*°C/g,
    (_, a, b) => `${fmtNum((Number(a) * 9) / 5 + 32, 0)}°F/${fmtNum((Number(b) * 9) / 5 + 32, 0)}°F`
  );
  out = out.replace(
    /(?<![\d-])(\d+(?:\.\d+)?)\s*(–|-|to)\s*(\d+(?:\.\d+)?)\s*°C/g,
    (_, a, sep, b) => {
      const dec = a.includes(".") || b.includes(".") ? 1 : 0;
      const space = sep === "to" ? " " : "";
      return `${fmtNum((Number(a) * 9) / 5 + 32, dec)}${space}${sep}${space}${fmtNum(
        (Number(b) * 9) / 5 + 32,
        dec
      )}°F`;
    }
  );
  out = out.replace(/(-?\d+(?:\.\d+)?)\s*°C/g, (_, a) => {
    const dec = a.includes(".") ? 1 : 0;
    return `${fmtNum((Number(a) * 9) / 5 + 32, dec)}°F`;
  });

  // 9. Fuel volume (L)
  out = out.replace(/(^|[\s(])([+-]?\d+(?:\.\d+)?)\s*L(?=$|[\s.,;):/])/g, (_, lead, a) => {
    return `${lead}${fmtNum(Number(a) * L_TO_GAL, 1, a.startsWith("+"))} gal`;
  });

  // 10. Track distance (km)
  out = out.replace(/(\d+(?:\.\d+)?)\s*km\b(?!\/)/g, (_, a) => {
    return `${fmtNum(Number(a) * KM_TO_MI, 2)} mi`;
  });

  // 11. Aerodynamic Force (N -> lbs; avoid N/mm and Nm which were handled above)
  out = out.replace(/(^|[\s(])([+-]?\d+(?:\.\d+)?)\s*N(?=$|[\s.,;):])/g, (_, lead, a) => {
    return `${lead}${fmtNum(Number(a) * N_TO_LBS, 0, a.startsWith("+"))} lbs`;
  });

  return out;
}
