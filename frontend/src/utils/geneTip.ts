/**
 * geneTip: the helpers of the gene tooltips (components/GeneTip.tsx) that
 * are not components. placeTip works out where a tooltip goes over its view,
 * and the small text helpers serve the tooltip and the labels of both views,
 * the family grid and the gene clusters. They are kept out of GeneTip.tsx
 * because React's fast refresh can only update a file in place when it
 * exports nothing but components.
 */

import type { GeneNode } from '../types'

export function count(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`
}

export function shorten(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text
}

export function displayName(gene: GeneNode): string {
  return gene.name && gene.name !== gene.gene_id ? gene.name : 'Unnamed gene'
}

/** Where a tooltip goes in its view: centred on the gene, above it, or below it near the top of the screen. */
export interface TipPlace {
  left: number
  top: number
  below: boolean
}

const TIP_HALF_WIDTH = 136 // half of TipBox's w-64, plus a margin
const ROOM_ABOVE = 220 // about the height of the tallest tooltip

export function placeTip(target: Element, area: HTMLElement): TipPlace {
  const box = target.getBoundingClientRect()
  const frame = area.getBoundingClientRect()
  const centre = box.left + box.width / 2 - frame.left
  const left = Math.min(Math.max(centre, TIP_HALF_WIDTH), frame.width - TIP_HALF_WIDTH)
  const below = box.top < ROOM_ABOVE
  return { left, top: below ? box.bottom - frame.top + 8 : box.top - frame.top - 8, below }
}
