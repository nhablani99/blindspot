"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useAuth } from "@clerk/nextjs";
import { readNotificationStream, type ChannelPost, type NotificationItem } from "@/lib/api";

type NotificationsState = {
  items: NotificationItem[] | null; // null until the first snapshot arrives
  connected: boolean;
  drop: (id: number) => void; // remove a card right away after a decision, before the stream says so
  refresh: () => void; // reconnect now for a fresh snapshot (after an inbox check or a 409)
  // Be told when a shipment changes (its id), or when changes may have been missed while the stream
  // was down (null: reload everything). Returns the unsubscribe function.
  onShipmentChange: (listener: ShipmentListener) => () => void;
  // Be told about a new or just-acknowledged team channel post, or (null) that posts may have been
  // missed while the stream was down. Returns the unsubscribe function.
  onChannelPost: (listener: ChannelListener) => () => void;
};

type ShipmentListener = (shipmentId: number | null) => void;
type ChannelListener = (post: ChannelPost | null) => void;

const NotificationsContext = createContext<NotificationsState | null>(null);

const MAX_BACKOFF_MS = 30_000;

// Resolve after `ms`, or as soon as `signal` aborts.
function wait(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, ms);
    signal.addEventListener("abort", () => (clearTimeout(timer), resolve()), { once: true });
  });
}

// One live notification stream per tab, shared by the nav badge, the dashboard, shipment pages and Notifications.
// The server ends each stream after a few minutes; this reconnects with a fresh Clerk token, and
// backs off (1s, 2s, 4s ... 30s) while the server cannot be reached.
export function NotificationsProvider({ children }: { children: ReactNode }) {
  const { isLoaded, isSignedIn, getToken } = useAuth();
  const [items, setItems] = useState<NotificationItem[] | null>(null);
  const [connected, setConnected] = useState(false);
  const [generation, setGeneration] = useState(0);
  const shipmentListeners = useRef(new Set<ShipmentListener>());
  const channelListeners = useRef(new Set<ChannelListener>());
  const hadSnapshot = useRef(false);

  useEffect(() => {
    if (!isLoaded || !isSignedIn) return;
    const controller = new AbortController();
    const { signal } = controller;
    let failures = 0;
    // Tell every subscribed page about a shipment change.
    const notify = (shipmentId: number | null) => shipmentListeners.current.forEach((listener) => listener(shipmentId));
    // Tell every subscribed page about a channel post.
    const notifyChannel = (post: ChannelPost | null) => channelListeners.current.forEach((listener) => listener(post));

    (async () => {
      while (!signal.aborted) {
        try {
          await readNotificationStream(
            await getToken(),
            {
              onSnapshot: (list) => {
                failures = 0;
                setConnected(true);
                setItems(list);
                // A reconnect: anything accepted while the stream was down was never announced.
                if (hadSnapshot.current) {
                  notify(null);
                  notifyChannel(null);
                }
                hadSnapshot.current = true;
              },
              // Newest first: each addition goes on top (the server sends a batch oldest first).
              onAdd: (item) => setItems((list) => (list?.some((n) => n.id === item.id) ? list : [item, ...(list ?? [])])),
              onRemove: (id) => setItems((list) => list?.filter((n) => n.id !== id) ?? null),
              onShipmentUpdated: notify,
              onChannelPost: notifyChannel,
            },
            signal,
          );
        } catch {
          failures += 1;
          setConnected(false);
        }
        if (signal.aborted) return;
        // At least a second even after a clean end, so a proxy that cuts streams short cannot cause a reconnect storm.
        await wait(Math.min(MAX_BACKOFF_MS, 1000 * 2 ** Math.max(0, failures - 1)), signal);
      }
    })();

    return () => controller.abort();
  }, [isLoaded, isSignedIn, getToken, generation]);

  const drop = useCallback((id: number) => setItems((list) => list?.filter((n) => n.id !== id) ?? null), []);
  const refresh = useCallback(() => setGeneration((g) => g + 1), []);
  const onShipmentChange = useCallback((listener: ShipmentListener) => {
    shipmentListeners.current.add(listener);
    return () => void shipmentListeners.current.delete(listener);
  }, []);
  const onChannelPost = useCallback((listener: ChannelListener) => {
    channelListeners.current.add(listener);
    return () => void channelListeners.current.delete(listener);
  }, []);

  const value = useMemo<NotificationsState>(
    // Signed out, nothing is shown even if a previous user's list is still in state.
    () => ({ items: isSignedIn ? items : null, connected: Boolean(isSignedIn) && connected, drop, refresh, onShipmentChange, onChannelPost }),
    [isSignedIn, items, connected, drop, refresh, onShipmentChange, onChannelPost],
  );
  return <NotificationsContext.Provider value={value}>{children}</NotificationsContext.Provider>;
}

// The live pending updates and the controls around them.
export function useNotifications(): NotificationsState {
  const value = useContext(NotificationsContext);
  if (!value) throw new Error("useNotifications must be used inside NotificationsProvider");
  return value;
}
