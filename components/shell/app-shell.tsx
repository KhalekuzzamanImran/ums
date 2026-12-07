"use client";

import type { ReactNode } from "react";
import { useDefaultWorkspace } from "@/components/workspace/workspace-selector";
import { ShellProvider, Sidebar } from "./sidebar";
import { Topbar } from "./topbar";

function DefaultWorkspace() {
  useDefaultWorkspace();
  return null;
}

export function AppShell({ children }: { children: ReactNode }) {
  return <ShellProvider>
    <DefaultWorkspace />
    <a href="#main" className="sr-only z-50 rounded bg-primary px-3 py-2 text-white focus:not-sr-only focus:fixed focus:left-3 focus:top-3">Skip to content</a>
    <div className="flex min-h-dvh">
      <Sidebar />
      <div className="flex min-w-0 flex-1 flex-col">
        <Topbar />
        <main id="main" tabIndex={-1} className="min-w-0 flex-1 px-4 py-5 sm:px-6 lg:px-8 focus:outline-none">{children}</main>
      </div>
    </div>
  </ShellProvider>;
}
