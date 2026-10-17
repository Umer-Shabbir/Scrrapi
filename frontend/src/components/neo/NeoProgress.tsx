// Data/Progress (page "01 — Components", node 29:106). Determinate: 16px bar,
// 3px ink border, sand track, blue fill, percentage outside the bar. Meter
// (quota-style thresholds) isn't used yet -- no screen has real quota data.

import { fillTransition } from "../../theme/motion";
import { color, font } from "../../theme/neobrutalist";

interface NeoProgressProps {
  pct: number;
  width?: number;
  showLabel?: boolean;
}

export default function NeoProgress({ pct, width = 100, showLabel = true }: NeoProgressProps) {
  const clamped = Math.max(0, Math.min(100, pct));
  return (
    <span style={{ display: "inline-flex", alignItems: "center", gap: 12 }}>
      <span
        style={{
          display: "block",
          width,
          height: 16,
          border: `3px solid ${color.ink}`,
          background: color.sand,
          position: "relative",
          boxSizing: "border-box",
        }}
      >
        <span
          style={{
            display: "block",
            position: "absolute",
            left: 0,
            top: 0,
            height: 10,
            width: `${clamped}%`,
            background: color.blue,
            // Linear 300ms fill per DESIGN.md §7 -- mechanical, no soft easing.
            transition: fillTransition,
          }}
        />
      </span>
      {showLabel && (
        <span
          style={{
            fontFamily: font.body,
            fontWeight: 700,
            fontSize: 11,
            letterSpacing: "0.315px",
            textTransform: "uppercase",
            color: color.ink,
            whiteSpace: "nowrap",
            fontVariantNumeric: "tabular-nums",
          }}
        >
          {Math.round(clamped)}%
        </span>
      )}
    </span>
  );
}
