import type { ReactNode } from "react";

// Two stacked copies of a label; on parent hover the first rolls up and out
// as the second rolls in. Pure CSS so it also works inside Clerk's button.
export function RollLabel({ children }: { children: ReactNode }) {
  return (
    <span className="roll-label relative inline-flex overflow-hidden">
      <span className="roll-label__a block">{children}</span>
      <span aria-hidden className="roll-label__b absolute inset-0 block">
        {children}
      </span>
    </span>
  );
}
