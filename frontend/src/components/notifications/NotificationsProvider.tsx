"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useAuth } from "@clerk/nextjs";
import {
  getNeedsYou,
  readNotificationStream,
  type ChannelPost,
  type MemoryAlert,
  type NeedsYouTask,
  type NotificationItem,
} from "@/lib/api";

// One line of agent activity: a reminder sent, a task that needs the user, or a quiet channel reminded.
export type Activity = {
  key: string; // unique across alerts and channel reminders
  tone: "sent" | "needs_you" | "channel";
  text: string;
  link: string;
  at: string;
};

const MAX_ACTIVITY = 20;

// A memory agent alert as an activity line.
function alertActivity(alert: MemoryAlert): Activity {
  return {
    key: `alert-${alert.id}`,
    tone: alert.kind === "reminder_sent" ? "sent" : "needs_you",
    text: alert.text,
    link: alert.link,
    at: alert.created_at,
  };
}

// A channel reminder as an activity line.
function reminderActivity(post: ChannelPost): Activity {
  return {
    key: `reminder-${post.id}`,
    tone: "channel",
    text: `Reminded ${post.department} about ${post.po_number}: nobody has said "Got it" in 4 hours.`,
    link: "/channels",
    at: post.reminded_at ?? post.posted_at,
  };
}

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
  // What the memory agent did while this tab was open, newest first (reminders, escalations, quiet channels).
  activity: Activity[];
  // Escalated tasks the user has to act on, oldest due first; null until first loaded.
  needsYou: NeedsYouTask[] | null;
  dropNeedsYou: (taskId: number) => void; // remove a task right away after marking it done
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
  const [activity, setActivity] = useState<Activity[]>([]);
  const shipmentListeners = useRef(new Set<ShipmentListener>());
  const channelListeners = useRef(new Set<ChannelListener>());
  const hadSnapshot = useRef(false);
  const [needsYou, setNeedsYou] = useState<NeedsYouTask[] | null>(null);
  const needsYouRequest = useRef(0);

  // Reload the Needs you list; a slower, older response never overwrites a newer one, and a failed
  // reload keeps what is shown.
  const reloadNeedsYou = useCallback(async () => {
    const request = ++needsYouRequest.current;
    try {
      const list = await getNeedsYou(await getToken());
      if (request === needsYouRequest.current) setNeedsYou(list);
    } catch {
      // The next shipment change or reconnect tries again.
    }
  }, [getToken]);

  useEffect(() => {
    if (!isLoaded || !isSignedIn) return;
    const controller = new AbortController();
    const { signal } = controller;
    let failures = 0;
    // Tell every subscribed page about a shipment change; escalations and closed tasks change Needs you too.
    const notify = (shipmentId: number | null) => {
      shipmentListeners.current.forEach((listener) => listener(shipmentId));
      void reloadNeedsYou();
    };
    // Tell every subscribed page about a channel post.
    const notifyChannel = (post: ChannelPost | null) => channelListeners.current.forEach((listener) => listener(post));
    // Put an activity line on top, once.
    const addActivity = (line: Activity) =>
      setActivity((list) => (list.some((a) => a.key === line.key) ? list : [line, ...list].slice(0, MAX_ACTIVITY)));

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
                void reloadNeedsYou();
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
              // A sent reminder or an escalation changes the shipment's tasks too.
              onMemoryAlert: (alert) => {
                addActivity(alertActivity(alert));
                notify(alert.shipment_id);
              },
              onChannelReminder: (post) => addActivity(reminderActivity(post)),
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
  }, [isLoaded, isSignedIn, getToken, generation, reloadNeedsYou]);

  const drop = useCallback((id: number) => setItems((list) => list?.filter((n) => n.id !== id) ?? null), []);
  const refresh = useCallback(() => setGeneration((g) => g + 1), []);
  const dropNeedsYou = useCallback(
    (taskId: number) => setNeedsYou((list) => list?.filter((t) => t.task_id !== taskId) ?? null),
    [],
  );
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
    () => ({
      items: isSignedIn ? items : null,
      connected: Boolean(isSignedIn) && connected,
      drop,
      refresh,
      onShipmentChange,
      onChannelPost,
      activity: isSignedIn ? activity : [],
      needsYou: isSignedIn ? needsYou : null,
      dropNeedsYou,
    }),
    [isSignedIn, items, connected, drop, refresh, onShipmentChange, onChannelPost, activity, needsYou, dropNeedsYou],
  );
  return <NotificationsContext.Provider value={value}>{children}</NotificationsContext.Provider>;
}

// The live pending updates and the controls around them.
export function useNotifications(): NotificationsState {
  const value = useContext(NotificationsContext);
  if (!value) throw new Error("useNotifications must be used inside NotificationsProvider");
  return value;
}
