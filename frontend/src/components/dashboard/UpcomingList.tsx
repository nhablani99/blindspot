import Link from "next/link";
import type { OrderRow } from "@/lib/api";
import { MarkerShape } from "./MarkerShape";
import { shortDate, upcoming } from "./deadlines";

// Phones get the deadlines as a list instead of a squeezed chart: overdue first, then soonest.
export function UpcomingList({ orders, now }: { orders: OrderRow[]; now: Date }) {
  const items = upcoming(orders, now);
  if (items.length === 0) return <p className="text-[14px] text-ink-500">Nothing due in the coming weeks</p>;
  return (
    <ul aria-label="Upcoming deadlines" className="divide-y divide-ink-900/[0.06]">
      {items.map((m) => {
        const body = (
          <>
            <span className="grid size-6 shrink-0 place-items-center">
              <MarkerShape kind={m.kind} state={m.state} />
            </span>
            <span className="min-w-0 flex-1">
              <span className="block truncate text-[14px] text-ink-900">{m.label}</span>
              <span className="block truncate font-mono text-[12px] text-ink-500">
                {m.order.po_number ?? m.order.title} · {m.party ?? "No party yet"}
              </span>
            </span>
            <span className="shrink-0 text-right">
              <span className="block font-mono text-[13px] text-ink-900 tabular-nums">{shortDate(m.date)}</span>
              {m.state === "overdue" && <span className="block text-[11px] font-medium text-sodium-ink">Overdue</span>}
            </span>
          </>
        );
        return (
          <li key={`${m.order.title}-${m.key}`}>
            {m.order.conversation_id ? (
              <Link href={`/orders/${m.order.conversation_id}`} className="flex items-center gap-3 py-3 active:bg-ink-50">
                {body}
              </Link>
            ) : (
              <div className="flex items-center gap-3 py-3">{body}</div>
            )}
          </li>
        );
      })}
    </ul>
  );
}
