import { beforeEach, describe, expect, it, vi } from "vitest";
import { allowedPath, sameOrigin, scopeHeadersFrom } from "@/lib/server/proxy-policy";

const mocks = vi.hoisted(() => ({
  backend: vi.fn(), renew: vi.fn(), cookies: { has: vi.fn(), get: vi.fn(), set: vi.fn(), delete: vi.fn() },
}));
vi.mock("server-only", () => ({}));
vi.mock("next/headers", () => ({ cookies: async () => mocks.cookies }));
vi.mock("@/app/backend", () => ({ backend: mocks.backend }));
vi.mock("@/lib/server/session", () => ({ renewSession: mocks.renew }));

const T = "20000000-0000-4000-8000-00000000000a";
const context = (path: string) => ({ params: Promise.resolve({ path: path.split("/").filter(Boolean) }) });

describe("browser proxy allowlist", () => {
  it("allows scoped reads and the narrow set of authorized mutations only", () => {
    expect(allowedPath("GET", "auth/me/tenants/")).toBe(true);
    expect(allowedPath("GET", `workspace/dashboards/main/widgets/power/`)).toBe(true);
    expect(allowedPath("POST", "workspace/revisions/")).toBe(true);
    expect(allowedPath("POST", "auth/me/tenants/")).toBe(false);
    for (const path of ["onboarding/apply/", `capabilities/tenants/${T}/`, "edge/ingest/", "auth/login/", "admin/", "workspace/../auth/login/"]) {
      expect(allowedPath("GET", path)).toBe(false);
      expect(allowedPath("POST", path)).toBe(false);
    }
    expect(allowedPath("DELETE", "workspace/revisions/")).toBe(false);
    // Tenant administration: reads, creation and revocation by POST, edits by PATCH only.
    const id = "6f1c2a10-0000-4000-8000-000000000001";
    expect(allowedPath("GET", "admin/audit/")).toBe(true);
    expect(allowedPath("GET", "admin/entitlements/")).toBe(true);
    expect(allowedPath("POST", "admin/entitlements/")).toBe(false);
    expect(allowedPath("PATCH", "admin/entitlements/")).toBe(false);
    expect(allowedPath("POST", `admin/memberships/${id}/revoke/`)).toBe(true);
    expect(allowedPath("PATCH", `admin/roles/${id}/`)).toBe(true);
    expect(allowedPath("PATCH", "admin/roles/")).toBe(false);
    expect(allowedPath("PATCH", "workspace/revisions/")).toBe(false);
    expect(allowedPath("DELETE", `admin/memberships/${id}/`)).toBe(false);
    expect(allowedPath("PUT", "electrical/topology/")).toBe(false);
  });
  it("forwards only UUID scope headers and requires same-origin marked POSTs", () => {
    expect(scopeHeadersFrom(new Headers({ "X-Tenant-ID": T, Cookie: "x" }))?.get("X-Tenant-ID")).toBe(T);
    expect(scopeHeadersFrom(new Headers({ "X-Tenant-ID": T }))?.has("Cookie")).toBe(false);
    expect(scopeHeadersFrom(new Headers({ "X-Tenant-ID": "other" }))).toBeNull();
    const request = (headers: Record<string, string>) => new Request("http://ums.test/api/ums/x/", { method: "POST", headers });
    expect(sameOrigin(request({ origin: "http://ums.test", host: "ums.test", "x-ums-request": "1" }))).toBe(true);
    expect(sameOrigin(request({ origin: "http://evil.test", host: "ums.test", "x-ums-request": "1" }))).toBe(false);
    expect(sameOrigin(request({ origin: "http://ums.test", host: "ums.test" }))).toBe(false);
  });
});

describe("browser proxy route", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    mocks.cookies.has.mockReturnValue(true);
  });

  it("renews an expired session once and retries the request", async () => {
    const { GET } = await import("@/app/api/ums/[...path]/route");
    mocks.backend.mockResolvedValueOnce(new Response(null, { status: 401 })).mockResolvedValueOnce(Response.json({ tenants: [], truncated: false }));
    mocks.renew.mockResolvedValue(true);
    const response = await GET(new Request("http://ums.test/api/ums/auth/me/tenants/"), context("auth/me/tenants"));
    expect(response.status).toBe(200);
    expect(mocks.backend).toHaveBeenCalledTimes(2);
    expect(response.headers.get("cache-control")).toBe("no-store");
  });

  it("returns 401 when the session cannot be renewed (session expiration)", async () => {
    const { GET } = await import("@/app/api/ums/[...path]/route");
    mocks.cookies.has.mockReturnValue(false);
    mocks.renew.mockResolvedValue(false);
    const response = await GET(new Request("http://ums.test/api/ums/auth/me/"), context("auth/me"));
    expect(response.status).toBe(401);
    expect(mocks.backend).not.toHaveBeenCalled();
  });

  it("passes through backend authorization decisions such as revoked permissions", async () => {
    const { GET } = await import("@/app/api/ums/[...path]/route");
    mocks.backend.mockResolvedValue(Response.json({ detail: "Tenant is not accessible." }, { status: 403 }));
    const response = await GET(new Request("http://ums.test/api/ums/organizations/", { headers: { "X-Tenant-ID": T } }), context("organizations"));
    expect(response.status).toBe(403);
    expect(mocks.backend.mock.calls[0][1].headers.get("X-Tenant-ID")).toBe(T);
  });

  it("streams private report downloads with their disposition and never caches them", async () => {
    const { GET } = await import("@/app/api/ums/[...path]/route");
    const artifact = "90000000-0000-4000-8000-000000000001";
    mocks.backend.mockResolvedValue(new Response("a,b\n1,2\n", { headers: { "content-type": "text/csv", "content-disposition": 'attachment; filename="r.csv"' } }));
    const response = await GET(new Request(`http://ums.test/api/ums/reports/artifacts/${artifact}/`), context(`reports/artifacts/${artifact}`));
    expect(response.headers.get("content-disposition")).toContain("r.csv");
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(await response.text()).toBe("a,b\n1,2\n");
  });

  it("rejects cross-origin POSTs and unknown routes before contacting the backend", async () => {
    const { POST, GET } = await import("@/app/api/ums/[...path]/route");
    const cross = await POST(new Request("http://ums.test/api/ums/workspace/revisions/", { method: "POST", body: "{}",
      headers: { origin: "http://evil.test", host: "ums.test", "x-ums-request": "1" } }), context("workspace/revisions"));
    expect(cross.status).toBe(403);
    expect((await GET(new Request("http://ums.test/api/ums/onboarding/apply/"), context("onboarding/apply"))).status).toBe(404);
    expect(mocks.backend).not.toHaveBeenCalled();
  });
});

describe("session renewal redirect target", () => {
  it("accepts only same-application relative paths", async () => {
    const { safeNext } = await import("@/app/api/session/renew/route");
    expect(safeNext("/dashboards/a")).toBe("/dashboards/a");
    expect(safeNext("//evil.example")).toBe("/");
    expect(safeNext("https://evil.example")).toBe("/");
    expect(safeNext(null)).toBe("/");
  });
});
