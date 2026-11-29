/**
 * GeneClusters: an answer's clusters of neighbouring genes, one row of
 * arrows per cluster in chromosome order, with the clusters that share a
 * gene family grouped across species (utils/geneClusters.ts). Each arrow
 * points the way its gene is read; a cluster mostly on the reverse strand is
 * drawn reversed, and its label says so. The genes are evenly spaced: the
 * label gives the cluster's span, and a gene's tooltip its exact position.
 *
 * Hovering over a gene lights up its family in every cluster, and the light
 * stays when the pointer leaves the gene, so the tooltip need not cover it,
 * until the pointer leaves the clusters. Clicking a gene opens the Analysis
 * Drawer, as clicking a node in the network view does.
 */

import { useRef, useState } from 'react'
import type { GeneNode } from '../../types'
import type { GeneCluster, GeneClusters as GeneClustersData } from '../../utils/geneClusters'
import { isUnnamed } from '../../utils/familyGrid'
import { useSearchStore } from '../../store/searchStore'
import { useUiStore } from '../../store/uiStore'
import { GeneTipBody, TipBox } from '../GeneTip'
import { count, displayName, placeTip, shorten } from '../../utils/geneTip'
import type { TipPlace } from '../../utils/geneTip'
import { LegendItem } from '../LegendItem'

const LABEL_WIDTH = 200
const SLOT = 56 // room for one gene: its arrow and the gap after it
const ARROW_WIDTH = 40
const ARROW_HEIGHT = 14
const POINT = 8 // length of an arrow's point
const TRACK_HEIGHT = 48
const GROUP_GAP = 14
const TOP = 6
const MAX_LONE_NAMES = 20

const BLUE = '#60A5FA' // Tailwind blue-400, the app's accent
const AMBER = '#FBBF24' // amber-400: the family of the gene under the pointer
const BACKBONE = '#374151' // gray-700
const RULE = '#1F2937' // gray-800
const SELECTED = '#F9FAFB' // gray-50

type Direction = 'right' | 'left' | 'none'

function arrowPath(x: number, y: number, direction: Direction): string {
  const top = y - ARROW_HEIGHT / 2
  const bottom = y + ARROW_HEIGHT / 2
  const end = x + ARROW_WIDTH
  if (direction === 'right') return `M${x} ${top}H${end - POINT}L${end} ${y}L${end - POINT} ${bottom}H${x}Z`
  if (direction === 'left') return `M${end} ${top}H${x + POINT}L${x} ${y}L${x + POINT} ${bottom}H${end}Z`
  return `M${x} ${top}H${end}V${bottom}H${x}Z`
}

/** The way a gene's arrow points as drawn: the way it is read, flipped in a reversed cluster. */
function direction(gene: GeneNode, reversed: boolean): Direction {
  if (gene.strand !== '+' && gene.strand !== '-') return 'none'
  return (gene.strand === '+') !== reversed ? 'right' : 'left'
}

function chromosomeLabel(chromosome: string): string {
  return chromosome.length <= 4 ? `chr ${chromosome}` : chromosome
}

function spanLabel(cluster: GeneCluster): string {
  const bp = cluster.end - cluster.start + 1
  return bp < 1000 ? `${bp} bp` : `${Math.round(bp / 1000)} kb`
}

export function GeneClusters({ clusters }: { clusters: GeneClustersData }) {
  const setSelectedGene = useSearchStore((s) => s.setSelectedGene)
  const selectedGene = useSearchStore((s) => s.selectedGene)
  const openDrawer = useUiStore((s) => s.openDrawer)

  const areaRef = useRef<HTMLDivElement>(null)
  const [tip, setTip] = useState<{ place: TipPlace; gene: GeneNode } | null>(null)
  const [lit, setLit] = useState<{ geneId: string; family: string | null } | null>(null)

  // Rows: one per cluster, with a gap and a rule between groups.
  const rows: { cluster: GeneCluster; top: number; startsGroup: boolean }[] = []
  let bottom = TOP
  clusters.groups.forEach((group, index) => {
    if (index > 0) bottom += GROUP_GAP
    group.forEach((cluster, position) => {
      rows.push({ cluster, top: bottom, startsGroup: index > 0 && position === 0 })
      bottom += TRACK_HEIGHT
    })
  })
  const longest = Math.max(...rows.map((row) => row.cluster.genes.length))
  const width = LABEL_WIDTH + longest * SLOT
  const height = bottom + 4

  // How many of the genes drawn here, not of the whole answer, are in each family.
  const familySize = new Map<string, number>()
  for (const { cluster } of rows) {
    for (const gene of cluster.genes) {
      const family = clusters.families.get(gene.gene_id)
      if (family) familySize.set(family, (familySize.get(family) ?? 0) + 1)
    }
  }

  const showTip = (target: Element, gene: GeneNode) => {
    if (areaRef.current) setTip({ place: placeTip(target, areaRef.current), gene })
    setLit({ geneId: gene.gene_id, family: clusters.families.get(gene.gene_id) ?? null })
  }
  const hideTip = () => setTip(null)

  const open = (gene: GeneNode) => {
    setSelectedGene(gene)
    openDrawer()
  }

  const familyNote = (gene: GeneNode): string | null => {
    const family = clusters.families.get(gene.gene_id)
    const size = family ? familySize.get(family) ?? 0 : 0
    return family && size > 1 ? `Its family, ${family}, has ${size} genes in these clusters, lit up in amber` : null
  }

  const lone = clusters.loneGenes.map(displayName)

  return (
    <section className="px-6 pb-6 pt-3" aria-label="Clusters of neighbouring genes">
      <p className="text-sm text-gray-400">
        {count(clusters.clusterCount, 'cluster')} of neighbouring genes, at most 10 kb apart, in chromosome order.
        Each arrow points the way its gene is read. Hover over a gene to light up its family in every cluster, click it
        to open it.
      </p>

      <div ref={areaRef} className="relative mt-3">
        <div className="overflow-x-auto">
          <svg
            width={width}
            height={height}
            viewBox={`0 0 ${width} ${height}`}
            role="group"
            aria-label="Gene clusters"
            onMouseLeave={() => setLit(null)}
          >
            {rows.map(({ cluster, top, startsGroup }) => {
              const y = top + 16
              const lineEnd = LABEL_WIDTH + (cluster.genes.length - 1) * SLOT + ARROW_WIDTH
              return (
                <g key={`${cluster.taxon}-${cluster.chromosome}-${cluster.start}`}>
                  {startsGroup && <line x1={0} y1={top - GROUP_GAP / 2} x2={width} y2={top - GROUP_GAP / 2} stroke={RULE} />}
                  <text x={8} y={y + 1} fontSize={13} className="fill-gray-100">
                    <title>{cluster.speciesName}</title>
                    {cluster.speciesLabel} <tspan className="fill-gray-400">{chromosomeLabel(cluster.chromosome)}</tspan>
                  </text>
                  <text x={8} y={y + 17} fontSize={11} className="fill-gray-500">
                    {(cluster.start / 1e6).toFixed(2)} Mb, {spanLabel(cluster)}
                    {cluster.reversed ? ', reversed' : ''}
                  </text>
                  <line x1={LABEL_WIDTH} y1={y} x2={lineEnd} y2={y} stroke={BACKBONE} strokeWidth={2} />
                  {cluster.genes.map((gene, index) => {
                    const x = LABEL_WIDTH + index * SLOT
                    const unnamed = isUnnamed(gene)
                    const family = clusters.families.get(gene.gene_id)
                    const isLit =
                      lit !== null && (lit.geneId === gene.gene_id || (lit.family !== null && family === lit.family))
                    const color = isLit ? AMBER : BLUE
                    const selected = selectedGene?.gene_id === gene.gene_id
                    return (
                      <g
                        key={gene.gene_id}
                        tabIndex={0}
                        role="button"
                        aria-label={`${displayName(gene)}, ${cluster.speciesName}`}
                        className="cursor-pointer outline-none"
                        onMouseEnter={(e) => showTip(e.currentTarget, gene)}
                        onFocus={(e) => showTip(e.currentTarget, gene)}
                        onMouseLeave={hideTip}
                        onBlur={hideTip}
                        onClick={() => open(gene)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' || e.key === ' ') {
                            e.preventDefault()
                            open(gene)
                          }
                        }}
                      >
                        <rect x={x - 6} y={y - 11} width={ARROW_WIDTH + 12} height={36} fill="transparent" />
                        <path
                          d={arrowPath(x, y, direction(gene, cluster.reversed))}
                          fill={unnamed ? 'none' : color}
                          stroke={selected ? SELECTED : unnamed ? color : 'none'}
                          strokeWidth={1.5}
                        />
                        <text
                          x={x + ARROW_WIDTH / 2}
                          y={y + 22}
                          textAnchor="middle"
                          fontSize={11}
                          className={`${isLit ? 'fill-amber-300' : unnamed ? 'fill-gray-500' : 'fill-gray-300'}${unnamed ? ' italic' : ''}`}
                        >
                          {unnamed ? 'unnamed' : shorten(gene.name, 9)}
                        </text>
                      </g>
                    )
                  })}
                </g>
              )
            })}
          </svg>
        </div>

        {tip && (
          <TipBox place={tip.place}>
            <GeneTipBody gene={tip.gene} note={familyNote(tip.gene)} />
          </TipBox>
        )}
      </div>

      {lone.length > 0 && (
        <p className="mt-3 text-xs text-gray-400">
          {count(lone.length, 'gene')} with no neighbour in the answer: {lone.slice(0, MAX_LONE_NAMES).join(', ')}
          {lone.length > MAX_LONE_NAMES && `, and ${lone.length - MAX_LONE_NAMES} more`}. The network view shows them.
        </p>
      )}

      <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1 text-xs text-gray-400">
        <LegendItem mark={<path d="M1 3H9L13 7L9 11H1Z" fill={BLUE} />}>Gene found by the search, pointing the way it is read</LegendItem>
        <LegendItem mark={<path d="M1.5 3.5H9L12.5 7L9 10.5H1.5Z" fill="none" stroke={BLUE} strokeWidth={1.5} />}>
          Unnamed gene
        </LegendItem>
        <LegendItem mark={<path d="M1 3H9L13 7L9 11H1Z" fill={AMBER} />}>The family of the gene under the pointer</LegendItem>
      </div>
    </section>
  )
}
