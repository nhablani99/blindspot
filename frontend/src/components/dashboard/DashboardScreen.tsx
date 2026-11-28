"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useAuth } from "@clerk/nextjs";
import { listOrders, listShipments, type OrderRow, type ShipmentCard } from "@/lib/api";
import { AssistantPanel } from "@/components/assistant/AssistantPanel";
import { StatusMark } from "@/components/history/StatusMark";
import { TopNav } from "@/components/nav/TopNav";
import { useNotifications } from "@/components/notifications/NotificationsProvider";
import { ShipmentCards } from "@/components/shipments/ShipmentCards";
import { NeedsReview } from "./NeedsReview";
import { OrdersTable } from "./OrdersTable";
import { Timeline } from "./Timeline";
import { UpcomingList } from "./UpcomingList";
import { STAGES, timelineWindow } from "./deadlines";

// Dashboard: every shipment as a live card, then every order by stage and on a deadline timeline.
export function DashboardScreen() {
  const { getToken, isLoaded } = useAuth();
  const { onShipmentChange } = useNotifications();
  const [shipments, setShipments] = useState<ShipmentCard[] | null>(null);
  const [shipmentsFailed, setShipmentsFailed] = useState(false);
  // "now" is taken in the browser when the orders arrive, and fixed for the visit so every marker is
  // judged against the same moment (a render-time Date would be frozen into the prerendered shell).
  const [data, setData] = useState<{ orders: OrderRow[]; now: Date } | null>(null);
  const [failed, setFailed] = useState(false);
  const [view, setView] = useState<"chart" | "table">("chart");
  const [asking, setAsking] = useState(false);
  const orders = data?.orders ?? null;

  // Load the shipment cards and every order. A reload that fails keeps what is already shown.
  const load = useCallback(
    (isCancelled: () => boolean) => {
      getToken().then((token) => {
        listShipments(token)
          .then((list) => !isCancelled() && (setShipments(list), setShipmentsFailed(false)))
          .catch(() => !isCancelled() && setShipmentsFailed(true));
        listOrders(token)
          .then((list) => !isCancelled() && (setData({ orders: list, now: new Date() }), setFailed(false)))
          .catch(() => !isCancelled() && setFailed(true));
      });
    },
    [getToken],
  );

  // Load once Clerk can hand out a token, and again whenever the stream says a shipment changed
  // (an accepted update moves its status, ETA and the stage counts).
  useEffect(() => {
    if (!isLoaded) return;
    let cancelled = false;
    const isCancelled = () => cancelled;
    load(isCancelled);
    const unsubscribe = onShipmentChange(() => load(isCancelled));
    return () => {
      cancelled = true;
      unsubscribe();
    };
  }, [isLoaded, load, onShipmentChange]);

  const booked = orders?.filter((o) => o.stage !== "draft") ?? [];
  const drafts = orders?.filter((o) => o.stage === "draft") ?? [];
  const counts = Object.fromEntries(STAGES.map((s) => [s.key, orders?.filter((o) => o.stage === s.key).length ?? 0]));

  return (
    <div className="min-h-dvh pb-16">
      <TopNav current="dashboard" />

      <main className="mx-auto w-full max-w-[1280px] px-6 pt-12 sm:px-8 sm:pt-16">
        <div className="flex items-start justify-between gap-4">
          <div>
            <h1 className="text-[32px] leading-tight font-medium tracking-[-0.02em] text-ink-900 sm:text-[40px]">Dashboard</h1>
            <p className="mt-2 text-[15px] leading-relaxed text-ink-500">
              Where every shipment is now, and each order&apos;s deadlines from two weeks back to six weeks ahead
            </p>
          </div>
          <button
            type="button"
            onClick={() => setAsking(true)}
            aria-haspopup="dialog"
            className="h-10 shrink-0 rounded-full border border-ink-900/10 bg-white px-4 text-[14px] text-ink-900 transition-[background-color,transform] duration-100 hover:bg-ink-50 active:scale-[0.97]"
          >
            Ask
          </button>
        </div>
        {asking && <AssistantPanel onClose={() => setAsking(false)} />}

        <NeedsReview />

        <ShipmentCards shipments={shipments} failed={shipmentsFailed} />

        {failed && !data ? (
          <p role="status" className="mt-10 text-[14px] text-sodium-ink">
            Could not load your orders. Check your connection and reload the page
          </p>
        ) : !data || !orders ? (
          <p className="mt-10 text-[14px] text-ink-400">Loading orders</p>
        ) : (
          <div className="fade-rise">
            {/* Stage strip: plain figures; zero is muted, a customs hold is the one that needs attention. */}
            <dl className="mt-10 grid grid-cols-4 overflow-hidden rounded-[var(--radius-card)] border border-ink-900/[0.08] bg-white lg:grid-cols-8">
              {STAGES.map((s, i) => (
                <div
                  key={s.key}
                  className={`px-4 py-4 ${i % 4 ? "border-l" : ""} ${i >= 4 ? "border-t lg:border-t-0" : ""} ${
                    i === 4 ? "lg:border-l" : ""
                  } border-ink-900/[0.06]`}
                >
                  {/* Two reserved lines on phones so "Customs hold" is never cut; one line on wide screens. */}
                  <dt className="min-h-8 text-[12px] leading-4 text-ink-500 lg:min-h-0 lg:truncate">{s.label}</dt>
                  <dd
                    data-testid={`count-${s.key}`}
                    className={`mt-1 text-[24px] leading-none font-medium tabular-nums ${
                      counts[s.key] === 0
                        ? "text-ink-400"
                        : s.key === "customs_hold"
                          ? "text-sodium-ink"
                          : "text-ink-900"
                    }`}
                  >
                    {counts[s.key]}
                  </dd>
                </div>
              ))}
            </dl>

            <section aria-labelledby="deadlines" className="mt-8 rounded-[var(--radius-card)] border border-ink-900/[0.08] bg-white p-6">
              <div className="flex items-center justify-between gap-4">
                <h2 id="deadlines" className="text-[15px] font-medium text-ink-900">
                  Deadlines
                </h2>
                {booked.length > 0 && (
                  <div className="hidden rounded-full bg-ink-900/[0.04] p-1 md:flex">
                    {(["chart", "table"] as const).map((v) => (
                      <button
                        key={v}
                        type="button"
                        aria-pressed={view === v}
                        onClick={() => setView(v)}
                        className={`h-8 rounded-full px-4 text-[13px] capitalize transition-colors duration-100 ${
                          view === v ? "bg-white text-ink-900 shadow-[0_1px_2px_rgba(18,17,19,0.08)]" : "text-ink-500 hover:text-ink-900"
                        }`}
                      >
                        {v}
                      </button>
                    ))}
                  </div>
                )}
              </div>

              <div className="mt-6">
                {booked.length === 0 ? (
                  // The logo's dashed bar: nothing to see yet.
                  <div className="rounded-[12px] border border-dashed border-ink-900/[0.16] p-6">
                    <p className="text-[15px] text-ink-900">No booked orders to plot yet</p>
                    <p className="mt-2 text-[13px] text-ink-500">Confirm a draft and its deadlines appear here.</p>
                  </div>
                ) : (
                  <>
                    <div className="hidden md:block">
                      {view === "chart" ? (
                        <Timeline orders={booked} win={timelineWindow(data.now)} now={data.now} />
                      ) : (
                        <OrdersTable orders={booked} now={data.now} />
                      )}
                    </div>
                    <div className="md:hidden">
                      <UpcomingList orders={booked} now={data.now} />
                    </div>
                  </>
                )}
              </div>
            </section>

            {drafts.length > 0 && (
              <section className="mt-8">
                <h2 id="drafts" className="text-[15px] font-medium text-ink-900">
                  Not booked yet
                </h2>
                <ul
                  aria-labelledby="drafts"
                  className="mt-4 divide-y divide-ink-900/[0.06] overflow-hidden rounded-[var(--radius-card)] border border-ink-900/[0.08] bg-white"
                >
                  {drafts.map((d, i) => (
                    <li key={`${d.title}-${i}`}>
                      <Link
                        href={d.conversation_id ? `/orders/${d.conversation_id}` : "/orders"}
                        className="flex h-12 items-center gap-4 px-5 text-[14px] text-ink-900 transition-colors duration-100 hover:bg-ink-50 active:bg-ink-100"
                      >
                        <StatusMark status="draft" tone="light" />
                        <span className="min-w-0 flex-1 truncate">{d.title}</span>
                        <span className="text-[13px] text-ink-500">Finish and confirm</span>
                      </Link>
                    </li>
                  ))}
                </ul>
              </section>
            )}
          </div>
        )}
      </main>
    </div>
  );
}
