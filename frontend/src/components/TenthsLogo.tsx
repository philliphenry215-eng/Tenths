import { useId } from "react";
import type { ThemeId } from "../App";

interface BrandPalette {
  bg: string;
  ink: string;
  gold: string;
  blue: string;
  mid1: string;
  mid2: string;
  mid3: string;
  border: string;
}

const BRAND_PALETTES: Record<ThemeId, BrandPalette> = {
  S4SGoldBlue: {
    bg: "#0B0D12",
    ink: "#ECF0F6",
    gold: "#FFD440",
    blue: "#2D73DC",
    mid1: "#3A82EA",
    mid2: "#8CA6BA",
    mid3: "#E5C14A",
    border: "#242B3A",
  },
  StealthDark: {
    bg: "#0A0B0E",
    ink: "#F5F7FA",
    gold: "#FFFFFF",
    blue: "#6E788A",
    mid1: "#8C96A8",
    mid2: "#BCC4D1",
    mid3: "#E2E7F0",
    border: "#2A2F3D",
  },
  S4SGoldBlueLight: {
    bg: "#F4F6FA",
    ink: "#121722",
    gold: "#E2A600",
    blue: "#2260C4",
    mid1: "#2D73DC",
    mid2: "#7492B5",
    mid3: "#CFA008",
    border: "#D5DCE8",
  },
};

const T_WHITE_TOP = "M 0,0 L 54.5,0 L 32.5,46.5 L 32.5,22 L 0,22 Z";
const T_GOLD_WING = "M 61.5,0 L 92,0 L 92,22 L 59.5,22 L 32.5,63.5 Z";
const T_WHITE_STEM = "M 59.5,22 L 59.5,100 L 32.5,100 L 32.5,63.5 Z";
const E_PATH =
  "M 0,0 L 84,0 L 84,21 L 25,21 L 25,39.5 L 72,39.5 L 72,59.5 L 25,59.5 L 25,79 L 84,79 L 84,100 L 0,100 Z";
const N_PATH =
  "M 0,0 L 26,0 L 69,63.5 L 69,0 L 94,0 L 94,100 L 68,100 L 25,36.5 L 25,100 L 0,100 Z";
const T_SOLID_PATH =
  "M 0,0 L 90,0 L 90,22 L 58.5,22 L 58.5,100 L 31.5,100 L 31.5,22 L 0,22 Z";
const H_PATH =
  "M 0,0 L 25.5,0 L 25.5,39 L 68.5,39 L 68.5,0 L 94,0 L 94,100 L 68.5,100 L 68.5,60 L 25.5,60 L 25.5,100 L 0,100 Z";
const S_PATH =
  "M 86,20.5 L 30.5,20.5 C 24.5,20.5 22.5,23 22.5,28.5 C 22.5,34.5 25,37 32,38 L 65.5,42 C 83,44 91,52.5 91,69.5 C 91,89 79.5,100 57.5,100 L 3,100 L 3,79.5 L 57.5,79.5 C 64,79.5 66.5,77 66.5,71 C 66.5,65 64,62.5 56.5,61.5 L 23.5,57.5 C 6.5,55.5 0,46.5 0,29.5 C 0,10.5 11.5,0 32.5,0 L 86,0 Z";
const DOT_1_WORDMARK =
  "M 0,80 L 17.5,80 L 17.5,100 L 0,100 Z M 24,30 L 58,30 L 58,100 L 37.5,100 L 37.5,47 L 24,47 Z";
const DOT_1_ICON =
  "M 0,80 L 18,80 L 18,100 L 0,100 Z M 25,30 L 60,30 L 60,100 L 39,100 L 39,47.5 L 25,47.5 Z";

interface LogoProps {
  theme: ThemeId;
  className?: string;
}

export function TenthsWordmark({ theme, className }: LogoProps) {
  const gradId = useId();
  const p = BRAND_PALETTES[theme];

  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 760 156"
      fill="none"
      className={className}
      role="img"
      aria-label="Tenths"
    >
      <defs>
        <linearGradient
          id={gradId}
          x1="-18"
          y1="0"
          x2="674"
          y2="0"
          gradientUnits="userSpaceOnUse"
        >
          <stop offset="0%" stopColor={p.blue} />
          <stop offset="30%" stopColor={p.mid1} />
          <stop offset="56%" stopColor={p.mid2} />
          <stop offset="80%" stopColor={p.mid3} />
          <stop offset="100%" stopColor={p.gold} />
        </linearGradient>
      </defs>
      <g transform="translate(64, 14) skewX(-18)">
        <g transform="translate(0, 0)">
          <path d={T_WHITE_TOP} fill={p.ink} />
          <path d={T_WHITE_STEM} fill={p.ink} />
          <path d={T_GOLD_WING} fill={p.gold} />
        </g>
        <path transform="translate(103, 0)" d={E_PATH} fill={p.ink} />
        <path transform="translate(203, 0)" d={N_PATH} fill={p.ink} />
        <path transform="translate(307, 0)" d={T_SOLID_PATH} fill={p.ink} />
        <path transform="translate(407, 0)" d={H_PATH} fill={p.ink} />
        <path transform="translate(517, 0)" d={S_PATH} fill={p.ink} />
        <path transform="translate(615, 0)" d={DOT_1_WORDMARK} fill={p.gold} />
        <path
          d="M -6,114.5 L 674,114.5 L 674,115.6 L -18,126.8 Z"
          fill={`url(#${gradId})`}
        />
      </g>
    </svg>
  );
}

interface IconProps extends LogoProps {
  withTile?: boolean;
}

export function TenthsIcon({ theme, className, withTile = true }: IconProps) {
  const gradId = useId();
  const p = BRAND_PALETTES[theme];

  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 512 512"
      fill="none"
      className={className}
      role="img"
      aria-label="Tenths T.1 Icon"
    >
      <defs>
        <linearGradient
          id={gradId}
          x1="-14"
          y1="0"
          x2="142"
          y2="0"
          gradientUnits="userSpaceOnUse"
        >
          <stop offset="0%" stopColor={p.blue} />
          <stop offset="32%" stopColor={p.mid1} />
          <stop offset="60%" stopColor={p.mid2} />
          <stop offset="82%" stopColor={p.mid3} />
          <stop offset="100%" stopColor={p.gold} />
        </linearGradient>
      </defs>
      {withTile && (
        <rect
          x="16"
          y="16"
          width="480"
          height="480"
          rx="108"
          fill={p.bg}
          stroke={p.border}
          strokeWidth="10"
        />
      )}
      <g transform="translate(146, 114) scale(2.22) skewX(-18)">
        <path d={T_WHITE_TOP} fill={p.ink} />
        <path d={T_WHITE_STEM} fill={p.ink} />
        <path d={T_GOLD_WING} fill={p.gold} />
        <path transform="translate(73, 0)" d={DOT_1_ICON} fill={p.gold} />
        <path
          d="M -2,115 L 142,115 L 142,117 L -14,130.5 Z"
          fill={`url(#${gradId})`}
        />
      </g>
    </svg>
  );
}
