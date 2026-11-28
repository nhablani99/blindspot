import type { Shipment } from "@/lib/api";

// "Oct 30" from an ISO date or timestamp, read in UTC so the day never shifts.
function shortDate(iso: string): string {
  return new Date(iso.length === 10 ? `${iso}T00:00:00Z` : iso).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

// The shipment a confirmed PO just opened: what is coming, from whom, and what it is waiting on.
export function ShipmentCard({ shipment }: { shipment: Shipment }) {
  const units = shipment.items.reduce((sum, i) => sum + i.quantity, 0);
  const title = shipment.items.length === 1 ? shipment.items[0].name : `${shipment.items.length} products`;

  return (
    <article className="fade-rise w-full max-w-[440px] rounded-[var(--radius-panel)] border border-white/[0.06] bg-ink-900 p-6 shadow-[0_8px_24px_rgba(18,17,19,0.12)]">
      <div className="flex items-baseline justify-between">
        <span className="font-mono text-[13px] text-ink-400">{shipment.po_number}</span>
        <span className="flex items-center gap-2 text-[13px] text-ink-200">
          <span className="size-1.5 rounded-full bg-clear" />
          Booked
        </span>
      </div>
      <p className="mt-3 text-[20px] leading-tight font-medium text-ink-50">{title}</p>
      <p className="mt-1 font-mono text-[13px] text-ink-400 tabular-nums">
        {units.toLocaleString("en-US")} units · {shipment.supplier_name}
        {shipment.supplier_created ? " (new contact)" : ""}
      </p>

      {shipment.items.length > 1 && (
        <ul className="mt-4 space-y-1 font-mono text-[13px] tabular-nums">
          {shipment.items.map((item, i) => (
            <li key={`${item.sku}-${i}`}className="flex justify-between gap-4 text-ink-400">
              <span className="truncate">
                {item.sku} <span className="text-ink-500">· {item.name}</span>
              </span>
              <span className="shrink-0 text-ink-200">{item.quantity.toLocaleString("en-US")}</span>
            </li>
          ))}
        </ul>
      )}

      <div className="mt-6 flex items-baseline justify-between">
        <span className="text-[13px] text-ink-400">Waiting on</span>
        <span className="font-mono text-[12px] text-ink-500">
          {shipment.expected_ready_date ? `Ready ${shortDate(shipment.expected_ready_date)}` : "Ready date unknown"}
        </span>
      </div>
      <ol className="mt-3 font-mono text-[13px] tabular-nums">
        {shipment.tasks.map((task) => (
          <li key={task.id} className="flex items-baseline justify-between gap-4 border-t border-white/[0.06] py-3">
            <span className="min-w-0">
              <span className="block text-ink-200">{task.description}</span>
              <span className="block truncate text-[12px] text-ink-500">
                {task.party_name ?? "Forwarder not assigned yet"}
              </span>
            </span>
            {/* An estimated date is drawn with the dashed blind-spot underline. */}
            <span
              className={`shrink-0 text-ink-50 ${shipment.due_dates_estimated ? "border-b border-dashed border-ink-500" : ""}`}
              title={shipment.due_dates_estimated ? "Estimated: no ready date was given" : undefined}
            >
              {shortDate(task.due_at)}
            </span>
          </li>
        ))}
      </ol>
      {shipment.due_dates_estimated && (
        <p className="mt-1 text-[12px] text-ink-500">Dates are estimates until the ready date is known</p>
      )}
    </article>
  );
}
