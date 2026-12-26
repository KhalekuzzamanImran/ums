import { cookies } from "next/headers";

export async function backend(path: string, init: RequestInit = {}, authenticated = true) {
  const origin = new URL(process.env.UMS_BACKEND_URL ?? "http://127.0.0.1:8000");
  if (origin.protocol !== "https:" &&
      (process.env.NODE_ENV === "production" || !["127.0.0.1", "localhost"].includes(origin.hostname))) {
    throw new Error("A trusted HTTPS backend is required.");
  }
  const headers = new Headers(init.headers);
  if (authenticated) {
    const access = (await cookies()).get("ums_access")?.value;
    if (access) headers.set("Authorization", "Bearer " + access);
  }
  return fetch(new URL("/api/v1/" + path, origin), {
    ...init, headers, cache: "no-store", redirect: "error", signal: AbortSignal.timeout(15_000),
  });
}
