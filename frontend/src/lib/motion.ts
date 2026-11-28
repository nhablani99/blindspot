// One easing curve and a few durations, shared by every animation.
export const EASE = "expo.out"; // closest GSAP preset to cubic-bezier(0.16, 1, 0.3, 1)
export const DUR_ENTER = 0.8;
export const DUR_CHAR = 0.45;
export const STAGGER_CHAR = 0.02;

// True when the visitor asked the OS for less motion.
export function prefersReducedMotion(): boolean {
  return typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}
