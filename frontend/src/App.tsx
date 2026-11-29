/**
 * App — Root component for Gene-Intel Discovery Engine.
 *
 * Layout:
 *   - Top bar: logo + persona selector + ingestion status
 *   - Search area: SearchBar + Discovery Chips
 *   - Main: the answer as a family grid (FamilyGrid) or a network
 *     (GraphView, static on node click), with a switch between the two when
 *     the answer has genes from two species or more
 *   - Right: AnalysisDrawer (opens on node click)
 *   - Error/empty state overlays
 */

import { useMemo, useState } from 'react'
import type { SearchResponse } from './types'
import { useSearchStore } from './store/searchStore'
import { SearchBar } from './components/SearchBar/SearchBar'
import { GraphView } from './components/GraphView/GraphView'
import { GraphControls } from './components/GraphView/GraphControls'
import { FamilyGrid } from './components/FamilyGrid/FamilyGrid'
import { ResultsViewSwitch } from './components/ResultsViewSwitch'
import type { ResultsView } from './components/ResultsViewSwitch'
import { AnalysisDrawer } from './components/AnalysisDrawer/AnalysisDrawer'
import { PersonaSelector } from './components/PersonaSelector'
import { IngestionStatus } from './components/IngestionStatus'
import { Explanation } from './components/Explanation'
import { buildFamilyGrid, prefersFamilyGrid } from './utils/familyGrid'

export default function App() {
  const { results, isLoading, error } = useSearchStore()

  const nodes = results?.nodes ?? []
  const edges = results?.edges ?? []

  // The family grid, for answers with genes from two species or more. Each
  // new answer opens on the view that suits it; a switch made for one answer
  // does not carry over to the next.
  const grid = useMemo(() => buildFamilyGrid(results?.nodes ?? []), [results])
  const [picked, setPicked] = useState<{ results: SearchResponse; view: ResultsView } | null>(null)
  const view: ResultsView =
    picked && picked.results === results
      ? picked.view
      : prefersFamilyGrid(grid, nodes.length, edges.length)
        ? 'grid'
        : 'network'
  const showGrid = view === 'grid' && grid !== null

  return (
    <div className="min-h-screen bg-gray-950 text-white flex flex-col">
      {/* Top bar */}
      <header className="flex items-center justify-between px-6 py-3 border-b border-gray-800 bg-gray-900">
        <div className="flex items-center gap-3">
          <span className="text-lg font-bold text-blue-400 tracking-tight">Gene-Intel</span>
          <span className="text-xs text-gray-500 hidden sm:block">
            Discovery Engine — 15 species
          </span>
        </div>
        <div className="flex items-center gap-3">
          <IngestionStatus />
          <PersonaSelector />
        </div>
      </header>

      {/* Search area */}
      <div className="px-6 py-4 border-b border-gray-800 bg-gray-900/50">
        <SearchBar />
      </div>

      {/* Error banner */}
      {error && (
        <div className="mx-6 mt-4 px-4 py-3 bg-red-900/40 border border-red-700 rounded-lg text-sm text-red-300">
          {error}
        </div>
      )}

      {/*
        The answer: a switch between the family grid and the network when the
        answer has a grid, then the grid, Claude's explanation, and the
        network. The grid is as tall as its rows and comes first, above the
        explanation. The network comes last, as before, and fills the rest of
        the screen; min-h-96 keeps it usable when a long explanation sits
        above it: the page scrolls instead of the graph shrinking to nothing.
      */}
      <main className={`flex-1 relative flex flex-col ${showGrid ? 'pb-6' : ''}`}>
        {isLoading && (
          <div className="absolute inset-0 flex items-center justify-center bg-gray-950/80 z-10">
            <div className="flex flex-col items-center gap-3">
              <svg className="animate-spin h-10 w-10 text-blue-400" viewBox="0 0 24 24" fill="none">
                <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
              </svg>
              <span className="text-gray-400 text-sm">
                Searching {results === null ? 'across 15 species' : ''}…
              </span>
            </div>
          </div>
        )}

        {grid && (
          <div className="px-6 pt-4">
            <ResultsViewSwitch
              view={showGrid ? 'grid' : 'network'}
              onChange={(next) => results && setPicked({ results, view: next })}
            />
          </div>
        )}

        {showGrid && <FamilyGrid grid={grid} />}

        {/* Results explanation */}
        {results?.explanation && (
          <div className="mx-6 mt-4 px-4 py-3 bg-blue-900/20 border border-blue-800/50 rounded-lg text-sm text-gray-300 leading-relaxed">
            <Explanation text={results.explanation} />
          </div>
        )}

        {/*
          GraphView and the sigma container in it take their height from
          h-full. This box's height comes from flex-1 in main, a column that
          has no height of its own, so a percentage height directly inside it
          does not resolve and sigma would get a 0 px container. The inner box
          fills it by absolute positioning, which gives them a height to
          resolve against.
        */}
        {!showGrid && (
          <div className="relative flex-1 overflow-hidden min-h-96">
            <div className="absolute inset-0">
              <GraphView nodes={nodes} edges={edges} />
            </div>
            <GraphControls nodes={nodes} />
          </div>
        )}
      </main>

      {/* Analysis Drawer */}
      <AnalysisDrawer />
    </div>
  )
}
