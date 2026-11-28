"use client";

import Link from "next/link";
import type { ConversationSummary } from "@/lib/api";
import { PlusIcon } from "@/components/po/icons";
import { groupByDay, timeLabel } from "./groups";
import { StatusMark } from "./StatusMark";

type Props = {
  conversations: ConversationSummary[] | null; // null while loading
  activeId: number | null;
  onNewOrder: () => void;
  onNavigate?: () => void; // lets the mobile sheet close after a pick
};

// Black history column: one row per order conversation, newest first, grouped by day.
export function HistorySidebar({ conversations, activeId, onNewOrder, onNavigate }: Props) {
  const groups = conversations ? groupByDay(conversations) : [];

  return (
    <nav aria-label="Order history" className="flex h-full w-full flex-col bg-ink-950">
      {/* The mark leads home, so the order screen is never a dead end. */}
      <Link href="/" aria-label="BLINDSPOT home" className="flex h-14 shrink-0 items-center gap-2 px-5">
        <span aria-hidden className="relative block size-4">
          <span className="absolute inset-y-0 left-0 w-[5px] rounded-[2px] bg-ink-50" />
          <span className="absolute inset-y-0 right-0 w-[5px] rounded-[2px] border border-dashed border-ink-50" />
        </span>
        <span aria-hidden className="text-[15px] font-semibold tracking-[0.02em] text-ink-50">BLINDSPOT</span>
      </Link>

      <div className="px-3">
        <button
          type="button"
          onClick={() => {
            onNewOrder();
            onNavigate?.();
          }}
          className="flex h-9 w-full items-center gap-2 rounded-[var(--radius-control)] bg-ink-50 px-3 text-[14px] font-medium text-ink-900 transition-[background-color,transform] duration-100 hover:bg-white active:scale-[0.98]"
        >
          <PlusIcon />
          New order
        </button>
      </div>

      <div className="mt-6 min-h-0 flex-1 overflow-y-auto px-3 pb-4">
        {conversations === null ? (
          <p className="px-2 text-[13px] text-ink-500">Loading orders</p>
        ) : groups.length === 0 ? (
          <p className="px-2 text-[13px] leading-relaxed text-ink-500">Orders you start appear here</p>
        ) : (
          groups.map((group) => (
            <section key={group.label} className="mt-6 first:mt-0">
              <h2 className="px-2 pb-2 text-[12px] text-ink-500">{group.label}</h2>
              <ul className="flex flex-col gap-0.5">
                {group.items.map((c) => {
                  const active = c.id === activeId;
                  return (
                    <li key={c.id}>
                      <Link
                        href={`/orders/${c.id}`}
                        onClick={onNavigate}
                        aria-current={active ? "page" : undefined}
                        className={`flex h-9 items-center gap-3 rounded-[8px] px-2 text-[14px] transition-colors duration-100 ${
                          active
                            ? "bg-white/[0.07] text-ink-50 shadow-[inset_0_1px_0_rgba(255,255,255,0.06)]"
                            : "text-ink-200 hover:bg-white/[0.04] hover:text-ink-50 active:bg-white/[0.07]"
                        }`}
                      >
                        <StatusMark status={c.status} tone="dark" />
                        <span className="min-w-0 flex-1 truncate">{c.title}</span>
                        <span className="shrink-0 font-mono text-[12px] text-ink-500 tabular-nums">
                          {timeLabel(c.updated_at)}
                        </span>
                      </Link>
                    </li>
                  );
                })}
              </ul>
            </section>
          ))
        )}
      </div>
    </nav>
  );
}
