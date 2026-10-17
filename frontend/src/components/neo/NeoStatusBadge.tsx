// Status/Badge (page "01 — Components", node 17:34). 2px ink border, flat
// semantic fill, uppercase text with a 1-char glyph prefix so state survives
// grayscale. Text stays ink-colored on every fill, including pink, per spec
// (badge text is below the size threshold for safe white-on-pink).

import { color, font } from "../../theme/neobrutalist";
import type { JobStatus } from "../../types";

const FILL: Record<JobStatus, string> = {
  queued: color.sand,
  running: color.blue,
  paused: color.yellow,
  done: color.green,
  error: color.pink,
  cancelled: color.sand,
};

// Chips that flip background (sand) must flip foreground (ink); accent chips flip neither (onAccent).
const FG: Record<JobStatus, string> = {
  queued: color.ink,
  running: color.onAccent,
  paused: color.onAccent,
  done: color.onAccent,
  error: color.onAccent,
  cancelled: color.ink,
};

const GLYPH: Record<JobStatus, string> = {
  queued: "●",
  running: "●",
  paused: "!",
  done: "✓",
  error: "✕",
  cancelled: "✕",
};

export default function NeoStatusBadge({ status }: { status: JobStatus }) {
  return (
    <span
      key={status}
      className="neo-pop"
      style={{
        display: "inline-flex",
        alignItems: "center",
        justifyContent: "center",
        height: 20,
        minWidth: 80,
        padding: "0 8px",
        border: `2px solid ${color.ink}`,
        background: FILL[status] ?? color.sand,
        fontFamily: font.body,
        fontWeight: 700,
        fontSize: 11,
        letterSpacing: "0.42px",
        textTransform: "uppercase",
        color: FG[status] ?? color.ink,
        whiteSpace: "nowrap",
        transition: "background 120ms linear",
      }}
    >
      <span className={status === "running" ? "neo-pulse-square" : undefined} style={{ display: "inline-block" }}>
        {GLYPH[status] ?? "●"}
      </span>{" "}
      {status}
    </span>
  );
}
