"use client";

import { ArrowDown, ArrowUp, ArrowUpDown, ChevronLeft, ChevronRight, Columns3, Search } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuLabel, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState, ErrorState } from "@/components/ui/states";
import { cn } from "@/lib/utils";
import { DropdownMenu as M } from "radix-ui";

export type Column<T> = {
  id: string; header: string; cell: (row: T) => ReactNode; sortField?: string; align?: "right"; hideable?: boolean; className?: string;
};

export type Sort = { field: string; direction: "asc" | "desc" } | null;

/** DRF ordering parameter for a sort ("-field" for descending). */
export const ordering = (sort: Sort) => (sort ? `${sort.direction === "desc" ? "-" : ""}${sort.field}` : undefined);

export function DataTable<T>({ columns, rows, rowKey, pending, error, onRetry, onRowClick, sort, onSort, empty, caption, toolbar,
  page, pageSize, total, onPage, hasNext }: {
  columns: Column<T>[]; rows: T[] | undefined; rowKey: (row: T) => string; pending?: boolean; error?: unknown; onRetry?: () => void;
  onRowClick?: (row: T) => void; sort?: Sort; onSort?: (sort: Sort) => void; empty?: ReactNode; caption: string; toolbar?: ReactNode;
  page?: number; pageSize?: number; total?: number; onPage?: (page: number) => void; hasNext?: boolean;
}) {
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  const visible = columns.filter((column) => !hidden.has(column.id));
  const hideable = columns.filter((column) => column.hideable !== false);
  const cycle = (field: string) => onSort?.(sort?.field !== field ? { field, direction: "asc" } : sort.direction === "asc" ? { field, direction: "desc" } : null);
  const pages = total !== undefined && pageSize ? Math.max(1, Math.ceil(total / pageSize)) : undefined;

  return <div className="rounded-lg border border-border bg-surface shadow-card">
    <div className="flex flex-wrap items-center gap-2 border-b border-border p-2.5">
      {toolbar}
      <DropdownMenu>
        <DropdownMenuTrigger asChild><Button variant="outline" size="sm" className="ml-auto"><Columns3 />Columns</Button></DropdownMenuTrigger>
        <DropdownMenuContent>
          <DropdownMenuLabel>Visible columns</DropdownMenuLabel>
          {hideable.map((column) => <M.CheckboxItem key={column.id} checked={!hidden.has(column.id)} onSelect={(event) => event.preventDefault()}
            onCheckedChange={(checked) => setHidden((current) => { const next = new Set(current); if (checked) next.delete(column.id); else next.add(column.id); return next; })}
            className="flex cursor-default items-center gap-2 rounded-md px-2 py-1.5 text-sm outline-none data-[highlighted]:bg-surface-muted">
            <span className={cn("flex size-4 items-center justify-center rounded border border-border-strong text-[10px]", !hidden.has(column.id) && "border-primary bg-primary text-white")}>
              {!hidden.has(column.id) && "✓"}</span>{column.header}</M.CheckboxItem>)}
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
    <div className="overflow-x-auto scrollbar-thin">
      <table className="w-full text-sm">
        <caption className="sr-only">{caption}</caption>
        <thead className="bg-surface-muted/60 text-left text-xs text-muted-foreground">
          <tr>{visible.map((column) => <th key={column.id} scope="col" className={cn("whitespace-nowrap px-3 py-2 font-medium", column.align === "right" && "text-right")}
            aria-sort={column.sortField && sort?.field === column.sortField ? (sort.direction === "asc" ? "ascending" : "descending") : undefined}>
            {column.sortField && onSort ? <button type="button" onClick={() => cycle(column.sortField!)} className="inline-flex items-center gap-1 hover:text-foreground">
              {column.header}{sort?.field === column.sortField ? (sort.direction === "asc" ? <ArrowUp className="size-3" /> : <ArrowDown className="size-3" />) : <ArrowUpDown className="size-3 opacity-50" />}
            </button> : column.header}
          </th>)}</tr>
        </thead>
        <tbody>
          {pending ? Array.from({ length: 6 }, (_, i) => <tr key={i} className="border-t border-border">{visible.map((column) =>
            <td key={column.id} className="px-3 py-2.5"><Skeleton className="h-4" /></td>)}</tr>)
            : rows?.map((row) => <tr key={rowKey(row)} className={cn("border-t border-border", onRowClick && "cursor-pointer hover:bg-surface-muted/60")}
              onClick={onRowClick ? () => onRowClick(row) : undefined}
              onKeyDown={onRowClick ? (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); onRowClick(row); } } : undefined}
              tabIndex={onRowClick ? 0 : undefined}>
              {visible.map((column) => <td key={column.id} className={cn("px-3 py-2.5 align-middle", column.align === "right" && "text-right tabular", column.className)}>{column.cell(row)}</td>)}
            </tr>)}
        </tbody>
      </table>
      {!pending && error ? <ErrorState error={error} onRetry={onRetry} subject="this list" /> : null}
      {!pending && !error && rows?.length === 0 && (empty ?? <EmptyState title="No records" compact>Nothing matches the current filters.</EmptyState>)}
    </div>
    {onPage && page !== undefined && <div className="flex items-center justify-between gap-2 border-t border-border px-3 py-2 text-xs text-muted-foreground">
      <span>{total !== undefined ? `${total.toLocaleString()} record${total === 1 ? "" : "s"}` : ""}</span>
      <div className="flex items-center gap-1">
        <span className="mr-1">Page {page}{pages ? ` of ${pages}` : ""}</span>
        <Button variant="outline" size="icon-sm" aria-label="Previous page" disabled={page <= 1 || pending} onClick={() => onPage(page - 1)}><ChevronLeft /></Button>
        <Button variant="outline" size="icon-sm" aria-label="Next page" disabled={!(hasNext ?? (pages ? page < pages : false)) || pending} onClick={() => onPage(page + 1)}><ChevronRight /></Button>
      </div>
    </div>}
  </div>;
}

export function SearchInput({ value, onChange, placeholder = "Search…", label = "Search" }:
  { value: string; onChange: (value: string) => void; placeholder?: string; label?: string }) {
  return <div className="relative w-full sm:w-64">
    <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-subtle-foreground" />
    <Input aria-label={label} value={value} onChange={(event) => onChange(event.target.value)} placeholder={placeholder} className="h-8 pl-8 text-xs" />
  </div>;
}

export function FilterChips<T extends string>({ options, value, onChange, label }:
  { options: { value: T; label: string }[]; value: T; onChange: (value: T) => void; label: string }) {
  return <div role="radiogroup" aria-label={label} className="inline-flex rounded-md border border-border p-0.5">
    {options.map((option) => <button key={option.value} type="button" role="radio" aria-checked={value === option.value} onClick={() => onChange(option.value)}
      className={cn("rounded px-2.5 py-1 text-xs font-medium", value === option.value ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:text-foreground")}>
      {option.label}</button>)}
  </div>;
}

/** Debounce a search term so typing does not issue a request per keystroke. */
export function useDebounced<T>(value: T, delay = 300) {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return debounced;
}
