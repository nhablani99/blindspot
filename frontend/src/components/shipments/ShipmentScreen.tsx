"use client";

import Link from "next/link";
import { Fragment, useCallback, useEffect, useState, type ReactNode } from "react";
import { useAuth } from "@clerk/nextjs";
import { ApiError, getShipment, type OpenTask, type ProductImpact, type ShipmentDetail, type TimelineEntry } from "@/lib/api";
import { TopNav } from "@/components/nav/TopNav";
import { useNotifications } from "@/components/notifications/NotificationsProvider";
import { EmailSheet } from "@/components/notifications/EmailSheet";
import { parseDay, shortDate } from "@/components/dashboard/deadlines";
import { DraftsPanel } from "./DraftsPanel";
import { RiskBadge } from "./RiskBadge";
import { RouteBar } from "./RouteBar";
import { ACTION_LABEL, EVENT_LABEL, impactFigures, lastFreeDayCountdown, STATUS_LABEL } from "./tracking";

type Loaded = { shipment: ShipmentDetail; now: Date };

const CARD = "rounded-[var(--radius-card)] border border-ink-900/[0.08] bg-white";

// A date-only value as "Dec 4", or null.
function day(iso: string | null): string | null {
  return iso ? shortDate(parseDay(iso)) : null;
}

// The last free day as the page's one large figure: days left, sodium when storage charges are close.
function LastFreeDay({ shipment, now }: Loaded) {
  if (!shipment.last_free_day) {
    return (
      <div className="border-b border-ink-900/[0.06] p-6">
        <p className="text-[13px] text-ink-500">Last free day</p>
        <p className="mt-2 text-[15px] text-ink-400">Not known yet</p>
      </div>
    );
  }
  const c = lastFreeDayCountdown(shipment.last_free_day, shipment.status, now);
  return (
    <div className="border-b border-ink-900/[0.06] p-6" data-testid="lfd-countdown">
      <p className="text-[13px] text-ink-500">Last free day</p>
      <p className={`mt-2 font-mono text-[40px] leading-none font-medium tracking-[-0.02em] tabular-nums ${c.risk ? "text-sodium-ink" : "text-ink-900"}`}>
        {c.figure}
      </p>
      <p className="mt-2 text-[13px] text-ink-500">
        {c.caption} · <span className="font-mono tabular-nums">{day(shipment.last_free_day)}</span>
      </p>
    </div>
  );
}

// One fact row; a value not known yet reads as such rather than as a dash.
function Fact({ label, children, mono = false }: { label: string; children: ReactNode; mono?: boolean }) {
  return (
    <div className="flex items-baseline justify-between gap-4 py-2">
      <dt className="shrink-0 text-[13px] text-ink-500">{label}</dt>
      <dd className={`min-w-0 text-right text-[14px] break-words ${children ? "text-ink-900" : "text-ink-400"} ${mono && children ? "font-mono text-[13px] tabular-nums" : ""}`}>
        {children || "Not known yet"}
      </dd>
    </div>
  );
}

// The shipment's facts under the countdown.
function KeyFacts({ shipment, now }: Loaded) {
  return (
    <section aria-labelledby="facts" className={CARD}>
      <h2 id="facts" className="sr-only">
        Key facts
      </h2>
      <LastFreeDay shipment={shipment} now={now} />
      <dl className="px-6 py-4">
        <Fact label="ETA" mono>
          {day(shipment.current_eta)}
        </Fact>
        <Fact label="Supplier">{shipment.supplier_name}</Fact>
        <Fact label="Vessel">{shipment.vessel}</Fact>
        <Fact label="Container" mono>
          {shipment.container_no}
        </Fact>
        <Fact label="Booking" mono>
          {shipment.booking_no}
        </Fact>
        <Fact label="B/L" mono>
          {shipment.bl_no}
        </Fact>
      </dl>
      {shipment.items.length > 0 && (
        <div className="border-t border-ink-900/[0.06] px-6 py-4">
          <h3 className="text-[13px] text-ink-500">Items</h3>
          <ul className="mt-2">
            {shipment.items.map((item, i) => (
              <li key={`${item.name}-${i}`} className="flex items-baseline justify-between gap-4 py-1 text-[14px] text-ink-900">
                <span className="min-w-0 truncate">{item.name}</span>
                <span className="shrink-0 font-mono text-[13px] text-ink-500 tabular-nums">{item.quantity.toLocaleString("en-US")}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

// One product's forecast: its risk, the dates and gap, why it matters, and what to do about it.
function ImpactRow({ product }: { product: ProductImpact }) {
  return (
    <li className="py-4" data-testid={`impact-${product.product_id}`}>
      <div className="flex items-start justify-between gap-4">
        <p className="min-w-0 pt-0.5 text-[14px] font-medium break-words text-ink-900">{product.name}</p>
        <RiskBadge level={product.risk_level} />
      </div>
      {product.stockout_date && (
        // Each figure stays whole when the line wraps on a narrow screen; it may break at the separators.
        <p className="mt-1 font-mono text-[12px] text-ink-500 tabular-nums">
          {impactFigures(product).map((f, i) => (
            <Fragment key={f}>
              {i > 0 && " · "}
              <span className="whitespace-nowrap">{f}</span>
            </Fragment>
          ))}
        </p>
      )}
      <p className="mt-2 text-[14px] leading-snug text-ink-700">{product.explanation}</p>
      {product.suggested_actions.length > 0 && (
        <div className="mt-3">
          <h4 className="text-[12px] text-ink-500">Suggested</h4>
          <ul className="mt-1 flex flex-wrap gap-x-4 gap-y-1">
            {product.suggested_actions.map((a) => (
              <li key={a} className="text-[13px] text-ink-900 before:mr-1.5 before:text-ink-400 before:content-['→']">
                {ACTION_LABEL[a] ?? a}
              </li>
            ))}
          </ul>
        </div>
      )}
    </li>
  );
}

// Whether stock lasts until this shipment can be sold, per product, worst first.
function Impact({ shipment }: { shipment: ShipmentDetail }) {
  return (
    <section aria-labelledby="impact" className={`${CARD} p-6`} data-testid="impact-panel">
      <div className="flex items-baseline justify-between gap-4">
        <h2 id="impact" className="text-[15px] font-medium text-ink-900">
          Stock impact
        </h2>
        {shipment.impact_assessed_at && (
          <p className="text-[12px] text-ink-400">
            Forecast <time dateTime={shipment.impact_assessed_at} className="font-mono tabular-nums">{shortDate(new Date(shipment.impact_assessed_at))}</time>
          </p>
        )}
      </div>
      {shipment.impact.length === 0 ? (
        <div className="mt-4 rounded-[12px] border border-dashed border-ink-900/[0.16] p-6">
          <p className="text-[15px] text-ink-900">No stock forecast yet</p>
          <p className="mt-2 text-[13px] text-ink-500">It appears once an update for this shipment is accepted.</p>
        </div>
      ) : (
        <ul className="mt-2 divide-y divide-ink-900/[0.06]">
          {shipment.impact.map((p) => (
            <ImpactRow key={p.product_id} product={p} />
          ))}
        </ul>
      )}
    </section>
  );
}

// Accepted facts, newest first, each linking to the email it came from.
function Timeline({ events, onOpenEmail }: { events: TimelineEntry[]; onOpenEmail: (id: number) => void }) {
  return (
    <section aria-labelledby="timeline" className={`${CARD} p-6`}>
      <h2 id="timeline" className="text-[15px] font-medium text-ink-900">
        Timeline
      </h2>
      {events.length === 0 ? (
        <div className="mt-4 rounded-[12px] border border-dashed border-ink-900/[0.16] p-6">
          <p className="text-[15px] text-ink-900">No accepted updates yet</p>
          <p className="mt-2 text-[13px] text-ink-500">Accept an update in Notifications and it lands here.</p>
        </div>
      ) : (
        <ol className="mt-2 divide-y divide-ink-900/[0.06]">
          {events.map((e) => (
            <li key={e.id} className="grid grid-cols-[64px_1fr] gap-x-4 py-4 sm:grid-cols-[72px_1fr_auto]">
              <time dateTime={e.occurred_at} className="pt-0.5 font-mono text-[13px] text-ink-500 tabular-nums">
                {shortDate(new Date(e.occurred_at))}
              </time>
              <div className="min-w-0">
                <p className="text-[14px] leading-snug text-ink-900">{e.description}</p>
                <p className="mt-1 text-[12px] text-ink-500">{EVENT_LABEL[e.event_type] ?? "Update"}</p>
              </div>
              <div className="col-start-2 mt-2 sm:col-start-3 sm:mt-0">
                {e.email_id !== null ? (
                  <button
                    type="button"
                    onClick={() => onOpenEmail(e.email_id as number)}
                    className="h-8 rounded-[var(--radius-control)] px-3 text-[13px] text-ink-500 underline-offset-4 transition-colors duration-100 hover:bg-ink-50 hover:text-ink-900 hover:underline active:bg-ink-100 max-sm:-ml-3 sm:-mr-3"
                  >
                    Source email
                  </button>
                ) : (
                  <span className="text-[12px] text-ink-400">No source</span>
                )}
              </div>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

// Tasks still open on this shipment: who we wait on and by when; late ones in sodium.
function Tasks({ tasks }: { tasks: OpenTask[] }) {
  return (
    <section aria-labelledby="tasks" className={`${CARD} p-6`}>
      <h2 id="tasks" className="text-[15px] font-medium text-ink-900">
        Open tasks
        {tasks.length > 0 && <span className="ml-2 font-mono text-[13px] font-normal text-ink-400 tabular-nums">{tasks.length}</span>}
      </h2>
      {tasks.length === 0 ? (
        <p className="mt-4 text-[14px] text-ink-500">Nothing waiting on anyone</p>
      ) : (
        <ul className="mt-2 divide-y divide-ink-900/[0.06]">
          {tasks.map((t) => {
            const late = t.status !== "waiting";
            return (
              <li key={t.id} className="flex items-center gap-4 py-3">
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[14px] text-ink-900">{t.description}</span>
                  <span className="block truncate text-[12px] text-ink-500">{t.party_name ? `Waiting on ${t.party_name}` : "No party yet"}</span>
                </span>
                <span className="shrink-0 text-right">
                  <span className="block font-mono text-[13px] text-ink-900 tabular-nums">{shortDate(new Date(t.due_at))}</span>
                  {late && <span className="block text-[11px] font-medium text-sodium-ink">{t.status === "overdue" ? "Overdue" : "Escalated"}</span>}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

// One shipment, live: where it is on the route, its facts and countdown, what happened and what is open.
export function ShipmentScreen({ id }: { id: number }) {
  const { getToken, isLoaded } = useAuth();
  const { onShipmentChange } = useNotifications();
  const [data, setData] = useState<Loaded | null>(null);
  const [error, setError] = useState<{ status: number; message: string } | null>(null);
  const [openEmail, setOpenEmail] = useState<number | null>(null);

  // Load the shipment. "now" is taken when it arrives so the countdown is judged against one moment.
  // A reload that fails keeps what is already shown.
  const load = useCallback(
    (isCancelled: () => boolean) =>
      getToken()
        .then((token) => getShipment(id, token))
        .then((shipment) => !isCancelled() && (setData({ shipment, now: new Date() }), setError(null)))
        .catch((e) => {
          if (isCancelled()) return;
          setError(e instanceof ApiError ? { status: e.status, message: e.message } : { status: 0, message: "Could not load this shipment" });
        }),
    [getToken, id],
  );

  // Load once Clerk is ready, and again when the stream says this shipment changed (or may have).
  useEffect(() => {
    if (!isLoaded) return;
    let cancelled = false;
    const isCancelled = () => cancelled;
    load(isCancelled);
    const unsubscribe = onShipmentChange((changed) => (changed === null || changed === id) && load(isCancelled));
    return () => {
      cancelled = true;
      unsubscribe();
    };
  }, [isLoaded, load, onShipmentChange, id]);

  const s = data?.shipment;

  return (
    <div className="min-h-dvh pb-16">
      <TopNav current="dashboard" />

      <main className="mx-auto w-full max-w-[1280px] px-6 pt-12 sm:px-8 sm:pt-16">
        <Link href="/dashboard" className="text-[13px] text-ink-500 underline-offset-4 transition-colors duration-100 hover:text-ink-900 hover:underline">
          Dashboard
        </Link>

        {error && !data ? (
          error.status === 404 ? (
            <div className="mt-6">
              <h1 className="text-[32px] leading-tight font-medium tracking-[-0.02em] text-ink-900">Shipment not found</h1>
              <p className="mt-2 text-[15px] text-ink-500">It may have been removed, or it belongs to another account.</p>
            </div>
          ) : (
            <p role="status" className="mt-6 text-[14px] text-sodium-ink">
              {error.message}
            </p>
          )
        ) : !data || !s ? (
          <p className="mt-6 text-[14px] text-ink-400">Loading shipment</p>
        ) : (
          <div className="fade-rise">
            <h1 className="mt-4 font-mono text-[32px] leading-tight font-medium tracking-[-0.02em] text-ink-900 tabular-nums sm:text-[40px]">
              {s.po_number}
            </h1>
            <p className="mt-2 text-[15px] text-ink-500">
              {STATUS_LABEL[s.status]}
              {s.current_eta && (
                <>
                  {" · ETA "}
                  <span className="font-mono tabular-nums">{day(s.current_eta)}</span>
                </>
              )}
              {" · "}
              {s.supplier_name}
            </p>

            <section aria-label="Status" className={`${CARD} mt-8 p-6`}>
              <RouteBar status={s.status} />
            </section>

            <div className="mt-8 grid items-start gap-8 lg:grid-cols-[minmax(0,1fr)_360px]">
              <div className="order-2 flex flex-col gap-8 lg:order-1">
                <DraftsPanel shipmentId={s.id} onOpenEmail={setOpenEmail} />
                <Impact shipment={s} />
                <Timeline events={s.timeline_events} onOpenEmail={setOpenEmail} />
                <Tasks tasks={s.tasks} />
              </div>
              <div className="order-1 lg:order-2">
                <KeyFacts shipment={s} now={data.now} />
              </div>
            </div>
          </div>
        )}
      </main>

      {openEmail !== null && <EmailSheet key={openEmail} emailId={openEmail} onClose={() => setOpenEmail(null)} />}
    </div>
  );
}
