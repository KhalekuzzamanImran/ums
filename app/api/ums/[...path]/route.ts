import { cookies } from "next/headers";
import { backend } from "@/app/backend";
import { allowedPath, isInvitationTokenRoute, sameOrigin, scopeHeadersFrom } from "@/lib/server/proxy-policy";
import { renewSession } from "@/lib/server/session";

export const dynamic = "force-dynamic";

const PASS_HEADERS = ["content-type", "content-disposition", "retry-after", "x-request-id", "content-length"];

function deny(status: number, message: string) {
  return Response.json({ error: { message } }, { status, headers: { "Cache-Control": "no-store" } });
}

async function forward(request: Request, segments: string[]) {
  const method = request.method;
  const path = segments.map(encodeURIComponent).join("/") + "/";
  if (!allowedPath(method, path)) return deny(404, "This API route is not available to the browser.");
  const mutating = method === "POST" || method === "PATCH";
  if (mutating && !sameOrigin(request)) return deny(403, "Cross-origin request rejected.");
  const authenticated = !isInvitationTokenRoute(method, path);
  const headers = authenticated ? scopeHeadersFrom(request.headers) : new Headers();
  if (!headers) return deny(400, "Workspace context headers must be UUIDs.");

  const body = mutating ? await request.text() : undefined;
  if (body !== undefined) {
    if (body.length > 512_000) return deny(413, "The request body is too large.");
    headers.set("Content-Type", "application/json");
  }
  const query = authenticated ? new URL(request.url).search : "";
  const call = () => backend(path + query, { method, headers, body }, authenticated);

  if (authenticated && !(await cookies()).has("ums_access") && !(await renewSession())) {
    return deny(401, "Your session has expired. Sign in again.");
  }
  let response: Response;
  try {
    response = await call();
    if (authenticated && response.status === 401 && (await renewSession())) response = await call();
  } catch {
    return deny(503, "The Common UMS service could not be reached.");
  }
  const out = new Headers({ "Cache-Control": "no-store" });
  for (const name of PASS_HEADERS) {
    const value = response.headers.get(name);
    if (value) out.set(name, value);
  }
  return new Response(response.body, { status: response.status, headers: out });
}

type Context = { params: Promise<{ path: string[] }> };

export async function GET(request: Request, context: Context) {
  return forward(request, (await context.params).path);
}

export async function POST(request: Request, context: Context) {
  return forward(request, (await context.params).path);
}

export async function PATCH(request: Request, context: Context) {
  return forward(request, (await context.params).path);
}
