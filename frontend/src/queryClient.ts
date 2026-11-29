/**
 * The app's React Query client, made here rather than in main.tsx so that the
 * tests in tests/ run queries with the same defaults as the browser.
 */

import { QueryClient } from '@tanstack/react-query'

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: 1,
        staleTime: 5 * 60 * 1000,
      },
    },
  })
}
