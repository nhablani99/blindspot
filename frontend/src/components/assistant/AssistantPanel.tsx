"use client";

import { useCallback, useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { useAuth } from "@clerk/nextjs";
import {
  ApiError,
  MAX_QUESTION_CHARS,
  askAssistant,
  getAssistantConversation,
  speakReply,
  transcribeQuestion,
  type AssistantMessage,
} from "@/lib/api";
import { CloseIcon, MicIcon, PlusIcon, SendIcon, SpeakerIcon } from "@/components/po/icons";
import { ReplyText } from "./ReplyText";
import { useRecorder } from "./useRecorder";

const STORAGE_KEY = "blindspot.assistant.conversation";
const SUGGESTIONS = ["Which shipments are at risk?", "What is overdue, and who are we waiting on?", "Any updates waiting for me?"];

// What the assistant is doing, by tool: the line it shows before the reply.
const LOOKUP: Record<string, string> = {
  list_shipments: "Looking up shipments",
  get_shipment: "Opening the shipment",
  get_timeline: "Reading the timeline",
  get_impact: "Checking stockout risk",
  list_tasks: "Checking tasks",
  list_pending_updates: "Checking updates waiting for review",
  search_emails: "Searching email",
};

type Pending = { lookup: string | null; text: string };

// The saved conversation id, or null. Storage can be blocked; the panel then just starts fresh.
function storedConversation(): number | null {
  try {
    const value = Number(window.localStorage.getItem(STORAGE_KEY));
    return Number.isInteger(value) && value > 0 ? value : null;
  } catch {
    return null;
  }
}

// Remember (or forget, with null) which conversation the panel resumes.
function storeConversation(id: number | null) {
  try {
    if (id === null) window.localStorage.removeItem(STORAGE_KEY);
    else window.localStorage.setItem(STORAGE_KEY, String(id));
  } catch {
    // Without storage the next visit starts a new chat; nothing else depends on it.
  }
}

// "0:07" for a recording's length.
function clock(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

// The assistant in a sheet from the right edge (full screen on phones). Answers stream in, with a line
// saying what it is looking up; the mic fills the input for review; replies can be read aloud.
export function AssistantPanel({ onClose }: { onClose: () => void }) {
  const { getToken } = useAuth();
  const dialog = useRef<HTMLDialogElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const end = useRef<HTMLDivElement>(null);
  const stream = useRef<AbortController | null>(null);
  const audio = useRef<{ el: HTMLAudioElement; url: string } | null>(null);

  // Read once: the panel only mounts in the browser, after a click.
  const [savedId] = useState(storedConversation);
  const [conversationId, setConversationId] = useState<number | null>(null);
  const [messages, setMessages] = useState<AssistantMessage[]>([]);
  const [pending, setPending] = useState<Pending | null>(null);
  const [question, setQuestion] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(savedId !== null);
  const [transcribing, setTranscribing] = useState(false);
  const [speech, setSpeech] = useState<{ id: string; state: "loading" | "playing" } | null>(null);

  // Stop and release any reply that is playing.
  const stopAudio = useCallback(() => {
    if (audio.current) {
      audio.current.el.pause();
      URL.revokeObjectURL(audio.current.url);
      audio.current = null;
    }
    setSpeech(null);
  }, []);

  // Turn a finished recording into text in the input, for the user to check before sending.
  const onRecorded = useCallback(
    async (recording: Blob | null) => {
      if (!recording) return;
      setTranscribing(true);
      setError(null);
      try {
        const text = await transcribeQuestion(recording, await getToken());
        if (text) setQuestion((q) => (q.trim() ? `${q.trim()} ${text}` : text).slice(0, MAX_QUESTION_CHARS));
        else setError("Nothing was heard. Try again a little closer to the mic");
        input.current?.focus();
      } catch (e) {
        setError(e instanceof ApiError ? e.message : "Could not turn the recording into text");
      } finally {
        setTranscribing(false);
      }
    },
    [getToken],
  );
  const recorder = useRecorder(onRecorded);

  // Open as a modal, and resume the saved conversation.
  useEffect(() => {
    dialog.current?.showModal();
    if (savedId === null) return;
    let cancelled = false;
    getToken()
      .then((token) => getAssistantConversation(savedId, token))
      .then((c) => {
        if (cancelled) return;
        setConversationId(c.id);
        setMessages(c.messages);
      })
      .catch((e) => {
        if (cancelled) return;
        if (e instanceof ApiError && e.status === 404) storeConversation(null);
        else setError("Could not load the last conversation");
      })
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [getToken, savedId]);

  // Closing the panel stops any reply in flight and any audio.
  useEffect(
    () => () => {
      stream.current?.abort();
      if (audio.current) {
        audio.current.el.pause();
        URL.revokeObjectURL(audio.current.url);
      }
    },
    [],
  );

  // Keep the newest message in view.
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
  }, [messages, pending]);

  // Ask a question and stream the reply into the conversation.
  async function ask(text: string) {
    const message = text.trim();
    if (!message || pending) return;
    setError(null);
    setQuestion("");
    if (input.current) input.current.style.height = "";
    setMessages((list) => [...list, { id: `local-${Date.now()}`, role: "user", text: message }]);
    setPending({ lookup: null, text: "" });
    const controller = new AbortController();
    stream.current = controller;
    let finished = false;
    try {
      await askAssistant(
        { conversation_id: conversationId, message },
        await getToken(),
        {
          onConversation: (c) => {
            setConversationId(c.id);
            storeConversation(c.id);
          },
          // Text before a lookup was the model thinking aloud; the lookup line replaces it.
          onTool: (name) => setPending({ lookup: LOOKUP[name] ?? "Looking it up", text: "" }),
          onToken: (t) => setPending((p) => ({ lookup: p?.lookup ?? null, text: (p?.text ?? "") + t })),
          onDone: (reply) => {
            finished = true;
            setMessages((list) => [...list, { id: reply.message_id, role: "assistant", text: reply.text }]);
            setPending(null);
          },
          onError: (msg) => {
            finished = true;
            setError(msg);
            setPending(null);
          },
        },
        controller.signal,
      );
      if (!finished && !controller.signal.aborted) setError("The reply was cut off. Ask again");
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not reach the assistant");
    } finally {
      if (!finished) setPending(null);
      stream.current = null;
    }
  }

  // Send the typed question.
  function submit(e: FormEvent) {
    e.preventDefault();
    void ask(question);
  }

  // Enter sends; Shift+Enter starts a new line.
  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      void ask(question);
    }
  }

  // Start or stop recording a spoken question.
  async function toggleMic() {
    if (recorder.state === "recording") {
      recorder.stop();
      return;
    }
    setError(null);
    try {
      await recorder.start();
    } catch (e) {
      const refused = e instanceof DOMException && (e.name === "NotAllowedError" || e.name === "SecurityError");
      setError(refused ? "Microphone access is blocked. Allow it in the browser to ask by voice" : "Could not start the microphone");
    }
  }

  // Read a reply aloud, or stop it if it is the one playing.
  async function toggleSpeech(message: AssistantMessage) {
    if (speech?.id === message.id) {
      stopAudio();
      return;
    }
    stopAudio();
    if (conversationId === null) return;
    setSpeech({ id: message.id, state: "loading" });
    try {
      const blob = await speakReply(conversationId, message.id, await getToken());
      const url = URL.createObjectURL(blob);
      const el = new Audio(url);
      audio.current = { el, url };
      el.onended = stopAudio;
      await el.play();
      setSpeech({ id: message.id, state: "playing" });
    } catch (e) {
      stopAudio();
      setError(e instanceof ApiError ? e.message : "Could not play the reply");
    }
  }

  // Start a fresh conversation.
  function newChat() {
    stream.current?.abort();
    stopAudio();
    storeConversation(null);
    setConversationId(null);
    setMessages([]);
    setPending(null);
    setError(null);
    setQuestion("");
    input.current?.focus();
  }

  const busy = pending !== null;
  const recording = recorder.state === "recording";
  const empty = !loading && messages.length === 0 && !busy;

  return (
    <dialog
      ref={dialog}
      aria-labelledby="assistant-title"
      onClose={onClose}
      onClick={(e) => e.target === dialog.current && dialog.current?.close()}
      className="sheet-in fixed inset-y-0 right-0 left-auto m-0 h-dvh max-h-dvh w-full max-w-[520px] bg-paper p-0 text-ink-900 backdrop:bg-ink-950/30"
    >
      <div className="flex h-full flex-col">
        <div className="flex h-16 shrink-0 items-center justify-between gap-4 border-b border-ink-900/[0.08] pr-4 pl-6">
          <h2 id="assistant-title" className="text-[15px] font-medium">
            Ask about your shipments
          </h2>
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={newChat}
              disabled={messages.length === 0 && !busy}
              className="inline-flex h-9 items-center gap-2 rounded-full px-3 text-[13px] text-ink-500 transition-colors duration-100 hover:bg-ink-50 hover:text-ink-900 active:bg-ink-100 disabled:pointer-events-none disabled:opacity-40"
            >
              <PlusIcon />
              New chat
            </button>
            <button
              type="button"
              onClick={() => dialog.current?.close()}
              aria-label="Close"
              className="inline-flex size-9 items-center justify-center rounded-full text-ink-500 transition-colors duration-100 hover:bg-ink-50 hover:text-ink-900 active:bg-ink-100"
            >
              <CloseIcon />
            </button>
          </div>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto px-6 py-6" aria-live="polite" aria-busy={busy}>
          {loading ? (
            <p className="text-[14px] text-ink-400">Loading conversation</p>
          ) : empty ? (
            <div className="fade-rise">
              <p className="text-[15px] leading-relaxed text-ink-900">
                Answers come from your shipments, tasks, forecasts and email, with the email each fact came from
              </p>
              <ul className="mt-6 flex flex-col gap-2">
                {SUGGESTIONS.map((s) => (
                  <li key={s}>
                    <button
                      type="button"
                      onClick={() => void ask(s)}
                      className="w-full rounded-[12px] border border-ink-900/[0.08] bg-white px-4 py-3 text-left text-[14px] text-ink-900 transition-colors duration-100 hover:bg-ink-50 active:bg-ink-100"
                    >
                      {s}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          ) : (
            <ol className="flex flex-col gap-6">
              {messages.map((m) =>
                m.role === "user" ? (
                  <li key={m.id} className="flex justify-end">
                    <p className="max-w-[85%] rounded-[16px] bg-ink-50 px-4 py-2.5 text-[15px] leading-relaxed whitespace-pre-wrap text-ink-900">
                      {m.text}
                    </p>
                  </li>
                ) : (
                  <li key={m.id}>
                    <ReplyText text={m.text} />
                    {!m.id.startsWith("local-") && (
                      <button
                        type="button"
                        onClick={() => void toggleSpeech(m)}
                        aria-pressed={speech?.id === m.id && speech.state === "playing"}
                        className="-ml-3 mt-2 inline-flex h-8 items-center gap-2 rounded-full px-3 text-[13px] text-ink-500 transition-colors duration-100 hover:bg-ink-50 hover:text-ink-900 active:bg-ink-100"
                      >
                        <SpeakerIcon />
                        {speech?.id === m.id ? (speech.state === "playing" ? "Stop" : "Loading audio") : "Read aloud"}
                      </button>
                    )}
                  </li>
                ),
              )}
              {pending && (
                <li>
                  {pending.lookup && (
                    <p className="mb-2 font-mono text-[12px] text-ink-400">{pending.lookup}</p>
                  )}
                  {pending.text ? (
                    <ReplyText text={pending.text} />
                  ) : (
                    !pending.lookup && <p className="font-mono text-[12px] text-ink-400">Reading the question</p>
                  )}
                </li>
              )}
            </ol>
          )}
          <div ref={end} />
        </div>

        <form onSubmit={submit} className="shrink-0 border-t border-ink-900/[0.08] px-4 pt-3 pb-[max(12px,env(safe-area-inset-bottom))]">
          {error && (
            <p role="status" className="mb-2 px-2 text-[13px] text-sodium-ink">
              {error}
            </p>
          )}
          <div className="flex items-end gap-2 rounded-[var(--radius-card)] border border-ink-900/[0.1] bg-white p-1.5 focus-within:border-ink-900/30">
            <label htmlFor="assistant-question" className="sr-only">
              Your question
            </label>
            <textarea
              id="assistant-question"
              ref={input}
              rows={1}
              value={question}
              maxLength={MAX_QUESTION_CHARS}
              placeholder={recording ? `Listening ${clock(recorder.seconds)}` : transcribing ? "Turning speech into text" : "Ask a question"}
              disabled={recording || transcribing}
              onChange={(e) => {
                setQuestion(e.target.value);
                e.target.style.height = "";
                e.target.style.height = `${Math.min(e.target.scrollHeight, 160)}px`;
              }}
              onKeyDown={onKeyDown}
              className="min-h-9 flex-1 resize-none bg-transparent px-2.5 py-2 text-[15px] leading-5 text-ink-900 outline-none placeholder:text-ink-400 disabled:opacity-60"
            />
            <button
              type="button"
              onClick={() => void toggleMic()}
              disabled={transcribing || busy}
              aria-pressed={recording}
              aria-label={recording ? "Stop recording" : "Ask by voice"}
              className={`inline-flex size-9 shrink-0 items-center justify-center rounded-full transition-colors duration-100 disabled:opacity-40 ${
                recording ? "bg-ink-900 text-paper" : "text-ink-500 hover:bg-ink-50 hover:text-ink-900 active:bg-ink-100"
              }`}
            >
              {recording ? <span aria-hidden className="size-2.5 rounded-[2px] bg-paper" /> : <MicIcon />}
            </button>
            <button
              type="submit"
              disabled={!question.trim() || busy || recording || transcribing}
              aria-label="Send"
              className="inline-flex size-9 shrink-0 items-center justify-center rounded-full bg-ink-900 text-paper transition-[background-color,transform,opacity] duration-100 hover:bg-ink-800 active:scale-[0.96] disabled:opacity-30"
            >
              <SendIcon />
            </button>
          </div>
          <p className="mt-2 px-2 text-[12px] text-ink-400">Reads your data only. It cannot change anything</p>
        </form>
      </div>
    </dialog>
  );
}
