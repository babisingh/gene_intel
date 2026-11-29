/**
 * The query behind the gene panel (AnalysisDrawer), kept apart from
 * useGeneDetail.ts so that tests/geneDetailQuery.test.ts can run it on a real
 * React Query client.
 *
 * Every answer costs a Claude call: GET /api/gene/{id} has Agent C write the
 * explanation each time it is asked. So the panel asks only while it is open,
 * and it keeps each answer (one per gene and persona) for the rest of the
 * visit. Nothing asks again by itself. Until 2026-11-30 the query stayed
 * active after the panel closed, and its answer counted as out of date after
 * 5 minutes, so returning to the tab, a reconnect, a persona change with the
 * panel closed or the automatic retry of a failed request each sent the last
 * gene opened to Claude again, with nothing on screen.
 */

import { queryOptions } from '@tanstack/react-query'
import type { GeneDetailResponse, Persona } from '../types'

export type FetchGene = (geneId: string, persona: Persona) => Promise<GeneDetailResponse>

export function geneDetailQuery(
  geneId: string | null,
  persona: Persona,
  panelOpen: boolean,
  fetchGene: FetchGene,
) {
  return queryOptions({
    queryKey: ['gene', geneId, persona],
    queryFn: () => fetchGene(geneId!, persona),
    enabled: geneId !== null && panelOpen,
    // Never out of date and never dropped, so an answer seen once is shown
    // again without a call: on reopening the panel, or on going back to a
    // gene or persona seen earlier.
    staleTime: Infinity,
    gcTime: Infinity,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    // A failed request is tried again only when you ask: the panel's
    // Try again button, or closing and reopening the panel.
    retry: false,
  })
}
