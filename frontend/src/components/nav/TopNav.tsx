"use client";

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { UserButton, useAuth } from "@clerk/nextjs";
import { listConversations } from "@/lib/api";
import { useNotifications } from "@/components/notifications/NotificationsProvider";
import { BellIcon, ChannelIcon, PlusIcon } from "@/components/po/icons";

type Tab = "home" | "dashboard" | "orders" | "notifications" | "channels";

type ItemProps = {
  href: string;
  number: string;
  current: boolean;
  children: ReactNode;
  badge?: number; // a count that needs attention, shown beside the label
  className?: string;
};

// One numbered destination; the raised mono number is decoration, hidden on phones and from screen readers.
function NavItem({ href, number, current, children, badge = 0, className = "inline-flex" }: ItemProps) {
  return (
    <Link
      href={href}
      aria-current={current ? "page" : undefined}
      className={`${className} h-10 items-center rounded-full px-2 text-[13px] whitespace-nowrap transition-colors duration-100 sm:px-4 sm:text-[15px] ${
        current
          ? "bg-ink-900/[0.06] text-ink-900"
          : "text-ink-500 hover:bg-ink-900/[0.03] hover:text-ink-900 active:bg-ink-900/[0.06]"
      }`}
    >
      <span>
        {children}
        <sup aria-hidden className="ml-1 hidden font-mono text-[11px] text-ink-400 tabular-nums sm:inline">
          {number}
        </sup>
        {badge > 0 && (
          <span className="ml-1.5 font-mono text-[12px] text-sodium-ink tabular-nums">
            {badge}
            <span className="sr-only"> need attention</span>
          </span>
        )}
      </span>
    </Link>
  );
}

// Pending reviews plus escalated tasks for the badge, so anything that needs the user shows on every page.
function useNotificationCount(): number {
  const { items, needsYou } = useNotifications();
  return (items?.length ?? 0) + (needsYou?.length ?? 0);
}

// The most recent order, so "Orders" reopens where the user left off; a new order when there are none.
function useOrdersHref(): string {
  const { getToken, isLoaded } = useAuth();
  const [href, setHref] = useState("/orders");
  useEffect(() => {
    if (!isLoaded) return;
    let cancelled = false;
    getToken()
      .then(listConversations)
      .then((list) => !cancelled && list[0] && setHref(`/orders/${list[0].id}`))
      .catch(() => {}); // the plain /orders link still works
    return () => {
      cancelled = true;
    };
  }, [isLoaded, getToken]);
  return href;
}

type Props = {
  current: Tab;
  // On the order chat the black sidebar already shows the mark right beside the pill on wide screens.
  besideSidebar?: boolean;
};

// Floating pill navigation on every signed-in page. Content scrolls under its translucent material.
export function TopNav({ current, besideSidebar = false }: Props) {
  const ordersHref = useOrdersHref();
  const pending = useNotificationCount();
  return (
    <header className="sticky top-0 z-30 px-4 pt-4 sm:px-6 sm:pt-6">
      <nav
        aria-label="Main"
        className="nav-material mx-auto flex h-14 max-w-[960px] items-center gap-1 rounded-full border border-ink-900/[0.08] p-2 shadow-[0_8px_24px_rgba(18,17,19,0.06)]"
      >
        <Link
          href="/"
          aria-label="BLINDSPOT home"
          className={`hidden h-10 shrink-0 items-center gap-2 rounded-full px-3 sm:flex ${besideSidebar ? "lg:hidden" : ""}`}
        >
          <span aria-hidden className="relative block size-4">
            <span className="absolute inset-y-0 left-0 w-[5px] rounded-[2px] bg-ink-900" />
            <span className="absolute inset-y-0 right-0 w-[5px] rounded-[2px] border border-dashed border-ink-900" />
          </span>
          <span aria-hidden className="hidden text-[15px] font-semibold tracking-[0.02em] text-ink-900 md:inline">
            BLINDSPOT
          </span>
        </Link>

        <div className="flex min-w-0 flex-1 items-center justify-start gap-1 sm:justify-center">
          <NavItem href="/" number="01" current={current === "home"}>
            Home
          </NavItem>
          <NavItem href="/dashboard" number="02" current={current === "dashboard"}>
            Dashboard
          </NavItem>
          <NavItem href={ordersHref} number="03" current={current === "orders"}>
            Orders
          </NavItem>
          {/* The fourth and fifth text tabs only fit from lg; below that the same links are icons, and on
              phones Channels has no room at all (it is linked from Notifications instead). */}
          <NavItem
            href="/notifications"
            number="04"
            current={current === "notifications"}
            badge={pending}
            className="hidden lg:inline-flex"
          >
            Notifications
          </NavItem>
          <NavItem href="/channels" number="05" current={current === "channels"} className="hidden lg:inline-flex">
            Channels
          </NavItem>
        </div>

        <Link
          href="/channels"
          aria-current={current === "channels" ? "page" : undefined}
          aria-label="Channels"
          className={`hidden size-10 shrink-0 place-items-center rounded-full transition-colors duration-100 sm:grid lg:hidden ${
            current === "channels" ? "bg-ink-900/[0.06] text-ink-900" : "text-ink-500 hover:bg-ink-900/[0.03] hover:text-ink-900"
          }`}
        >
          <ChannelIcon />
        </Link>

        <Link
          href="/notifications"
          aria-current={current === "notifications" ? "page" : undefined}
          aria-label={pending > 0 ? `Notifications, ${pending} pending` : "Notifications"}
          className={`relative grid size-10 shrink-0 place-items-center rounded-full transition-colors duration-100 lg:hidden ${
            current === "notifications" ? "bg-ink-900/[0.06] text-ink-900" : "text-ink-500 hover:bg-ink-900/[0.03] hover:text-ink-900"
          }`}
        >
          <BellIcon />
          {pending > 0 && (
            <span
              aria-hidden
              className="absolute top-1 right-1 grid h-4 min-w-4 place-items-center rounded-full bg-sodium-ink px-1 font-mono text-[10px] leading-none text-paper tabular-nums"
            >
              {pending}
            </span>
          )}
        </Link>

        <Link
          href="/orders"
          aria-label="New order"
          className="inline-flex h-10 shrink-0 items-center justify-center rounded-full bg-ink-900 text-[14px] font-medium text-paper transition-[background-color,transform] duration-100 hover:bg-ink-700 active:scale-[0.97] max-sm:w-10 sm:px-5"
        >
          <PlusIcon className="sm:hidden" />
          <span aria-hidden className="hidden sm:inline">
            New order
          </span>
        </Link>
        <div className="grid size-10 shrink-0 place-items-center">
          <UserButton />
        </div>
      </nav>
    </header>
  );
}
