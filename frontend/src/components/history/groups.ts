// Grouping and time labels for the order history list.
import type { ConversationSummary } from "@/lib/api";

export type HistoryGroup = { label: string; items: ConversationSummary[] };

const DAY = 24 * 60 * 60 * 1000;

// Local midnight of the given date, so "today" follows the viewer's clock.
function startOfDay(d: Date): number {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
}

// Split conversations (already newest first) into Today, Previous 7 days and Older; empty groups are dropped.
export function groupByDay(items: ConversationSummary[], now = new Date()): HistoryGroup[] {
  const today = startOfDay(now);
  const groups: HistoryGroup[] = [
    { label: "Today", items: [] },
    { label: "Previous 7 days", items: [] },
    { label: "Older", items: [] },
  ];
  for (const item of items) {
    const t = new Date(item.updated_at).getTime();
    groups[t >= today ? 0 : t >= today - 7 * DAY ? 1 : 2].items.push(item);
  }
  return groups.filter((g) => g.items.length > 0);
}

// "14:02" for today, "Nov 26" for anything older.
export function timeLabel(iso: string, now = new Date()): string {
  const d = new Date(iso);
  return d.getTime() >= startOfDay(now)
    ? d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })
    : d.toLocaleDateString("en-US", { month: "short", day: "numeric" });
}
