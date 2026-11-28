// Pure logic behind the dashboard: stages, the date window, markers and the upcoming list.
import type { OrderRow, OrderStage } from "@/lib/api";

const DAY = 24 * 60 * 60 * 1000;
export const DAYS_BEFORE = 14;
export const DAYS_AFTER = 42;

export const STAGES: { key: OrderStage; label: string }[] = [
  { key: "draft", label: "Draft" },
  { key: "booked", label: "Booked" },
  { key: "in_transit", label: "In transit" },
  { key: "at_port", label: "At port" },
  { key: "customs_hold", label: "Customs hold" },
  { key: "cleared", label: "Cleared" },
  { key: "out_for_delivery", label: "Out for delivery" },
  { key: "delivered", label: "Delivered" },
];

export type MarkerKind = "invoice" | "booking" | "ready" | "other";
export type MarkerState = "waiting" | "done" | "overdue" | "date";

export type Marker = {
  key: string;
  kind: MarkerKind;
  label: string;
  date: Date;
  party: string | null;
  state: MarkerState;
};

export type Window = { start: Date; end: Date };

// Local midnight, so "today" follows the viewer's clock.
function startOfDay(d: Date): Date {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate());
}

// Two weeks back to six weeks ahead of today.
export function timelineWindow(now: Date): Window {
  const start = new Date(startOfDay(now).getTime() - DAYS_BEFORE * DAY);
  return { start, end: new Date(start.getTime() + (DAYS_BEFORE + DAYS_AFTER) * DAY) };
}

// A YYYY-MM-DD date as local noon, so it never slips a day across time zones.
export function parseDay(iso: string): Date {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d, 12);
}

// Which marker shape a task gets, from its description.
function kindOf(description: string): MarkerKind {
  if (/invoice/i.test(description)) return "invoice";
  if (/booking/i.test(description)) return "booking";
  return "other";
}

// Every dated point of one order: its tasks and its cargo ready date, earliest first.
export function markersFor(order: OrderRow, now: Date): Marker[] {
  const markers: Marker[] = order.tasks.map((t, i) => {
    const date = new Date(t.due_at);
    const late = t.status === "overdue" || t.status === "escalated" || (t.status === "waiting" && date < now);
    return {
      key: `t${i}`,
      kind: kindOf(t.description),
      label: t.description,
      date,
      party: t.party_name,
      state: t.status === "done" ? "done" : late ? "overdue" : "waiting",
    };
  });
  if (order.expected_ready_date) {
    markers.push({
      key: "ready",
      kind: "ready",
      label: "Cargo ready",
      date: parseDay(order.expected_ready_date),
      party: order.supplier_name,
      state: "date",
    });
  }
  return markers.sort((a, b) => a.date.getTime() - b.date.getTime());
}

// Where a date sits across the window, 0-100, clamped; `outside` says which edge it was clamped to.
export function position(date: Date, win: Window): { pct: number; outside: -1 | 0 | 1 } {
  const span = win.end.getTime() - win.start.getTime();
  const raw = ((date.getTime() - win.start.getTime()) / span) * 100;
  if (raw < 0) return { pct: 0, outside: -1 };
  if (raw > 100) return { pct: 100, outside: 1 };
  return { pct: raw, outside: 0 };
}

// The Mondays inside the window, for the week grid.
export function weekTicks(win: Window): Date[] {
  const ticks: Date[] = [];
  const d = new Date(win.start);
  d.setDate(d.getDate() + ((8 - d.getDay()) % 7)); // next Monday (or today if Monday)
  for (; d <= win.end; d.setDate(d.getDate() + 7)) ticks.push(new Date(d));
  return ticks;
}

export type Upcoming = Marker & { order: OrderRow };

// Open deadlines across all orders for the phone list: overdue first, then soonest.
export function upcoming(orders: OrderRow[], now: Date): Upcoming[] {
  return orders
    .flatMap((order) => markersFor(order, now).map((m) => ({ ...m, order })))
    .filter((m) => m.state === "overdue" || (m.state !== "done" && m.date >= startOfDay(now)))
    .sort((a, b) => Number(b.state === "overdue") - Number(a.state === "overdue") || a.date.getTime() - b.date.getTime());
}

// "Dec 13".
export function shortDate(d: Date): string {
  return d.toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

// Words for a marker's state, used in tooltips and labels so state never relies on colour.
export function stateText(state: MarkerState): string {
  return { waiting: "Waiting", done: "Done", overdue: "Overdue", date: "Expected" }[state];
}
