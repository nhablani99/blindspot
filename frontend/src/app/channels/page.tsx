import { ChannelsScreen } from "@/components/channels/ChannelsScreen";
import { parseDepartment } from "@/components/channels/departments";

// The Channels tab: approved messages to each internal team, live, with "Got it".
export default async function ChannelsPage({ searchParams }: PageProps<"/channels">) {
  const { d } = await searchParams;
  return <ChannelsScreen requested={parseDepartment(d)} />;
}
