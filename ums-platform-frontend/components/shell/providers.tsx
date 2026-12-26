"use client";

import { QueryClientProvider } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { TooltipProvider } from "@/components/ui/tooltip";
import type { Identity } from "@/lib/api/schemas";
import { createQueryClient } from "@/lib/query-client";
import { ThemeProvider } from "@/lib/theme";
import { WorkspaceProvider } from "@/lib/workspace";

export function PlatformProviders({ identity, children }: { identity: Identity; children: ReactNode }) {
  const [client] = useState(() => {
    const created = createQueryClient(() => {
      // Session expired and could not be renewed: purge cached tenant data, then leave with a full navigation.
      created.clear();
      window.location.replace(new URL("/login?login=expired", window.location.origin).href);
    });
    return created;
  });
  return <ThemeProvider>
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <WorkspaceProvider identity={identity}>{children}</WorkspaceProvider>
      </TooltipProvider>
    </QueryClientProvider>
  </ThemeProvider>;
}
