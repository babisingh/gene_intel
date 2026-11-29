/**
 * geneClusters: finds the clusters of neighbouring genes in a search answer,
 * for the gene clusters view (components/GeneClusters/GeneClusters.tsx).
 *
 * The graph links two genes with CO_LOCATED_WITH when they are at most
 * 10 kb apart on a chromosome (backend/app/ingestion/neighborhood_builder.py),
 * and an answer carries every such link between its genes. A cluster is the
 * genes those links connect, in chromosome order. A cluster whose genes are
 * mostly on the reverse strand is drawn reversed, so every cluster reads in
 * the direction its genes are read: the human HOXA cluster, on the reverse
 * strand of chromosome 7, then runs HOXA1 to HOXA13 like mouse Hoxa.
 *
 * Clusters that share a gene family, named as in the family grid
 * (familyGrid.familyKeys), form one group: human HOXA with mouse Hoxa and
 * zebrafish hoxaa and hoxab.
 *
 * Free of React; it imports familyGrid.ts with its extension so that Node can
 * run it as is (frontend/tests/geneClusters.test.ts).
 */

import type { GeneNode, GraphEdge } from '../types'
import { SPECIES_SHORT_NAMES, TREE_OF_LOADED_SPECIES, familyKeys, isUnnamed, leafOrder } from './familyGrid.ts'

export interface GeneCluster {
  taxon: string
  /** Short species name, as in the family grid's columns. */
  speciesLabel: string
  /** Scientific name, as the genes give it. */
  speciesName: string
  chromosome: string
  /** First and last base the cluster's genes cover. */
  start: number
  end: number
  /** The genes in the order to draw them: chromosome order, reversed when `reversed`. */
  genes: GeneNode[]
  reversed: boolean
}

export interface GeneClusters {
  /** Clusters that share a gene family, one group each; the largest groups first. */
  groups: GeneCluster[][]
  clusterCount: number
  /** Genes of the answer that are in a cluster. */
  clusteredGenes: number
  /** Genes with no neighbour in the answer. */
  loneGenes: GeneNode[]
  /** Each named gene's family, by gene_id, to light up a family across clusters. */
  families: Map<string, string>
}

const byName = (a: string, b: string) => a.localeCompare(b, undefined, { numeric: true, sensitivity: 'base' })

/** Union-find over keys, with the root found by walking up. */
function makeSets(keys: string[]) {
  const parent = new Map(keys.map((key) => [key, key]))
  const find = (key: string): string => {
    let root = key
    while (parent.get(root) !== root) root = parent.get(root)!
    parent.set(key, root)
    return root
  }
  const join = (a: string, b: string) => {
    const ra = find(a)
    const rb = find(b)
    if (ra !== rb) parent.set(rb, ra)
  }
  return { find, join }
}

/** The answer's clusters of neighbouring genes, or null when no two of its genes are neighbours. */
export function buildGeneClusters(nodes: GeneNode[], edges: GraphEdge[]): GeneClusters | null {
  const byId = new Map(nodes.map((gene) => [gene.gene_id, gene]))
  const genes = makeSets([...byId.keys()])
  for (const edge of edges) {
    const a = byId.get(edge.source)
    const b = byId.get(edge.target)
    if (edge.type !== 'CO_LOCATED_WITH' || !a || !b) continue
    if (a.species_taxon !== b.species_taxon || a.chromosome !== b.chromosome) continue
    genes.join(a.gene_id, b.gene_id)
  }

  const members = new Map<string, GeneNode[]>()
  for (const gene of nodes) {
    const root = genes.find(gene.gene_id)
    members.set(root, [...(members.get(root) ?? []), gene])
  }

  const clusters: GeneCluster[] = []
  const loneGenes: GeneNode[] = []
  for (const group of members.values()) {
    if (group.length < 2) {
      loneGenes.push(...group)
      continue
    }
    const ordered = [...group].sort((a, b) => a.start - b.start || a.end - b.end)
    const reverse = ordered.filter((gene) => gene.strand === '-').length
    const forward = ordered.filter((gene) => gene.strand === '+').length
    const reversed = reverse > forward
    const first = ordered[0]
    clusters.push({
      taxon: first.species_taxon,
      speciesLabel: SPECIES_SHORT_NAMES[first.species_taxon] ?? first.species_name ?? first.species_taxon,
      speciesName: first.species_name || first.species_taxon,
      chromosome: first.chromosome,
      start: Math.min(...ordered.map((gene) => gene.start)),
      end: Math.max(...ordered.map((gene) => gene.end)),
      genes: reversed ? ordered.reverse() : ordered,
      reversed,
    })
  }
  if (clusters.length === 0) return null

  // Group the clusters that share a family.
  const families = familyKeys(nodes.filter((gene) => !isUnnamed(gene)))
  const groups = makeSets(clusters.map((_, index) => String(index)))
  const firstWithFamily = new Map<string, number>()
  clusters.forEach((cluster, index) => {
    for (const gene of cluster.genes) {
      const family = families.get(gene.gene_id)
      if (family === undefined) continue
      const seen = firstWithFamily.get(family)
      if (seen === undefined) firstWithFamily.set(family, index)
      else groups.join(String(seen), String(index))
    }
  })

  const speciesOrder = new Map(leafOrder(TREE_OF_LOADED_SPECIES).map((taxon, index) => [taxon, index]))
  const rank = (taxon: string) => speciesOrder.get(taxon) ?? speciesOrder.size
  const grouped = new Map<string, GeneCluster[]>()
  clusters.forEach((cluster, index) => {
    const root = groups.find(String(index))
    grouped.set(root, [...(grouped.get(root) ?? []), cluster])
  })
  const result = [...grouped.values()].map((group) =>
    group.sort(
      (a, b) =>
        rank(a.taxon) - rank(b.taxon) || byName(a.chromosome, b.chromosome) || a.start - b.start,
    ),
  )
  // Groups found in several species first, the most species and genes first;
  // then each species' own clusters, in the tree's order and along its
  // chromosomes, so that, say, mouse's Rhox clusters on X stay together.
  const speciesIn = (group: GeneCluster[]) => new Set(group.map((cluster) => cluster.taxon)).size
  const genesIn = (group: GeneCluster[]) => group.reduce((sum, cluster) => sum + cluster.genes.length, 0)
  result.sort((a, b) => {
    if (speciesIn(a) > 1 || speciesIn(b) > 1) {
      return speciesIn(b) - speciesIn(a) || genesIn(b) - genesIn(a) || byName(a[0].genes[0].name, b[0].genes[0].name)
    }
    return rank(a[0].taxon) - rank(b[0].taxon) || byName(a[0].chromosome, b[0].chromosome) || a[0].start - b[0].start
  })

  return {
    groups: result,
    clusterCount: clusters.length,
    clusteredGenes: nodes.length - loneGenes.length,
    loneGenes,
    families,
  }
}

/**
 * Whether to open an answer on its gene clusters: when it is mostly about
 * neighbouring genes, as the family grid's rule puts it (prefersFamilyGrid),
 * and most of its genes are in a cluster.
 */
export function prefersGeneClusters(clusters: GeneClusters | null, nodeCount: number, edgeCount: number): boolean {
  return clusters !== null && edgeCount * 2 >= nodeCount && clusters.clusteredGenes * 2 >= nodeCount
}
