/**
 * ResultsViewSwitch: picks how App.tsx draws an answer: as a family grid
 * (FamilyGrid), as clusters of neighbouring genes (GeneClusters) or as a
 * network (GraphView). App.tsx offers only the views an answer has, and shows
 * the switch only when there are two or more.
 */

export type ResultsView = 'grid' | 'clusters' | 'network'

const LABELS: Record<ResultsView, string> = {
  grid: 'Family grid',
  clusters: 'Gene clusters',
  network: 'Network',
}

interface ResultsViewSwitchProps {
  views: ResultsView[]
  view: ResultsView
  onChange: (view: ResultsView) => void
}

export function ResultsViewSwitch({ views, view, onChange }: ResultsViewSwitchProps) {
  return (
    <div role="tablist" aria-label="How to show the answer" className="inline-flex rounded-lg border border-gray-700 bg-gray-900 p-0.5">
      {views.map((option) => (
        <button
          key={option}
          type="button"
          role="tab"
          aria-selected={view === option}
          onClick={() => onChange(option)}
          className={`rounded-md px-3 py-1 text-xs transition-colors ${
            view === option ? 'bg-gray-700 text-white' : 'text-gray-400 hover:text-gray-200'
          }`}
        >
          {LABELS[option]}
        </button>
      ))}
    </div>
  )
}
