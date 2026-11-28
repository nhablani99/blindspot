"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import { UserButton, useAuth } from "@clerk/nextjs";
import { listConversations, type ConversationSummary } from "@/lib/api";
import { PoIntake } from "@/components/po/PoIntake";
import { SidebarIcon } from "@/components/po/icons";
import { HistorySidebar } from "./HistorySidebar";
import { MobileHistorySheet } from "./MobileHistorySheet";

// The conversation id in /dashboard/{id}, or null on /dashboard.
function routeConversationId(pathname: string): number | null {
  const match = pathname.match(/^\/dashboard\/(\d+)$/);
  return match ? Number(match[1]) : null;
}

// Dashboard shell: history sidebar plus the open order. It lives in the layout so a new order keeps its
// in-flight state when its URL changes from /dashboard to /dashboard/{id}.
export function Workspace() {
  const pathname = usePathname();
  const router = useRouter();
  const { getToken, isLoaded } = useAuth();
  const routeId = routeConversationId(pathname);

  // `key` remounts the chat; it changes only when the user opens another order or starts a new one.
  const [view, setView] = useState({ key: 0, id: routeId });
  const [prevRouteId, setPrevRouteId] = useState(routeId);
  if (routeId !== prevRouteId) {
    setPrevRouteId(routeId);
    if (routeId !== view.id) setView({ key: view.key + 1, id: routeId });
  }

  const [conversations, setConversations] = useState<ConversationSummary[] | null>(null);
  const [sheetOpen, setSheetOpen] = useState(false);
  const menuButton = useRef<HTMLButtonElement>(null);

  // Reload the sidebar list; a failed refresh keeps the last list rather than blanking it.
  const refresh = useCallback(async () => {
    try {
      setConversations(await listConversations(await getToken()));
    } catch {
      setConversations((current) => current ?? []);
    }
  }, [getToken]);

  // Load the list once Clerk can hand out a token.
  useEffect(() => {
    if (!isLoaded) return;
    let cancelled = false;
    getToken()
      .then(listConversations)
      .then((list) => !cancelled && setConversations(list))
      .catch(() => !cancelled && setConversations((current) => current ?? []));
    return () => {
      cancelled = true;
    };
  }, [isLoaded, getToken]);

  // Start a fresh order, even when already on /dashboard.
  const newOrder = useCallback(() => {
    setView((v) => ({ key: v.key + 1, id: null }));
    router.push("/dashboard");
  }, [router]);

  // The chat created its conversation: point the URL at it without remounting the chat.
  const onCreated = useCallback(
    (id: number) => {
      setView((v) => ({ ...v, id }));
      router.replace(`/dashboard/${id}`);
      void refresh();
    },
    [router, refresh],
  );

  const closeSheet = useCallback(() => setSheetOpen(false), []);
  const sidebar = (onNavigate?: () => void) => (
    <HistorySidebar conversations={conversations} activeId={view.id} onNewOrder={newOrder} onNavigate={onNavigate} />
  );

  return (
    <div className="flex min-h-dvh">
      <div className="sticky top-0 hidden h-dvh w-[264px] shrink-0 lg:flex">{sidebar()}</div>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center gap-3 border-b border-ink-900/[0.08] px-4 lg:hidden">
          <button
            ref={menuButton}
            type="button"
            onClick={() => setSheetOpen(true)}
            aria-label="Open order history"
            aria-expanded={sheetOpen}
            className="grid size-9 place-items-center rounded-[var(--radius-control)] text-ink-700 transition-colors duration-100 hover:bg-ink-50 active:bg-ink-100"
          >
            <SidebarIcon />
          </button>
          <span className="flex-1 text-[15px] font-semibold tracking-[0.02em]">BLINDSPOT</span>
          <UserButton />
        </header>

        <PoIntake
          key={view.key}
          conversationId={view.id}
          onCreated={onCreated}
          onChanged={refresh}
          onNewOrder={newOrder}
        />
      </div>

      <MobileHistorySheet open={sheetOpen} onClose={closeSheet} returnFocusTo={menuButton}>
        {sidebar(closeSheet)}
      </MobileHistorySheet>
    </div>
  );
}
