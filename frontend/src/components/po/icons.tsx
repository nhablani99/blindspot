// The three line icons PO intake needs, drawn to one 16px / 1.5 stroke spec so no icon package is added.
type IconProps = { className?: string };

const base = {
  width: 16,
  height: 16,
  viewBox: "0 0 16 16",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 1.5,
  strokeLinecap: "round" as const,
  strokeLinejoin: "round" as const,
  "aria-hidden": true,
};

// Plus sign, for adding an item row.
export function PlusIcon({ className }: IconProps) {
  return (
    <svg {...base} className={className}>
      <path d="M8 3.5v9M3.5 8h9" />
    </svg>
  );
}

// Cross, for removing an item row.
export function CloseIcon({ className }: IconProps) {
  return (
    <svg {...base} className={className}>
      <path d="M4.5 4.5l7 7M11.5 4.5l-7 7" />
    </svg>
  );
}

// Panel with a left column, for opening the order history on small screens.
export function SidebarIcon({ className }: IconProps) {
  return (
    <svg {...base} className={className}>
      <rect x="2.5" y="3" width="11" height="10" rx="2" />
      <path d="M6.5 3v10" />
    </svg>
  );
}

// Upward arrow, for sending a chat message.
export function SendIcon({ className }: IconProps) {
  return (
    <svg {...base} className={className}>
      <path d="M8 13V3.5M4 7.5l4-4 4 4" />
    </svg>
  );
}
