"use client";

import { LogOut, Monitor, Moon, Sun } from "lucide-react";
import { PageHeader } from "@/components/shell/page-header";
import { useSignOut } from "@/components/shell/topbar";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { useTheme } from "@/lib/theme";
import { cn } from "@/lib/utils";
import { useWorkspace } from "@/lib/workspace";

export default function SettingsPage() {
  const { identity } = useWorkspace();
  const { preference, setPreference } = useTheme();
  const signOut = useSignOut();
  return <div className="max-w-3xl space-y-4">
    <PageHeader title="Settings" description="Your account, session and display preferences." />
    <Card><CardHeader><div><CardTitle>Account</CardTitle><CardDescription>Provisioned by your organization.</CardDescription></div></CardHeader>
      <CardContent><dl className="grid gap-3 text-sm sm:grid-cols-2">
        <div><dt className="text-xs text-muted-foreground">Name</dt><dd>{[identity.first_name, identity.last_name].filter(Boolean).join(" ") || "—"}</dd></div>
        <div><dt className="text-xs text-muted-foreground">Email</dt><dd>{identity.email}</dd></div></dl></CardContent></Card>
    <Card><CardHeader><div><CardTitle>Appearance</CardTitle><CardDescription>Stored on this device only.</CardDescription></div></CardHeader>
      <CardContent><div role="radiogroup" aria-label="Theme" className="grid grid-cols-3 gap-2">
        {([["light", Sun, "Light"], ["dark", Moon, "Dark"], ["system", Monitor, "System"]] as const).map(([value, Icon, label]) =>
          <button key={value} type="button" role="radio" aria-checked={preference === value} onClick={() => setPreference(value)}
            className={cn("flex flex-col items-center gap-1.5 rounded-lg border p-3 text-sm", preference === value ? "border-primary bg-primary-soft text-primary" : "border-border hover:bg-surface-muted")}>
            <Icon className="size-4" />{label}</button>)}</div></CardContent></Card>
    <Card><CardHeader><div><CardTitle>Session</CardTitle><CardDescription>Sessions renew automatically while active. Signing out revokes the session on the server and clears cached data in this browser.</CardDescription></div></CardHeader>
      <CardContent><Button variant="outline" onClick={() => void signOut()}><LogOut />Sign out</Button></CardContent></Card>
  </div>;
}
