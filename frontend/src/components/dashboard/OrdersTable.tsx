import Link from "next/link";
import type { OrderRow } from "@/lib/api";
import { STAGES, markersFor, shortDate, type Marker } from "./deadlines";

// A deadline cell: its date, and the word "Overdue" when late, so state never relies on colour.
function DueCell({ marker }: { marker?: Marker }) {
  if (!marker) return <td className="px-4 py-3 text-ink-400">—</td>;
  return (
    <td className="px-4 py-3 font-mono text-[13px] tabular-nums">
      <span className={marker.state === "overdue" ? "text-sodium-ink" : marker.state === "done" ? "text-ink-400" : "text-ink-900"}>
        {shortDate(marker.date)}
        {marker.state === "overdue" && " · Overdue"}
        {marker.state === "done" && " · Done"}
      </span>
    </td>
  );
}

// The timeline's data as a table: the accessible view of the same orders.
export function OrdersTable({ orders, now }: { orders: OrderRow[]; now: Date }) {
  const stageLabel = Object.fromEntries(STAGES.map((s) => [s.key, s.label]));
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-[14px]">
        <thead className="text-[12px] text-ink-500">
          <tr className="border-b border-ink-900/[0.08]">
            {["Order", "Supplier", "Units", "Invoice due", "Booking due", "Cargo ready", "Stage"].map((h) => (
              <th key={h} scope="col" className={`px-4 py-2 font-normal ${h === "Units" ? "text-right" : ""}`}>
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-ink-900/[0.06]">
          {orders.map((order, i) => {
            const markers = markersFor(order, now);
            const find = (kind: Marker["kind"]) => markers.find((m) => m.kind === kind);
            return (
              <tr key={`${order.title}-${i}`}>
                <th scope="row" className="px-4 py-3 font-normal">
                  {order.conversation_id ? (
                    <Link href={`/orders/${order.conversation_id}`} className="text-ink-900 underline-offset-4 hover:underline">
                      {order.po_number ?? order.title}
                    </Link>
                  ) : (
                    (order.po_number ?? order.title)
                  )}
                </th>
                <td className="px-4 py-3 text-ink-700">{order.supplier_name}</td>
                <td className="px-4 py-3 text-right font-mono text-[13px] text-ink-900 tabular-nums">
                  {order.units?.toLocaleString("en-US")}
                </td>
                <DueCell marker={find("invoice")} />
                <DueCell marker={find("booking")} />
                <DueCell marker={find("ready")} />
                <td className="px-4 py-3 text-ink-700">{stageLabel[order.stage]}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
