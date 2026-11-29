"""
The example buttons' questions, the query each one runs, and their kept answers.

Every click on an example button used to ask Claude twice, once to write the
query (Agent A) and once to explain the genes (Agent C): each click cost
credit, and the same button could come back with other genes or none, as the
buttons did before the queries below were checked. Now:

  - A button's question runs its stored query below instead of asking Agent A.
    Each one is the query Agent A wrote for its button in the live run of
    2026-11-29, 08:04 to 08:09 UTC, which returned exactly the genes that
    frontend/src/components/SearchBar/DiscoveryChips.tsx lists for it.
  - api/search.py keeps each button's answer, explanation included, per
    persona, until the web app restarts (every deploy restarts it) or the
    graph is rebuilt. So the first click on a button in a persona asks
    Claude once, for the explanation, and later clicks ask it nothing and
    show the same answer.

The questions must stay identical to DiscoveryChips.tsx, character for
character: tests/test_example_queries.py checks that they do.

Connected to:
  - graph_workflow.py: agent_a_node runs stored_query() when it has one
  - api/search.py: keeps and serves the answers (kept_answers)
  - db/queries/search_queries.py: graph_build_id() tells one graph build from the next
"""

from __future__ import annotations

from typing import Any

# Question (as the button sends it) to the query it runs, in the buttons' order.
EXAMPLE_QUERIES: dict[str, str] = {
    "Find genes with the glucagon peptide hormone domain (Pfam PF00123) in all species": (
        "MATCH (g:Gene)-[:HAS_DOMAIN]->(d:Domain)\n"
        "WHERE d.domain_id = 'Pfam:PF00123'\n"
        "OPTIONAL MATCH (g)-[:HAS_DOMAIN]->(d2:Domain)\n"
        "RETURN g as gene, collect(DISTINCT d2.domain_id) as domains, g.species_taxon as species\n"
        "LIMIT 300"
    ),
    "Find insulin/IGF/relaxin family genes (Pfam PF00049) in all species": (
        "MATCH (g:Gene)-[:HAS_DOMAIN]->(d:Domain)\n"
        "WHERE d.domain_id = 'Pfam:PF00049'\n"
        "OPTIONAL MATCH (g)-[:HAS_DOMAIN]->(d2:Domain)\n"
        "RETURN g as gene, collect(DISTINCT d2.domain_id) as domains, g.species_taxon as species\n"
        "LIMIT 300"
    ),
    "Compare tyrosine kinase genes (Pfam PF07714) between human and chimpanzee": (
        "MATCH (g:Gene)-[:HAS_DOMAIN]->(d:Domain)\n"
        "WHERE d.domain_id = 'Pfam:PF07714' AND g.species_taxon IN ['9606', '9598']\n"
        "OPTIONAL MATCH (g)-[:HAS_DOMAIN]->(d2:Domain)\n"
        "RETURN g as gene, collect(DISTINCT d2.domain_id) as domains, g.species_taxon as species\n"
        "LIMIT 300"
    ),
    "Find G protein-coupled receptor genes (Pfam PF00001) in human": (
        "MATCH (g:Gene)-[:HAS_DOMAIN]->(d:Domain)\n"
        "WHERE g.species_taxon = '9606' AND d.domain_id = 'Pfam:PF00001'\n"
        "RETURN g as gene, collect(DISTINCT d.domain_id) as domains, g.species_taxon as species\n"
        "LIMIT 300"
    ),
    "Show uncharacterized human genes, named like C9orf72 or CXorf38, that carry known protein domains": (
        "MATCH (g:Gene)-[:HAS_DOMAIN]->(d:Domain)\n"
        "WHERE g.species_taxon = '9606'\n"
        "  AND g.name =~ '(?i)C[0-9XY]+orf[0-9]+'\n"
        "  AND g.name =~ '(?i).*(uncharacterized|hypothetical|LOC[0-9]+|orf[0-9]+).*'\n"
        "RETURN g as gene, collect(DISTINCT d.domain_id) as domains, g.species_taxon as species\n"
        "LIMIT 300"
    ),
    "Find E. coli penicillin-binding proteins (Pfam PF00905) and Mur ligases (Pfam PF08245), "
    "cell wall enzymes that human cells lack": (
        "MATCH (g:Gene)-[:HAS_DOMAIN]->(d:Domain)\n"
        "WHERE g.species_taxon = '511145'\n"
        "  AND d.domain_id IN ['Pfam:PF00905', 'Pfam:PF08245']\n"
        "OPTIONAL MATCH (g)-[:HAS_DOMAIN]->(d2:Domain)\n"
        "RETURN g as gene, collect(DISTINCT d2.domain_id) as domains, g.species_taxon as species\n"
        "LIMIT 300"
    ),
    "Find homeobox genes (Pfam PF00046) in human, mouse, zebrafish and fruit fly "
    "that have another homeobox gene as a neighbour": (
        "MATCH (g:Gene)-[:HAS_DOMAIN]->(d:Domain)\n"
        "WHERE d.domain_id = 'Pfam:PF00046'\n"
        "AND g.species_taxon IN ['9606', '10090', '7955', '7227']\n"
        "MATCH (g)-[r:CO_LOCATED_WITH]-(n:Gene)-[:HAS_DOMAIN]->(d2:Domain)\n"
        "WHERE d2.domain_id = 'Pfam:PF00046'\n"
        "OPTIONAL MATCH (g)-[:HAS_DOMAIN]->(d3:Domain)\n"
        "RETURN g as gene, collect(DISTINCT d3.domain_id) as domains, g.species_taxon as species\n"
        "LIMIT 300"
    ),
    "Compare light-harvesting chlorophyll a/b binding genes (Pfam PF00504) between green alga, moss and rice": (
        "MATCH (g:Gene)-[:HAS_DOMAIN]->(d:Domain)\n"
        "WHERE d.domain_id = 'Pfam:PF00504'\n"
        "  AND g.species_taxon IN ['3055', '3218', '4530']\n"
        "OPTIONAL MATCH (g)-[:HAS_DOMAIN]->(d2:Domain)\n"
        "RETURN g as gene, collect(DISTINCT d2.domain_id) as domains, g.species_taxon as species\n"
        "LIMIT 300"
    ),
    "Show genes with more than 80 exons in all species": (
        "MATCH (g:Gene)\n"
        "WHERE g.exon_count > 80\n"
        "OPTIONAL MATCH (g)-[:HAS_DOMAIN]->(d:Domain)\n"
        "RETURN g as gene, collect(DISTINCT d.domain_id) as domains, g.species_taxon as species\n"
        "LIMIT 300"
    ),
    "Find human basic helix-loop-helix transcription factor genes (Pfam PF00010) "
    "whose UTRs are longer than their coding sequence": (
        "MATCH (g:Gene)-[:HAS_DOMAIN]->(d:Domain)\n"
        "WHERE g.species_taxon = '9606'\n"
        "  AND d.domain_id = 'Pfam:PF00010'\n"
        "  AND g.utr_cds_ratio > 1.0\n"
        "RETURN g as gene, collect(DISTINCT d.domain_id) as domains, g.species_taxon as species\n"
        "LIMIT 300"
    ),
    "Show compact E. coli ribosomal protein genes under 500 bp (names starting with rpl, rpm or rps)": (
        "MATCH (g:Gene)\n"
        "WHERE g.species_taxon = '511145'\n"
        "  AND g.length < 500\n"
        "  AND g.name =~ '(?i)^(rpl|rpm|rps).*'\n"
        "OPTIONAL MATCH (g)-[:HAS_DOMAIN]->(d:Domain)\n"
        "RETURN g as gene, collect(DISTINCT d.domain_id) as domains, g.species_taxon as species\n"
        "LIMIT 300"
    ),
    "Find Xenopus tropicalis genes that carry a neurotransmitter-gated ion channel domain (Pfam PF02931) "
    "and have more than 8 exons": (
        "MATCH (g:Gene)-[:HAS_DOMAIN]->(d:Domain)\n"
        "WHERE g.species_taxon = '8364'\n"
        "  AND d.domain_id = 'Pfam:PF02931'\n"
        "  AND g.exon_count > 8\n"
        "OPTIONAL MATCH (g)-[:HAS_DOMAIN]->(d2:Domain)\n"
        "RETURN g as gene, collect(DISTINCT d2.domain_id) as domains, g.species_taxon as species\n"
        "LIMIT 300"
    ),
}

# Personas whose answers are kept: the three the app offers. A request with
# any other persona is answered as before and not kept.
KEPT_PERSONAS = frozenset({"business", "student", "researcher"})


def stored_query(question: str, species_filter: list | None = None) -> str | None:
    """
    The stored query for an example button's question, or None for any other
    question. A species filter is not part of a stored query, so a filtered
    search goes to Agent A as before.
    """
    if species_filter:
        return None
    return EXAMPLE_QUERIES.get(question.strip())


def example_number(question: str) -> int:
    """The button's place in the list, from 1, for the log."""
    return list(EXAMPLE_QUERIES).index(question.strip()) + 1


class KeptAnswers:
    """
    The example buttons' answers, per question and persona, for one graph
    build. The answers of an earlier build are dropped as soon as an answer
    for a new build is kept, so a rebuilt graph never shows an old answer.
    """

    def __init__(self) -> None:
        self._build: str | None = None
        self._answers: dict[tuple[str, str], Any] = {}

    def get(self, question: str, persona: str, build: str | None) -> Any:
        if build is None or build != self._build:
            return None
        return self._answers.get((question.strip(), persona))

    def keep(self, question: str, persona: str, build: str | None, answer: Any) -> None:
        if build is None or persona not in KEPT_PERSONAS:
            return
        if build != self._build:
            self._build, self._answers = build, {}
        self._answers[(question.strip(), persona)] = answer

    def clear(self) -> None:
        self._build, self._answers = None, {}


kept_answers = KeptAnswers()
