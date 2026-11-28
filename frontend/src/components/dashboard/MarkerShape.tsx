import type { MarkerKind, MarkerState } from "./deadlines";

// Ink for a marker: sodium only for overdue (always paired with the word "Overdue"), hollow when done.
function paint(state: MarkerState): { fill: string; stroke: string } {
  if (state === "overdue") return { fill: "var(--sodium)", stroke: "var(--sodium-ink)" };
  if (state === "done") return { fill: "var(--paper)", stroke: "var(--ink-400)" };
  return { fill: "var(--ink-900)", stroke: "var(--ink-900)" };
}

// The marker shape carries identity: circle = commercial invoice, square = booking, triangle = cargo ready.
export function MarkerShape({ kind, state, size = 12 }: { kind: MarkerKind; state: MarkerState; size?: number }) {
  const { fill, stroke } = paint(state);
  const common = { fill, stroke, strokeWidth: 1.5 };
  return (
    <svg width={size} height={size} viewBox="0 0 12 12" aria-hidden className="block overflow-visible">
      {kind === "invoice" && <circle cx="6" cy="6" r="4.75" {...common} />}
      {kind === "booking" && <rect x="1.25" y="1.25" width="9.5" height="9.5" rx="1.5" {...common} />}
      {kind === "ready" && <path d="M6 1.25 10.9 10.4H1.1Z" strokeLinejoin="round" {...common} />}
      {kind === "other" && <path d="M6 1 11 6 6 11 1 6Z" strokeLinejoin="round" {...common} />}
    </svg>
  );
}
