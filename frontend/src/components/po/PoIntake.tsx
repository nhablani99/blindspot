"use client";

import { useCallback, useEffect, useRef, useState, type RefObject } from "react";
import { useAuth } from "@clerk/nextjs";
import {
  ApiError,
  confirmPo,
  createConversation,
  getConversation,
  parsePo,
  patchConversation,
  type ChatMessage,
  type ConversationPatch,
  type Shipment,
} from "@/lib/api";
import { prefersReducedMotion } from "@/lib/motion";
import { ConfirmCard } from "./ConfirmCard";
import { ShipmentCard } from "./ShipmentCard";
import { SendIcon, SidebarIcon } from "./icons";
import { blockingGaps, draftFromParse, draftTitle, restoreDraft, toConfirmRequest, type Draft } from "./draft";

const EXAMPLE = "PO-1042 from Yantian Cookware, 2,000 × DO-5QT-RED Dutch ovens, ready Nov 1";
const DRAFT_SAVE_DELAY_MS = 500;

type Props = {
  conversationId: number | null; // null: a new order, created on its first message
  onCreated: (id: number) => void;
  onChanged: () => void; // title or status changed, so the sidebar should refresh
  onNewOrder: () => void;
  onOpenHistory: () => void; // phones: opens the history sheet
  historyOpen: boolean;
  historyButtonRef: RefObject<HTMLButtonElement | null>;
};

type HistoryButtonProps = { onOpen: () => void; open: boolean; buttonRef: RefObject<HTMLButtonElement | null> };

// Phones only: the sidebar is a sheet there, opened from beside the heading.
function HistoryButton({ onOpen, open, buttonRef }: HistoryButtonProps) {
  return (
    <button
      ref={buttonRef}
      type="button"
      onClick={onOpen}
      aria-label="Order history"
      aria-expanded={open}
      className="inline-flex h-9 shrink-0 items-center gap-2 rounded-full border border-ink-900/10 px-3 text-[13px] text-ink-700 transition-colors duration-100 hover:bg-ink-50 active:bg-ink-100 lg:hidden"
    >
      <SidebarIcon />
      History
    </button>
  );
}

// One order conversation: the user types a PO, checks what was read, and confirming opens a shipment.
// Every message and draft edit is saved to the conversation so the history sidebar can reopen it.
export function PoIntake({
  conversationId,
  onCreated,
  onChanged,
  onNewOrder,
  onOpenHistory,
  historyOpen,
  historyButtonRef,
}: Props) {
  const { getToken } = useAuth();
  const initialId = useRef(conversationId);
  const idRef = useRef(conversationId);
  const [loadState, setLoadState] = useState<"loading" | "ready" | "missing" | "error">(
    conversationId === null ? "ready" : "loading",
  );
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const messagesRef = useRef<ChatMessage[]>([]);
  const [text, setText] = useState("");
  const [reading, setReading] = useState(false);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [serverError, setServerError] = useState<{ message: string; field: string | null } | null>(null);
  const [shipment, setShipment] = useState<Shipment | null>(null);
  const [saveFailed, setSaveFailed] = useState(false);
  const titleRef = useRef("New order");
  const saveChain = useRef<Promise<void>>(Promise.resolve());
  const pendingDraftSave = useRef<{ timer: ReturnType<typeof setTimeout>; run: () => void } | null>(null);
  const endRef = useRef<HTMLDivElement>(null);

  // Open a saved conversation once, on mount; a conversation created here later is already in memory.
  useEffect(() => {
    const id = initialId.current;
    if (id === null) return;
    let cancelled = false;
    (async () => {
      try {
        const conv = await getConversation(id, await getToken());
        if (cancelled) return;
        messagesRef.current = conv.messages;
        setMessages(conv.messages);
        setDraft(restoreDraft(conv.draft));
        setShipment(conv.shipment);
        titleRef.current = conv.title;
        setLoadState("ready");
      } catch (e) {
        if (!cancelled) setLoadState(e instanceof ApiError && e.status === 404 ? "missing" : "error");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [getToken]);

  // Saves run one at a time, in order, so an older save can never overwrite a newer one.
  const save = useCallback(
    (patch: ConversationPatch) => {
      const id = idRef.current;
      if (id === null) return Promise.resolve();
      saveChain.current = saveChain.current.then(async () => {
        try {
          await patchConversation(id, patch, await getToken());
          setSaveFailed(false);
        } catch {
          setSaveFailed(true);
        }
      });
      return saveChain.current;
    },
    [getToken],
  );

  // Write a pending draft edit now instead of after the delay (on confirm or when leaving the order).
  const flushDraftSave = useCallback(() => {
    const pending = pendingDraftSave.current;
    if (!pending) return;
    clearTimeout(pending.timer);
    pendingDraftSave.current = null;
    pending.run();
  }, []);
  useEffect(() => flushDraftSave, [flushDraftSave]);

  // The new sidebar title when this draft changes it, else undefined.
  const titleChange = (d: Draft | null): string | undefined => {
    const title = draftTitle(d);
    if (title === titleRef.current) return undefined;
    titleRef.current = title;
    return title;
  };

  // Append one chat line and return the full list for saving.
  const append = (message: ChatMessage): ChatMessage[] => {
    const next = [...messagesRef.current, message];
    messagesRef.current = next;
    setMessages(next);
    return next;
  };

  // Keep the newest exchange in view; edits inside the draft should not scroll.
  const hasDraft = draft !== null;
  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "end" });
  }, [messages, hasDraft, shipment]);

  // Send the message to /parse and turn the result into an editable draft.
  async function send() {
    const message = text.trim();
    if (!message || reading) return;
    append({ role: "user", text: message });
    setText("");
    setReading(true);
    try {
      // A new order becomes a conversation on its first message, so empty orders never pile up.
      if (idRef.current === null) {
        const conv = await createConversation(await getToken());
        idRef.current = conv.id;
        onCreated(conv.id);
      }
      void save({ messages: messagesRef.current });

      const res = await parsePo(message, await getToken());
      const { parsed } = res;
      if (!parsed.po_number && !parsed.supplier_name && parsed.items.length === 0) {
        // Keep any draft already on screen; this message just did not add to it.
        void save({
          messages: append({
            role: "agent",
            text: "No purchase order found in that message. Include the PO number, the supplier and the items",
          }),
        });
        return;
      }
      const next = draftFromParse(res);
      const missing = blockingGaps(next).length;
      setDraft(next);
      setServerError(null);
      const title = titleChange(next);
      await save({
        messages: append({
          role: "agent",
          text:
            missing === 0
              ? `Read ${parsed.po_number}. Check the details, then create the shipment`
              : `Read your message. ${missing === 1 ? "One detail is" : `${missing} details are`} missing and marked below`,
        }),
        draft: next,
        ...(title ? { title } : {}),
      });
      if (title) onChanged();
    } catch (e) {
      void save({
        messages: append({
          role: "agent",
          text: e instanceof ApiError ? e.message : "Something went wrong. Try again",
          tone: "error",
        }),
      });
    } finally {
      setReading(false);
    }
  }

  // Draft edits show at once and are saved after a short pause in typing.
  function editDraft(next: Draft) {
    setDraft(next);
    setServerError(null);
    if (pendingDraftSave.current) clearTimeout(pendingDraftSave.current.timer);
    const run = () => {
      const title = titleChange(next);
      void save({ draft: next, ...(title ? { title } : {}) }).then(() => title && onChanged());
    };
    pendingDraftSave.current = {
      timer: setTimeout(() => {
        pendingDraftSave.current = null;
        run();
      }, DRAFT_SAVE_DELAY_MS),
      run,
    };
  }

  // Save the checked draft into this conversation and show the shipment it opened.
  async function confirm() {
    if (!draft) return;
    flushDraftSave();
    setSubmitting(true);
    setServerError(null);
    try {
      const created = await confirmPo(
        { ...toConfirmRequest(draft), conversation_id: idRef.current },
        await getToken(),
      );
      setShipment(created);
      setDraft(null);
      titleRef.current = created.po_number;
      await save({
        messages: append({
          role: "agent",
          text: `Created the shipment for ${created.po_number}. It is waiting on ${created.tasks.length} documents`,
        }),
      });
      onChanged();
    } catch (e) {
      setServerError(
        e instanceof ApiError
          ? { message: e.message, field: e.field }
          : { message: "Something went wrong. Try again", field: null },
      );
    } finally {
      setSubmitting(false);
    }
  }

  const heading = shipment?.po_number ?? (draft ? draftTitle(draft) : null);

  if (loadState !== "ready") {
    return (
      <section className="flex flex-1 flex-col px-6 pt-8 sm:px-12 lg:px-16">
        <div className="mx-auto w-full max-w-[760px]">
          {loadState === "loading" ? (
            <p className="text-[14px] text-ink-400">Loading order</p>
          ) : (
            <>
              <div className="flex items-start justify-between gap-4">
                <h1 className="text-[28px] leading-tight font-medium tracking-[-0.01em] text-ink-900">
                  {loadState === "missing" ? "Order not found" : "Could not load this order"}
                </h1>
                <HistoryButton onOpen={onOpenHistory} open={historyOpen} buttonRef={historyButtonRef} />
              </div>
              <p className="mt-2 text-[15px] leading-relaxed text-ink-500">
                {loadState === "missing"
                  ? "It may belong to another account, or the link is wrong."
                  : "Check your connection and reload the page."}
              </p>
              <button
                type="button"
                onClick={onNewOrder}
                className="mt-6 h-10 rounded-[var(--radius-control)] bg-ink-900 px-5 text-[14px] font-medium text-paper transition-[background-color,transform] duration-100 hover:bg-ink-700 active:scale-[0.98]"
              >
                New order
              </button>
            </>
          )}
        </div>
      </section>
    );
  }

  return (
    <section className="flex flex-1 flex-col px-6 pt-8 sm:px-12 lg:px-16">
      <div className="mx-auto flex w-full max-w-[760px] flex-1 flex-col">
        <div className="flex items-start justify-between gap-4">
          <h1 className="text-[28px] leading-tight font-medium tracking-[-0.01em] text-ink-900">
            {heading && heading !== "New order" ? heading : "New purchase order"}
          </h1>
          <HistoryButton onOpen={onOpenHistory} open={historyOpen} buttonRef={historyButtonRef} />
        </div>
        {messages.length === 0 && (
          <p className="mt-2 text-[15px] leading-relaxed text-ink-500">
            Paste the PO or type its details. You check what was read before anything is saved.
          </p>
        )}

        <ol aria-live="polite" className="mt-8 flex flex-col gap-4">
          {messages.map((m, i) => (
            <li key={i} className={m.role === "user" ? "flex justify-end" : ""}>
              {m.role === "user" ? (
                <p className="max-w-[85%] rounded-[var(--radius-card)] bg-ink-50 px-4 py-3 text-[14px] leading-relaxed whitespace-pre-wrap text-ink-900">
                  {m.text}
                </p>
              ) : (
                <p className={`text-[14px] leading-relaxed ${m.tone === "error" ? "text-sodium-ink" : "text-ink-700"}`}>
                  {m.text}
                </p>
              )}
            </li>
          ))}
          {reading && <li className="text-[14px] text-ink-400">Reading the PO</li>}
        </ol>

        {draft && !shipment && (
          <div className="mt-4">
            <ConfirmCard
              draft={draft}
              onChange={editDraft}
              onConfirm={confirm}
              submitting={submitting}
              serverError={serverError}
            />
          </div>
        )}
        {shipment && (
          <div className="mt-4">
            <ShipmentCard shipment={shipment} />
          </div>
        )}
        <div ref={endRef} className="flex-1" />

        <div className="sticky bottom-0 bg-paper pt-4 pb-8">
          {saveFailed && (
            <p role="status" className="mb-2 text-[12px] text-sodium-ink">
              Not saved to your history yet. Check your connection
            </p>
          )}
          {shipment ? (
            // One conversation holds one order; the next PO starts its own.
            <div className="flex items-center justify-between gap-4 rounded-[var(--radius-card)] border border-ink-900/[0.08] bg-white px-4 py-3">
              <p className="text-[14px] text-ink-500">
                {shipment.po_number} is booked. The next PO gets its own order
              </p>
              <button
                type="button"
                onClick={onNewOrder}
                className="h-9 shrink-0 rounded-[var(--radius-control)] border border-ink-900/10 px-4 text-[14px] font-medium text-ink-900 transition-[background-color,transform] duration-100 hover:bg-ink-50 active:scale-[0.98]"
              >
                New order
              </button>
            </div>
          ) : (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void send();
              }}
            >
              <div className="relative rounded-[var(--radius-card)] border border-ink-900/10 bg-white transition-colors duration-150 focus-within:border-ink-900/50">
                <label htmlFor="po-message" className="sr-only">
                  Purchase order details
                </label>
                <textarea
                  id="po-message"
                  rows={3}
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                  onKeyDown={(e) => {
                    // Enter sends, Shift+Enter breaks the line; never send mid IME composition.
                    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                      e.preventDefault();
                      void send();
                    }
                  }}
                  placeholder={EXAMPLE}
                  className="block w-full resize-none rounded-[var(--radius-card)] bg-transparent px-4 pt-3 pb-12 text-[14px] leading-relaxed text-ink-900 placeholder:text-ink-400 focus:outline-none"
                />
                <div className="absolute inset-x-2 bottom-2 flex items-center justify-between pl-2">
                  <span className="font-mono text-[12px] text-ink-400">
                    <kbd className="rounded-[4px] border border-ink-900/10 px-1">Enter</kbd> to send
                  </span>
                  <button
                    type="submit"
                    aria-label="Send"
                    disabled={!text.trim() || reading}
                    className="grid size-8 place-items-center rounded-[8px] bg-ink-900 text-paper transition-[background-color,opacity,transform] duration-150 hover:bg-ink-700 active:scale-[0.96] disabled:opacity-30 disabled:hover:bg-ink-900"
                  >
                    <SendIcon />
                  </button>
                </div>
              </div>
            </form>
          )}
        </div>
      </div>
    </section>
  );
}
