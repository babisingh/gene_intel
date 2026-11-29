/**
 * ResultsViewSwitch: picks how App.tsx draws an answer, as a family grid
 * (FamilyGrid) or as a network (GraphView). App.tsx shows it only for
 * answers that have a grid, which takes genes from two species or more.
 */

export type ResultsView = 'grid' | 'network'

const OPTIONS: { view: ResultsView; label: string }[] = [
  { view: 'grid', label: 'Family grid' },
  { view: 'network', label: 'Network' },
]

interface ResultsViewSwitchProps {
  view: ResultsView
  onChange: (view: ResultsView) => void
}

export function ResultsViewSwitch({ view, onChange }: ResultsViewSwitchProps) {
  return (
    <div role="tablist" aria-label="How to show the answer" className="inline-flex rounded-lg border border-gray-700 bg-gray-900 p-0.5">
      {OPTIONS.map((option) => (
        <button
          key={option.view}
          type="button"
          role="tab"
          aria-selected={view === option.view}
          onClick={() => onChange(option.view)}
          className={`rounded-md px-3 py-1 text-xs transition-colors ${
            view === option.view ? 'bg-gray-700 text-white' : 'text-gray-400 hover:text-gray-200'
          }`}
        >
          {option.label}
        </button>
      ))}
    </div>
  )
}
