"use client";

import { useQueries } from "@tanstack/react-query";
import { useCallback, useMemo } from "react";
import { apiGet, scopeHeaders } from "@/lib/api/client";
import { resourceKey } from "@/lib/api/keys";
import { devicePage, equipmentDetail, sitePage } from "@/lib/api/schemas";
import { useScopedQuery, useWorkspace } from "@/lib/workspace";

/** Display names for site, device and asset identifiers that the user can read. */
export function useNames(assets: string[] = []) {
  const { scope } = useWorkspace();
  const sites = useScopedQuery("sites/", sitePage, { level: "organization", query: { page_size: 200 }, staleTime: 300_000, retry: false });
  const devices = useScopedQuery("devices/", devicePage, { query: { page_size: 200 }, staleTime: 300_000, retry: false });
  const unique = useMemo(() => [...new Set(assets)].slice(0, 20), [assets]);
  const details = useQueries({
    queries: unique.map((asset) => ({
      queryKey: resourceKey(scope, `equipment/assets/${asset}/`),
      queryFn: ({ signal }: { signal: AbortSignal }) => apiGet(`equipment/assets/${asset}/`, equipmentDetail, { headers: scopeHeaders(scope), signal }),
      staleTime: 300_000, retry: false, enabled: !!scope.organization,
    })),
  });
  const table = useMemo(() => {
    const map = new Map<string, string>();
    for (const site of sites.data?.results ?? []) map.set(site.public_id, site.name);
    for (const device of devices.data?.results ?? []) map.set(device.public_id, device.name);
    details.forEach((detail, index) => { if (detail.data) map.set(unique[index], detail.data.system_name); });
    return map;
  }, [sites.data, devices.data, details, unique]);
  return useCallback((id: string) => table.get(id), [table]);
}
