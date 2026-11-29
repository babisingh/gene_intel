/**
 * FamilyGrid: an answer drawn as gene families (rows) by species (columns),
 * under the tree that relates the species, one dot per gene. Rings are
 * unnamed genes: blue when a domain only that family shares placed them in
 * it, grey when no family fits. utils/familyGrid.ts builds the grid from
 * every gene in the answer, in the browser, so it needs no request.
 *
 * Clicking a gene opens the Analysis Drawer, as clicking a node in the
 * network view does.
 */

import { useRef, useState } from 'react'
import type { ReactNode } from 'react'
import type { GeneNode } from '../../types'
import type { ColumnTree, FamilyGrid as FamilyGridData, FamilyRow, GridGene } from '../../utils/familyGrid'
import { useSearchStore } from '../../store/searchStore'
import { useUiStore } from '../../store/uiStore'
import { geneValuesBasis } from '../../utils/geneValues'

const LABEL_WIDTH = 184
const COLUMN_WIDTH = 76
const TREE_STEP = 12 // height of one branching level of the tree
const TREE_TOP = 6
const STEM = 8
const MAX_DOTS = 4 // genes a cell draws as dots; more show as a count
const DOT_GAP = 16
const MANY_ROWS = 30 // above this, rows are shorter, and rows with one gene in every species fold

const BLUE = '#60A5FA' // Tailwind blue-400, the app's accent
const GREY = '#9CA3AF' // gray-400
const TREE_LINE = '#4B5563' // gray-600
const RULE = '#1F2937' // gray-800
const EMPTY = '#374151' // gray-700
const SELECTED = '#F9FAFB' // gray-50

interface Segment {
  x1: number
  y1: number
  x2: number
  y2: number
}

type TipContent =
  | { kind: 'gene'; entry: GridGene }
  | { kind: 'many'; entries: GridGene[]; species: string }

function treeHeight(tree: ColumnTree): number {
  return typeof tree === 'number' ? 0 : 1 + Math.max(...tree.map(treeHeight))
}

/** The tree's lines, leaves at `bottom` above their columns, as a cladogram. */
function treeSegments(tree: ColumnTree, xOf: (column: number) => number, bottom: number): Segment[] {
  const segments: Segment[] = []
  const walk = (node: ColumnTree): { x: number; height: number } => {
    if (typeof node === 'number') return { x: xOf(node), height: 0 }
    const branches = node.map(walk)
    const height = 1 + Math.max(...branches.map((branch) => branch.height))
    const y = bottom - height * TREE_STEP
    const first = branches[0].x
    const last = branches[branches.length - 1].x
    segments.push({ x1: first, y1: y, x2: last, y2: y })
    for (const branch of branches) {
      segments.push({ x1: branch.x, y1: y, x2: branch.x, y2: bottom - branch.height * TREE_STEP })
    }
    return { x: (first + last) / 2, height }
  }
  const root = walk(tree)
  const rootY = bottom - root.height * TREE_STEP
  segments.push({ x1: root.x, y1: rootY - STEM, x2: root.x, y2: rootY })
  return segments
}

/** One gene in every species, and none placed by a domain: nothing to see but presence. */
function isUniform(row: FamilyRow): boolean {
  return row.kind === 'family' && row.cells.every((cell) => cell.length === 1 && !cell[0].placedBy)
}

function count(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`
}

function subLabel(row: FamilyRow): string {
  if (row.kind === 'other') return `${count(row.geneCount, 'gene')}, no match by name`
  if (row.kind === 'unnamed') return `${count(row.geneCount, 'gene')}, no family found`
  return `${count(row.geneCount, 'gene')} in ${count(row.speciesCount, 'species', 'species')}`
}

function shorten(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text
}

function displayName(gene: GeneNode): string {
  return gene.name && gene.name !== gene.gene_id ? gene.name : 'Unnamed gene'
}

export function FamilyGrid({ grid }: { grid: FamilyGridData }) {
  const setSelectedGene = useSearchStore((s) => s.setSelectedGene)
  const selectedGene = useSearchStore((s) => s.selectedGene)
  const openDrawer = useUiStore((s) => s.openDrawer)

  const areaRef = useRef<HTMLDivElement>(null)
  const [tip, setTip] = useState<{ left: number; top: number; content: TipContent } | null>(null)
  const [showAll, setShowAll] = useState(false)

  const uniform = grid.rows.filter(isUniform)
  const canFold = grid.rows.length > MANY_ROWS && uniform.length >= 5
  const rows = canFold && !showAll ? grid.rows.filter((row) => !isUniform(row)) : grid.rows
  const rowHeight = rows.length > MANY_ROWS ? 30 : 42

  const columnX = (column: number) => LABEL_WIDTH + column * COLUMN_WIDTH + COLUMN_WIDTH / 2
  const treeBottom = TREE_TOP + STEM + treeHeight(grid.tree) * TREE_STEP
  const labelY = treeBottom + 17
  const gridTop = treeBottom + 28
  const width = LABEL_WIDTH + grid.species.length * COLUMN_WIDTH + 8
  const height = gridTop + rows.length * rowHeight + 4
  const segments = treeSegments(grid.tree, columnX, treeBottom)

  const showTip = (target: Element, content: TipContent) => {
    const area = areaRef.current
    if (!area) return
    const box = target.getBoundingClientRect()
    const frame = area.getBoundingClientRect()
    const half = 136
    const left = Math.min(Math.max(box.left + box.width / 2 - frame.left, half), frame.width - half)
    setTip({ left, top: box.top - frame.top, content })
  }
  const hideTip = () => setTip(null)

  const open = (gene: GeneNode) => {
    setSelectedGene(gene)
    openDrawer()
  }

  const renderCell = (row: FamilyRow, cell: GridGene[], column: number, y: number): ReactNode => {
    const x = columnX(column)
    const species = grid.species[column].name
    if (cell.length === 0) {
      return <circle cx={x} cy={y} r={1.5} fill={EMPTY} />
    }
    if (cell.length > MAX_DOTS) {
      const color = row.kind === 'unnamed' ? GREY : BLUE
      const content: TipContent = { kind: 'many', entries: cell, species }
      return (
        <g
          tabIndex={0}
          role="img"
          aria-label={`${cell.length} genes, ${species}`}
          className="outline-none"
          onMouseEnter={(e) => showTip(e.currentTarget, content)}
          onFocus={(e) => showTip(e.currentTarget, content)}
          onMouseLeave={hideTip}
          onBlur={hideTip}
        >
          <rect x={x - 16} y={y - 9} width={32} height={18} rx={9} fill="none" stroke={color} strokeWidth={1.5} />
          <text x={x} y={y + 4} textAnchor="middle" fontSize={12} fill={color}>
            {cell.length}
          </text>
        </g>
      )
    }
    return cell.map((entry, index) => {
      const cx = x + (index - (cell.length - 1) / 2) * DOT_GAP
      const ring = row.kind === 'unnamed' || entry.placedBy !== undefined
      const color = row.kind === 'unnamed' ? GREY : BLUE
      const selected = selectedGene?.gene_id === entry.gene.gene_id
      const content: TipContent = { kind: 'gene', entry }
      return (
        <g
          key={entry.gene.gene_id}
          tabIndex={0}
          role="button"
          aria-label={`${displayName(entry.gene)}, ${species}`}
          className="cursor-pointer outline-none"
          onMouseEnter={(e) => showTip(e.currentTarget, content)}
          onFocus={(e) => showTip(e.currentTarget, content)}
          onMouseLeave={hideTip}
          onBlur={hideTip}
          onClick={() => open(entry.gene)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault()
              open(entry.gene)
            }
          }}
        >
          <circle cx={cx} cy={y} r={8} fill="transparent" />
          {selected && <circle cx={cx} cy={y} r={8.5} fill="none" stroke={SELECTED} strokeWidth={1.5} />}
          {ring ? (
            <circle cx={cx} cy={y} r={5.5} fill="none" stroke={color} strokeWidth={2} />
          ) : (
            <circle cx={cx} cy={y} r={6} fill={color} />
          )}
        </g>
      )
    })
  }

  return (
    <section className="px-6 pb-6 pt-3" aria-label="Gene families by species">
      <p className="text-sm text-gray-400">
        {count(grid.familyCount, 'family', 'families')} across {count(grid.species.length, 'species', 'species')},
        one dot per gene. Hover over a gene for details, click it to open it.
      </p>
      {canFold && (
        <p className="mt-1 text-sm text-gray-400">
          {showAll ? 'Showing' : 'Hiding'} {count(uniform.length, 'family', 'families')} with one gene in every
          species.{' '}
          <button
            type="button"
            onClick={() => setShowAll(!showAll)}
            className="text-blue-400 underline hover:text-blue-300"
          >
            {showAll ? 'Hide them' : 'Show them'}
          </button>
        </p>
      )}

      <div ref={areaRef} className="relative mt-3">
        <div className="overflow-x-auto">
          <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="group" aria-label="Family grid">
            {segments.map((s, i) => (
              <line key={i} x1={s.x1} y1={s.y1} x2={s.x2} y2={s.y2} stroke={TREE_LINE} strokeWidth={1.5} />
            ))}
            {grid.species.map((species, column) => (
              <text key={species.taxon} x={columnX(column)} y={labelY} textAnchor="middle" fontSize={12} className="fill-gray-400">
                <title>{species.name}</title>
                {species.label}
              </text>
            ))}
            {rows.map((row, index) => {
              const top = gridTop + index * rowHeight
              const middle = top + rowHeight / 2
              const tall = rowHeight > 30
              return (
                <g key={row.key}>
                  <line x1={0} y1={top} x2={width} y2={top} stroke={RULE} />
                  <text
                    x={8}
                    y={tall ? middle - 3 : middle + 4}
                    fontSize={13}
                    className={row.kind === 'family' ? 'fill-gray-100' : 'fill-gray-300 italic'}
                  >
                    <title>{subLabel(row)}</title>
                    {shorten(row.label, 22)}
                  </text>
                  {tall && (
                    <text x={8} y={middle + 12} fontSize={11} className="fill-gray-500">
                      {subLabel(row)}
                    </text>
                  )}
                  {row.cells.map((cell, column) => (
                    <g key={grid.species[column].taxon}>{renderCell(row, cell, column, middle)}</g>
                  ))}
                </g>
              )
            })}
            <line x1={0} y1={height - 4} x2={width} y2={height - 4} stroke={RULE} />
          </svg>
        </div>

        {tip && (
          <div
            className="pointer-events-none absolute z-20 w-64 -translate-x-1/2 -translate-y-full rounded-lg border border-gray-700 bg-gray-900 p-3 text-xs shadow-xl"
            style={{ left: tip.left, top: tip.top - 8 }}
          >
            <TipBody content={tip.content} />
          </div>
        )}
      </div>

      <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1 text-xs text-gray-400">
        <LegendItem mark={<circle cx={7} cy={7} r={5.5} fill={BLUE} />}>Gene found by the search</LegendItem>
        <LegendItem mark={<circle cx={7} cy={7} r={4.5} fill="none" stroke={BLUE} strokeWidth={2} />}>
          Unnamed gene, placed by a domain only that family shares
        </LegendItem>
        <LegendItem mark={<circle cx={7} cy={7} r={4.5} fill="none" stroke={GREY} strokeWidth={2} />}>
          Unnamed gene, no family found
        </LegendItem>
        <LegendItem mark={<circle cx={7} cy={7} r={1.5} fill={EMPTY} />}>None in the answer</LegendItem>
      </div>
    </section>
  )
}

function LegendItem({ mark, children }: { mark: ReactNode; children: ReactNode }) {
  return (
    <span className="flex items-center gap-1.5">
      <svg width={14} height={14} aria-hidden="true">
        {mark}
      </svg>
      {children}
    </span>
  )
}

function TipBody({ content }: { content: TipContent }) {
  if (content.kind === 'many') {
    const names = content.entries.map((entry) => displayName(entry.gene))
    const shown = names.slice(0, 12)
    return (
      <>
        <div className="font-semibold text-white">{content.entries.length} genes</div>
        <div className="text-gray-400">{content.species}</div>
        <div className="mt-1 text-gray-300">
          {shown.join(', ')}
          {names.length > shown.length && `, and ${names.length - shown.length} more`}
        </div>
        <div className="mt-1 text-gray-600">The network view shows each of them</div>
      </>
    )
  }

  const { gene, placedBy } = content.entry
  // cds_length leaves out the stop codon, so it is three times the protein's
  // length when it describes one transcript; a sum over transcripts is not.
  const facts = [
    gene.cds_length && gene.canonical_source ? `${Math.round(gene.cds_length / 3)} amino acids` : null,
    gene.cds_length && !gene.canonical_source ? `CDS ${gene.cds_length.toLocaleString()} bp` : null,
    gene.exon_count ? count(gene.exon_count, 'exon') : null,
  ].filter(Boolean)
  const basis = geneValuesBasis(gene)
  return (
    <>
      <div className="font-semibold text-white">{displayName(gene)}</div>
      <div className="text-gray-400">{gene.species_name}</div>
      <div className="font-mono text-gray-500">{gene.gene_id}</div>
      {facts.length > 0 && (
        <div className="mt-1 text-gray-300">
          {facts.join(', ')}
          {basis && <span className="text-gray-500"> ({basis})</span>}
        </div>
      )}
      {gene.chromosome && <div className="text-gray-300">Chromosome {gene.chromosome}</div>}
      {placedBy && <div className="mt-1 text-blue-300">Placed here by {placedBy}, which only this family shares</div>}
      <div className="mt-1 text-gray-600">Click to open the gene</div>
    </>
  )
}
