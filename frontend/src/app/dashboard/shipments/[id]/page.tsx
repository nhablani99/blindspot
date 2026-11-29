import { Suspense } from "react";
import { notFound } from "next/navigation";
import { TopNav } from "@/components/nav/TopNav";
import { ShipmentScreen } from "@/components/shipments/ShipmentScreen";

// The frame shown at once on navigation, matching ShipmentScreen's own loading state.
function ShipmentFallback() {
  return (
    <div className="min-h-dvh pb-16">
      <TopNav current="dashboard" />
      <main className="mx-auto w-full max-w-[1280px] px-6 pt-12 sm:px-8 sm:pt-16">
        <p className="mt-6 text-[14px] text-ink-400">Loading shipment</p>
      </main>
    </div>
  );
}

// Reads the id from the URL; an id that is not a positive whole number is a 404.
async function ShipmentFromParams({ params }: { params: PageProps<"/dashboard/shipments/[id]">["params"] }) {
  const { id } = await params;
  if (!/^[1-9]\d*$/.test(id)) notFound();
  return <ShipmentScreen id={Number(id)} />;
}

// One shipment's live tracking page. The URL is read behind Suspense so navigation shows the frame instantly.
export default function ShipmentPage({ params }: PageProps<"/dashboard/shipments/[id]">) {
  return (
    <Suspense fallback={<ShipmentFallback />}>
      <ShipmentFromParams params={params} />
    </Suspense>
  );
}
