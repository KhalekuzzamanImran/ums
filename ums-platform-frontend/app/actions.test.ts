import { beforeEach, describe, expect, it, vi } from "vitest";
import { refreshSession, signIn, signOut } from "./actions";

const mocks = vi.hoisted(() => ({
  backend: vi.fn(),
  cookies: { set: vi.fn(), delete: vi.fn(), get: vi.fn() },
}));
vi.mock("next/headers", () => ({ cookies: async () => mocks.cookies }));
vi.mock("next/navigation", () => ({ redirect: (url: string) => { throw new Error(url); } }));
vi.mock("./backend", () => ({ backend: mocks.backend }));

describe("session actions with isolated API fixtures", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    mocks.cookies.get.mockReturnValue({ value: "fixture-refresh" });
  });

  it("stores an authenticated session in HttpOnly cookies", async () => {
    mocks.backend.mockResolvedValue(Response.json({ access: "fixture-access", refresh: "fixture-refresh" }));
    const form = new FormData();
    form.set("email", "operator@example.test");
    form.set("password", "fixture");
    await expect(signIn(form)).rejects.toThrow("/");
    expect(mocks.cookies.set).toHaveBeenCalledWith(
      "ums_access", "fixture-access", expect.objectContaining({ httpOnly: true }),
    );
  });

  it("clears both cookies after refresh rejection", async () => {
    mocks.backend.mockResolvedValue(new Response(null, { status: 401 }));
    await expect(refreshSession()).rejects.toThrow("/?login=expired");
    expect(mocks.cookies.delete.mock.calls).toEqual([["ums_access"], ["ums_refresh"]]);
  });

  it("sends the refresh token for server-side revocation on logout", async () => {
    mocks.backend.mockResolvedValue(new Response(null, { status: 204 }));
    await expect(signOut()).rejects.toThrow("/");
    expect(mocks.backend).toHaveBeenCalledWith("auth/logout/", expect.objectContaining({
      method: "POST", body: JSON.stringify({ refresh: "fixture-refresh" }),
    }));
    expect(mocks.cookies.delete.mock.calls).toEqual([["ums_access"], ["ums_refresh"]]);
  });

  it("clears the local session and redirects when the logout service is unavailable", async () => {
    mocks.backend.mockRejectedValue(new Error("Service unavailable"));
    await expect(signOut()).rejects.toThrow("/login");
    expect(mocks.cookies.delete.mock.calls).toEqual([["ums_access"], ["ums_refresh"]]);
  });
});
