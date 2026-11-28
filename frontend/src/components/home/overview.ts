// What the home page shows, derived from the order list (already newest first).
import type { ConversationSummary } from "@/lib/api";

export type Overview = {
  drafts: number;
  booked: number;
  recent: ConversationSummary[];
  latestBookedId: number | null;
};

export const RECENT_LIMIT = 5;

// Counts, the five newest orders, and the newest booked order.
export function summarize(list: ConversationSummary[]): Overview {
  const booked = list.filter((c) => c.status === "booked");
  return {
    drafts: list.length - booked.length,
    booked: booked.length,
    recent: list.slice(0, RECENT_LIMIT),
    latestBookedId: booked[0]?.id ?? null,
  };
}
