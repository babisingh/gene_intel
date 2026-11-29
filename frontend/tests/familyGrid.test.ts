// Tests for src/utils/familyGrid.ts. Run them with `npm test` (Node 22.18 or
// later, which runs TypeScript files as they are).

import { test } from 'node:test'
import assert from 'node:assert/strict'

import {
  TREE_OF_LOADED_SPECIES,
  buildFamilyGrid,
  familyKeys,
  isUnnamed,
  leafOrder,
  prefersFamilyGrid,
  pruneTree,
} from '../src/utils/familyGrid.ts'

const HUMAN = '9606'
const MOUSE = '10090'
const CHICKEN = '9031'
const FROG = '8364'
const ZEBRAFISH = '7955'

let serial = 0
function gene(name: string, taxon: string, domains: string[] = [], geneId?: string) {
  serial += 1
  return {
    gene_id: geneId ?? `G${serial}`,
    name,
    species_taxon: taxon,
    species_name: `species ${taxon}`,
    domains,
  }
}

function rowCells(grid: any, label: string): string[] {
  const row = grid.rows.find((r: any) => r.label === label)
  assert.ok(row, `no row labelled ${label}`)
  return row.cells.map((cell: any[]) => cell.map((entry) => entry.gene.name).join('+'))
}

test('the tree lists all 15 loaded species once', () => {
  const leaves = leafOrder(TREE_OF_LOADED_SPECIES)
  assert.equal(leaves.length, 15)
  assert.equal(new Set(leaves).size, 15)
})

test('pruning keeps the branching order and drops nodes left with one branch', () => {
  const tree = pruneTree(TREE_OF_LOADED_SPECIES, new Set([ZEBRAFISH, HUMAN, CHICKEN, MOUSE]))
  assert.deepEqual(tree, [[[HUMAN, MOUSE], CHICKEN], ZEBRAFISH])
  assert.deepEqual(pruneTree(TREE_OF_LOADED_SPECIES, new Set([HUMAN, '7227'])), [HUMAN, '7227'])
  assert.equal(pruneTree(TREE_OF_LOADED_SPECIES, new Set(['1'])), null)
})

test('an answer from one species has no grid', () => {
  assert.equal(buildFamilyGrid([gene('GCG', HUMAN), gene('GIP', HUMAN)]), null)
})

test('columns follow the tree, whatever order the genes come in', () => {
  const grid = buildFamilyGrid([
    gene('gcga', ZEBRAFISH),
    gene('GCG', CHICKEN),
    gene('Gcg', MOUSE),
    gene('GCG', HUMAN),
  ])!
  assert.deepEqual(grid.species.map((s) => s.label), ['Human', 'Mouse', 'Chicken', 'Zebrafish'])
  assert.deepEqual(grid.tree, [[[0, 1], 2], 3])
})

test('orthologs share a row, with zebrafish a and b copies in it', () => {
  const grid = buildFamilyGrid([
    gene('GCG', HUMAN),
    gene('Gcg', MOUSE),
    gene('gcg', FROG),
    gene('gcga', ZEBRAFISH),
    gene('gcgb', ZEBRAFISH),
  ])!
  assert.deepEqual(rowCells(grid, 'GCG'), ['GCG', 'Gcg', 'gcg', 'gcga+gcgb'])
  assert.equal(grid.rows.length, 1)
})

test('extra copies join the family of their name without the suffix', () => {
  const keys = familyKeys([
    gene('LRP1', HUMAN, [], 'h1'),
    gene('LRP1B', HUMAN, [], 'h2'),
    gene('TTN', HUMAN, [], 'h3'),
    gene('INS', HUMAN, [], 'h4'),
    gene('lrp1aa', ZEBRAFISH, [], 'z1'),
    gene('lrp1ab', ZEBRAFISH, [], 'z2'),
    gene('lrp1bb', ZEBRAFISH, [], 'z3'),
    gene('ttn.1', ZEBRAFISH, [], 'z4'),
    gene('ttn.2', ZEBRAFISH, [], 'z5'),
    gene('Ins1', MOUSE, [], 'm1'),
    gene('Ins2', MOUSE, [], 'm2'),
  ] as any)
  assert.equal(keys.get('z1'), 'LRP1')
  assert.equal(keys.get('z2'), 'LRP1')
  assert.equal(keys.get('z3'), 'LRP1B')
  assert.equal(keys.get('z4'), 'TTN')
  assert.equal(keys.get('z5'), 'TTN')
  assert.equal(keys.get('m1'), 'INS')
  assert.equal(keys.get('m2'), 'INS')
})

test('names that only look like copies keep their own family', () => {
  const keys = familyKeys([
    gene('IGF1', HUMAN, [], 'h1'),
    gene('Igf1', MOUSE, [], 'm1'),
    gene('Igf2', MOUSE, [], 'm2'),
    gene('Nppa', MOUSE, [], 'm3'),
    gene('Nppb', MOUSE, [], 'm4'),
    gene('NPP', HUMAN, [], 'h2'),
    gene('dlx3b', ZEBRAFISH, [], 'z1'),
    gene('INS', HUMAN, [], 'h3'),
    gene('Ins1', MOUSE, [], 'm5'),
  ] as any)
  // No gene is named IGF, and only capitalised names (mouse style) lose a digit.
  assert.equal(keys.get('m1'), 'IGF1')
  assert.equal(keys.get('m2'), 'IGF2')
  // Mouse names keep their a and b: only all-lowercase (zebrafish style) names lose them.
  assert.equal(keys.get('m3'), 'NPPA')
  assert.equal(keys.get('m4'), 'NPPB')
  // No gene in the answer is named DLX3.
  assert.equal(keys.get('z1'), 'DLX3B')
  // One numbered copy is not a set of copies.
  assert.equal(keys.get('m5'), 'INS1')
})

test('an unnamed gene joins the family whose own domain it carries', () => {
  const grid = buildFamilyGrid([
    gene('GCG', HUMAN, ['Pfam:PF00123', 'InterPro:IPR015550']),
    gene('GCG', CHICKEN, ['Pfam:PF00123', 'InterPro:IPR015550']),
    gene('GIP', HUMAN, ['Pfam:PF00123', 'InterPro:IPR039078']),
    gene('GIP', CHICKEN, ['Pfam:PF00123', 'InterPro:IPR039078']),
    gene('ENSGALG00010025482', CHICKEN, ['Pfam:PF00123', 'InterPro:IPR015550'], 'ENSGALG00010025482'),
    // Carries only the domain every gene has, so nothing places it.
    gene('ENSXETG00000039807', FROG, ['Pfam:PF00123'], 'ENSXETG00000039807'),
  ])!
  assert.deepEqual(rowCells(grid, 'GCG'), ['GCG', 'ENSGALG00010025482+GCG', ''])
  const placed = grid.rows.find((r) => r.label === 'GCG')!.cells[1].find((e) => e.placedBy)!
  assert.equal(placed.placedBy, 'InterPro:IPR015550')
  assert.deepEqual(rowCells(grid, 'Unnamed genes'), ['', '', 'ENSXETG00000039807'])
})

test('an unnamed gene whose domain two families share is not placed', () => {
  const vip = ['Pfam:PF00123', 'InterPro:IPR046963', 'InterPro:IPR015523']
  const ghrh = ['Pfam:PF00123', 'InterPro:IPR046963']
  const grid = buildFamilyGrid([
    gene('VIP', HUMAN, vip),
    gene('VIP', MOUSE, vip),
    gene('GHRH', HUMAN, ghrh),
    gene('GHRH', MOUSE, ghrh),
    gene('', MOUSE, ghrh, 'ENSMUSG00000000001'),
  ])!
  assert.deepEqual(rowCells(grid, 'Unnamed genes'), ['', ''])
  assert.equal(grid.rows.find((r) => r.kind === 'unnamed')!.geneCount, 1)
})

test('rows: families by how many species have them, then single genes, then unnamed genes', () => {
  const grid = buildFamilyGrid([
    gene('SCT', HUMAN),
    gene('SCT', CHICKEN),
    gene('GIP', HUMAN),
    gene('Gip', MOUSE),
    gene('GIP', CHICKEN),
    gene('INS-IGF2', HUMAN),
    gene('ENSMUSG00000000002', MOUSE, [], 'ENSMUSG00000000002'),
  ])!
  assert.deepEqual(
    grid.rows.map((r) => [r.kind, r.label, r.speciesCount, r.geneCount]),
    [
      ['family', 'GIP', 3, 3],
      ['family', 'SCT', 2, 2],
      ['other', 'Other named genes', 1, 1],
      ['unnamed', 'Unnamed genes', 1, 1],
    ],
  )
  assert.equal(grid.familyCount, 2)
  assert.equal(grid.crossSpeciesShare, 5 / 7)
})

test('the grid opens first for families across species, the network for neighbour questions', () => {
  const nodes = [gene('GCG', HUMAN), gene('Gcg', MOUSE), gene('GIP', HUMAN), gene('Gip', MOUSE)]
  const grid = buildFamilyGrid(nodes)
  assert.equal(prefersFamilyGrid(grid, nodes.length, 0), true)
  assert.equal(prefersFamilyGrid(grid, nodes.length, 2), false)
  assert.equal(prefersFamilyGrid(null, nodes.length, 0), false)

  const unmatched = [gene('AAA', HUMAN), gene('Bbb', MOUSE), gene('CCC', HUMAN)]
  assert.equal(prefersFamilyGrid(buildFamilyGrid(unmatched), unmatched.length, 0), false)
})

test('names that are only IDs count as unnamed', () => {
  for (const name of ['ENSG00000282218', 'LOC100496712', 'si:ch211-207i1.2', 'zgc:113912', 'Gm11639', 'Cre01.g066917', 'Pp3c10_25360', 'Os02g0764500', 'AT1G01010', '']) {
    assert.equal(isUnnamed(gene(name, HUMAN) as any), true, name)
  }
  for (const name of ['C9orf72', 'Ilp2', 'gcga', 'ttn.1', 'INS-IGF2', 'CabE']) {
    assert.equal(isUnnamed(gene(name, HUMAN) as any), false, name)
  }
  assert.equal(isUnnamed(gene('YBL011W', '4932', [], 'YBL011W') as any), true)
})
