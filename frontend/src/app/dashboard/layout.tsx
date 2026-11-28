import { Suspense } from "react";
import { Workspace } from "@/components/history/Workspace";

// The static App Shell shown before the URL-dependent workspace streams in: same frame, no data.
function WorkspaceShell() {
  return (
    <div className="flex min-h-dvh">
      <div className="sticky top-0 hidden h-dvh w-[264px] shrink-0 bg-ink-950 lg:block" />
      <div className="flex-1">
        <div className="h-14 border-b border-ink-900/[0.08] lg:hidden" />
      </div>
    </div>
  );
}

// The workspace lives here, not in the pages, so it survives moving between /dashboard and
// /dashboard/{id}; the pages only mark which order the URL points at. It reads the URL, so with
// cacheComponents it must sit behind Suspense.
export default function DashboardLayout({ children }: LayoutProps<"/dashboard">) {
  return (
    <>
      <Suspense fallback={<WorkspaceShell />}>
        <Workspace />
      </Suspense>
      {children}
    </>
  );
}
