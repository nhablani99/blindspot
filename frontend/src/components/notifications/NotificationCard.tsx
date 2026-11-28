import Link from "next/link";
import type { NotificationItem } from "@/lib/api";
import { SpeakerIcon } from "@/components/po/icons";

const EVENT_LABEL: Record<string, string> = {
  vessel_change: "Vessel change",
  eta_change: "New ETA",
  customs_hold: "Customs hold",
  customs_cleared: "Customs cleared",
  document_received: "Document received",
  pickup_confirmed: "Pickup confirmed",
  delivered: "Delivered",
  other: "Update",
};

const FACTS: [key: string, label: string][] = [
  ["new_eta", "New ETA"],
  ["vessel", "Vessel"],
  ["container_no", "Container"],
  ["booking_no", "Booking"],
  ["bl_no", "B/L"],
];

// "Nov 24" from an ISO date or timestamp, read in UTC so the day never shifts.
export function shortDay(iso: string): string {
  return new Date(iso.length === 10 ? `${iso}T00:00:00Z` : iso).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

// How the email was tied to the shipment, in the user's words.
function linkedBy(n: NotificationItem): string {
  const pct = n.link_confidence != null ? ` (${Math.round(n.link_confidence * 100)}% match)` : "";
  return n.link_method === "exact" ? `Linked by shipment ID${pct}` : `Linked by PO reference${pct}`;
}

// A dashed tag: the logo's blind-spot bar, used where something deserves a second look.
function Flag({ tone, children }: { tone: "risk" | "neutral"; children: string }) {
  return (
    <span
      className={`inline-flex h-6 items-center rounded-[6px] border border-dashed px-2 text-[12px] ${
        tone === "risk" ? "border-sodium-ink/50 text-sodium-ink" : "border-ink-400 text-ink-700"
      }`}
    >
      {children}
    </span>
  );
}

type Props = {
  item: NotificationItem;
  busy: boolean;
  speech: "idle" | "loading" | "playing";
  onAccept: () => void;
  onReject: () => void;
  onSpeak: () => void;
  onOpenEmail: () => void;
};

// One pending update: what changed, the facts behind it, where it came from, and the review actions.
export function NotificationCard({ item, busy, speech, onAccept, onReject, onSpeak, onOpenEmail }: Props) {
  const facts = FACTS.filter(([key]) => typeof item.extracted[key] === "string" && item.extracted[key]);
  return (
    <article className="fade-rise flex min-w-0 flex-col rounded-[var(--radius-card)] border border-ink-900/[0.08] bg-white p-6">
      <div className="flex items-baseline justify-between gap-4">
        <p className="text-[13px] text-ink-500">
          {EVENT_LABEL[item.event_type] ?? "Update"} ·{" "}
          {item.conversation_id ? (
            <Link href={`/orders/${item.conversation_id}`} className="font-mono text-ink-900 underline-offset-4 hover:underline">
              {item.po_number}
            </Link>
          ) : (
            <span className="font-mono text-ink-900">{item.po_number}</span>
          )}
        </p>
        <time dateTime={item.email.received_at} className="shrink-0 font-mono text-[12px] text-ink-400 tabular-nums">
          {shortDay(item.email.received_at)}
        </time>
      </div>

      <p className="mt-3 text-[16px] leading-relaxed text-ink-900">{item.summary}</p>

      {facts.length > 0 && (
        <dl className="mt-4 flex flex-wrap gap-x-6 gap-y-2">
          {facts.map(([key, label]) => (
            <div key={key} className="flex items-baseline gap-2">
              <dt className="text-[12px] text-ink-500">{label}</dt>
              <dd className="font-mono text-[13px] text-ink-900 tabular-nums">
                {key === "new_eta" ? shortDay(String(item.extracted[key])) : String(item.extracted[key])}
              </dd>
            </div>
          ))}
        </dl>
      )}

      <div className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-2 text-[12px] text-ink-500">
        <button
          type="button"
          onClick={onOpenEmail}
          title="Open the source email"
          className="max-w-full min-w-0 truncate rounded-[4px] text-left underline decoration-ink-900/20 underline-offset-4 transition-colors duration-100 hover:text-ink-900 hover:decoration-ink-900"
        >
          <span className="sr-only">Source email: </span>
          {item.email.from_address} · &ldquo;{item.email.subject}&rdquo;
        </button>
        <span className="font-mono text-ink-400 tabular-nums">{linkedBy(item)}</span>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <span className="font-mono text-[12px] text-ink-700 tabular-nums">{Math.round(item.confidence * 100)}% confident</span>
        {item.check_closely && <Flag tone="neutral">Check this</Flag>}
        {item.email.folder === "spam" && <Flag tone="risk">From spam</Flag>}
      </div>

      {/* Pushes the actions to the bottom when cards share a grid row. */}
      <div aria-hidden className="flex-1" />

      <div className="mt-6 flex flex-wrap items-center gap-2 border-t border-ink-900/[0.06] pt-4">
        <button
          type="button"
          onClick={onAccept}
          disabled={busy}
          className="h-9 rounded-full bg-ink-900 px-4 text-[14px] font-medium text-paper transition-[background-color,transform,opacity] duration-100 hover:bg-ink-700 active:scale-[0.97] disabled:opacity-40"
        >
          Accept
        </button>
        <button
          type="button"
          onClick={onReject}
          disabled={busy}
          className="h-9 rounded-full border border-ink-900/10 px-4 text-[14px] text-ink-900 transition-[background-color,transform,opacity] duration-100 hover:bg-ink-50 active:scale-[0.97] disabled:opacity-40"
        >
          Reject
        </button>
        <button
          type="button"
          onClick={onSpeak}
          aria-pressed={speech === "playing"}
          className="ml-auto inline-flex h-9 items-center gap-2 rounded-full px-3 text-[13px] text-ink-500 transition-colors duration-100 hover:bg-ink-50 hover:text-ink-900 active:bg-ink-100"
        >
          <SpeakerIcon />
          {speech === "playing" ? "Stop" : speech === "loading" ? "Loading audio" : "Read aloud"}
        </button>
      </div>
    </article>
  );
}
