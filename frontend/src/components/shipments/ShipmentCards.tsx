"use client";

import Link from "next/link";
import type { ShipmentCard } from "@/lib/api";
import { parseDay, shortDate } from "@/components/dashboard/deadlines";
import { RiskBadge } from "./RiskBadge";
import { RouteBar } from "./RouteBar";
import { STATUS_LABEL } from "./tracking";

// One shipment as a card: PO, stockout risk, main product, where it is on the route and when it
// arrives. The risk slot has a fixed height so a badge appearing never moves the card; a shipment
// that is covered, or not forecast yet, leaves it empty so only real risk draws the eye.
function Card({ shipment }: { shipment: ShipmentCard }) {
  return (
    <Link
      href={`/dashboard/shipments/${shipment.id}`}
      data-testid={`shipment-${shipment.id}`}
      className="flex h-full flex-col rounded-[var(--radius-card)] border border-ink-900/[0.08] bg-white p-5 transition-colors duration-100 hover:border-ink-900/[0.16] hover:bg-ink-50/60 active:bg-ink-50"
    >
      <div className="flex h-6 items-center justify-between gap-3">
        <span className="font-mono text-[13px] text-ink-500 tabular-nums">{shipment.po_number}</span>
        <span data-slot="risk" className="flex h-6 items-center">
          {shipment.risk_level && shipment.risk_level !== "none" && <RiskBadge level={shipment.risk_level} />}
        </span>
      </div>
      <p className="mt-2 truncate text-[15px] text-ink-900">
        {shipment.product ?? <span className="text-ink-400">No items yet</span>}
        {shipment.more_products > 0 && <span className="text-ink-500"> +{shipment.more_products} more</span>}
      </p>
      <div className="mt-auto pt-6">
        <RouteBar status={shipment.status} compact />
        <div className="mt-3 flex items-baseline justify-between gap-3 text-[13px]">
          <span className={shipment.status === "customs_hold" ? "font-medium text-sodium-ink" : "text-ink-900"}>
            {STATUS_LABEL[shipment.status]}
          </span>
          <span className="font-mono text-ink-500 tabular-nums">
            {shipment.current_eta ? `ETA ${shortDate(parseDay(shipment.current_eta))}` : "ETA not known"}
          </span>
        </div>
      </div>
    </Link>
  );
}

// Every shipment as a card, soonest arrival first.
export function ShipmentCards({ shipments, failed }: { shipments: ShipmentCard[] | null; failed: boolean }) {
  return (
    <section aria-labelledby="shipments" className="mt-10">
      <h2 id="shipments" className="text-[15px] font-medium text-ink-900">
        Shipments
        {shipments && shipments.length > 0 && (
          <span className="ml-2 font-mono text-[13px] font-normal text-ink-400 tabular-nums">{shipments.length}</span>
        )}
      </h2>
      <div className="mt-4">
        {failed && !shipments ? (
          <p role="status" className="text-[14px] text-sodium-ink">
            Could not load your shipments. Check your connection and reload the page
          </p>
        ) : !shipments ? (
          <p className="text-[14px] text-ink-400">Loading shipments</p>
        ) : shipments.length === 0 ? (
          <div className="rounded-[12px] border border-dashed border-ink-900/[0.16] p-6">
            <p className="text-[15px] text-ink-900">No shipments yet</p>
            <p className="mt-2 text-[13px] text-ink-500">Confirm an order and its shipment appears here.</p>
          </div>
        ) : (
          <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {shipments.map((s) => (
              <li key={s.id}>
                <Card shipment={s} />
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}
