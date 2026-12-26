"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Bell, MailOpen } from "lucide-react";
import { useState } from "react";
import { FilterChips } from "@/components/data/data-table";
import { PageHeader } from "@/components/shell/page-header";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState, ErrorState } from "@/components/ui/states";
import { apiPost, scopeHeaders } from "@/lib/api/client";
import { inbox, inboxItem } from "@/lib/api/schemas";
import { formatDateTime } from "@/lib/format";
import { cn } from "@/lib/utils";
import { useScopedQuery, useWorkspace } from "@/lib/workspace";

export default function NotificationsPage() {
  const { scope } = useWorkspace();
  const queryClient = useQueryClient();
  const [filter, setFilter] = useState<"unread" | "all">("unread");
  const query = useScopedQuery("notifications/inbox/", inbox, { refetchInterval: 120_000 });
  const read = useMutation({
    mutationFn: (id: string) => apiPost(`notifications/inbox/${id}/read/`, {}, inboxItem, { headers: scopeHeaders(scope) }),
    onSuccess: () => queryClient.invalidateQueries({ predicate: (q) => q.queryKey[6] === "notifications/inbox/" }),
  });
  const items = query.data?.results.filter((item) => filter === "all" || item.read_at === null);
  return <div>
    <PageHeader title="Notifications" description="In-application notifications delivered to you for authorized alerts."
      actions={<FilterChips label="Filter" value={filter} onChange={setFilter} options={[{ value: "unread", label: "Unread" }, { value: "all", label: "All" }]} />} />
    {query.isPending ? <Skeleton className="h-48" /> : query.error ? <ErrorState error={query.error} onRetry={() => query.refetch()} subject="your notifications" />
      : !items?.length ? <EmptyState icon={Bell} title={filter === "unread" ? "You're all caught up" : "No notifications"} />
      : <ul className="divide-y divide-border rounded-lg border border-border bg-surface shadow-card">{items.map((item) => <li key={item.id} className="flex gap-3 px-4 py-3">
        <span className={cn("mt-1.5 size-2 shrink-0 rounded-full", item.read_at ? "bg-transparent" : "bg-primary")} aria-label={item.read_at ? "Read" : "Unread"} />
        <div className="min-w-0 flex-1"><p className={cn("text-sm", !item.read_at && "font-semibold")}>{item.subject}</p>
          <p className="mt-0.5 line-clamp-2 text-xs text-muted-foreground">{item.body}</p>
          <p className="mt-1 text-[11px] text-subtle-foreground">{formatDateTime(item.accepted_at)}</p></div>
        {!item.read_at && <Button size="sm" variant="ghost" onClick={() => read.mutate(item.id)} disabled={read.isPending}><MailOpen />Mark read</Button>}
      </li>)}</ul>}
  </div>;
}
