/**
 * familyGrid: sorts the genes of a search answer into gene families (rows)
 * and species (columns, in the order of the tree of life), for the family
 * grid view (components/FamilyGrid/FamilyGrid.tsx).
 *
 * A family is the genes that share a name. Ensembl gives orthologs the same
 * name in every species, written in each species' style (human GCG, mouse
 * Gcg, frog gcg), so a gene's name in capitals is its family. Three kinds of
 * extra copies join the family of their name without the suffix, when
 * another gene in the answer has that name:
 *   - zebrafish copies named with a or b (gcga, gcgb, lrp1aa)
 *   - zebrafish copies named with .1 or .2 (ttn.1, ttn.2)
 *   - a species' numbered copies, when it has two or more of them (mouse
 *     Ins1 and Ins2, where other species have one INS)
 * An unnamed gene joins the family whose domain signature it shares: at
 * least half of the domains most of the family carry, including one that
 * no other family carries. Domains every gene in the answer has, such as
 * the one the question asked for, do not count.
 *
 * Families of one gene go in one row, "other named genes", and unnamed genes
 * no family matches go in a last row.
 *
 * Free of React, and its only import is a type, so Node can run it as is:
 * frontend/tests/familyGrid.test.ts.
 */

import type { GeneNode } from '../types'

/** A tree of taxon IDs: a leaf is a taxon ID, a node lists its branches. */
export type TaxonTree = string | TaxonTree[]

/** The pruned tree, with each leaf replaced by its column's index. */
export type ColumnTree = number | ColumnTree[]

/** How the 15 loaded species are related (backend: bio_dictionary.LOADED_SPECIES). */
export const TREE_OF_LOADED_SPECIES: TaxonTree = [
  [
    [
      [
        [
          [
            [
              [['9606', '9598'], '10090'], // mammals: human, chimpanzee, mouse
              '9031', // chicken
            ],
            '8364', // western clawed frog
          ],
          '7955', // zebrafish
        ],
        ['7227', '6239'], // fruit fly, roundworm
      ],
      ['4932', '162425'], // yeast, black mould
    ],
    [[['3702', '4530'], '3218'], '3055'], // thale cress, rice, moss, green alga
  ],
  '511145', // E. coli K-12
]

/** Column headings: the backend's common names, shortened to fit a column. */
export const SPECIES_SHORT_NAMES: Record<string, string> = {
  '9606': 'Human',
  '9598': 'Chimp',
  '10090': 'Mouse',
  '9031': 'Chicken',
  '8364': 'Frog',
  '7955': 'Zebrafish',
  '7227': 'Fly',
  '6239': 'Worm',
  '4932': 'Yeast',
  '162425': 'Mould',
  '3702': 'Cress',
  '4530': 'Rice',
  '3218': 'Moss',
  '3055': 'Alga',
  '511145': 'E. coli',
}

export interface SpeciesColumn {
  taxon: string
  label: string
  /** Scientific name, as the genes give it. */
  name: string
}

export interface GridGene {
  gene: GeneNode
  /** For an unnamed gene placed in a family: the shared domain that placed it. */
  placedBy?: string
}

export type RowKind = 'family' | 'other' | 'unnamed'

export interface FamilyRow {
  key: string
  label: string
  kind: RowKind
  /** The row's genes in each column, by column index. */
  cells: GridGene[][]
  geneCount: number
  speciesCount: number
}

export interface FamilyGrid {
  species: SpeciesColumn[]
  tree: ColumnTree
  rows: FamilyRow[]
  /** Rows of kind 'family'. */
  familyCount: number
  /** Share of the answer's genes that are in a family found in two or more species. */
  crossSpeciesShare: number
}

// Names that are only an ID: Ensembl and NCBI placeholders, zebrafish clone
// names, mouse gene models, and the locus tags of the alga, moss, rice and
// thale cress genomes.
const PLACEHOLDER_NAME =
  /^(?:ENS[A-Z]*G\d+|LOC\d+|Gm\d+|Cre\d+\.g\d+|Pp3c\d+_\d+|Os\d+g\d+|AT[1-5CM]G\d+)$|^(?:si|zgc|im|wu|sb):/i

export function isUnnamed(gene: GeneNode): boolean {
  const name = (gene.name ?? '').trim()
  return name === '' || name === gene.gene_id || PLACEHOLDER_NAME.test(name)
}

/** The tree with only the given taxa, and with nodes left with one branch removed. */
export function pruneTree(tree: TaxonTree, keep: Set<string>): TaxonTree | null {
  if (typeof tree === 'string') return keep.has(tree) ? tree : null
  const branches = tree
    .map((branch) => pruneTree(branch, keep))
    .filter((branch): branch is TaxonTree => branch !== null)
  if (branches.length === 0) return null
  return branches.length === 1 ? branches[0] : branches
}

export function leafOrder(tree: TaxonTree): string[] {
  return typeof tree === 'string' ? [tree] : tree.flatMap(leafOrder)
}

function toColumnTree(tree: TaxonTree, column: Map<string, number>): ColumnTree {
  return typeof tree === 'string'
    ? column.get(tree)!
    : tree.map((branch) => toColumnTree(branch, column))
}

/** Each named gene's family key, by gene_id. */
export function familyKeys(named: GeneNode[]): Map<string, string> {
  const names = new Set(named.map((gene) => gene.name.trim().toUpperCase()))

  // How many genes of each species end in each "stem + one digit".
  const numbered = new Map<string, number>()
  for (const gene of named) {
    const match = /^(.*\D)\d$/.exec(gene.name.trim())
    if (match) {
      const id = `${gene.species_taxon}|${match[1].toUpperCase()}`
      numbered.set(id, (numbered.get(id) ?? 0) + 1)
    }
  }

  const keys = new Map<string, string>()
  for (const gene of named) {
    const name = gene.name.trim()
    const upper = name.toUpperCase()
    let key = upper

    if (name === name.toLowerCase()) {
      const dotted = /^(.+)\.\d+$/.exec(name)
      if (dotted && names.has(dotted[1].toUpperCase())) {
        key = dotted[1].toUpperCase()
      } else {
        for (let cut = 1; cut <= 2; cut++) {
          if (!/^[ab]+$/.test(name.slice(-cut))) break
          const stem = upper.slice(0, -cut)
          if (stem.length >= 2 && names.has(stem)) {
            key = stem
            break
          }
        }
      }
    }

    const digit = /^(.*\D)\d$/.exec(name)
    if (key === upper && digit && name !== upper) {
      const stem = digit[1].toUpperCase()
      if (names.has(stem) && (numbered.get(`${gene.species_taxon}|${stem}`) ?? 0) >= 2) key = stem
    }

    keys.set(gene.gene_id, key)
  }
  return keys
}

/** Domains present in at least half of the genes, minus the ones to ignore. */
function signature(genes: GeneNode[], ignore: Set<string>): Set<string> {
  const counts = new Map<string, number>()
  for (const gene of genes) {
    for (const domain of new Set(gene.domains)) counts.set(domain, (counts.get(domain) ?? 0) + 1)
  }
  const result = new Set<string>()
  for (const [domain, count] of counts) {
    if (!ignore.has(domain) && count * 2 >= genes.length) result.add(domain)
  }
  return result
}

/**
 * The family an unnamed gene belongs to, by its domains, and the domain that
 * decided it; null when no family, or more than one, fits as well.
 */
function placeByDomains(
  gene: GeneNode,
  signatures: Map<string, Set<string>>,
  owners: Map<string, number>,
): { key: string; domain: string } | null {
  const domains = new Set(gene.domains)
  let best: { key: string; domain: string; coverage: number } | null = null
  let tied = false

  for (const [key, sig] of signatures) {
    if (sig.size === 0) continue
    const shared = [...sig].filter((domain) => domains.has(domain))
    const unique = shared.filter((domain) => owners.get(domain) === 1)
    const coverage = shared.length / sig.size
    if (unique.length === 0 || coverage < 0.5) continue
    if (best === null || coverage > best.coverage) {
      best = { key, domain: unique.sort()[0], coverage }
      tied = false
    } else if (coverage === best.coverage) {
      tied = true
    }
  }
  return best && !tied ? { key: best.key, domain: best.domain } : null
}

const byName = (a: string, b: string) => a.localeCompare(b, undefined, { numeric: true, sensitivity: 'base' })

/** The answer as a grid of families by species, or null for fewer than two species. */
export function buildFamilyGrid(nodes: GeneNode[]): FamilyGrid | null {
  const present = new Set(nodes.map((gene) => gene.species_taxon))
  if (present.size < 2) return null

  // Columns: the species in the tree, in its order, then any it does not know.
  const known = pruneTree(TREE_OF_LOADED_SPECIES, present)
  const knownOrder = known === null ? [] : leafOrder(known)
  const unknown = [...present].filter((taxon) => !knownOrder.includes(taxon))
  const order = [...knownOrder, ...unknown]
  const taxonTree: TaxonTree = known === null ? unknown : unknown.length ? [known, ...unknown] : known
  const column = new Map(order.map((taxon, index) => [taxon, index]))
  const species = order.map((taxon) => ({
    taxon,
    label: SPECIES_SHORT_NAMES[taxon] ?? taxon,
    name: nodes.find((gene) => gene.species_taxon === taxon)?.species_name || taxon,
  }))

  // Families from names.
  const named = nodes.filter((gene) => !isUnnamed(gene))
  const unnamed = nodes.filter((gene) => isUnnamed(gene))
  const keys = familyKeys(named)
  const members = new Map<string, GridGene[]>()
  for (const gene of named) {
    const key = keys.get(gene.gene_id)!
    members.set(key, [...(members.get(key) ?? []), { gene }])
  }

  // Unnamed genes, placed by domains.
  const everywhere = new Set(nodes.length ? nodes[0].domains : [])
  for (const gene of nodes) {
    const domains = new Set(gene.domains)
    for (const domain of everywhere) if (!domains.has(domain)) everywhere.delete(domain)
  }
  const signatures = new Map(
    [...members].map(([key, genes]) => [key, signature(genes.map((g) => g.gene), everywhere)]),
  )
  const owners = new Map<string, number>()
  for (const sig of signatures.values()) {
    for (const domain of sig) owners.set(domain, (owners.get(domain) ?? 0) + 1)
  }
  const unplaced: GridGene[] = []
  for (const gene of unnamed) {
    const place = placeByDomains(gene, signatures, owners)
    if (place) members.get(place.key)!.push({ gene, placedBy: place.domain })
    else unplaced.push({ gene })
  }

  const toRow = (key: string, label: string, kind: RowKind, genes: GridGene[]): FamilyRow => {
    const cells: GridGene[][] = order.map(() => [])
    for (const entry of genes) cells[column.get(entry.gene.species_taxon)!].push(entry)
    for (const cell of cells) cell.sort((a, b) => byName(a.gene.name, b.gene.name))
    return {
      key,
      label,
      kind,
      cells,
      geneCount: genes.length,
      speciesCount: cells.filter((cell) => cell.length > 0).length,
    }
  }

  const families: FamilyRow[] = []
  const singles: GridGene[] = []
  for (const [key, genes] of members) {
    if (genes.length === 1) {
      singles.push(...genes)
      continue
    }
    // Label: the first gene, in column order, that has the family's own name.
    const own = genes
      .filter((entry) => entry.gene.name.trim().toUpperCase() === key)
      .sort((a, b) => column.get(a.gene.species_taxon)! - column.get(b.gene.species_taxon)!)
    families.push(toRow(key, own.length ? own[0].gene.name.trim() : key, 'family', genes))
  }
  families.sort((a, b) => b.speciesCount - a.speciesCount || byName(a.label, b.label))

  const rows = [...families]
  if (singles.length) rows.push(toRow('other named genes', 'Other named genes', 'other', singles))
  if (unplaced.length) rows.push(toRow('unnamed genes', 'Unnamed genes', 'unnamed', unplaced))

  const shared = families.filter((row) => row.speciesCount >= 2).reduce((sum, row) => sum + row.geneCount, 0)
  return {
    species,
    tree: toColumnTree(taxonTree, column),
    rows,
    familyCount: families.length,
    crossSpeciesShare: nodes.length ? shared / nodes.length : 0,
  }
}

/**
 * Whether to open an answer on its family grid rather than the network: when
 * most of its genes are in families found in several species, and it is not
 * mostly a question about neighbouring genes, which the network shows.
 */
export function prefersFamilyGrid(grid: FamilyGrid | null, nodeCount: number, edgeCount: number): boolean {
  return grid !== null && grid.crossSpeciesShare >= 0.5 && edgeCount * 2 < nodeCount
}
