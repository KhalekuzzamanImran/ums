import { refreshSession, signIn, signOut } from "./actions";
import { cookies } from "next/headers";
import { backend } from "./backend";
import { dashboardList, navigation, workspace, type NavItem } from "./contracts";

function Menu({ items }: { items: NavItem[] }) {
  return <ul>{items.map((item) => <li key={item.code}>{item.route === "dashboard" ? <a href="#dashboards">{item.label}</a> : item.label}
    {item.children.length > 0 && <Menu items={item.children} />}</li>)}</ul>;
}

export default async function Page({ searchParams }: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const params = await searchParams;
  const identity = await backend("auth/me/").catch(() => null);
  if (!identity) return <main><h1>Service unavailable</h1><p>The Common UMS API could not be reached.</p></main>;
  if (!identity.ok) return <main><h1>Sign in</h1>
    {params.login && <p role="alert">{params.login === "expired" ? "Session expired. Sign in again." : "Sign-in failed. Check your credentials."}</p>}
    {(await cookies()).has("ums_refresh") && <form action={refreshSession}><button>Renew session</button></form>}
    <form action={signIn}>
      <label>Email<input name="email" type="email" autoComplete="username" required /></label>
      <label>Password<input name="password" type="password" autoComplete="current-password" required /></label>
      <button>Sign in</button>
    </form></main>;
  const selected = workspace.safeParse(params);
  const scope = selected.success
    ? { "X-Tenant-ID": selected.data.tenant, "X-Organization-ID": selected.data.organization }
    : null;
  const [nav, dashboards] = scope ? await Promise.all([
    backend("workspace/navigation/", { headers: scope }).then(async (result) =>
      result.ok ? navigation.safeParse(await result.json()) : null),
    backend("workspace/dashboards/", { headers: scope }).then(async (result) =>
      result.ok ? dashboardList.safeParse(await result.json()) : null),
  ]) : [null, null];
  return <main><h1>Workspace</h1>
    <form><label>Tenant ID<input name="tenant" defaultValue={selected.data?.tenant} required /></label>
      <label>Organization ID<input name="organization" defaultValue={selected.data?.organization} required /></label>
      <button>Open workspace</button></form>
    <form action={signOut}><button>Sign out</button></form>
    {scope && <div className="grid"><nav aria-label="Workspace">
      {nav?.success ? <Menu items={nav.data.items} /> : <p>Navigation unavailable for this workspace.</p>}
      </nav><section id="dashboards"><h2>Dashboards</h2>
      {dashboards?.success ? dashboards.data.dashboards.map((board) => <article key={board.code}>
        <h3>{board.label}</h3>{board.widgets.map((widget) => <p key={widget.code}>{widget.label}</p>)}
      </article>) : <p>Dashboard configuration is unavailable for this workspace.</p>}
    </section></div>}
  </main>;
}
