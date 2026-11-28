"use client";

import Link from "next/link";
import { useNotifications } from "@/components/notifications/NotificationsProvider";
import { ReviewQueue } from "@/components/notifications/ReviewQueue";
import { useReviewActions } from "@/components/notifications/useReviewActions";

// Pending updates on the dashboard, arriving live. Hidden while there is nothing to review, but it
// stays long enough to show what the last accept or reject did.
export function NeedsReview() {
  const { items } = useNotifications();
  const actions = useReviewActions();
  const count = items?.length ?? 0;
  if (count === 0 && !actions.message) return null;

  return (
    <section aria-labelledby="needs-review" className="mt-10">
      <div className="flex items-baseline justify-between gap-4">
        <h2 id="needs-review" className="text-[15px] font-medium text-ink-900">
          Needs review
          {count > 0 && <span className="ml-2 font-mono text-[13px] font-normal text-sodium-ink tabular-nums">{count}</span>}
        </h2>
        <Link href="/notifications" className="text-[13px] text-ink-500 underline-offset-4 transition-colors duration-100 hover:text-ink-900 hover:underline">
          All notifications
        </Link>
      </div>
      <div className="mt-1">
        <ReviewQueue actions={actions} layout="grid" empty={<p className="text-[14px] text-ink-500">Nothing left to review</p>} />
      </div>
    </section>
  );
}
