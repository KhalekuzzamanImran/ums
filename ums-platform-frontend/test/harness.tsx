/**
 * Component-test harness. MOCKED FIXTURES ONLY: the browser proxy (/api/ums/*)
 * is replaced by an in-memory route table. Integrated acceptance runs against a
 * real isolated backend in Playwright (e2e/), never against these fixtures.
 */
import { QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactNode } from "react";
import { vi } from "vitest";
import { TooltipProvider } from "@/components/ui/tooltip";
import type { Identity } from "@/lib/api/schemas";
import { createQueryClient } from "@/lib/query-client";
import { ThemeProvider } from "@/lib/theme";
import { WorkspaceProvider } from "@/lib/workspace";

export const IDS = {
  user: "10000000-0000-4000-8000-000000000001",
  tenantA: "20000000-0000-4000-8000-00000000000a",
  tenantB: "20000000-0000-4000-8000-00000000000b",
  orgA: "30000000-0000-4000-8000-00000000000a",
  orgB: "30000000-0000-4000-8000-00000000000b",
  concern: "40000000-0000-4000-8000-000000000001",
  site: "50000000-0000-4000-8000-000000000001",
  building: "60000000-0000-4000-8000-000000000001",
  device: "70000000-0000-4000-8000-000000000001",
  metric: "80000000-0000-4000-8000-000000000001",
};

export const identity: Identity = { public_id: IDS.user, email: "operator@example.test", first_name: "Test", last_name: "Operator", is_active: true };

export type Call = { method: string; path: string; search: URLSearchParams; headers: Headers; body: unknown };
type Handler = (call: Call) => { status?: number; body?: unknown; headers?: Record<string, string> } | undefined;

/** Install a fake proxy. Handlers are tried in order; unmatched routes answer 404 like a disabled switch. */
export function mockApi(...handlers: Handler[]) {
  const calls: Call[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = new URL(String(input), "http://ums.test");
    const call: Call = {
      method: init.method ?? "GET", // The client sends slash-less proxy paths; fixtures use the backend's slash-terminated form.
      path: `${url.pathname.replace(/^\/api\/ums\//, "").replace(/\/+$/, "")}/`, search: url.searchParams,
      headers: new Headers(init.headers), body: init.body ? JSON.parse(String(init.body)) : undefined,
    };
    calls.push(call);
    for (const handler of handlers) {
      const result = handler(call);
      if (result) return new Response(result.body === undefined ? null : JSON.stringify(result.body),
        { status: result.status ?? 200, headers: { "content-type": "application/json", ...result.headers } });
    }
    return new Response(JSON.stringify({ error: { message: "Not found" } }), { status: 404 });
  });
  vi.stubGlobal("fetch", fetchMock);
  return { calls, fetchMock };
}

export const route = (method: string, path: string | RegExp, respond: (call: Call) => { status?: number; body?: unknown; headers?: Record<string, string> }): Handler =>
  (call) => call.method === method && (typeof path === "string" ? call.path === path : path.test(call.path)) ? respond(call) : undefined;

export function renderWithProviders(ui: ReactNode, { onUnauthenticated = vi.fn() } = {}) {
  const client = createQueryClient(onUnauthenticated);
  client.setDefaultOptions({ queries: { ...client.getDefaultOptions().queries, retry: false } });
  const result = render(<ThemeProvider><QueryClientProvider client={client}><TooltipProvider>
    <WorkspaceProvider identity={identity}>{ui}</WorkspaceProvider></TooltipProvider></QueryClientProvider></ThemeProvider>);
  return { ...result, client };
}

export function selectWorkspace(selection: Record<string, string>) {
  window.sessionStorage.setItem(`ums.workspace.${IDS.user}`, JSON.stringify(selection));
}
