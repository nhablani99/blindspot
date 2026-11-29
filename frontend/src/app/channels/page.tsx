import { Suspense } from "react";
import { ChannelsScreen } from "@/components/channels/ChannelsScreen";
import { parseDepartment } from "@/components/channels/departments";
import { TopNav } from "@/components/nav/TopNav";

// The frame shown at once on navigation, matching ChannelsScreen's own loading state.
function ChannelsFallback() {
  return (
    <div className="min-h-dvh pb-16">
      <TopNav current="channels" />
      <main className="mx-auto w-full max-w-[880px] px-6 pt-12 sm:px-8 sm:pt-16">
        <h1 className="text-[32px] leading-tight font-medium tracking-[-0.02em] text-ink-900 sm:text-[40px]">Channels</h1>
        <p className="mt-2 text-[15px] text-ink-500">Messages you approved on a shipment, for the team that has to act on them</p>
        <p className="mt-8 text-[14px] text-ink-400">Loading channel</p>
      </main>
    </div>
  );
}

// Reads the requested department (?d=) from the URL.
async function ChannelsFromSearchParams({ searchParams }: { searchParams: PageProps<"/channels">["searchParams"] }) {
  const { d } = await searchParams;
  return <ChannelsScreen requested={parseDepartment(d)} />;
}

// The Channels tab: approved messages to each internal team, live, with "Got it".
// The URL is read behind Suspense so navigation shows the frame instantly.
export default function ChannelsPage({ searchParams }: PageProps<"/channels">) {
  return (
    <Suspense fallback={<ChannelsFallback />}>
      <ChannelsFromSearchParams searchParams={searchParams} />
    </Suspense>
  );
}
