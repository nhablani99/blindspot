"use client";

import { useState, type ReactNode } from "react";
import { EmailSheet } from "./EmailSheet";
import { NotificationCard } from "./NotificationCard";
import { useNotifications } from "./NotificationsProvider";
import type { ReviewActions } from "./useReviewActions";

type Props = {
  actions: ReviewActions;
  layout: "list" | "grid";
  empty: ReactNode; // shown when the snapshot has arrived and nothing is pending
};

// The live pending updates as cards, the outcome of the last action, and the source-email sheet.
export function ReviewQueue({ actions, layout, empty }: Props) {
  const { items, connected } = useNotifications();
  const [openEmail, setOpenEmail] = useState<number | null>(null);
  const { message } = actions;

  return (
    <>
      <p role="status" className={`min-h-5 text-[14px] ${message?.tone === "error" ? "text-sodium-ink" : "text-ink-700"}`}>
        {message?.text ?? (items !== null && !connected ? "Reconnecting to live updates" : "")}
      </p>

      {items === null ? (
        <p className="mt-2 text-[14px] text-ink-400">Loading notifications</p>
      ) : items.length === 0 ? (
        <div className="mt-2">{empty}</div>
      ) : (
        <div className={`mt-2 grid gap-4 ${layout === "grid" ? "xl:grid-cols-2" : ""}`}>
          {items.map((item) => (
            <NotificationCard
              key={item.id}
              item={item}
              busy={actions.busyId === item.id}
              speech={actions.speechFor(item.id)}
              onAccept={() => actions.decide(item, "accept")}
              onReject={() => actions.decide(item, "reject")}
              onSpeak={() => actions.speak(item)}
              onOpenEmail={() => setOpenEmail(item.email.id)}
            />
          ))}
        </div>
      )}

      {openEmail !== null && <EmailSheet key={openEmail} emailId={openEmail} onClose={() => setOpenEmail(null)} />}
    </>
  );
}
