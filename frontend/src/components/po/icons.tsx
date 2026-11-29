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

// Delete: a bin, drawn in the same 16px stroke as the other icons.
export function TrashIcon({ className }: IconProps) {
  return (
    <svg {...base} className={className}>
      <path d="M3 4.5h10M6.5 4.5V3h3v1.5M4.5 4.5l.6 8.5h5.8l.6-8.5" />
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

// Bell, for notifications on small screens.
export function BellIcon({ className }: IconProps) {
  return (
    <svg {...base} className={className}>
      <path d="M4 11.5h8l-1-1.5V7a3 3 0 0 0-6 0v3l-1 1.5Z" />
      <path d="M6.75 13.25a1.4 1.4 0 0 0 2.5 0" />
    </svg>
  );
}

// Hash, for team channels on small screens.
export function ChannelIcon({ className }: IconProps) {
  return (
    <svg {...base} className={className}>
      <path d="M6.5 2.75 5.25 13.25M10.75 2.75 9.5 13.25M3 6h10.25M2.75 10H13" />
    </svg>
  );
}

// Speaker, for reading a notification aloud.
export function SpeakerIcon({ className }: IconProps) {
  return (
    <svg {...base} className={className}>
      <path d="M3 6.25h2l3-2.5v8.5l-3-2.5H3Z" />
      <path d="M10.5 6a2.75 2.75 0 0 1 0 4M12.25 4.25a5.25 5.25 0 0 1 0 7.5" />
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

// Microphone, for asking the assistant by voice.
export function MicIcon({ className }: IconProps) {
  return (
    <svg {...base} className={className}>
      <rect x="5.75" y="2" width="4.5" height="7.5" rx="2.25" />
      <path d="M3.5 7.5a4.5 4.5 0 0 0 9 0M8 12v2" />
    </svg>
  );
}
