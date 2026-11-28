"use client";

import Link from "next/link";
import { useState } from "react";
import { useAuth } from "@clerk/nextjs";
import { ApiError, runIntake, type IntakeRunResult } from "@/lib/api";
import { TopNav } from "@/components/nav/TopNav";
import { useNotifications } from "./NotificationsProvider";
import { ReviewQueue } from "./ReviewQueue";
import { useReviewActions } from "./useReviewActions";

// What an inbox check found, in one line.
function describeRun(r: IntakeRunResult): string {
  if (r.processed === 0 && r.failed === 0) return "Checked inbox: no new email";
  const parts = [`${r.linked} new`];
  if (r.unlinked) parts.push(`${r.unlinked} unlinked`);
  if (r.failed) parts.push(`${r.failed} could not be read`);
  return `Checked inbox: ${parts.join(" · ")}`;
}

// Notifications: every pending update to accept or reject, live, and a way to check the inbox.
export function NotificationsScreen() {
  const { getToken } = useAuth();
  const { refresh } = useNotifications();
  const actions = useReviewActions();
  const [checking, setChecking] = useState(false);

  // Run the intake agent, show what it found, and pull the new cards in right away.
  async function checkInbox() {
    setChecking(true);
    try {
      const result = await runIntake(await getToken());
      actions.setMessage({ text: describeRun(result), tone: result.failed ? "error" : "info" });
      refresh();
    } catch (e) {
      actions.setMessage({ text: e instanceof ApiError ? e.message : "Could not check the inbox", tone: "error" });
    } finally {
      setChecking(false);
    }
  }

  return (
    <div className="min-h-dvh pb-16">
      <TopNav current="notifications" />
      <main className="mx-auto w-full max-w-[880px] px-6 pt-12 sm:px-8 sm:pt-16">
        <div className="flex items-start justify-between gap-4">
          <div>
            <h1 className="text-[32px] leading-tight font-medium tracking-[-0.02em] text-ink-900 sm:text-[40px]">Notifications</h1>
            <p className="mt-2 text-[15px] leading-relaxed text-ink-500">
              Updates read from your email. Nothing changes until you accept it.
            </p>
            {/* Phones have no room for Channels in the nav, so it is reached from here. */}
            <Link
              href="/channels"
              className="mt-3 inline-flex h-8 items-center text-[14px] text-ink-900 underline decoration-ink-900/20 underline-offset-4 transition-colors duration-100 hover:decoration-ink-900 sm:hidden"
            >
              Team channels
            </Link>
          </div>
          <button
            type="button"
            onClick={checkInbox}
            disabled={checking}
            className="h-10 shrink-0 rounded-full border border-ink-900/10 bg-white px-4 text-[14px] text-ink-900 transition-[background-color,transform,opacity] duration-100 hover:bg-ink-50 active:scale-[0.97] disabled:opacity-50"
          >
            {checking ? "Checking inbox" : "Check inbox"}
          </button>
        </div>

        <div className="mt-6">
          <ReviewQueue
            actions={actions}
            layout="list"
            empty={
              // The logo's dashed bar again: nothing in view right now.
              <div className="fade-rise rounded-[var(--radius-panel)] border border-dashed border-ink-900/[0.16] p-8">
                <p className="text-[17px] font-medium text-ink-900">Nothing to review</p>
                <p className="mt-2 max-w-[460px] text-[14px] leading-relaxed text-ink-500">
                  When an email changes something about a shipment, it shows up here to accept or reject.
                </p>
              </div>
            }
          />
        </div>
      </main>
    </div>
  );
}
