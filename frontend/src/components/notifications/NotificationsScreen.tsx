"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useAuth } from "@clerk/nextjs";
import {
  ApiError,
  NOTIFICATIONS_CHANGED,
  acceptNotification,
  listNotifications,
  rejectNotification,
  runIntake,
  speakNotification,
  type IntakeRunResult,
  type NotificationItem,
  type ReviewResult,
} from "@/lib/api";
import { TopNav } from "@/components/nav/TopNav";
import { NotificationCard, shortDay } from "./NotificationCard";

const FIELD_WORDS: Record<string, string> = {
  container_no: "container",
  booking_no: "booking",
  bl_no: "B/L",
};

// What accepting did, in one line: "ETA now Nov 24 · vessel MSC Aurora · container MSKU7731026".
function describeAccept(po: string, r: ReviewResult): string {
  const parts = Object.entries(r.applied).map(([field, value]) =>
    field === "current_eta"
      ? `ETA now ${shortDay(value)}`
      : field === "vessel"
        ? `vessel ${value}`
        : field === "status"
          ? `status ${value.replace(/_/g, " ")}`
          : `${FIELD_WORDS[field] ?? field} ${value}`,
  );
  // An older or passing mention did not overwrite what the shipment already knows; say what was kept.
  const shown = (field: string, value: string) => (field === "current_eta" ? shortDay(value) : value);
  const word = (field: string) => (field === "current_eta" ? "ETA" : (FIELD_WORDS[field] ?? field));
  const clashes = r.conflicts.map(
    (c) => `kept ${word(c.field)} ${shown(c.field, c.kept)}; the email said ${shown(c.field, c.ignored)}`,
  );
  return [`Accepted ${po}`, ...(parts.length ? parts : ["nothing on the shipment needed changing"]), ...clashes].join(" · ");
}

// What an inbox check found, in one line.
function describeRun(r: IntakeRunResult): string {
  if (r.processed === 0 && r.failed === 0) return "Checked inbox: no new email";
  const parts = [`${r.linked} new`];
  if (r.unlinked) parts.push(`${r.unlinked} unlinked`);
  if (r.failed) parts.push(`${r.failed} could not be read`);
  return `Checked inbox: ${parts.join(" · ")}`;
}

// Tell the nav badge to refetch.
function announceChange() {
  window.dispatchEvent(new Event(NOTIFICATIONS_CHANGED));
}

// Notifications: pending updates to accept or reject, read aloud, and a way to check the inbox.
export function NotificationsScreen() {
  const { getToken, isLoaded } = useAuth();
  const [items, setItems] = useState<NotificationItem[] | null>(null);
  const [message, setMessage] = useState<{ text: string; tone: "info" | "error" } | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [checking, setChecking] = useState(false);
  const [speech, setSpeech] = useState<{ id: number; state: "loading" | "playing" } | null>(null);
  const audio = useRef<{ el: HTMLAudioElement; url: string } | null>(null);

  // Load (or reload) the pending list.
  const load = useCallback(async () => {
    try {
      setItems(await listNotifications(await getToken()));
    } catch (e) {
      setItems((current) => current ?? []);
      setMessage({ text: e instanceof ApiError ? e.message : "Could not load notifications", tone: "error" });
    }
  }, [getToken]);

  // First load once Clerk can hand out a token.
  useEffect(() => {
    if (!isLoaded) return;
    let cancelled = false;
    getToken()
      .then(listNotifications)
      .then((list) => !cancelled && setItems(list))
      .catch((e) => {
        if (cancelled) return;
        setItems([]);
        setMessage({ text: e instanceof ApiError ? e.message : "Could not load notifications", tone: "error" });
      });
    return () => {
      cancelled = true;
    };
  }, [isLoaded, getToken]);

  // Stop and release any audio that is playing.
  const stopAudio = useCallback(() => {
    if (audio.current) {
      audio.current.el.pause();
      URL.revokeObjectURL(audio.current.url);
      audio.current = null;
    }
    setSpeech(null);
  }, []);
  useEffect(() => stopAudio, [stopAudio]);

  // Accept or reject one update, then drop it from the list and refresh the badge.
  async function review(item: NotificationItem, action: "accept" | "reject") {
    setBusyId(item.id);
    try {
      const token = await getToken();
      const result = action === "accept" ? await acceptNotification(item.id, token) : await rejectNotification(item.id, token);
      setItems((list) => list?.filter((n) => n.id !== item.id) ?? null);
      setMessage({
        text: action === "accept" ? describeAccept(item.po_number, result) : `Rejected the ${item.po_number} update. The shipment is unchanged`,
        tone: "info",
      });
      if (speech?.id === item.id) stopAudio();
      announceChange();
    } catch (e) {
      setMessage({ text: e instanceof ApiError ? e.message : "Something went wrong. Try again", tone: "error" });
      if (e instanceof ApiError && e.status === 409) void load(); // someone else reviewed it already
    } finally {
      setBusyId(null);
    }
  }

  // Play a notification's summary; pressing again stops it. Only one plays at a time.
  async function speak(item: NotificationItem) {
    if (speech?.id === item.id) return stopAudio();
    stopAudio();
    setSpeech({ id: item.id, state: "loading" });
    try {
      const blob = await speakNotification(item.id, await getToken());
      const url = URL.createObjectURL(blob);
      const el = new Audio(url);
      el.onended = stopAudio;
      audio.current = { el, url };
      await el.play();
      setSpeech({ id: item.id, state: "playing" });
    } catch (e) {
      stopAudio();
      setMessage({ text: e instanceof ApiError ? e.message : "Could not play the audio", tone: "error" });
    }
  }

  // Run the intake agent, then show what it found.
  async function checkInbox() {
    setChecking(true);
    try {
      const result = await runIntake(await getToken());
      setMessage({ text: describeRun(result), tone: result.failed ? "error" : "info" });
      await load();
      announceChange();
    } catch (e) {
      setMessage({ text: e instanceof ApiError ? e.message : "Could not check the inbox", tone: "error" });
    } finally {
      setChecking(false);
    }
  }

  const checkButton = (
    <button
      type="button"
      onClick={checkInbox}
      disabled={checking}
      className="h-10 shrink-0 rounded-full border border-ink-900/10 bg-white px-4 text-[14px] text-ink-900 transition-[background-color,transform,opacity] duration-100 hover:bg-ink-50 active:scale-[0.97] disabled:opacity-50"
    >
      {checking ? "Checking inbox" : "Check inbox"}
    </button>
  );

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
          </div>
          {checkButton}
        </div>

        <p role="status" className={`mt-6 min-h-5 text-[14px] ${message?.tone === "error" ? "text-sodium-ink" : "text-ink-700"}`}>
          {message?.text ?? ""}
        </p>

        {items === null ? (
          <p className="mt-6 text-[14px] text-ink-400">Loading notifications</p>
        ) : items.length === 0 ? (
          // The logo's dashed bar again: nothing in view right now.
          <div className="fade-rise mt-6 rounded-[var(--radius-panel)] border border-dashed border-ink-900/[0.16] p-8">
            <p className="text-[17px] font-medium text-ink-900">Nothing to review</p>
            <p className="mt-2 max-w-[460px] text-[14px] leading-relaxed text-ink-500">
              When an email changes something about a shipment, it shows up here to accept or reject.
            </p>
          </div>
        ) : (
          <div className="fade-rise mt-6 flex flex-col gap-4">
            {items.map((item) => (
              <NotificationCard
                key={item.id}
                item={item}
                busy={busyId === item.id}
                speech={speech?.id === item.id ? speech.state : "idle"}
                onAccept={() => review(item, "accept")}
                onReject={() => review(item, "reject")}
                onSpeak={() => speak(item)}
              />
            ))}
          </div>
        )}
      </main>
    </div>
  );
}
