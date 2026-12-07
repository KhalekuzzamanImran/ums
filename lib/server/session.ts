import "server-only";
import { cookies } from "next/headers";
import { backend } from "@/app/backend";
import { tokens } from "@/app/contracts";

export const sessionFlags = {
  httpOnly: true, secure: process.env.NODE_ENV === "production", sameSite: "lax" as const, path: "/",
};

export async function clearSession() {
  const storage = await cookies();
  storage.delete("ums_access");
  storage.delete("ums_refresh");
}

/** Rotate the access token with the refresh cookie. Returns false and clears the session on rejection. */
export async function renewSession(): Promise<boolean> {
  const storage = await cookies();
  const refresh = storage.get("ums_refresh")?.value;
  if (!refresh) return false;
  const response = await backend("auth/refresh/", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ refresh }),
  }, false).catch(() => null);
  if (!response?.ok) {
    if (response && (response.status === 401 || response.status === 400)) await clearSession();
    return false;
  }
  const parsed = tokens.partial({ refresh: true }).safeParse(await response.json());
  if (!parsed.success) return false;
  storage.set("ums_access", parsed.data.access, sessionFlags);
  if (parsed.data.refresh) storage.set("ums_refresh", parsed.data.refresh, sessionFlags);
  return true;
}
