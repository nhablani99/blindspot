"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import gsap from "gsap";
import { useGSAP } from "@gsap/react";
import { DUR_ENTER, EASE, prefersReducedMotion } from "@/lib/motion";

gsap.registerPlugin(useGSAP);

// Hex mirrors of the CSS tokens, because GSAP tweens between literal colors.
const INK_200 = "#d9d9dd";
const SODIUM = "#e8742b";

// Seconds into each loop when the forwarder email lands; the loop is 12s long.
const T_EMAIL = 2.4;
const T_RESET = 10.6;
const LOOP = 12;

// Two values stacked in one grid cell, so the box is as wide as the longer one
// and swapping them never shifts the layout.
function Swap({ from, to, name }: { from: ReactNode; to: ReactNode; name: string }) {
  return (
    <span className="inline-grid overflow-hidden align-bottom">
      <span data-from={name} className="col-start-1 row-start-1 text-right">
        {from}
      </span>
      <span data-to={name} className="invisible col-start-1 row-start-1 text-right">
        {to}
      </span>
    </span>
  );
}

// Formats seconds since the last sync the way a status line would.
function syncedLabel(seconds: number): string {
  return seconds < 5 ? "Synced just now" : `Synced ${seconds}s ago`;
}

// Live shipment card beside the sign-in form. It replays the product's core
// moment on a loop: an email arrives, the ETA slips, the stockout is flagged.
export function ShipmentPreview() {
  const root = useRef<HTMLDivElement>(null);
  const [sinceSync, setSinceSync] = useState(12);

  // The sync clock ticks every second; the timeline resets it when mail lands.
  useEffect(() => {
    const id = setInterval(() => setSinceSync((s) => s + 1), 1000);
    return () => clearInterval(id);
  }, []);

  useGSAP(
    () => {
      const q = gsap.utils.selector(root);

      // The "after" state, used as the static view when motion is reduced.
      const showLate = () => {
        gsap.set(q("[data-from]"), { yPercent: -100, autoAlpha: 0 });
        gsap.set(q("[data-to]"), { yPercent: 0, autoAlpha: 1 });
        gsap.set(q("[data-strike]"), { scaleX: 1 });
        gsap.set(q("[data-old-date]"), { autoAlpha: 1 });
        gsap.set(q("[data-arrive-dot]"), { backgroundColor: SODIUM });
        gsap.set(q("[data-gap-fill]"), { scaleY: 1 });
        gsap.set(q("[data-impact]"), { autoAlpha: 1, y: 0 });
        gsap.set(q("[data-toast]"), { autoAlpha: 0 });
      };

      if (prefersReducedMotion()) {
        // Static "after" state, faded in rather than slid in.
        showLate();
        gsap.fromTo(q("[data-card]"), { autoAlpha: 0 }, { autoAlpha: 1, duration: 0.2, ease: "power1.out" });
        return;
      }

      // Every loop starts from the "on track" state.
      const showOnTrack = () => {
        gsap.set(q("[data-from]"), { yPercent: 0, autoAlpha: 1 });
        gsap.set(q("[data-to]"), { yPercent: 100, autoAlpha: 0 });
        gsap.set(q("[data-strike]"), { scaleX: 0 });
        gsap.set(q("[data-old-date]"), { autoAlpha: 0 });
        gsap.set(q("[data-arrive-dot]"), { backgroundColor: INK_200 });
        gsap.set(q("[data-gap-fill]"), { scaleY: 0, autoAlpha: 1 });
        gsap.set(q("[data-impact]"), { autoAlpha: 0, y: 8 });
        gsap.set(q("[data-toast]"), { autoAlpha: 0, y: 8 });
      };
      showOnTrack();

      const roll = (name: string) =>
        gsap
          .timeline()
          .to(q(`[data-from="${name}"]`), { yPercent: -100, autoAlpha: 0, duration: 0.45, ease: EASE }, 0)
          .to(q(`[data-to="${name}"]`), { yPercent: 0, autoAlpha: 1, duration: 0.45, ease: EASE }, 0.05);

      // The exact reverse of roll(): values leave the way they came in.
      const rollBack = (name: string) =>
        gsap
          .timeline()
          .to(q(`[data-to="${name}"]`), { yPercent: 100, autoAlpha: 0, duration: 0.45, ease: EASE }, 0)
          .to(q(`[data-from="${name}"]`), { yPercent: 0, autoAlpha: 1, duration: 0.45, ease: EASE }, 0.05);

      const loop = gsap.timeline({ repeat: -1, paused: true, defaults: { ease: EASE } });
      loop
        .call(showOnTrack, [], 0)
        // 1. The forwarder's email arrives.
        .to(q("[data-toast]"), { autoAlpha: 1, y: 0, duration: 0.45 }, T_EMAIL)
        .call(() => setSinceSync(0), [], T_EMAIL)
        // 2. The blind spot on the route fills in: we now know where the box is.
        .to(q("[data-gap-fill]"), { scaleY: 1, duration: 0.9 }, T_EMAIL + 0.7)
        // 3. Status flips and the dates slip, the downstream ones following.
        .add(roll("status"), T_EMAIL + 1.1)
        .to(q("[data-arrive-dot]"), { backgroundColor: SODIUM, duration: 0.3 }, T_EMAIL + 1.1)
        .add(roll("arrive"), T_EMAIL + 1.2)
        .to(q("[data-old-date]"), { autoAlpha: 1, duration: 0.3 }, T_EMAIL + 1.3)
        .to(q("[data-strike]"), { scaleX: 1, duration: 0.35 }, T_EMAIL + 1.45)
        .add(roll("customs"), T_EMAIL + 1.55)
        .add(roll("warehouse"), T_EMAIL + 1.65)
        // 4. The impact engine flags the stockout.
        .to(q("[data-impact]"), { autoAlpha: 1, y: 0, duration: 0.6 }, T_EMAIL + 2.2)
        // The email slides down into the card it just updated.
        .to(q("[data-toast]"), { autoAlpha: 0, y: 12, duration: 0.45 }, T_EMAIL + 4.2)
        // 5. Hold, then rewind along the same paths so the next loop starts clean.
        .to(q("[data-impact]"), { autoAlpha: 0, y: 8, duration: 0.5 }, T_RESET)
        .add(rollBack("warehouse"), T_RESET + 0.1)
        .add(rollBack("customs"), T_RESET + 0.2)
        .to(q("[data-strike]"), { scaleX: 0, duration: 0.3 }, T_RESET + 0.2)
        .to(q("[data-old-date]"), { autoAlpha: 0, duration: 0.3 }, T_RESET + 0.3)
        .add(rollBack("arrive"), T_RESET + 0.3)
        .add(rollBack("status"), T_RESET + 0.4)
        .to(q("[data-arrive-dot]"), { backgroundColor: INK_200, duration: 0.3 }, T_RESET + 0.4)
        .to(q("[data-gap-fill]"), { scaleY: 0, duration: 0.6 }, T_RESET + 0.4)
        .to({}, { duration: LOOP - T_RESET - 0.5 }, T_RESET + 0.5);

      // The loop pauses while hovered (so it can be read) or off-screen.
      let hovered = false;
      let visible = true;
      let entered = false;
      const sync = () => (entered && !hovered && visible ? loop.play() : loop.pause());
      const el = root.current!;
      const onEnter = () => ((hovered = true), sync());
      const onLeave = () => ((hovered = false), sync());
      el.addEventListener("pointerenter", onEnter);
      el.addEventListener("pointerleave", onLeave);
      const io = new IntersectionObserver(([entry]) => ((visible = entry.isIntersecting), sync()));
      io.observe(el);

      // Entrance once, then the loop takes over.
      gsap
        .timeline({ defaults: { ease: EASE }, delay: 0.3, onComplete: () => ((entered = true), sync()) })
        .from(q("[data-card]"), { y: 24, autoAlpha: 0, duration: DUR_ENTER })
        .from(q("[data-row]"), { y: 8, autoAlpha: 0, duration: 0.45, stagger: 0.06 }, "-=0.5");

      return () => {
        el.removeEventListener("pointerenter", onEnter);
        el.removeEventListener("pointerleave", onLeave);
        io.disconnect();
      };
    },
    { scope: root },
  );

  return (
    <div ref={root} className="relative w-full max-w-[440px]">
      {/* Incoming email, floating just above the card. */}
      <div
        data-toast
        className="invisible absolute inset-x-6 bottom-full mb-3 flex items-center gap-3 rounded-[var(--radius-card)] border border-white/[0.06] bg-ink-800 px-4 py-3"
      >
        <span className="size-1.5 shrink-0 rounded-full bg-ink-200" />
        <p className="min-w-0 truncate text-[13px] text-ink-200">
          <span className="text-ink-400">Forwarder</span> · Container rolled to MSC Aurora
        </p>
      </div>

      <div
        data-card
        className="rounded-[var(--radius-panel)] border border-white/[0.06] bg-ink-900 p-6 shadow-[0_24px_64px_rgba(0,0,0,0.35)]"
      >
        <div className="flex items-baseline justify-between">
          <span className="font-mono text-[13px] text-ink-400">PO-1042</span>
          <span className="text-[13px] text-ink-200">
            <Swap
              name="status"
              from={
                <span className="flex items-center justify-end gap-2">
                  <span className="size-1.5 rounded-full bg-clear" />
                  On track
                </span>
              }
              to={
                <span className="flex items-center justify-end gap-2">
                  <span className="size-1.5 rounded-full bg-sodium" />
                  9 days late
                </span>
              }
            />
          </span>
        </div>
        <p className="mt-3 text-[20px] font-medium leading-tight text-ink-50">Dutch oven</p>
        <p className="mt-1 font-mono text-[13px] tabular-nums text-ink-400">
          2,000 units · MSKU 7731026
        </p>

        <ol className="mt-6 font-mono text-[13px] tabular-nums">
          <Milestone label="Booked" done>
            Nov 1
          </Milestone>
          <Milestone label="Departed Yantian" done gapBelow>
            Nov 6
          </Milestone>
          <Milestone label="Arrives Long Beach" dot="arrive" emphasis>
            {/* The old ETA appears struck through to the left once the new one lands. */}
            <span data-old-date className="invisible relative mr-2 inline-block text-ink-500">
              Nov 15
              <span data-strike className="absolute inset-x-0 top-1/2 h-px origin-left bg-current" />
            </span>
            <span className="text-ink-50">
              <Swap name="arrive" from="Nov 15" to="Nov 24" />
            </span>
          </Milestone>
          <Milestone label="Clears customs">
            <Swap name="customs" from="Nov 18" to="Nov 27" />
          </Milestone>
          <Milestone label="At warehouse" last>
            <Swap name="warehouse" from="Nov 20" to="Nov 29" />
          </Milestone>
        </ol>

        <div data-impact className="mt-6 rounded-[var(--radius-card)] bg-ink-800 p-4">
          <div className="flex items-baseline justify-between">
            <span className="text-[13px] text-ink-400">Projected stockout</span>
            <span className="font-mono text-[13px] text-sodium">High risk</span>
          </div>
          <p className="mt-1 text-[16px] text-ink-50">
            Nov 28, about <span className="tabular-nums">600</span> units short
          </p>
          <p className="mt-2 text-[13px] text-ink-400">Source: forwarder email, Nov 2</p>
        </div>

        <p className="mt-4 font-mono text-[12px] tabular-nums text-ink-500" aria-live="off">
          {syncedLabel(sinceSync)}
        </p>
      </div>
    </div>
  );
}

type MilestoneProps = {
  label: string;
  done?: boolean;
  last?: boolean;
  gapBelow?: boolean;
  emphasis?: boolean;
  dot?: string;
  children: ReactNode;
};

// One stop on the route: a dot, the line to the next stop, label and date.
function Milestone({ label, done, last, gapBelow, emphasis, dot, children }: MilestoneProps) {
  return (
    <li data-row className="relative flex gap-4 pb-5 last:pb-0">
      <span className="flex w-3 shrink-0 justify-center">
        <span
          data-arrive-dot={dot ? "" : undefined}
          className={`relative z-10 mt-1.5 size-2 rounded-full ${
            done || dot ? "bg-ink-200" : "border border-ink-500 bg-ink-900"
          }`}
        />
        {!last && (
          <span className="absolute top-[18px] bottom-[-2px] left-[5.5px] w-px">
            {gapBelow ? (
              // The blind spot: dashed until an email tells us where the box is.
              <>
                <span className="absolute inset-0 border-l border-dashed border-ink-500" />
                <span data-gap-fill className="absolute inset-0 origin-top bg-ink-200" />
              </>
            ) : (
              <span className={`absolute inset-0 ${done ? "bg-ink-200" : "bg-ink-700"}`} />
            )}
          </span>
        )}
      </span>
      <div className="flex flex-1 items-baseline justify-between gap-4">
        <span className={`font-sans text-[14px] ${done || emphasis ? "text-ink-100" : "text-ink-400"}`}>
          {label}
        </span>
        <span className="text-ink-400">{children}</span>
      </div>
    </li>
  );
}
