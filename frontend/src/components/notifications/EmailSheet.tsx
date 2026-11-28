"use client";

import { useEffect, useRef, useState } from "react";
import { useAuth } from "@clerk/nextjs";
import { ApiError, getEmail, type EmailDetail } from "@/lib/api";
import { CloseIcon } from "@/components/po/icons";

// "Nov 27, 09:30" in UTC, the same clock the cards use.
function stamp(iso: string): string {
  return new Date(iso).toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
    timeZone: "UTC",
  });
}

// The email a notification came from, in a sheet from the right edge. A native modal dialog gives
// the focus trap, Escape to close and the inert page behind it.
export function EmailSheet({ emailId, onClose }: { emailId: number; onClose: () => void }) {
  const { getToken } = useAuth();
  const dialog = useRef<HTMLDialogElement>(null);
  const [email, setEmail] = useState<EmailDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Open as a modal on mount.
  useEffect(() => {
    dialog.current?.showModal();
  }, []);

  // Load the email.
  useEffect(() => {
    let cancelled = false;
    getToken()
      .then((token) => getEmail(emailId, token))
      .then((e) => !cancelled && setEmail(e))
      .catch((e) => !cancelled && setError(e instanceof ApiError ? e.message : "Could not load the email"));
    return () => {
      cancelled = true;
    };
  }, [emailId, getToken]);

  return (
    <dialog
      ref={dialog}
      aria-labelledby="email-sheet-title"
      onClose={onClose}
      // A click on the backdrop (the dialog element itself, outside the panel) closes it.
      onClick={(e) => e.target === dialog.current && dialog.current?.close()}
      className="sheet-in fixed inset-y-0 right-0 left-auto m-0 h-dvh max-h-dvh w-full max-w-[560px] bg-paper p-0 text-ink-900 backdrop:bg-ink-950/30"
    >
      <div className="flex h-full flex-col">
        <div className="flex h-16 shrink-0 items-center justify-between gap-4 border-b border-ink-900/[0.08] px-6">
          <h2 id="email-sheet-title" className="text-[15px] font-medium">
            Source email
          </h2>
          <button
            type="button"
            onClick={() => dialog.current?.close()}
            aria-label="Close"
            className="inline-flex size-9 items-center justify-center rounded-full text-ink-500 transition-colors duration-100 hover:bg-ink-50 hover:text-ink-900 active:bg-ink-100"
          >
            <CloseIcon />
          </button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto px-6 py-6">
          {error ? (
            <p role="status" className="text-[14px] text-sodium-ink">
              {error}
            </p>
          ) : !email ? (
            <p className="text-[14px] text-ink-400">Loading email</p>
          ) : (
            <article>
              <p className="text-[17px] leading-snug font-medium">{email.subject}</p>
              <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-[13px] text-ink-500">
                <span className="min-w-0 break-all">{email.from_address}</span>
                <time dateTime={email.received_at} className="font-mono text-[12px] text-ink-400 tabular-nums">
                  {stamp(email.received_at)} UTC
                </time>
                {email.folder === "spam" && (
                  <span className="inline-flex h-6 items-center rounded-[6px] border border-dashed border-sodium-ink/50 px-2 text-[12px] text-sodium-ink">
                    From spam
                  </span>
                )}
              </div>

              <p className="mt-6 text-[15px] leading-relaxed whitespace-pre-wrap text-ink-900">{email.body}</p>

              {email.attachments.length > 0 && (
                <div className="mt-8 border-t border-ink-900/[0.06] pt-4">
                  <h3 className="text-[13px] text-ink-500">Attachments</h3>
                  <ul className="mt-2 flex flex-col gap-1">
                    {email.attachments.map((name, i) => (
                      <li key={`${name}-${i}`} className="font-mono text-[13px] break-all text-ink-900">
                        {name}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </article>
          )}
        </div>
      </div>
    </dialog>
  );
}
