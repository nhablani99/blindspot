import { DEPARTMENTS, type Department } from "@/lib/api";

export const DEPARTMENT_LABEL: Record<Department, string> = {
  marketing: "Marketing",
  store: "Store",
  operations: "Operations",
  support: "Support",
};

// The department named in a URL, or null when it is missing or not one of ours.
export function parseDepartment(value: string | string[] | undefined): Department | null {
  return typeof value === "string" && (DEPARTMENTS as string[]).includes(value) ? (value as Department) : null;
}

// "Nov 28, 14:02" in UTC, the clock the rest of the app shows.
export function stamp(iso: string): string {
  return new Date(iso).toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
    timeZone: "UTC",
  });
}
