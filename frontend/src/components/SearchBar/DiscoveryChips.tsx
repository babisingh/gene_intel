/**
 * DiscoveryChips — Sample queries rendered as clickable pills above the search bar.
 * Primary onboarding mechanism for new users.
 *
 * The backend runs each question below with the query its checked live run
 * of 2026-11-29 used (backend/app/agents/example_queries.py) instead of
 * asking Claude to write one, and keeps each answer per persona until the
 * next deploy or graph rebuild. A question edited here must be edited there
 * too, character for character; backend/tests/test_example_queries.py
 * checks that they match.
 */

import type { DiscoveryChip } from '../../types'

// Each query was run on the live site on 2026-11-29 and returned the genes in
// its comment, which is what the graph holds for it: every query stays under
// the 300-gene LIMIT, so its answer is complete. Naming the Pfam domain keeps
// Agent A from guessing one. The earlier buttons were declined by Claude, came
// back empty (gene names matched as words, a KEGG source no domain has),
// returned a count instead of genes, or failed when Neo4j rejected the query.
export const DISCOVERY_CHIPS: DiscoveryChip[] = [
  // ── CROSS-SPECIES ──
  {
    // 38 genes in 6 vertebrates
    label: 'Glucagon family across species',
    query: 'Find genes with the glucagon peptide hormone domain (Pfam PF00123) in all species',
    category: 'cross-species',
  },
  {
    // 60 genes in 8 animals, none in plants or fungi
    label: 'Insulin family across animals',
    query: 'Find insulin/IGF/relaxin family genes (Pfam PF00049) in all species',
    category: 'cross-species',
  },
  {
    // 283 genes: human 138, chimpanzee 145
    label: 'Human vs chimp kinases',
    query: 'Compare tyrosine kinase genes (Pfam PF07714) between human and chimpanzee',
    category: 'cross-species',
  },

  // ── DRUG DISCOVERY ──
  {
    // 290 genes
    label: 'Human GPCR drug targets',
    query: 'Find G protein-coupled receptor genes (Pfam PF00001) in human',
    category: 'drug-discovery',
  },
  {
    // 204 to 220 genes, depending on the name pattern Agent A writes
    label: 'Novel target candidates',
    query: 'Show uncharacterized human genes, named like C9orf72 or CXorf38, that carry known protein domains',
    category: 'drug-discovery',
  },
  {
    // 11 genes: 5 penicillin-binding proteins and 6 Mur ligases; no human gene has either domain
    label: 'Antibiotic targets in E. coli',
    query: 'Find E. coli penicillin-binding proteins (Pfam PF00905) and Mur ligases (Pfam PF08245), cell wall enzymes that human cells lack',
    category: 'drug-discovery',
  },

  // ── EVOLUTION ──
  {
    // 199 genes: Hox and Dlx clusters (mouse 70, zebrafish 67, human 50, fly 12)
    label: 'Conserved Hox clusters',
    query: 'Find homeobox genes (Pfam PF00046) in human, mouse, zebrafish and fruit fly that have another homeobox gene as a neighbour',
    category: 'evolution',
  },
  {
    // 132 genes: moss 77, green alga 36, rice 19
    label: 'Photosynthesis across kingdoms',
    query: 'Compare light-harvesting chlorophyll a/b binding genes (Pfam PF00504) between green alga, moss and rice',
    category: 'evolution',
  },
  {
    // 223 genes, most in human (40) and zebrafish (39)
    label: 'Complex splicing champions',
    query: 'Show genes with more than 80 exons in all species',
    category: 'evolution',
  },

  // ── GENE STRUCTURE ──
  {
    // 68 genes, among them MYC, CLOCK, ASCL1 and the HES, HEY and ID genes
    label: 'UTR-heavy regulators',
    query: 'Find human basic helix-loop-helix transcription factor genes (Pfam PF00010) whose UTRs are longer than their coding sequence',
    category: 'structure',
  },
  {
    // 42 of the 54 ribosomal protein genes
    label: 'Bacterial compact genes',
    query: 'Show compact E. coli ribosomal protein genes under 500 bp (names starting with rpl, rpm or rps)',
    category: 'structure',
  },
  {
    // 35 genes: GABA-A, glycine, nicotinic and 5-HT3 receptor subunits
    label: 'Xenopus splicing complexity',
    query: 'Find Xenopus tropicalis genes that carry a neurotransmitter-gated ion channel domain (Pfam PF02931) and have more than 8 exons',
    category: 'structure',
  },
]

const CATEGORY_STYLES: Record<DiscoveryChip['category'], string> = {
  'cross-species': 'bg-purple-900/50 text-purple-300 hover:bg-purple-800/60 border-purple-700',
  'drug-discovery': 'bg-blue-900/50 text-blue-300 hover:bg-blue-800/60 border-blue-700',
  'evolution': 'bg-green-900/50 text-green-300 hover:bg-green-800/60 border-green-700',
  'structure': 'bg-amber-900/50 text-amber-300 hover:bg-amber-800/60 border-amber-700',
}

interface DiscoveryChipsProps {
  onSelect: (query: string) => void
}

export function DiscoveryChips({ onSelect }: DiscoveryChipsProps) {
  return (
    <div className="flex flex-wrap gap-2">
      {DISCOVERY_CHIPS.map((chip) => (
        <button
          key={chip.label}
          onClick={() => onSelect(chip.query)}
          className={`
            px-3 py-1.5 rounded-full text-xs font-medium border transition-colors cursor-pointer
            ${CATEGORY_STYLES[chip.category]}
          `}
          title={chip.query}
        >
          {chip.label}
        </button>
      ))}
    </div>
  )
}
