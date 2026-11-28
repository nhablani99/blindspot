import { UserButton } from "@clerk/nextjs";

// Signed-in placeholder until the shipment dashboard is built.
export default function Home() {
  return (
    <main className="flex min-h-dvh flex-col">
      <header className="flex h-14 items-center justify-between border-b border-ink-900/[0.08] px-6">
        <span className="text-[15px] font-semibold tracking-[0.02em]">BLINDSPOT</span>
        <UserButton />
      </header>
      <section className="flex flex-1 items-center justify-center px-6">
        <p className="text-[15px] text-ink-500">No shipments yet</p>
      </section>
    </main>
  );
}
