import type { ShipmentStatus } from "@/lib/api";
import { routeSteps, STATUS_LABEL, type Step } from "./tracking";

// One stop's bar: solid once passed or reached, the logo's dashed bar while still ahead; sodium on a hold.
function segmentClass(step: Step): string {
  if (step.held) return "bg-sodium";
  if (step.state === "ahead") return "border border-dashed border-ink-400";
  return "bg-ink-900";
}

// The route from booked to delivered as six bars. `compact` is the card trace (no labels);
// the full bar names every stop and marks the current one.
export function RouteBar({ status, compact = false }: { status: ShipmentStatus; compact?: boolean }) {
  const steps = routeSteps(status);

  if (compact) {
    return (
      <div role="img" aria-label={`Status: ${STATUS_LABEL[status]}`} className="grid grid-cols-6 gap-1">
        {steps.map((step) => (
          <span key={step.key} className={`h-1 rounded-[2px] ${segmentClass(step)}`} />
        ))}
      </div>
    );
  }

  // Phones have no room for six labels; they get one line naming the current stop instead.
  const at = steps.findIndex((s) => s.state === "current");
  const current = at === -1 ? steps.length - 1 : at;
  return (
    <>
      <ol aria-label="Route" className="grid grid-cols-6 gap-1">
        {steps.map((step) => (
          <li key={step.key} aria-current={step.state === "current" ? "step" : undefined} className="min-w-0">
            <span aria-hidden className={`block h-2 rounded-[3px] ${segmentClass(step)}`} />
            <span
              className={`mt-3 block truncate text-[13px] leading-4 max-sm:sr-only ${
                step.held ? "font-medium text-sodium-ink" : step.state === "current" ? "font-medium text-ink-900" : step.state === "done" ? "text-ink-500" : "text-ink-400"
              }`}
            >
              {step.label}
            </span>
            <span className="sr-only">{step.state === "done" ? ", passed" : step.state === "current" ? ", current" : ", ahead"}</span>
          </li>
        ))}
      </ol>
      <p aria-hidden className="mt-3 text-[13px] sm:hidden">
        <span className={`font-medium ${steps[current].held ? "text-sodium-ink" : "text-ink-900"}`}>{steps[current].label}</span>
        <span className="font-mono text-[12px] text-ink-400 tabular-nums">
          {"  "}
          {current + 1} of {steps.length}
        </span>
      </p>
    </>
  );
}
