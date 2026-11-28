"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useAuth } from "@clerk/nextjs";
import { ApiError, decideUpdate, speakUpdate, type Decision, type NotificationItem, type ReviewResult } from "@/lib/api";
import { useNotifications } from "./NotificationsProvider";
import { shortDay } from "./NotificationCard";

export type ReviewMessage = { text: string; tone: "info" | "error" };
export type SpeechState = "idle" | "loading" | "playing";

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

// Accept, reject and read aloud for notification cards, with one status line for their outcome.
export function useReviewActions() {
  const { getToken } = useAuth();
  const { drop, refresh } = useNotifications();
  const [message, setMessage] = useState<ReviewMessage | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [speech, setSpeech] = useState<{ id: number; state: "loading" | "playing" } | null>(null);
  const audio = useRef<{ el: HTMLAudioElement; url: string } | null>(null);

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

  // Accept or reject one update, then take its card away.
  async function decide(item: NotificationItem, decision: Decision) {
    setBusyId(item.id);
    try {
      const result = await decideUpdate(item.id, decision, await getToken());
      drop(item.id);
      setMessage({
        text: decision === "accept" ? describeAccept(item.po_number, result) : `Rejected the ${item.po_number} update. The shipment is unchanged`,
        tone: "info",
      });
      if (speech?.id === item.id) stopAudio();
    } catch (e) {
      setMessage({ text: e instanceof ApiError ? e.message : "Something went wrong. Try again", tone: "error" });
      if (e instanceof ApiError && e.status === 409) refresh(); // decided in another tab already
    } finally {
      setBusyId(null);
    }
  }

  // Play an update's summary; pressing again stops it. Only one plays at a time.
  async function speak(item: NotificationItem) {
    if (speech?.id === item.id) return stopAudio();
    stopAudio();
    setSpeech({ id: item.id, state: "loading" });
    try {
      const blob = await speakUpdate(item.id, await getToken());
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

  // The read-aloud state of one card.
  const speechFor = (id: number): SpeechState => (speech?.id === id ? speech.state : "idle");

  return { message, setMessage, busyId, speechFor, decide, speak };
}

export type ReviewActions = ReturnType<typeof useReviewActions>;
