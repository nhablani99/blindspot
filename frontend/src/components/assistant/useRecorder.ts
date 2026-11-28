"use client";

import { useCallback, useEffect, useRef, useState } from "react";

export type RecorderState = "idle" | "recording";

const MAX_SECONDS = 60; // long enough for a question; keeps the upload well under the server's limit

// The best audio type this browser can record that the server accepts.
function pickType(): string | undefined {
  if (typeof MediaRecorder === "undefined") return undefined;
  return ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg"].find((t) => MediaRecorder.isTypeSupported(t));
}

// Record one spoken question from the microphone. Every finished recording, whether stopped by the
// user or by the time limit, goes to `onRecorded` (null when nothing was captured).
export function useRecorder(onRecorded: (audio: Blob | null) => void) {
  const [state, setState] = useState<RecorderState>("idle");
  const [seconds, setSeconds] = useState(0);
  const recorder = useRef<MediaRecorder | null>(null);
  const timer = useRef<ReturnType<typeof setInterval> | null>(null);
  const deliver = useRef(onRecorded);

  // Always hand recordings to the latest callback.
  useEffect(() => {
    deliver.current = onRecorded;
  }, [onRecorded]);

  // Release the microphone and the timer.
  const release = useCallback(() => {
    if (timer.current) clearInterval(timer.current);
    timer.current = null;
    recorder.current?.stream.getTracks().forEach((track) => track.stop());
    recorder.current = null;
    setState("idle");
  }, []);

  // Stop recording; the audio arrives through onRecorded.
  const stop = useCallback(() => {
    if (recorder.current && recorder.current.state !== "inactive") recorder.current.stop();
  }, []);

  // Ask for the microphone and start recording; throws when it is refused or unavailable.
  const start = useCallback(async () => {
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      throw new Error("This browser cannot record audio");
    }
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const type = pickType();
    const rec = new MediaRecorder(stream, type ? { mimeType: type } : undefined);
    const chunks: Blob[] = [];
    rec.ondataavailable = (e) => {
      if (e.data.size > 0) chunks.push(e.data);
    };
    rec.onstop = () => {
      release();
      deliver.current(chunks.length ? new Blob(chunks, { type: rec.mimeType || type || "audio/webm" }) : null);
    };
    recorder.current = rec;
    rec.start();
    setSeconds(0);
    setState("recording");
    const startedAt = Date.now();
    timer.current = setInterval(() => {
      const elapsed = Math.floor((Date.now() - startedAt) / 1000);
      setSeconds(elapsed);
      if (elapsed >= MAX_SECONDS) rec.stop();
    }, 250);
  }, [release]);

  // Never leave the microphone on when the panel closes: drop the recording and release it.
  useEffect(
    () => () => {
      if (recorder.current) recorder.current.onstop = null;
      release();
    },
    [release],
  );

  return { state, seconds, start, stop };
}
