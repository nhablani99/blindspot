// Pure logic behind the tracking pages: where a shipment is on its route, and the last free day.
import type { ProductImpact, RiskLevel, ShipmentStatus } from "@/lib/api";
import { parseDay, shortDate } from "@/components/dashboard/deadlines";

const DAY = 24 * 60 * 60 * 1000;

// At or under this many days to the last free day, storage charges are close: the one sodium figure.
export const LFD_RISK_DAYS = 3;

export type StepState = "done" | "current" | "ahead";

export type Step = { key: string; label: string; state: StepState; held: boolean };

const ROUTE: { key: string; label: string }[] = [
  { key: "booked", label: "Booked" },
  { key: "in_transit", label: "In transit" },
  { key: "at_port", label: "At port" },
  { key: "customs", label: "Customs" },
  { key: "cleared", label: "Cleared" },
  { key: "delivered", label: "Delivered" },
];

// Which stop of the route each status lights. A customs hold sits on Customs; out for delivery is
// on its way to Delivered, so Cleared is behind it.
const STOP_FOR: Record<ShipmentStatus, number> = {
  booked: 0,
  in_transit: 1,
  at_port: 2,
  customs_hold: 3,
  cleared: 4,
  out_for_delivery: 5,
  delivered: 5,
};

// A stop that names the exact status when the box sits there in a particular way.
const CURRENT_LABEL = { customs_hold: "Customs hold", out_for_delivery: "Out for delivery" } as const;

// The six stops from booked to delivered, each passed, current or still ahead. Delivered is the end
// of the route, so once there every stop counts as passed.
export function routeSteps(status: ShipmentStatus): Step[] {
  const at = STOP_FOR[status];
  return ROUTE.map((stop, i) => ({
    ...stop,
    label: i === at && status in CURRENT_LABEL ? CURRENT_LABEL[status as keyof typeof CURRENT_LABEL] : stop.label,
    state: status === "delivered" || i < at ? "done" : i === at ? "current" : "ahead",
    held: i === at && status === "customs_hold",
  }));
}

export const STATUS_LABEL: Record<ShipmentStatus, string> = {
  booked: "Booked",
  in_transit: "In transit",
  at_port: "At port",
  customs_hold: "Customs hold",
  cleared: "Cleared",
  out_for_delivery: "Out for delivery",
  delivered: "Delivered",
};

export type Countdown = { days: number; figure: string; caption: string; risk: boolean };

// Whole days from today (viewer's clock) to the last free day, and how to say it. Once the box has
// left the port the date no longer threatens storage charges, so it is never flagged then.
export function lastFreeDayCountdown(lastFreeDay: string, status: ShipmentStatus, now: Date): Countdown {
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate(), 12);
  const days = Math.round((parseDay(lastFreeDay).getTime() - today.getTime()) / DAY);
  const gone = status === "out_for_delivery" || status === "delivered";
  const unit = (n: number) => (Math.abs(n) === 1 ? "day" : "days");
  return {
    days,
    figure: days === 0 ? "Today" : `${Math.abs(days)} ${unit(days)}`,
    caption: days > 0 ? "left before storage charges" : days === 0 ? "is the last free day" : "past the last free day",
    risk: !gone && days <= LFD_RISK_DAYS,
  };
}

export const EVENT_LABEL: Record<string, string> = {
  eta_change: "ETA change",
  vessel_change: "Vessel change",
  customs_hold: "Customs hold",
  customs_cleared: "Customs cleared",
  document_received: "Document received",
  pickup_confirmed: "Pickup confirmed",
  delivered: "Delivered",
  other: "Update",
};

// ---------- Stock impact ----------

export const RISK_LABEL: Record<RiskLevel, string> = {
  high: "High stockout risk",
  medium: "Stockout risk",
  unknown: "Risk unknown",
  low: "Stock tight",
  none: "Stock covered",
};

export const ACTION_LABEL: Record<string, string> = {
  pause_promotion: "Pause the promotion",
  enable_preorders: "Enable pre-orders",
  expedite_trucking: "Expedite trucking",
  notify_customers: "Notify customers",
};

// A product's forecast as short figures for one line: when it runs out, when stock lands, the gap.
// Every value comes from the server; nothing is recalculated here.
export function impactFigures(p: ProductImpact): string[] {
  const day = (iso: string) => shortDate(parseDay(iso));
  if (!p.stockout_date) return ["Not selling"];
  if (!p.available_date) return [`Out ${day(p.stockout_date)}`, "Restock date unknown"];
  if (p.gap_days && p.gap_days > 0) {
    const figures = [`Out ${day(p.stockout_date)}`, `Stock in ${day(p.available_date)}`, `${p.gap_days} ${p.gap_days === 1 ? "day" : "days"} without stock`];
    if (p.units_short) figures.push(`${p.units_short.toLocaleString("en-US")} units short`);
    return figures;
  }
  return [`Lasts to ${day(p.stockout_date)}`, `Stock in ${day(p.available_date)}`];
}
