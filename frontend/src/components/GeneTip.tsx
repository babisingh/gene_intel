/**
 * GeneTipBody: what a tooltip says about one gene in the family grid
 * (FamilyGrid) and the gene clusters (GeneClusters): its name, species and
 * ID, protein length and exons, and where it sits. `note` adds a line of the
 * view's own, such as why the grid placed an unnamed gene in a family.
 * placeTip and TipBox place the tooltip over the view, and the small text
 * helpers here serve both views' labels too.
 */

import type { ReactNode } from 'react'
import type { GeneNode } from '../types'
import { geneValuesBasis } from '../utils/geneValues'

export function count(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`
}

export function shorten(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text
}

export function displayName(gene: GeneNode): string {
  return gene.name && gene.name !== gene.gene_id ? gene.name : 'Unnamed gene'
}

const STRANDS = { '+': 'forward strand', '-': 'reverse strand' } as const

export function GeneTipBody({ gene, note }: { gene: GeneNode; note?: string | null }) {
  // cds_length leaves out the stop codon, so it is three times the protein's
  // length when it describes one transcript; a sum over transcripts is not.
  const facts = [
    gene.cds_length && gene.canonical_source ? `${Math.round(gene.cds_length / 3)} amino acids` : null,
    gene.cds_length && !gene.canonical_source ? `CDS ${gene.cds_length.toLocaleString('en-US')} bp` : null,
    gene.exon_count ? count(gene.exon_count, 'exon') : null,
  ].filter(Boolean)
  const basis = geneValuesBasis(gene)
  const strand = gene.strand ? `, ${STRANDS[gene.strand]}` : ''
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
      {gene.chromosome && (
        <div className="text-gray-300">
          Chromosome {gene.chromosome}: {gene.start.toLocaleString('en-US')} to {gene.end.toLocaleString('en-US')}
          {strand}
        </div>
      )}
      {note && <div className="mt-1 text-blue-300">{note}</div>}
      <div className="mt-1 text-gray-600">Click to open the gene</div>
    </>
  )
}

/** Where a tooltip goes in its view: centred on the gene, above it, or below it near the top of the screen. */
export interface TipPlace {
  left: number
  top: number
  below: boolean
}

const TIP_HALF_WIDTH = 136 // half of w-64, plus a margin
const ROOM_ABOVE = 220 // about the height of the tallest tooltip

export function placeTip(target: Element, area: HTMLElement): TipPlace {
  const box = target.getBoundingClientRect()
  const frame = area.getBoundingClientRect()
  const centre = box.left + box.width / 2 - frame.left
  const left = Math.min(Math.max(centre, TIP_HALF_WIDTH), frame.width - TIP_HALF_WIDTH)
  const below = box.top < ROOM_ABOVE
  return { left, top: below ? box.bottom - frame.top + 8 : box.top - frame.top - 8, below }
}

export function TipBox({ place, children }: { place: TipPlace; children: ReactNode }) {
  return (
    <div
      className={`pointer-events-none absolute z-20 w-64 -translate-x-1/2 ${place.below ? '' : '-translate-y-full'} rounded-lg border border-gray-700 bg-gray-900 p-3 text-xs shadow-xl`}
      style={{ left: place.left, top: place.top }}
    >
      {children}
    </div>
  )
}
