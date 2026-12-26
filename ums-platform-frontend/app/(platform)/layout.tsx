import { cookies, headers } from "next/headers";
import { redirect } from "next/navigation";
import type { ReactNode } from "react";
import { backend } from "@/app/backend";
import { AppShell } from "@/components/shell/app-shell";
import { PlatformProviders } from "@/components/shell/providers";
import { identity as identitySchema } from "@/lib/api/schemas";

export default async function PlatformLayout({ children }: { children: ReactNode }) {
  const storage = await cookies();
  if (!storage.has("ums_access") && !storage.has("ums_refresh")) redirect("/login");
  const response = await backend("auth/me/").catch(() => null);
  if (!response) {
    return <main className="flex min-h-dvh items-center justify-center p-6 text-center">
      <div><h1 className="text-lg font-semibold">Service unavailable</h1>
        <p className="mt-1 text-sm text-muted-foreground">The Common UMS API could not be reached. Try again shortly.</p></div>
    </main>;
  }
  if (response.status === 401) {
    if (!storage.has("ums_refresh")) redirect("/login?login=expired");
    const path = (await headers()).get("x-ums-path") ?? "/";
    redirect(`/api/session/renew?next=${encodeURIComponent(path)}`);
  }
  const parsed = identitySchema.safeParse(response.ok ? await response.json() : null);
  if (!parsed.success) redirect("/login?login=failed");
  return <PlatformProviders identity={parsed.data}><AppShell>{children}</AppShell></PlatformProviders>;
}
