import type { RiskLevel } from "@/lib/api";
import { RISK_LABEL } from "./tracking";

// Sodium only where stock runs out before the shipment can be sold; the rest stay graphite.
// Unknown is dashed, like a draft, because the forecast is waiting on an ETA.
const STYLE: Record<RiskLevel, string> = {
  high: "border-transparent bg-sodium-ink text-white",
  medium: "border-sodium-ink/40 text-sodium-ink",
  unknown: "border-dashed border-ink-400 text-ink-500",
  low: "border-ink-900/[0.16] text-ink-700",
  none: "border-ink-900/[0.08] text-ink-500",
};

// A shipment's or product's stockout risk as a small labelled pill.
export function RiskBadge({ level }: { level: RiskLevel }) {
  return (
    <span
      data-testid="risk-badge"
      data-risk={level}
      className={`inline-flex h-6 shrink-0 items-center rounded-full border px-2.5 text-[12px] font-medium whitespace-nowrap ${STYLE[level]}`}
    >
      {RISK_LABEL[level]}
    </span>
  );
}
