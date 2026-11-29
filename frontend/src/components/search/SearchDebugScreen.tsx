"use client";

import { useState, type FormEvent, type ReactNode } from "react";
import { useAuth } from "@clerk/nextjs";
import { ApiError, getSearchDebug, type DebugMergedHit, type SearchDebug } from "@/lib/api";
import { TopNav } from "@/components/nav/TopNav";

const EXAMPLES = ["problem at the port", "customs hold", "invoice"];

// "Nov 27" in UTC, the same clock the rest of the app uses.
function day(iso: string): string {
  return new Date(iso).toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
}

// One email in a stage: its rank, subject, sender and the stage's own score.
function Row({
  rank,
  subject,
  from,
  date,
  attachment,
  score,
  emailId,
  hovered,
  onHover,
}: {
  rank: number;
  subject: string;
  from: string;
  date: string;
  attachment: string | null;
  score: ReactNode;
  emailId: number;
  hovered: number | null;
  onHover: (id: number | null) => void;
}) {
  const lit = hovered === emailId;
  return (
    <li
      onMouseEnter={() => onHover(emailId)}
      onMouseLeave={() => onHover(null)}
      className={`flex gap-3 rounded-[10px] px-3 py-2.5 transition-colors duration-100 ${lit ? "bg-ink-900 text-paper" : "hover:bg-ink-50"}`}
    >
      <span className={`w-5 shrink-0 pt-px text-right font-mono text-[12px] tabular-nums ${lit ? "text-paper/60" : "text-ink-400"}`}>{rank}</span>
      <div className="min-w-0 flex-1">
        <p className="truncate text-[14px] leading-snug">{subject}</p>
        <p className={`mt-0.5 truncate text-[12px] ${lit ? "text-paper/70" : "text-ink-500"}`}>
          {from} · {day(date)}
          {attachment ? ` · ${attachment}` : ""}
        </p>
        <p className={`mt-1 font-mono text-[12px] tabular-nums ${lit ? "text-paper/80" : "text-ink-500"}`}>{score}</p>
      </div>
    </li>
  );
}

// One stage of the pipeline as a column.
function Stage({ title, note, empty, children }: { title: string; note: string; empty: string; children: ReactNode[] }) {
  return (
    <section className="flex min-w-0 flex-col rounded-[var(--radius-card)] border border-ink-900/[0.08] bg-white p-3">
      <div className="px-3 pt-2 pb-3">
        <h2 className="text-[15px] font-medium text-ink-900">{title}</h2>
        <p className="mt-0.5 font-mono text-[12px] text-ink-400">{note}</p>
      </div>
      {children.length ? <ol className="flex flex-col gap-0.5">{children}</ol> : <p className="px-3 pb-3 text-[13px] text-ink-400">{empty}</p>}
    </section>
  );
}

// How a merged email was found, and its fused score.
function mergedScore(m: DebugMergedHit, k: number): string {
  const ranks = [m.keyword_rank && `keyword #${m.keyword_rank}`, m.semantic_rank && `semantic #${m.semantic_rank}`].filter(Boolean).join(" + ");
  return `${ranks} → rrf ${m.rrf.toFixed(4)} (k=${k})`;
}

// Search pipeline: type a question, see each stage of the assistant's email search side by side.
// Hovering an email lights it up in every stage, so its path through the pipeline is visible.
export function SearchDebugScreen() {
  const { getToken } = useAuth();
  const [query, setQuery] = useState("");
  const [data, setData] = useState<SearchDebug | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const [hovered, setHovered] = useState<number | null>(null);

  // Run the pipeline for a query.
  async function run(q: string) {
    if (!q.trim()) return;
    setRunning(true);
    setError(null);
    try {
      setData(await getSearchDebug(q.trim(), await getToken()));
    } catch (e) {
      setData(null);
      if (e instanceof ApiError && e.status === 404) setError("Search debugging is turned off on this server. Set SEARCH_DEBUG_ENABLED=true in backend/.env");
      else setError(e instanceof ApiError ? e.message : "Could not run the search");
    } finally {
      setRunning(false);
    }
  }

  // Run the typed query.
  function submit(e: FormEvent) {
    e.preventDefault();
    void run(query);
  }

  const rowProps = { hovered, onHover: setHovered };

  return (
    <div className="min-h-dvh pb-16">
      <TopNav current="dashboard" />
      <main className="mx-auto w-full max-w-[1440px] px-6 pt-12 sm:px-8 sm:pt-16">
        <h1 className="text-[32px] leading-tight font-medium tracking-[-0.02em] text-ink-900 sm:text-[40px]">Search pipeline</h1>
        <p className="mt-2 max-w-[720px] text-[15px] leading-relaxed text-ink-500">
          How the assistant finds email: full-text and meaning search run side by side over your mail, are merged by rank, and the top five
          go to the answer
        </p>

        <form onSubmit={submit} className="mt-8 flex max-w-[720px] gap-2">
          <label htmlFor="debug-query" className="sr-only">
            Question
          </label>
          <input
            id="debug-query"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Ask in your own words"
            maxLength={100}
            className="h-11 min-w-0 flex-1 rounded-full border border-ink-900/10 bg-white px-5 text-[15px] text-ink-900 outline-none placeholder:text-ink-400 focus:border-ink-900/30"
          />
          <button
            type="submit"
            disabled={running || !query.trim()}
            className="h-11 shrink-0 rounded-full bg-ink-900 px-5 text-[14px] text-paper transition-[background-color,transform,opacity] duration-100 hover:bg-ink-800 active:scale-[0.97] disabled:opacity-40"
          >
            {running ? "Searching" : "Search"}
          </button>
        </form>
        <div className="mt-3 flex flex-wrap gap-2">
          {EXAMPLES.map((ex) => (
            <button
              key={ex}
              type="button"
              onClick={() => (setQuery(ex), void run(ex))}
              className="h-8 rounded-full border border-ink-900/10 bg-white px-3 text-[13px] text-ink-500 transition-colors duration-100 hover:bg-ink-50 hover:text-ink-900"
            >
              {ex}
            </button>
          ))}
        </div>

        {error && (
          <p role="status" className="mt-6 text-[14px] text-sodium-ink">
            {error}
          </p>
        )}

        {data && (
          <div className="fade-rise mt-10">
            {(data.semantic_status === "unavailable" || data.rerank_status === "unavailable") && (
              <p role="status" className="mb-4 rounded-[12px] border border-dashed border-sodium-ink/40 px-4 py-3 text-[14px] text-sodium-ink">
                Voyage refused a request, most likely the free tier&apos;s limit of 3 a minute.{" "}
                {data.semantic_status === "unavailable" ? "Meaning search was skipped; keyword results are shown. " : ""}
                {data.rerank_status === "unavailable" ? "Reranking was skipped; the merged order is shown. " : ""}
                Wait a minute and search again
              </p>
            )}

            <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
              <Stage title="Keyword" note={`Postgres full-text · top ${data.candidates}`} empty="No word matches">
                {data.keyword.map((h) => (
                  <Row key={h.email_id} {...h} emailId={h.email_id} score={`rank ${h.score.toFixed(3)}`} {...rowProps} />
                ))}
              </Stage>
              <Stage
                title="Meaning"
                note={
                  data.semantic_status !== "used"
                    ? `semantic search ${data.semantic_status}`
                    : data.semantic_threshold === null
                      ? `voyage-4 · HNSW · nothing within ${data.semantic_ceiling}`
                      : `voyage-4 · HNSW · within ${data.semantic_margin} of closest (≤ ${data.semantic_threshold.toFixed(2)})`
                }
                empty={data.semantic_status === "used" ? "Nothing close enough in meaning" : "Skipped"}
              >
                {data.semantic.map((h) => (
                  <Row key={h.email_id} {...h} emailId={h.email_id} score={`distance ${h.distance.toFixed(3)}`} {...rowProps} />
                ))}
              </Stage>
              <Stage title="Merged" note={`reciprocal rank fusion · k=${data.rrf_k}`} empty="No matches">
                {data.merged.map((m) => (
                  <Row key={m.email_id} {...m} emailId={m.email_id} score={mergedScore(m, data.rrf_k)} {...rowProps} />
                ))}
              </Stage>
              <Stage
                title="Reranked"
                note={data.rerank_status === "used" ? "Voyage rerank-3" : `reranking ${data.rerank_status}`}
                empty={data.rerank_status === "off" ? "Reranking is off (RERANK_ENABLED)" : data.rerank_status === "used" ? "No matches" : "Skipped"}
              >
                {(data.reranked ?? []).map((m) => (
                  <Row key={m.email_id} {...m} emailId={m.email_id} score={`relevance ${m.rerank_score?.toFixed(3)}`} {...rowProps} />
                ))}
              </Stage>
            </div>

            <section className="mt-8">
              <h2 className="text-[15px] font-medium text-ink-900">Sent to the assistant</h2>
              {data.results.length === 0 ? (
                <p className="mt-2 text-[14px] text-ink-400">Nothing matched, so the assistant would say it found no email about this</p>
              ) : (
                <ol className="mt-3 flex flex-col gap-3">
                  {data.results.map((m) => (
                    <li
                      key={m.email_id}
                      onMouseEnter={() => setHovered(m.email_id)}
                      onMouseLeave={() => setHovered(null)}
                      className={`rounded-[var(--radius-card)] border bg-white p-5 transition-colors duration-100 ${
                        hovered === m.email_id ? "border-ink-900/40" : "border-ink-900/[0.08]"
                      }`}
                    >
                      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
                        <p className="text-[15px] font-medium text-ink-900">
                          {m.rank}. {m.subject}
                        </p>
                        <p className="font-mono text-[12px] text-ink-500">
                          {m.match} · {m.from} · {day(m.date)}
                        </p>
                      </div>
                      <p className="mt-2 text-[14px] leading-relaxed text-ink-700">{m.text}</p>
                    </li>
                  ))}
                </ol>
              )}
            </section>
          </div>
        )}
      </main>
    </div>
  );
}
