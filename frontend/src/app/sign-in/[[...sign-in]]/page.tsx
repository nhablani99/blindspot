import { Suspense } from "react";
import { SignIn } from "@clerk/nextjs";
import { SplitReveal } from "@/components/motion/SplitReveal";
import { ShipmentPreview } from "@/components/login/ShipmentPreview";

// Clerk form restyled to the BLINDSPOT tokens; our page supplies the heading.
// Buttons shrink slightly on press so feedback starts on pointer-down, not release.
const clerkAppearance = {
  variables: {
    colorPrimary: "#19171b",
    colorPrimaryForeground: "#fbfbfc",
    colorBackground: "#fbfbfc",
    colorForeground: "#19171b",
    colorMutedForeground: "#6b6c71",
    colorInput: "#ffffff",
    colorInputForeground: "#19171b",
    colorBorder: "rgba(25, 23, 27, 0.10)",
    colorRing: "#19171b",
    colorDanger: "#b3261e",
    fontFamily: "var(--font-plex-sans)",
    fontFamilyButtons: "var(--font-plex-sans)",
    fontSize: "15px",
    borderRadius: "10px",
  },
  elements: {
    rootBox: "w-full!",
    cardBox: "w-full! max-w-none! shadow-none! border-0! rounded-none!",
    card: "w-full! max-w-none! bg-transparent! shadow-none! border-0! p-0! gap-6!",
    header: "hidden!",
    footer: "bg-transparent! bg-none! [&>*:first-child]:hidden! mt-2!",
    formButtonPrimary:
      "h-11! font-medium! shadow-none! bg-none! bg-ink-900! transition-[background-color,transform] duration-150 ease-out hover:bg-ink-700! active:scale-[0.97]! active:duration-100",
    formFieldInput: "h-11! shadow-none! border! border-ink-900/10!",
    socialButtonsBlockButton: "h-11! shadow-none! border! border-ink-900/10! transition-[background-color,transform] duration-150 ease-out hover:bg-ink-50! active:scale-[0.97]! active:duration-100",
  },
};

// The first screen of BLINDSPOT: sign-in on the left, a live shipment on the right.
export default function SignInPage() {
  return (
    <main className="grid min-h-dvh lg:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]">
      <section className="flex flex-col px-6 py-8 sm:px-12 lg:px-16">
        <header className="flex items-center gap-2">
          <span aria-hidden className="relative block size-4">
            <span className="absolute inset-y-0 left-0 w-[5px] rounded-[2px] bg-ink-900" />
            <span className="absolute inset-y-0 right-0 w-[5px] rounded-[2px] border border-dashed border-ink-900" />
          </span>
          <span className="text-[15px] font-semibold tracking-[0.02em]">BLINDSPOT</span>
        </header>

        <div className="mx-auto flex w-full max-w-[400px] flex-1 flex-col justify-center py-16">
          <SplitReveal className="text-[36px] leading-[1.1] font-medium tracking-[-0.02em] text-balance text-ink-900 sm:text-[44px]">
            Catch the delay before it becomes a stockout
          </SplitReveal>
          <p className="fade-rise mt-4 text-[16px] leading-relaxed text-ink-500">
            One live view of every inbound shipment, built from the emails your forwarder already
            sends.
          </p>
          <div className="fade-rise mt-10" style={{ animationDelay: "200ms" }}>
            {/* Clerk reads the URL, so it streams in after the static shell. */}
            <Suspense fallback={<div className="h-[280px]" />}>
              <SignIn appearance={clerkAppearance} />
            </Suspense>
          </div>
        </div>

        <footer className="font-mono text-[12px] text-ink-400">Access by invitation</footer>
      </section>

      <section className="relative flex items-center justify-center bg-ink-950 px-6 py-16 sm:px-12">
        <ShipmentPreview />
      </section>
    </main>
  );
}
