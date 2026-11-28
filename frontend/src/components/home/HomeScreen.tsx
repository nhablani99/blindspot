"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useAuth } from "@clerk/nextjs";
import { getConversation, listConversations, type ConversationSummary, type Shipment } from "@/lib/api";
import { StatusMark } from "@/components/history/StatusMark";
import { timeLabel } from "@/components/history/groups";
import { ShipmentCard } from "@/components/po/ShipmentCard";
import { TopNav } from "@/components/nav/TopNav";
import { summarize } from "./overview";

type Loaded = { list: ConversationSummary[]; latest: Shipment | null };

// Home: the pill nav over an overview of drafts, booked orders, recent orders and the latest shipment.
export function HomeScreen() {
  const { getToken, isLoaded } = useAuth();
  const [data, setData] = useState<Loaded | null>(null);
  const [failed, setFailed] = useState(false);

  // Load the order list, then the newest booked order's shipment for the card.
  useEffect(() => {
    if (!isLoaded) return;
    let cancelled = false;
    (async () => {
      try {
        const token = await getToken();
        const list = await listConversations(token);
        const { latestBookedId } = summarize(list);
        const latest = latestBookedId ? (await getConversation(latestBookedId, token)).shipment : null;
        if (!cancelled) setData({ list, latest });
      } catch {
        if (!cancelled) setFailed(true);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [isLoaded, getToken]);

  const overview = data ? summarize(data.list) : null;

  return (
    <div className="min-h-dvh pb-16">
      <TopNav current="home" />

      <main className="mx-auto w-full max-w-[1120px] px-6 pt-12 sm:px-8 sm:pt-16">
        <h1 className="text-[32px] leading-tight font-medium tracking-[-0.02em] text-ink-900 sm:text-[40px]">Orders</h1>
        <p className="mt-2 text-[15px] leading-relaxed text-ink-500">
          What is still a draft, what is booked, and the shipment you booked last.
        </p>

        {failed ? (
          <p role="status" className="mt-10 text-[14px] text-sodium-ink">
            Could not load your orders. Check your connection and reload the page
          </p>
        ) : !overview || !data ? (
          <p className="mt-10 text-[14px] text-ink-400">Loading orders</p>
        ) : data.list.length === 0 ? (
          <EmptyHome />
        ) : (
          <div className="fade-rise mt-10 grid items-start gap-8 lg:grid-cols-[minmax(0,1fr)_440px]">
            <div className="min-w-0">
              <div className="grid grid-cols-2 gap-4">
                <Stat
                  testId="count-drafts"
                  label="Not booked yet"
                  value={overview.drafts}
                  caption="Waiting for you to check and confirm"
                  attention={overview.drafts > 0}
                />
                <Stat testId="count-booked" label="Booked" value={overview.booked} caption="Shipments being tracked" />
              </div>

              <h2 id="recent-orders" className="mt-10 text-[15px] font-medium text-ink-900">
                Recent orders
              </h2>
              <ul
                aria-labelledby="recent-orders"
                className="mt-4 divide-y divide-ink-900/[0.06] overflow-hidden rounded-[var(--radius-card)] border border-ink-900/[0.08] bg-white"
              >
                {overview.recent.map((c) => (
                  <li key={c.id}>
                    <Link
                      href={`/orders/${c.id}`}
                      className="flex h-14 items-center gap-4 px-5 transition-colors duration-100 hover:bg-ink-50 active:bg-ink-100"
                    >
                      <StatusMark status={c.status} tone="light" />
                      <span className="min-w-0 flex-1 truncate text-[14px] text-ink-900">{c.title}</span>
                      <span className="w-16 shrink-0 text-[13px] text-ink-500">
                        {c.status === "booked" ? "Booked" : "Draft"}
                      </span>
                      <span className="w-14 shrink-0 text-right font-mono text-[12px] text-ink-400 tabular-nums">
                        {timeLabel(c.updated_at)}
                      </span>
                    </Link>
                  </li>
                ))}
              </ul>
            </div>

            <section aria-label="Latest shipment">
              <h2 className="text-[15px] font-medium text-ink-900">Latest shipment</h2>
              <div className="mt-4">
                {data.latest ? (
                  <ShipmentCard shipment={data.latest} />
                ) : (
                  // The logo's dashed bar again: a shipment that does not exist yet.
                  <div className="rounded-[var(--radius-panel)] border border-dashed border-ink-900/[0.16] p-6">
                    <p className="text-[15px] text-ink-900">No shipment booked yet</p>
                    <p className="mt-2 text-[13px] leading-relaxed text-ink-500">
                      Confirm a draft and its shipment shows here.
                    </p>
                  </div>
                )}
              </div>
            </section>
          </div>
        )}
      </main>
    </div>
  );
}

type StatProps = { testId: string; label: string; value: number; caption: string; attention?: boolean };

// A label, one figure and what it means; sodium only when the figure needs attention.
function Stat({ testId, label, value, caption, attention }: StatProps) {
  return (
    <div className="rounded-[var(--radius-card)] border border-ink-900/[0.08] bg-white p-5">
      <p className="text-[13px] text-ink-500">{label}</p>
      <p
        data-testid={testId}
        className={`mt-2 text-[40px] leading-none font-medium tracking-[-0.02em] tabular-nums ${
          attention ? "text-sodium-ink" : "text-ink-900"
        }`}
      >
        {value}
      </p>
      <p className="mt-3 text-[12px] text-ink-500">{caption}</p>
    </div>
  );
}

// First visit: nothing to summarize yet, so point at the one thing to do.
function EmptyHome() {
  return (
    <div className="fade-rise mt-10 rounded-[var(--radius-panel)] border border-dashed border-ink-900/[0.16] p-8">
      <p className="text-[17px] font-medium text-ink-900">No orders yet</p>
      <p className="mt-2 max-w-[440px] text-[14px] leading-relaxed text-ink-500">
        Paste or type a purchase order. Blindspot reads it, you check it, and the shipment is tracked from there.
      </p>
      <Link
        href="/orders"
        className="mt-6 inline-flex h-10 items-center rounded-full bg-ink-900 px-5 text-[14px] font-medium text-paper transition-[background-color,transform] duration-100 hover:bg-ink-700 active:scale-[0.97]"
      >
        New order
      </Link>
    </div>
  );
}
