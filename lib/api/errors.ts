/** A failed backend call as seen by the browser through the frontend proxy. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly details?: unknown,
    readonly retryAfterSeconds?: number,
    readonly requestId?: string,
  ) {
    super(message);
    this.name = "ApiError";
  }

  get unauthenticated() { return this.status === 401; }
  get forbidden() { return this.status === 403; }
  /** Disabled release switch, unknown route, or resource outside the readable scope. */
  get notFound() { return this.status === 404; }
  get conflict() { return this.status === 409; }
  get rateLimited() { return this.status === 429; }
  get unavailable() { return this.status === 502 || this.status === 503 || this.status === 504; }
  get retryable() { return this.rateLimited || this.unavailable || this.status === 0; }
}

export function errorMessage(status: number, body: unknown): string {
  const envelope = body as { error?: { message?: string; details?: unknown }; detail?: unknown } | null;
  const detail = envelope?.error?.message ?? envelope?.detail;
  if (typeof detail === "string" && detail) return detail;
  switch (status) {
    case 0: return "The Common UMS service could not be reached.";
    case 400: return "The request was rejected as invalid.";
    case 401: return "Your session has expired. Sign in again.";
    case 403: return "You do not have permission to access this resource.";
    case 404: return "This resource is unavailable in the selected workspace.";
    case 409: return "This item was changed by someone else.";
    case 429: return "Too many requests. Retrying shortly.";
    case 503: return "The service is temporarily unavailable. Retrying shortly.";
    default: return `The request failed (HTTP ${status}).`;
  }
}

/** Retry only transient failures, honoring Retry-After, and never 4xx authorization errors. */
export function shouldRetry(failureCount: number, error: unknown) {
  if (!(error instanceof ApiError)) return failureCount < 1;
  return error.retryable && failureCount < 3;
}

export function retryDelay(attempt: number, error: unknown) {
  if (error instanceof ApiError && error.retryAfterSeconds !== undefined) {
    return Math.min(error.retryAfterSeconds, 120) * 1000;
  }
  const base = Math.min(30_000, 1000 * 2 ** attempt);
  return base / 2 + Math.random() * (base / 2);
}
