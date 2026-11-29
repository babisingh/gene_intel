/**
 * LegendItem: one entry of a view's legend, a small mark drawn in SVG and
 * its meaning (FamilyGrid, GeneClusters).
 */

import type { ReactNode } from 'react'

export function LegendItem({ mark, children }: { mark: ReactNode; children: ReactNode }) {
  return (
    <span className="flex items-center gap-1.5">
      <svg width={14} height={14} aria-hidden="true">
        {mark}
      </svg>
      {children}
    </span>
  )
}
