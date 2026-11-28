"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useAuth } from "@clerk/nextjs";
import {
  acknowledgePost,
  ApiError,
  getChannel,
  listChannels,
  type ChannelPost,
  type ChannelSummary,
  type Department,
} from "@/lib/api";
import { TopNav } from "@/components/nav/TopNav";
import { EmailSheet } from "@/components/notifications/EmailSheet";
import { useNotifications } from "@/components/notifications/NotificationsProvider";
import { DEPARTMENT_LABEL, stamp } from "./departments";

// The tab to open: the one asked for if the user can open it, else the first with posts waiting, else the first.
function pickDepartment(requested: Department | null, channels: ChannelSummary[]): Department | null {
  if (requested && channels.some((c) => c.department === requested)) return requested;
  return (channels.find((c) => c.unacknowledged > 0) ?? channels[0])?.department ?? null;
}

// Replace a post by id, or add it on top (newest first).
function upsert(posts: ChannelPost[], post: ChannelPost): ChannelPost[] {
  return posts.some((p) => p.id === post.id) ? posts.map((p) => (p.id === post.id ? post : p)) : [post, ...posts];
}

// One tab per department the user can open; the count is posts nobody has acknowledged yet.
function Tabs({ channels, current }: { channels: ChannelSummary[]; current: Department }) {
  return (
    <nav aria-label="Departments" className="mt-8 flex gap-1 overflow-x-auto border-b border-ink-900/[0.08]">
      {channels.map((c) => {
        const active = c.department === current;
        return (
          <Link
            key={c.department}
            href={`/channels?d=${c.department}`}
            replace
            scroll={false}
            aria-current={active ? "page" : undefined}
            className={`-mb-px inline-flex h-11 shrink-0 items-center gap-2 border-b-2 px-3 text-[15px] transition-colors duration-100 ${
              active ? "border-ink-900 text-ink-900" : "border-transparent text-ink-500 hover:text-ink-900"
            }`}
          >
            {DEPARTMENT_LABEL[c.department]}
            {c.unacknowledged > 0 && (
              <span className="font-mono text-[12px] text-sodium-ink tabular-nums">
                {c.unacknowledged}
                <span className="sr-only"> waiting</span>
              </span>
            )}
          </Link>
        );
      })}
    </nav>
  );
}

type PostProps = {
  post: ChannelPost;
  viewer: string | null | undefined;
  busy: boolean;
  error: string | null;
  onAcknowledge: () => void;
  onOpenEmail: () => void;
};

// One approved message: which shipment, when, the words, and who has said "Got it".
function PostCard({ post, viewer, busy, error, onAcknowledge, onOpenEmail }: PostProps) {
  const acked = post.acknowledged_at !== null;
  const who = post.acknowledged_by === viewer ? "You" : (post.acknowledged_by_name ?? "A teammate");
  return (
    <li className="fade-rise rounded-[var(--radius-card)] border border-ink-900/[0.08] bg-white p-6" data-testid={`post-${post.id}`}>
      <div className="flex items-baseline justify-between gap-4">
        <p className="text-[13px] text-ink-500">
          {post.viewer_is_owner ? (
            <Link href={`/dashboard/shipments/${post.shipment_id}`} className="font-mono text-ink-900 underline-offset-4 hover:underline">
              {post.po_number}
            </Link>
          ) : (
            <span className="font-mono text-ink-900">{post.po_number}</span>
          )}
        </p>
        <time dateTime={post.posted_at} className="shrink-0 font-mono text-[12px] text-ink-400 tabular-nums">
          {stamp(post.posted_at)}
        </time>
      </div>

      <p className="mt-3 text-[15px] leading-relaxed whitespace-pre-wrap text-ink-900">{post.body}</p>

      <div className="mt-6 flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-ink-900/[0.06] pt-4">
        {acked ? (
          <p className="text-[13px] text-ink-700">
            Got it · {who}
            <time dateTime={post.acknowledged_at!} className="ml-2 font-mono text-[12px] text-ink-400 tabular-nums">
              {stamp(post.acknowledged_at!)}
            </time>
          </p>
        ) : (
          <>
            <button
              type="button"
              onClick={onAcknowledge}
              disabled={busy}
              className="h-9 rounded-full bg-ink-900 px-4 text-[14px] font-medium text-paper transition-[background-color,transform,opacity] duration-100 hover:bg-ink-700 active:scale-[0.97] disabled:opacity-40"
            >
              Got it
            </button>
            {/* The blind-spot tag: nobody on the team has seen this yet. */}
            <span className="inline-flex h-6 items-center rounded-[6px] border border-dashed border-sodium-ink/50 px-2 text-[12px] text-sodium-ink">
              Not seen yet
            </span>
          </>
        )}
        {post.viewer_is_owner && post.email_id !== null && (
          <button
            type="button"
            onClick={onOpenEmail}
            className="ml-auto h-8 rounded-[var(--radius-control)] px-3 text-[13px] text-ink-500 underline-offset-4 transition-colors duration-100 hover:bg-ink-50 hover:text-ink-900 hover:underline active:bg-ink-100 sm:-mr-3"
          >
            Source email
          </button>
        )}
      </div>
      {error && (
        <p role="status" className="mt-3 text-[13px] text-sodium-ink">
          {error}
        </p>
      )}
    </li>
  );
}

// Every channel the user can open, one department at a time, kept live by the shared stream.
export function ChannelsScreen({ requested }: { requested: Department | null }) {
  const { getToken, isLoaded, userId } = useAuth();
  const { onChannelPost } = useNotifications();
  const [channels, setChannels] = useState<ChannelSummary[] | null>(null);
  // The loaded posts and the department they belong to; a tab switch shows loading until they match.
  const [loaded, setLoaded] = useState<{ department: Department; posts: ChannelPost[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<number | null>(null);
  const [postError, setPostError] = useState<{ id: number; message: string } | null>(null);
  const [openEmail, setOpenEmail] = useState<number | null>(null);

  const current = channels ? pickDepartment(requested, channels) : null;
  const posts = loaded && loaded.department === current ? loaded.posts : null;
  // Change the open tab's posts in place.
  const updatePosts = (change: (list: ChannelPost[]) => ChannelPost[]) =>
    setLoaded((l) => (l ? { ...l, posts: change(l.posts) } : l));

  // The tab bar and its counts.
  const loadChannels = useCallback(
    () =>
      getToken()
        .then(listChannels)
        .then(setChannels)
        .catch((e) => setError(e instanceof ApiError ? e.message : "Could not load channels")),
    [getToken],
  );

  // The open department's posts.
  const loadPosts = useCallback(
    (department: Department) =>
      getToken()
        .then((token) => getChannel(department, token))
        .then((list) => (setLoaded({ department, posts: list }), setError(null)))
        .catch((e) => setError(e instanceof ApiError ? e.message : "Could not load this channel")),
    [getToken],
  );

  useEffect(() => {
    if (isLoaded) loadChannels();
  }, [isLoaded, loadChannels]);

  useEffect(() => {
    if (current) loadPosts(current);
  }, [current, loadPosts]);

  // A pushed post lands in place if it belongs to the open tab; counts are refetched either way.
  // After a reconnect (null) everything is reloaded, since posts may have been missed.
  useEffect(
    () =>
      onChannelPost((post) => {
        loadChannels();
        if (post === null) {
          if (current) loadPosts(current);
        } else {
          setLoaded((l) => (l && l.department === post.department ? { ...l, posts: upsert(l.posts, post) } : l));
        }
      }),
    [onChannelPost, loadChannels, loadPosts, current],
  );

  // "Got it": record it, or show who beat us to it and reload the post.
  const acknowledge = async (post: ChannelPost) => {
    setBusy(post.id);
    setPostError(null);
    try {
      const updated = await acknowledgePost(post.id, await getToken());
      updatePosts((list) => upsert(list, updated));
      loadChannels();
    } catch (e) {
      setPostError({ id: post.id, message: e instanceof ApiError ? e.message : "Could not record that" });
      if (e instanceof ApiError && e.status === 409 && current) loadPosts(current);
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="min-h-dvh pb-16">
      <TopNav current="channels" />

      <main className="mx-auto w-full max-w-[880px] px-6 pt-12 sm:px-8 sm:pt-16">
        <h1 className="text-[32px] leading-tight font-medium tracking-[-0.02em] text-ink-900 sm:text-[40px]">Channels</h1>
        <p className="mt-2 text-[15px] text-ink-500">Messages you approved on a shipment, for the team that has to act on them</p>

        {channels && current && <Tabs channels={channels} current={current} />}

        {error && !posts ? (
          <p role="status" className="mt-8 text-[14px] text-sodium-ink">
            {error}
          </p>
        ) : !posts || !current ? (
          <p className="mt-8 text-[14px] text-ink-400">Loading channel</p>
        ) : posts.length === 0 ? (
          <div className="mt-8 rounded-[12px] border border-dashed border-ink-900/[0.16] p-6">
            <p className="text-[15px] text-ink-900">Nothing posted to {DEPARTMENT_LABEL[current]} yet</p>
            <p className="mt-2 text-[13px] text-ink-500">Approve a draft on a shipment page and it lands here.</p>
          </div>
        ) : (
          <ul className="mt-8 flex flex-col gap-4">
            {posts.map((p) => (
              <PostCard
                key={p.id}
                post={p}
                viewer={userId}
                busy={busy === p.id}
                error={postError?.id === p.id ? postError.message : null}
                onAcknowledge={() => acknowledge(p)}
                onOpenEmail={() => setOpenEmail(p.email_id)}
              />
            ))}
          </ul>
        )}
      </main>

      {openEmail !== null && <EmailSheet key={openEmail} emailId={openEmail} onClose={() => setOpenEmail(null)} />}
    </div>
  );
}
