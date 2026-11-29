"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import { useAuth } from "@clerk/nextjs";
import { ApiError, deleteConversation, listConversations, type ConversationSummary } from "@/lib/api";
import { PoIntake } from "@/components/po/PoIntake";
import { TopNav } from "@/components/nav/TopNav";
import { HistorySidebar } from "./HistorySidebar";
import { MobileHistorySheet } from "./MobileHistorySheet";

// The conversation id in /orders/{id}, or null on /orders.
function routeConversationId(pathname: string): number | null {
  const match = pathname.match(/^\/orders\/(\d+)$/);
  return match ? Number(match[1]) : null;
}

// Dashboard shell: history sidebar plus the open order. It lives in the layout so a new order keeps its
// in-flight state when its URL changes from /orders to /orders/{id}.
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
  // The chat's History button (phones); focus returns to it when the sheet closes.
  const historyButton = useRef<HTMLButtonElement>(null);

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

  // Start a fresh order, even when already on /orders.
  const newOrder = useCallback(() => {
    setView((v) => ({ key: v.key + 1, id: null }));
    router.push("/orders");
  }, [router]);

  // The chat created its conversation: point the URL at it without remounting the chat.
  const onCreated = useCallback(
    (id: number) => {
      setView((v) => ({ ...v, id }));
      router.replace(`/orders/${id}`);
      void refresh();
    },
    [router, refresh],
  );

  // Delete an order's chat. Gone already (404) counts as deleted; any other failure is shown in the row.
  // Deleting the open order starts a fresh one, so the chat never points at a missing conversation.
  const onDelete = useCallback(
    async (conversation: ConversationSummary) => {
      try {
        await deleteConversation(conversation.id, await getToken());
      } catch (e) {
        if (!(e instanceof ApiError && e.status === 404)) throw e;
      }
      setConversations((list) => list?.filter((c) => c.id !== conversation.id) ?? null);
      if (conversation.id === view.id) newOrder();
    },
    [getToken, view.id, newOrder],
  );

  const closeSheet = useCallback(() => setSheetOpen(false), []);
  const sidebar = (onNavigate?: () => void) => (
    <HistorySidebar
      conversations={conversations}
      activeId={view.id}
      onNewOrder={newOrder}
      onNavigate={onNavigate}
      onDelete={onDelete}
    />
  );

  return (
    <div className="flex min-h-dvh">
      <div className="sticky top-0 hidden h-dvh w-[264px] shrink-0 lg:flex">{sidebar()}</div>

      <div className="flex min-w-0 flex-1 flex-col">
        <TopNav current="orders" besideSidebar />

        <PoIntake
          key={view.key}
          conversationId={view.id}
          onCreated={onCreated}
          onChanged={refresh}
          onNewOrder={newOrder}
          onOpenHistory={() => setSheetOpen(true)}
          historyOpen={sheetOpen}
          historyButtonRef={historyButton}
        />
      </div>

      <MobileHistorySheet open={sheetOpen} onClose={closeSheet} returnFocusTo={historyButton}>
        {sidebar(closeSheet)}
      </MobileHistorySheet>
    </div>
  );
}
