import { notFound } from "next/navigation";
import { ShipmentScreen } from "@/components/shipments/ShipmentScreen";

// One shipment's live tracking page; an id that is not a positive whole number is a 404.
export default async function ShipmentPage({ params }: PageProps<"/dashboard/shipments/[id]">) {
  const { id } = await params;
  if (!/^[1-9]\d*$/.test(id)) notFound();
  return <ShipmentScreen id={Number(id)} />;
}
