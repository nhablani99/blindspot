"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useAuth } from "@clerk/nextjs";
import { approveDraft, ApiError, discardDraft, getShipmentDrafts, MAX_DRAFT_CHARS, type Department, type DepartmentDraft } from "@/lib/api";
import { useNotifications } from "@/components/notifications/NotificationsProvider";
import { DEPARTMENT_LABEL } from "@/components/channels/departments";

const CARD = "rounded-[var(--radius-card)] border border-ink-900/[0.08] bg-white";

type Settled = { id: number; department: Department; posted: boolean };

type DraftProps = {
  draft: DepartmentDraft;
  busy: boolean;
  error: string | null;
  onApprove: (body: string | null) => void;
  onDiscard: () => void;
  onOpenEmail: () => void;
};

// One department's draft, editable in place, with post and discard.
function DraftCard({ draft, busy, error, onApprove, onDiscard, onOpenEmail }: DraftProps) {
  const [text, setText] = useState(draft.body);
  const trimmed = text.trim();
  const edited = trimmed !== draft.body.trim();
  const tooLong = trimmed.length > MAX_DRAFT_CHARS;
  const blank = trimmed.length === 0;
  const fieldId = `draft-${draft.id}`;
  const label = DEPARTMENT_LABEL[draft.department];

  return (
    <li className="py-4" data-testid={`draft-${draft.id}`}>
      <div className="flex items-baseline justify-between gap-4">
        <label htmlFor={fieldId} className="min-w-0 text-[14px] font-medium text-ink-900">
          {label}
          <span className="ml-2 font-normal text-ink-500">{draft.subject}</span>
        </label>
        {edited && <span className="shrink-0 text-[12px] text-ink-500">Edited</span>}
      </div>
      <textarea
        id={fieldId}
        value={text}
        onChange={(e) => setText(e.target.value)}
        disabled={busy}
        rows={4}
        className="mt-2 block min-h-24 w-full resize-y rounded-[var(--radius-control)] border border-ink-900/[0.10] bg-paper px-3 py-2 text-[14px] leading-relaxed text-ink-900 [field-sizing:content] transition-colors duration-100 focus:border-ink-900/30 focus:outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink-900 disabled:opacity-60"
      />
      <div className="mt-1 flex justify-end">
        <span className={`font-mono text-[12px] tabular-nums ${tooLong ? "text-sodium-ink" : "text-ink-400"}`}>
          {trimmed.length.toLocaleString("en-US")}/{MAX_DRAFT_CHARS.toLocaleString("en-US")}
        </span>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={() => onApprove(edited ? trimmed : null)}
          disabled={busy || blank || tooLong}
          className="h-9 rounded-full bg-ink-900 px-4 text-[14px] font-medium text-paper transition-[background-color,transform,opacity] duration-100 hover:bg-ink-700 active:scale-[0.97] disabled:opacity-40"
        >
          Post to {label}
        </button>
        <button
          type="button"
          onClick={onDiscard}
          disabled={busy}
          className="h-9 rounded-full border border-ink-900/10 px-4 text-[14px] text-ink-900 transition-[background-color,transform,opacity] duration-100 hover:bg-ink-50 active:scale-[0.97] disabled:opacity-40"
        >
          Discard
        </button>
        {draft.email_id !== null && (
          <button
            type="button"
            onClick={onOpenEmail}
            className="ml-auto h-8 rounded-[var(--radius-control)] px-3 text-[13px] text-ink-500 underline-offset-4 transition-colors duration-100 hover:bg-ink-50 hover:text-ink-900 hover:underline active:bg-ink-100 sm:-mr-3"
          >
            Source email
          </button>
        )}
      </div>
      {error && (
        <p role="status" className="mt-2 text-[13px] text-sodium-ink">
          {error}
        </p>
      )}
    </li>
  );
}

// Messages the communications agent drafted for the teams that must act; shown only while there are some.
export function DraftsPanel({ shipmentId, onOpenEmail }: { shipmentId: number; onOpenEmail: (id: number) => void }) {
  const { getToken, isLoaded } = useAuth();
  const { onShipmentChange } = useNotifications();
  const [drafts, setDrafts] = useState<DepartmentDraft[]>([]);
  const [settled, setSettled] = useState<Settled[]>([]);
  const [busy, setBusy] = useState<number | null>(null);
  const [errors, setErrors] = useState<Record<number, string>>({});

  // Load the pending drafts; a failed reload keeps what is shown.
  const load = useCallback(
    () =>
      getToken()
        .then((token) => getShipmentDrafts(shipmentId, token))
        .then(setDrafts)
        .catch(() => {}),
    [getToken, shipmentId],
  );

  // Load once Clerk is ready, and again when an accept on this shipment may have drafted new ones.
  useEffect(() => {
    if (!isLoaded) return;
    load();
    return onShipmentChange((changed) => (changed === null || changed === shipmentId) && load());
  }, [isLoaded, load, onShipmentChange, shipmentId]);

  // Approve or discard one draft; on a 409 (settled elsewhere, or superseded) reload the list.
  const settle = async (draft: DepartmentDraft, action: "post" | "discard", body: string | null = null) => {
    setBusy(draft.id);
    setErrors((all) => Object.fromEntries(Object.entries(all).filter(([id]) => Number(id) !== draft.id)));
    try {
      const token = await getToken();
      if (action === "post") await approveDraft(draft.id, body, token);
      else await discardDraft(draft.id, token);
      setDrafts((list) => list.filter((d) => d.id !== draft.id));
      setSettled((list) => [...list, { id: draft.id, department: draft.department, posted: action === "post" }]);
    } catch (e) {
      setErrors((all) => ({ ...all, [draft.id]: e instanceof ApiError ? e.message : "Could not save that. Try again" }));
      if (e instanceof ApiError && e.status === 409) load();
    } finally {
      setBusy(null);
    }
  };

  if (drafts.length === 0 && settled.length === 0) return null;

  return (
    <section aria-labelledby="drafts" className={`${CARD} p-6`} data-testid="drafts-panel">
      <div className="flex items-baseline justify-between gap-4">
        <h2 id="drafts" className="text-[15px] font-medium text-ink-900">
          Messages to your teams
        </h2>
        {drafts.length > 0 && (
          <p className="font-mono text-[12px] text-ink-400 tabular-nums">
            {drafts.length} {drafts.length === 1 ? "draft" : "drafts"}
          </p>
        )}
      </div>
      {drafts.length > 0 && (
        <ul className="mt-2 divide-y divide-ink-900/[0.06]">
          {drafts.map((d) => (
            <DraftCard
              key={d.id}
              draft={d}
              busy={busy === d.id}
              error={errors[d.id] ?? null}
              onApprove={(body) => settle(d, "post", body)}
              onDiscard={() => settle(d, "discard")}
              onOpenEmail={() => d.email_id !== null && onOpenEmail(d.email_id)}
            />
          ))}
        </ul>
      )}
      {settled.length > 0 && (
        <ul className={`flex flex-col gap-1 ${drafts.length > 0 ? "mt-2 border-t border-ink-900/[0.06] pt-4" : "mt-4"}`}>
          {settled.map((s) => (
            <li key={s.id} className="text-[13px] text-ink-500">
              {s.posted ? (
                <>
                  Posted to {DEPARTMENT_LABEL[s.department]} ·{" "}
                  <Link href={`/channels?d=${s.department}`} className="text-ink-900 underline-offset-4 hover:underline">
                    Open channel
                  </Link>
                </>
              ) : (
                <>Discarded the {DEPARTMENT_LABEL[s.department]} draft</>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
