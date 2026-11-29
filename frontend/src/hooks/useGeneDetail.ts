/**
 * Custom hook for the gene panel's detail and Claude explanation, asked for
 * only while the panel is open. The query itself is in geneDetailQuery.ts.
 */

import { useQuery } from '@tanstack/react-query'
import { api } from '../api/client'
import { useSearchStore } from '../store/searchStore'
import { useUiStore } from '../store/uiStore'
import { geneDetailQuery } from './geneDetailQuery'

export function useGeneDetail() {
  const geneId = useSearchStore((s) => s.selectedGene?.gene_id ?? null)
  const persona = useSearchStore((s) => s.persona)
  const panelOpen = useUiStore((s) => s.isDrawerOpen)

  return useQuery(geneDetailQuery(geneId, persona, panelOpen, api.gene))
}
