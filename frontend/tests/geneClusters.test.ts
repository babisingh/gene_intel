// Tests for src/utils/geneClusters.ts. Run them with `npm test` (Node 22.18 or
// later, which runs TypeScript files as they are).

import { test } from 'node:test'
import assert from 'node:assert/strict'

import { buildGeneClusters, prefersGeneClusters } from '../src/utils/geneClusters.ts'

const HUMAN = '9606'
const MOUSE = '10090'
const ZEBRAFISH = '7955'
const FLY = '7227'

function gene(name: string, taxon: string, chromosome: string, start: number, strand: '+' | '-') {
  return {
    gene_id: `${taxon}:${name}`,
    name,
    species_taxon: taxon,
    species_name: `species ${taxon}`,
    chromosome,
    start,
    end: start + 1000,
    strand,
    domains: [],
  }
}

function link(a: { gene_id: string }, b: { gene_id: string }) {
  return { source: a.gene_id, target: b.gene_id, type: 'CO_LOCATED_WITH', distance_bp: 5000 }
}

const names = (cluster: any) => cluster.genes.map((g: any) => g.name)

test('an answer with no neighbours has no clusters', () => {
  const nodes = [gene('GCG', HUMAN, '2', 100, '-'), gene('GIP', HUMAN, '17', 100, '-')]
  assert.equal(buildGeneClusters(nodes as any, []), null)
})

test('linked genes form a cluster in chromosome order; the rest are lone genes', () => {
  const a = gene('A', HUMAN, '1', 30_000, '+')
  const b = gene('B', HUMAN, '1', 10_000, '+')
  const c = gene('C', HUMAN, '1', 20_000, '+')
  const lone = gene('D', HUMAN, '5', 1, '+')
  // B-C and C-A chain into one cluster; A-B are 20 kb apart and not linked.
  const result = buildGeneClusters([a, b, c, lone] as any, [link(b, c), link(c, a)] as any)!
  assert.equal(result.clusterCount, 1)
  assert.deepEqual(names(result.groups[0][0]), ['B', 'C', 'A'])
  assert.equal(result.groups[0][0].reversed, false)
  assert.equal(result.groups[0][0].start, 10_000)
  assert.equal(result.groups[0][0].end, 31_000)
  assert.equal(result.clusteredGenes, 3)
  assert.deepEqual(result.loneGenes.map((g) => g.name), ['D'])
})

test('links to genes outside the answer, or across chromosomes, do not join genes', () => {
  const a = gene('A', HUMAN, '1', 100, '+')
  const b = gene('B', HUMAN, '2', 100, '+')
  const outside = { gene_id: 'not in the answer' }
  const result = buildGeneClusters([a, b] as any, [link(a, b), link(a, outside)] as any)
  assert.equal(result, null)
})

test('a cluster mostly on the reverse strand is drawn reversed, so it reads in its genes direction', () => {
  // As the human HOXA cluster: HOXA1 has the lowest coordinate, all on the reverse strand.
  const a1 = gene('HOXA1', HUMAN, '7', 27_092_000, '-')
  const a2 = gene('HOXA2', HUMAN, '7', 27_100_000, '-')
  const a3 = gene('HOXA3', HUMAN, '7', 27_106_000, '-')
  const result = buildGeneClusters([a2, a1, a3] as any, [link(a1, a2), link(a2, a3)] as any)!
  const cluster = result.groups[0][0]
  assert.equal(cluster.reversed, true)
  assert.deepEqual(names(cluster), ['HOXA3', 'HOXA2', 'HOXA1'])
})

test('clusters that share a family form one group, species in tree order, shared groups first', () => {
  const human = [gene('HOXA1', HUMAN, '7', 100, '+'), gene('HOXA2', HUMAN, '7', 5000, '+')]
  const zebrafish = [gene('hoxa1a', ZEBRAFISH, '19', 100, '+'), gene('hoxa2b', ZEBRAFISH, '16', 100, '+'), gene('hoxa9b', ZEBRAFISH, '16', 5000, '+'), gene('evx1', ZEBRAFISH, '19', 5000, '+')]
  const mouse = [gene('Hoxa1', MOUSE, '6', 100, '+'), gene('Hoxa2', MOUSE, '6', 5000, '+')]
  const fly = [gene('lbe', FLY, '3R', 100, '-'), gene('lbl', FLY, '3R', 5000, '-')]
  const mouseOnly = [gene('Rhox2a', MOUSE, 'X', 900, '+'), gene('Rhox3a', MOUSE, 'X', 5000, '+')]
  const result = buildGeneClusters(
    [...fly, ...mouseOnly, ...zebrafish, ...mouse, ...human] as any,
    [
      link(human[0], human[1]),
      link(mouse[0], mouse[1]),
      link(zebrafish[0], zebrafish[3]),
      link(zebrafish[1], zebrafish[2]),
      link(fly[0], fly[1]),
      link(mouseOnly[0], mouseOnly[1]),
    ] as any,
  )!
  assert.equal(result.clusterCount, 6)
  assert.deepEqual(
    result.groups.map((group) => group.map((cluster) => `${cluster.speciesLabel} ${cluster.chromosome}`)),
    [
      // hoxa1a links zebrafish chromosome 19 to the HOXA1 family, hoxa2b chromosome 16 to HOXA2.
      ['Human 7', 'Mouse 6', 'Zebrafish 16', 'Zebrafish 19'],
      // Then each species' own clusters, in the order of the tree.
      ['Mouse X'],
      ['Fly 3R'],
    ],
  )
  assert.equal(result.families.get(`${ZEBRAFISH}:hoxa2b`), 'HOXA2')
})

test('the clusters open first for answers mostly about neighbouring genes', () => {
  const a = gene('A', HUMAN, '1', 100, '+')
  const b = gene('B', HUMAN, '1', 5000, '+')
  const c = gene('C', HUMAN, '2', 100, '+')
  const result = buildGeneClusters([a, b, c] as any, [link(a, b), link(b, a)] as any)
  // Two links for three genes, two of them in a cluster.
  assert.equal(prefersGeneClusters(result, 3, 2), true)
  // One link: the answer is not mostly about neighbours.
  assert.equal(prefersGeneClusters(result, 3, 1), false)
  // Most genes have no neighbour.
  assert.equal(prefersGeneClusters(result, 5, 4), false)
  assert.equal(prefersGeneClusters(null, 3, 2), false)
})
