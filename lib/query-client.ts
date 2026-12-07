import { QueryCache, QueryClient, MutationCache } from "@tanstack/react-query";
import { ApiError, retryDelay, shouldRetry } from "./api/errors";

/** Server-state cache defaults: bounded retries for transient failures only, no aggressive polling. */
export function createQueryClient(onUnauthenticated: () => void) {
  const handle = (error: unknown) => {
    if (error instanceof ApiError && error.unauthenticated) onUnauthenticated();
  };
  return new QueryClient({
    queryCache: new QueryCache({ onError: handle }),
    mutationCache: new MutationCache({ onError: handle }),
    defaultOptions: {
      queries: {
        staleTime: 30_000, gcTime: 5 * 60_000, retry: shouldRetry, retryDelay,
        refetchOnWindowFocus: true, refetchIntervalInBackground: false,
      },
      mutations: { retry: false },
    },
  });
}
