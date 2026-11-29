import type { Metadata } from "next";
import { IBM_Plex_Mono, IBM_Plex_Sans } from "next/font/google";
import { Suspense } from "react";
import { ClerkProvider } from "@clerk/nextjs";
import { NotificationsProvider } from "@/components/notifications/NotificationsProvider";
import "./globals.css";

// Plex comes from industrial documentation, which fits a tool that reads
// manifests and bills of lading; the mono sets IDs, dates and figures.
const plexSans = IBM_Plex_Sans({
  variable: "--font-plex-sans",
  subsets: ["latin"],
  weight: ["400", "500", "600"],
});

const plexMono = IBM_Plex_Mono({
  variable: "--font-plex-mono",
  subsets: ["latin"],
  weight: ["400", "500"],
});

export const metadata: Metadata = {
  title: "BLINDSPOT",
  description: "Live view of every inbound shipment, built from the emails you already get",
};

// Root shell: loads fonts and global styles for every page.
export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html
      lang="en"
      className={`${plexSans.variable} ${plexMono.variable} h-full antialiased`}
    >
      <body className="min-h-full flex flex-col">
        {/* Clerk reads the request (cookies, headers); with cacheComponents that must sit behind Suspense. */}
        <Suspense>
          <ClerkProvider>
            <NotificationsProvider>{children}</NotificationsProvider>
          </ClerkProvider>
        </Suspense>
      </body>
    </html>
  );
}
