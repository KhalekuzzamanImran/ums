import { z } from "zod";
import { ApiError, errorMessage } from "./errors";
import type { Scope } from "./keys";

export type Query = Record<string, string | number | undefined>;

/** Workspace scope headers for one request; the backend re-authorizes every one. */
export type Level = "none" | "tenant" | "organization" | "scoped";

/** Headers for a scope level: "organization" omits site/location; "scoped" sends the full selection. */
export function scopeHeaders(scope: Scope, level: Level = "scoped") {
  const headers: Record<string, string> = {};
  if (level === "none" || !scope.tenant) return headers;
  headers["X-Tenant-ID"] = scope.tenant;
  if (level === "tenant" || !scope.organization) return headers;
  headers["X-Organization-ID"] = scope.organization;
  if (level === "scoped" && scope.site) {
    headers["X-Site-ID"] = scope.site;
    if (scope.location) headers["X-Location-ID"] = scope.location;
  }
  return headers;
}

function url(path: string, query?: Query) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query ?? {})) if (value !== undefined) params.set(key, String(value));
  const search = params.toString();
  // Next.js redirects slash-terminated routes (308), which costs a round trip and can drop
  // request headers; the proxy restores the backend's trailing slash itself.
  return `/api/ums/${path.replace(/^\/+/, "").replace(/\/+$/, "")}${search ? `?${search}` : ""}`;
}

async function failure(response: Response): Promise<ApiError> {
  const body = await response.json().catch(() => null);
  const retryAfter = Number(response.headers.get("retry-after"));
  const requestId = response.headers.get("x-request-id") ?? (body as { error?: { request_id?: string } } | null)?.error?.request_id;
  return new ApiError(response.status, errorMessage(response.status, body), body,
    Number.isFinite(retryAfter) && retryAfter > 0 ? retryAfter : undefined, requestId ?? undefined);
}

type Options = { headers?: Record<string, string>; query?: Query; signal?: AbortSignal };

export async function apiGet<T extends z.ZodType>(path: string, schema: T, options: Options = {}): Promise<z.infer<T>> {
  let response: Response;
  try {
    response = await fetch(url(path, options.query), {
      headers: options.headers, signal: options.signal, cache: "no-store", credentials: "same-origin",
    });
  } catch (error) {
    if ((error as Error).name === "AbortError") throw error;
    throw new ApiError(0, errorMessage(0, null));
  }
  if (!response.ok) throw await failure(response);
  const parsed = schema.safeParse(await response.json());
  if (!parsed.success) throw new ApiError(422, "The service returned data in an unexpected format.", parsed.error.issues);
  return parsed.data;
}

export async function apiPost<T extends z.ZodType>(path: string, body: unknown, schema: T, options: Options = {}) {
  return send("POST", path, body, schema, options);
}

export async function apiPatch<T extends z.ZodType>(path: string, body: unknown, schema: T, options: Options = {}) {
  return send("PATCH", path, body, schema, options);
}

async function send<T extends z.ZodType>(method: "POST" | "PATCH", path: string, body: unknown, schema: T, options: Options) {
  let response: Response;
  try {
    response = await fetch(url(path, options.query), {
      method, body: JSON.stringify(body ?? {}), signal: options.signal, credentials: "same-origin",
      headers: { ...options.headers, "Content-Type": "application/json", "X-UMS-Request": "1" },
    });
  } catch {
    throw new ApiError(0, errorMessage(0, null));
  }
  if (!response.ok) throw await failure(response);
  const text = await response.text();
  const parsed = schema.safeParse(text ? JSON.parse(text) : null);
  if (!parsed.success) throw new ApiError(422, "The service returned data in an unexpected format.", parsed.error.issues);
  return parsed.data as z.infer<T>;
}

/** Download a private artifact through the authenticated proxy without exposing a token. */
export async function apiDownload(path: string, headers: Record<string, string>, fallbackName: string) {
  const response = await fetch(url(path), { headers, credentials: "same-origin", cache: "no-store" });
  if (!response.ok) throw await failure(response);
  const disposition = response.headers.get("content-disposition") ?? "";
  const name = /filename="?([^";]+)"?/i.exec(disposition)?.[1] ?? fallbackName;
  const blob = await response.blob();
  const href = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = href;
  anchor.download = name;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(href), 1000);
  return name;
}
