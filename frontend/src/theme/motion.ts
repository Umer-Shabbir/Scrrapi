// Motion tokens aligned with DESIGN.md §7 (Motion).
// Mechanical, not organic: elements snap, land, and slide on straight lines.
// No scaling, no bounce/overshoot, no blur, and interactive transitions stay
// at or below 300ms (the live-feed yellow flash decay is the lone 600ms accent).

export const duration = {
  /** Instant snaps (nav active block, skeleton-to-content swap). */
  none: "0ms",
  /** Tactile button press-down into the hard shadow. */
  press: "80ms",
  /** Hover lifts, checkbox/radio/switch snaps. */
  fast: "120ms",
  /** Row expand, toast enter, tab panel reveal. */
  snap: "160ms",
  /** Modal/drawer/page enter, scrim fade. */
  base: "180ms",
  /** Live feed row insert slide. */
  live: "200ms",
  /** Progress bar linear fill. */
  fill: "300ms",
  /** Live feed yellow highlight decay. */
  flash: "600ms",
  // Legacy alias kept for compatibility with any external imports.
  instant: "80ms",
  slow: "280ms",
} as const;

export const easing = {
  /** Crisp deceleration on straight-line slides and enters. */
  out: "cubic-bezier(0, 0, 0, 1)",
  /** Mechanical press-down, exit, and progress bar fills. */
  linear: "linear",
  /** Exit easing for overlays. */
  in: "cubic-bezier(0.4, 0, 1, 1)",
  /** Standard mechanical curve matching CSS primitives. */
  standard: "cubic-bezier(0.2, 0, 0, 1)",
} as const;

/** Shared button/interactive-control transition -- hover lift, press landing. */
export const controlTransition = `transform ${duration.fast} ${easing.out}, box-shadow ${duration.fast} ${easing.out}`;

/** Linear width transition for determinate progress bars and meters. */
export const fillTransition = `width ${duration.fill} ${easing.linear}`;
