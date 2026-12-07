import { Activity, ShieldCheck, Zap } from "lucide-react";
import type { Metadata } from "next";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { LoginForm } from "@/components/auth/login-form";

export const metadata: Metadata = { title: "Sign in" };

const NOTICES: Record<string, string> = {
  expired: "Your session has ended. Sign in again to continue.",
  failed: "Sign-in failed. Check your credentials.",
  invalid: "Enter a valid email address and password.",
};

export default async function LoginPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  if ((await cookies()).has("ums_access")) redirect("/");
  const login = (await searchParams).login;
  const notice = typeof login === "string" && Object.hasOwn(NOTICES, login) ? NOTICES[login] : undefined;
  return <main className="grid min-h-dvh lg:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]">
    <section className="relative hidden overflow-hidden bg-nav p-10 text-nav-foreground lg:flex lg:flex-col">
      <div className="flex items-center gap-2.5">
        <span className="flex size-9 items-center justify-center rounded-lg bg-primary text-white"><Zap className="size-5" /></span>
        <span className="text-base font-semibold tracking-tight text-white">Common UMS</span>
      </div>
      <div className="my-auto max-w-md">
        <p className="text-[11px] font-semibold uppercase tracking-wider text-cyan-400">Industrial utility intelligence</p>
        <h1 className="mt-3 text-3xl font-semibold leading-tight tracking-tight text-white">
          Electricity, water, gas, steam and air — measured, governed and explained in one place.</h1>
        <ul className="mt-8 space-y-4 text-sm text-nav-muted">
          <li className="flex gap-3"><Activity className="mt-0.5 size-4 shrink-0 text-cyan-400" />
            Configuration-driven dashboards scoped from group to floor, with explicit data completeness.</li>
          <li className="flex gap-3"><ShieldCheck className="mt-0.5 size-4 shrink-0 text-cyan-400" />
            Every reading is re-authorized by tenant, organization, site and licensed capability.</li>
        </ul>
      </div>
      <svg aria-hidden className="pointer-events-none absolute -bottom-24 -right-24 size-[28rem] text-slate-800" viewBox="0 0 200 200" fill="none">
        {[30, 55, 80, 105].map((r) => <circle key={r} cx="100" cy="100" r={r} stroke="currentColor" strokeWidth="1" />)}
      </svg>
    </section>
    <section className="flex items-center justify-center px-5 py-10 sm:px-10">
      <div className="w-full max-w-sm">
        <div className="mb-8 flex items-center gap-2.5 lg:hidden">
          <span className="flex size-9 items-center justify-center rounded-lg bg-primary text-white"><Zap className="size-5" /></span>
          <span className="text-base font-semibold tracking-tight">Common UMS</span>
        </div>
        <h2 className="text-2xl font-semibold tracking-tight">Sign in</h2>
        <p className="mt-1 text-sm text-muted-foreground">Use the account provisioned by your organization.</p>
        <LoginForm notice={notice} />
        <p className="mt-8 text-xs text-subtle-foreground">Access is limited to authorized personnel. Activity is audited.</p>
      </div>
    </section>
  </main>;
}
