"use client";

import { useRef, type ElementType, type ReactNode } from "react";
import gsap from "gsap";
import { SplitText } from "gsap/SplitText";
import { useGSAP } from "@gsap/react";
import { DUR_CHAR, EASE, STAGGER_CHAR, prefersReducedMotion } from "@/lib/motion";

gsap.registerPlugin(SplitText, useGSAP);

type Props = {
  as?: ElementType;
  className?: string;
  delay?: number;
  children: ReactNode;
};

// Reveals a heading letter by letter, each sliding up out of a clipped line.
export function SplitReveal({ as: Tag = "h1", className, delay = 0, children }: Props) {
  const ref = useRef<HTMLElement>(null);

  useGSAP(
    () => {
      const el = ref.current;
      if (!el) return;
      if (prefersReducedMotion()) {
        // No sliding letters, just a short fade so the heading still arrives.
        gsap.fromTo(el, { autoAlpha: 0 }, { autoAlpha: 1, duration: 0.2, ease: "power1.out", delay });
        return;
      }
      const split = SplitText.create(el, { type: "lines,chars", mask: "lines" });
      gsap.set(el, { autoAlpha: 1 });
      gsap.from(split.chars, {
        yPercent: 110,
        duration: DUR_CHAR,
        ease: EASE,
        stagger: STAGGER_CHAR,
        delay,
      });
      return () => split.revert();
    },
    { scope: ref },
  );

  return (
    // Hidden until GSAP runs, so the unsplit text never flashes.
    <Tag ref={ref} className={className} style={{ visibility: "hidden" }}>
      {children}
    </Tag>
  );
}
