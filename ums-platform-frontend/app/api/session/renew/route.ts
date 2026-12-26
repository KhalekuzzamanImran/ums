import { NextResponse } from "next/server";
import { renewSession } from "@/lib/server/session";

export const dynamic = "force-dynamic";

/** Only same-application relative paths are accepted as the return target. */
export function safeNext(value: string | null) {
  return value && value.startsWith("/") && !value.startsWith("//") && !value.includes("\\") ? value : "/";
}

export async function GET(request: Request) {
  const url = new URL(request.url);
  const next = safeNext(url.searchParams.get("next"));
  const target = (await renewSession()) ? next : "/login?login=expired";
  return NextResponse.redirect(new URL(target, url.origin));
}
