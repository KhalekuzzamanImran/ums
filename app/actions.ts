"use server";

import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { backend } from "./backend";
import { credentials, tokens } from "./contracts";

const sessionFlags = { httpOnly: true, secure: process.env.NODE_ENV === "production",
                       sameSite: "lax" as const, path: "/" };

export async function signIn(form: FormData) {
  const data = credentials.safeParse({ email: form.get("email"), password: form.get("password") });
  if (!data.success) redirect("/?login=invalid");
  const response = await backend("auth/login/", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data.data),
  }, false);
  if (!response.ok) redirect("/?login=failed");
  const session = tokens.parse(await response.json());
  const storage = await cookies();

  storage.set("ums_access", session.access, sessionFlags);
  storage.set("ums_refresh", session.refresh, sessionFlags);
  redirect("/");
}

export type AuthState = { error: "invalid" | "failed" | "throttled" | "unavailable" } | null;

/** Login for the interactive form: returns a typed error instead of redirecting on failure. */
export async function authenticate(_previous: AuthState, form: FormData): Promise<AuthState> {
  const data = credentials.safeParse({ email: form.get("email"), password: form.get("password") });
  if (!data.success) return { error: "invalid" };
  const response = await backend("auth/login/", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data.data),
  }, false).catch(() => null);
  if (!response) return { error: "unavailable" };
  if (response.status === 429) return { error: "throttled" };
  if (response.status >= 500) return { error: "unavailable" };
  if (!response.ok) return { error: "failed" };
  const session = tokens.safeParse(await response.json());
  if (!session.success) return { error: "unavailable" };
  const storage = await cookies();
  storage.set("ums_access", session.data.access, sessionFlags);
  storage.set("ums_refresh", session.data.refresh, sessionFlags);
  redirect("/");
}

export async function signOut() {
  const storage = await cookies();
  const refresh = storage.get("ums_refresh")?.value;
  try {
    if (refresh) await backend("auth/logout/", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ refresh }),
    });
  } finally {
    storage.delete("ums_access");
    storage.delete("ums_refresh");
  }
  redirect("/login");
}

export async function refreshSession() {
  const storage = await cookies();
  const refresh = storage.get("ums_refresh")?.value;
  if (!refresh) redirect("/");
  const response = await backend("auth/refresh/", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ refresh }),
  }, false);
  if (!response.ok) {
    storage.delete("ums_access");
    storage.delete("ums_refresh");
    redirect("/?login=expired");
  }
  const session = tokens.partial({ refresh: true }).parse(await response.json());
  storage.set("ums_access", session.access, sessionFlags);
  if (session.refresh) storage.set("ums_refresh", session.refresh, sessionFlags);
  redirect("/");
}
