"use client";

import { useEffect, useRef, type ReactNode, type RefObject } from "react";
import { CloseIcon } from "@/components/po/icons";

type Props = {
  open: boolean;
  onClose: () => void;
  returnFocusTo: RefObject<HTMLElement | null>;
  children: ReactNode;
};

// The history sidebar as a modal sheet on small screens. It enters from the left and leaves the same way,
// moving only transform and opacity so it stays smooth; the global reduced-motion rule makes it instant.
export function MobileHistorySheet({ open, onClose, returnFocusTo, children }: Props) {
  const panel = useRef<HTMLDivElement>(null);

  // While open: Escape closes, the page behind cannot scroll, and focus moves into the sheet.
  useEffect(() => {
    if (!open) return;
    const trigger = returnFocusTo.current;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    const { overflow } = document.documentElement.style;
    document.documentElement.style.overflow = "hidden";
    document.addEventListener("keydown", onKey);
    panel.current?.querySelector<HTMLElement>("button, a")?.focus();
    return () => {
      document.removeEventListener("keydown", onKey);
      document.documentElement.style.overflow = overflow;
      trigger?.focus();
    };
  }, [open, onClose, returnFocusTo]);

  return (
    <div className="lg:hidden" inert={!open}>
      <div
        aria-hidden
        onClick={onClose}
        className={`fixed inset-0 z-40 bg-black/40 transition-opacity duration-300 ease-[var(--ease-out)] ${
          open ? "opacity-100" : "pointer-events-none opacity-0"
        }`}
      />
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-label="Order history"
        className={`fixed inset-y-0 left-0 z-50 flex w-[288px] max-w-[85vw] transition-[transform,opacity] duration-300 ease-[var(--ease-out)] ${
          open ? "translate-x-0 opacity-100" : "-translate-x-full opacity-0"
        }`}
      >
        {children}
        <button
          type="button"
          onClick={onClose}
          aria-label="Close order history"
          className="absolute top-3 right-3 grid size-8 place-items-center rounded-[8px] text-ink-400 transition-colors duration-100 hover:bg-white/[0.06] hover:text-ink-50"
        >
          <CloseIcon />
        </button>
      </div>
    </div>
  );
}
