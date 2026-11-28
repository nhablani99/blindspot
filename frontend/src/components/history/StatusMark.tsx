import type { ConversationSummary } from "@/lib/api";

type Props = { status: ConversationSummary["status"]; tone: "dark" | "light" };

// The logo's two bars as an order's status: solid once the shipment is booked, dashed while it is a draft.
export function StatusMark({ status, tone }: Props) {
  const booked = tone === "dark" ? "bg-ink-200" : "bg-ink-900";
  const draft = tone === "dark" ? "border border-dashed border-ink-400" : "border border-dashed border-ink-500";
  return (
    <>
      <span aria-hidden className={`h-3.5 w-[5px] shrink-0 rounded-[2px] ${status === "booked" ? booked : draft}`} />
      <span className="sr-only">{status === "booked" ? "Booked:" : "Draft:"}</span>
    </>
  );
}
