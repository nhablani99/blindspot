"use client";

import Link from "next/link";
import { useState, type ReactNode } from "react";
import type { OrderRow } from "@/lib/api";
import { MarkerShape } from "./MarkerShape";
import { markersFor, position, shortDate, stateText, weekTicks, type Marker, type Window } from "./deadlines";

const LABEL_COL = "220px";

type Tip = { row: number; marker: Marker; pct: number };

// Legend: shape names the deadline, sodium and hollow name the state.
function Legend() {
  const items: [ReactNode, string][] = [
    [<MarkerShape key="i" kind="invoice" state="waiting" />, "Commercial invoice"],
    [<MarkerShape key="b" kind="booking" state="waiting" />, "Booking confirmation"],
    [<MarkerShape key="r" kind="ready" state="date" />, "Cargo ready"],
    [<MarkerShape key="o" kind="invoice" state="overdue" />, "Overdue"],
    [<MarkerShape key="d" kind="invoice" state="done" />, "Done"],
  ];
  return (
    <ul className="flex flex-wrap items-center gap-x-5 gap-y-2 text-[12px] text-ink-500">
      {items.map(([shape, label]) => (
        <li key={label} className="flex items-center gap-2">
          {shape}
          {label}
        </li>
      ))}
    </ul>
  );
}

// One row per booked order on a shared date axis, with a marker per deadline and a line for today.
export function Timeline({ orders, win, now }: { orders: OrderRow[]; win: Window; now: Date }) {
  const [tip, setTip] = useState<Tip | null>(null);
  const today = position(now, win).pct;

  return (
    <div>
      <Legend />
      <div className="relative mt-6">
        {/* Week grid and today line sit behind the rows, across the plot column only. */}
        <div aria-hidden className="pointer-events-none absolute inset-y-0 right-0" style={{ left: LABEL_COL }}>
          {weekTicks(win).map((d) => {
            const pct = position(d, win).pct;
            return (
              <div key={d.toISOString()} className="absolute inset-y-0 w-px bg-ink-900/[0.05]" style={{ left: `${pct}%` }}>
                {/* A week label right next to today would sit under the "Today" tag, so it gives way. */}
                {Math.abs(pct - today) > 5 && (
                  <span className="absolute top-0 left-2 font-mono text-[11px] whitespace-nowrap text-ink-400 tabular-nums">
                    {shortDate(d)}
                  </span>
                )}
              </div>
            );
          })}
          <div className="absolute inset-y-0 w-px bg-ink-900" style={{ left: `${today}%` }}>
            <span className="absolute -top-px left-2 rounded-[4px] bg-ink-900 px-1.5 py-0.5 font-mono text-[11px] text-paper">
              Today
            </span>
          </div>
        </div>

        <div className="h-8" />
        {orders.map((order, row) => {
          const markers = markersFor(order, now);
          const spots = markers.map((m) => ({ m, ...position(m.date, win) }));
          const first = spots[0]?.pct ?? 0;
          const last = spots[spots.length - 1]?.pct ?? 0;
          const overdue = spots.find((s) => s.m.state === "overdue");
          const label = (
            <>
              <span className="block truncate text-[14px] text-ink-900">{order.po_number ?? order.title}</span>
              <span className="block truncate font-mono text-[12px] text-ink-500">{order.supplier_name}</span>
            </>
          );
          return (
            <div
              key={`${order.title}-${row}`}
              data-testid="timeline-row"
              className="grid h-14 items-center border-t border-ink-900/[0.06]"
              style={{ gridTemplateColumns: `${LABEL_COL} 1fr` }}
            >
              {order.conversation_id ? (
                <Link
                  href={`/orders/${order.conversation_id}`}
                  className="mr-4 min-w-0 rounded-[8px] px-2 py-1 transition-colors duration-100 hover:bg-ink-50 active:bg-ink-100"
                >
                  {label}
                </Link>
              ) : (
                <div className="mr-4 min-w-0 px-2">{label}</div>
              )}

              <div className="relative h-full">
                {/* The order's span, from its first to its last deadline. */}
                <div
                  aria-hidden
                  className="absolute top-1/2 h-px bg-ink-200"
                  style={{ left: `${first}%`, width: `${Math.max(last - first, 0)}%` }}
                />
                {spots.map(({ m, pct, outside }) => (
                  <button
                    key={m.key}
                    type="button"
                    aria-label={`${m.label}, ${m.party ?? "no party yet"}, ${shortDate(m.date)}, ${stateText(m.state)}`}
                    onMouseEnter={() => setTip({ row, marker: m, pct })}
                    onMouseLeave={() => setTip(null)}
                    onFocus={() => setTip({ row, marker: m, pct })}
                    onBlur={() => setTip(null)}
                    className={`absolute top-1/2 grid size-6 -translate-x-1/2 -translate-y-1/2 place-items-center rounded-full transition-colors duration-100 hover:bg-ink-900/[0.06] ${
                      outside ? "opacity-50" : ""
                    }`}
                    style={{ left: `${pct}%` }}
                  >
                    <MarkerShape kind={m.kind} state={m.state} />
                  </button>
                ))}
                {overdue && (
                  <span
                    className="absolute top-1/2 ml-4 -translate-y-1/2 rounded-[4px] bg-white px-1 text-[11px] font-medium whitespace-nowrap text-sodium-ink"
                    style={{ left: `${overdue.pct}%` }}
                  >
                    Overdue
                  </span>
                )}
                {tip?.row === row && (
                  <div
                    role="tooltip"
                    className={`pointer-events-none absolute bottom-full z-10 mb-1 rounded-[8px] bg-ink-900 px-3 py-2 text-[12px] whitespace-nowrap text-paper shadow-[0_8px_24px_rgba(18,17,19,0.16)] ${
                      tip.pct > 75 ? "-translate-x-full" : tip.pct < 25 ? "" : "-translate-x-1/2"
                    }`}
                    style={{ left: `${tip.pct}%` }}
                  >
                    <span className="block font-medium">{tip.marker.label}</span>
                    <span className="block text-ink-200">
                      {tip.marker.party ?? "No party assigned yet"} · {shortDate(tip.marker.date)} ·{" "}
                      {stateText(tip.marker.state)}
                    </span>
                  </div>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
