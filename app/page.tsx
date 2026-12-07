import { refreshSession, signIn, signOut } from "./actions";
import { cookies } from "next/headers";
import { backend } from "./backend";
import { dashboardList, navigation, type NavItem } from "./contracts";
import {
  buildScopeTree, locationPage, organizationPage, scopeHeaders, sitePage, unitPage, type ScopeNode,
} from "./hierarchy";
import { renderWidget } from "./widgets";
import { z } from "zod";

const selection = z.object({
  tenant: z.uuid(), organization: z.uuid().optional(), site: z.uuid().optional(), location: z.uuid().optional(),
});
type Selection = z.infer<typeof selection>;

function link(params: Record<string, string | undefined>) {
  return "?" + new URLSearchParams(Object.entries(params).filter((entry): entry is [string, string] => !!entry[1]))
    .toString();
}

function Menu({ items }: { items: NavItem[] }) {
  return <ul>{items.map((item) => <li key={item.code}>{item.route === "dashboard" ? <a href="#dashboards">{item.label}</a> : item.label}
    {item.children.length > 0 && <Menu items={item.children} />}</li>)}</ul>;
}

function ScopeTree({ nodes, selected }: { nodes: ScopeNode[]; selected: Selection }) {
  return <ul>{nodes.map((node) => {
    const active = node.kind === "location" ? selected.location === node.location
      : node.kind === "site" ? selected.site === node.site && !selected.location : false;
    return <li key={node.id}>{node.kind === "unit" ? <span>{node.label} <small>{node.detail.toLowerCase()}</small></span>
      : <a aria-current={active ? "page" : undefined}
          href={link({ tenant: selected.tenant, organization: selected.organization, site: node.site, location: node.location })}>
          {node.label} <small>{node.detail}</small></a>}
      {node.children.length > 0 && <ScopeTree nodes={node.children} selected={selected} />}</li>;
  })}</ul>;
}

async function read<T extends z.ZodType>(path: string, headers: Record<string, string>, schema: T) {
  const result = await backend(path, { headers }).catch(() => null);
  if (!result?.ok) return null;
  const parsed = schema.safeParse(await result.json());
  return parsed.success ? (parsed.data as z.infer<T>) : null;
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

  const parsed = selection.safeParse(params);
  const selected = parsed.success ? parsed.data : null;
  const organizations = selected
    ? await read("organizations/?page_size=200", { "X-Tenant-ID": selected.tenant }, organizationPage) : null;
  const orgHeaders = selected?.organization ? scopeHeaders({ tenant: selected.tenant, organization: selected.organization }) : null;
  const [units, sites, locations] = orgHeaders ? await Promise.all([
    read("organization-units/?page_size=200", orgHeaders, unitPage),
    read("sites/?page_size=200", orgHeaders, sitePage),
    read("locations/?page_size=200", orgHeaders, locationPage),
  ]) : [null, null, null];
  const tree = units && sites && locations ? buildScopeTree(units.results, sites.results, locations.results) : null;
  // Navigation, dashboards and widget data are read in the narrowest selected scope.
  const scope = selected?.organization
    ? scopeHeaders({ tenant: selected.tenant, organization: selected.organization, site: selected.site, location: selected.location })
    : null;
  const [nav, dashboards] = scope ? await Promise.all([
    read("workspace/navigation/", scope, navigation),
    read("workspace/dashboards/", scope, dashboardList),
  ]) : [null, null];
  const board = dashboards?.dashboards.find((item) => item.code === params.board);
  const widget = board?.widgets.find((item) => item.code === params.widget);
  const payload = scope && board && widget
    ? await backend("workspace/dashboards/" + encodeURIComponent(board.code) + "/widgets/" + encodeURIComponent(widget.code) + "/",
        { headers: scope }).then(async (result) => (result.ok ? await result.json() : null)).catch(() => null)
    : null;
  const scopeParams = { tenant: selected?.tenant, organization: selected?.organization, site: selected?.site, location: selected?.location };

  return <main><h1>Workspace</h1>
    <form><label>Tenant ID<input name="tenant" defaultValue={selected?.tenant} required /></label>
      <button>Open tenant</button></form>
    <form action={signOut}><button>Sign out</button></form>
    {selected && <div className="grid">
      <nav aria-label="Organizations"><h2>Organizations</h2>
        {organizations ? (organizations.results.length ? <ul>{organizations.results.map((org) => <li key={org.public_id}>
          <a aria-current={org.public_id === selected.organization ? "page" : undefined}
             href={link({ tenant: selected.tenant, organization: org.public_id })}>{org.name}</a></li>)}</ul>
          : <p>No organizations are accessible in this tenant.</p>) : <p>This tenant is not accessible.</p>}
        {selected.organization && <><h2>Scope</h2>
          <p><a href={link({ tenant: selected.tenant, organization: selected.organization })}>Whole organization</a></p>
          {tree ? <ScopeTree nodes={tree} selected={selected} /> : <p>The hierarchy is unavailable.</p>}</>}
      </nav>
      {scope && <section id="dashboards"><h2>Dashboards</h2>
        <nav aria-label="Workspace">{nav ? <Menu items={nav.items} /> : <p>Navigation unavailable for this scope.</p>}</nav>
        {dashboards ? (dashboards.dashboards.length ? dashboards.dashboards.map((item) => <article key={item.code}>
          <h3>{item.label}</h3>{item.widgets.map((entry) => <p key={entry.code}>
            <a href={link({ ...scopeParams, board: item.code, widget: entry.code })}>{entry.label}</a></p>)}
        </article>) : <p>No dashboards are available in this scope.</p>) : <p>Dashboard configuration is unavailable for this scope.</p>}
        {widget && <article><h3>{widget.label}</h3>
          {payload === null ? <p>This widget has no readable data in this scope.</p> : renderWidget(widget.kind, payload)}</article>}
      </section>}
    </div>}
  </main>;
}
