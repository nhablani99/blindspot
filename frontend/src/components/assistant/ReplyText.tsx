import { Fragment, type ReactNode } from "react";

// A citation the assistant was told to write: "(sender@domain, Nov 2)".
const CITATION = /(\([^()]*@[^()]*\))/g;

// A line of text with its email citations set like the app's other email metadata: quiet mono.
function withCitations(line: string): ReactNode {
  return line.split(CITATION).map((part, i) =>
    i % 2 ? (
      <span key={i} className="font-mono text-[12px] text-ink-500 break-all">
        {part}
      </span>
    ) : (
      <Fragment key={i}>{part}</Fragment>
    ),
  );
}

// An assistant reply: paragraphs, and lists from lines starting "- " (the only formatting it is asked to use).
export function ReplyText({ text }: { text: string }) {
  const blocks = text.trim().split(/\n{2,}/);
  return (
    <div className="flex flex-col gap-3 text-[15px] leading-relaxed text-ink-900">
      {blocks.map((block, b) => {
        const lines = block.split("\n").filter((l) => l.trim());
        if (lines.length && lines.every((l) => /^\s*[-•]\s/.test(l))) {
          return (
            <ul key={b} className="flex flex-col gap-1.5">
              {lines.map((l, i) => (
                <li key={i} className="flex gap-3">
                  <span aria-hidden className="mt-[11px] h-px w-2 shrink-0 bg-ink-400" />
                  <span className="min-w-0">{withCitations(l.replace(/^\s*[-•]\s/, ""))}</span>
                </li>
              ))}
            </ul>
          );
        }
        return (
          <p key={b} className="whitespace-pre-wrap">
            {withCitations(block)}
          </p>
        );
      })}
    </div>
  );
}
