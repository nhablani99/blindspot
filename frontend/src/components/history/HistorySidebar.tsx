"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import type { ConversationSummary } from "@/lib/api";
import { PlusIcon, TrashIcon } from "@/components/po/icons";
import { groupByDay, timeLabel } from "./groups";
import { StatusMark } from "./StatusMark";

type Props = {
  conversations: ConversationSummary[] | null; // null while loading
  activeId: number | null;
  onNewOrder: () => void;
  onNavigate?: () => void; // lets the mobile sheet close after a pick
  onDelete: (conversation: ConversationSummary) => Promise<void>; // rejects with a message to show
};

type RowProps = {
  conversation: ConversationSummary;
  active: boolean;
  onNavigate?: () => void;
  onDelete: (conversation: ConversationSummary) => Promise<void>;
};

// One order in the history: a link to it, and a delete button that asks inline before deleting.
function HistoryRow({ conversation: c, active, onNavigate, onDelete }: RowProps) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const deleteButton = useRef<HTMLButtonElement>(null);
  const cancelButton = useRef<HTMLButtonElement>(null);

  // Asking moves focus to Cancel, the safe choice; backing out returns it to the bin.
  useEffect(() => {
    if (confirming) cancelButton.current?.focus();
  }, [confirming]);

  // Leave the question without deleting.
  function cancel() {
    setConfirming(false);
    setError(null);
    requestAnimationFrame(() => deleteButton.current?.focus());
  }

  // Delete for real; on failure the question stays open with the reason.
  async function confirm() {
    setBusy(true);
    setError(null);
    try {
      await onDelete(c);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not delete this order");
      setBusy(false);
    }
  }

  if (confirming) {
    return (
      <li
        className="rounded-[8px] bg-white/[0.07] px-2 py-2.5"
        onKeyDown={(e) => e.key === "Escape" && !busy && cancel()}
      >
        <p className="truncate text-[14px] text-ink-50">Delete {c.title}?</p>
        <p className="mt-0.5 text-[12px] leading-snug text-ink-400">
          {c.status === "booked" ? "Only the chat is deleted. The shipment stays on your Dashboard." : "This draft can't be recovered."}
        </p>
        {error && (
          <p role="alert" className="mt-1.5 text-[12px] leading-snug text-sodium">
            {error}
          </p>
        )}
        <div className="mt-2 flex gap-2">
          <button
            type="button"
            onClick={confirm}
            disabled={busy}
            className="h-8 rounded-full bg-ink-50 px-3 text-[13px] font-medium text-ink-900 transition-[background-color,transform,opacity] duration-100 hover:bg-white active:scale-[0.97] disabled:opacity-50"
          >
            {busy ? "Deleting" : "Delete"}
          </button>
          <button
            ref={cancelButton}
            type="button"
            onClick={cancel}
            disabled={busy}
            className="h-8 rounded-full px-3 text-[13px] text-ink-200 transition-colors duration-100 hover:bg-white/[0.06] hover:text-ink-50 disabled:opacity-50"
          >
            Cancel
          </button>
        </div>
      </li>
    );
  }

  return (
    <li className="group flex items-center gap-0.5">
      <Link
        href={`/orders/${c.id}`}
        onClick={onNavigate}
        aria-current={active ? "page" : undefined}
        className={`flex h-9 min-w-0 flex-1 items-center gap-3 rounded-[8px] px-2 text-[14px] transition-colors duration-100 ${
          active
            ? "bg-white/[0.07] text-ink-50 shadow-[inset_0_1px_0_rgba(255,255,255,0.06)]"
            : "text-ink-200 hover:bg-white/[0.04] hover:text-ink-50 active:bg-white/[0.07]"
        }`}
      >
        <StatusMark status={c.status} tone="dark" />
        <span className="min-w-0 flex-1 truncate">{c.title}</span>
        <span className="shrink-0 font-mono text-[12px] text-ink-500 tabular-nums">{timeLabel(c.updated_at)}</span>
      </Link>
      {/* Shown on hover or keyboard focus with a mouse; always shown on touch screens, which have no hover. */}
      <button
        ref={deleteButton}
        type="button"
        onClick={() => setConfirming(true)}
        aria-label={`Delete ${c.title}`}
        className="flex size-8 shrink-0 items-center justify-center rounded-[8px] text-ink-500 opacity-0 transition-[color,background-color,opacity] duration-100 group-hover:opacity-100 hover:bg-white/[0.06] hover:text-ink-50 focus-visible:opacity-100 [@media(hover:none)]:opacity-100"
      >
        <TrashIcon />
      </button>
    </li>
  );
}

// Black history column: one row per order conversation, newest first, grouped by day.
export function HistorySidebar({ conversations, activeId, onNewOrder, onNavigate, onDelete }: Props) {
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
                {group.items.map((c) => (
                  <HistoryRow key={c.id} conversation={c} active={c.id === activeId} onNavigate={onNavigate} onDelete={onDelete} />
                ))}
              </ul>
            </section>
          ))
        )}
      </div>
    </nav>
  );
}
