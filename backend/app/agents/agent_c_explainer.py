"""
Agent C: Visualizer & Explainer

Responsibility: Take raw Cypher results (a list of matched Gene nodes + their domains
and neighbourhood context) and produce a human-readable explanation tailored to the
user's selected persona.

Persona register:
  - business:    Plain English, market framing, drug-target relevance highlighted
  - student:     Educational tone, biological concepts defined inline
  - researcher:  Full metadata, technical terminology, Cypher query shown, export hint

Connected to:
  - graph_workflow.py: called after Agent A fetches results from Neo4j
  - api/search.py: persona string comes from the request body
  - frontend ExplainerCard.tsx: renders the returned explanation text
"""

import logging
import re
from collections import Counter
from typing import Optional

from anthropic import Anthropic
from app.agents.llm_reply import reply_text
from app.config import settings

logger = logging.getLogger(__name__)

client = Anthropic(api_key=settings.anthropic_api_key)

# How many of a search's genes Agent C's prompt lists with their details, one
# line each. The rest are named, by species, without details.
GENES_IN_PROMPT = 20

# How many of each listed gene's domains the line shows.
DOMAINS_PER_GENE = 5

# A domain ID as the graph stores it, such as Pfam:PF00069 or InterPro:IPR000719.
DOMAIN_ID = re.compile(r"\b(?:Pfam:PF\d{5}|InterPro:IPR\d{6})\b")

# Explanations that reached agent_llm_max_tokens (2048) ran to 720 to 820
# words, and one stopped mid-sentence (2026-11-29), so ask for well under that.
LENGTH_INSTRUCTION = """
    Keep the whole answer under 500 words. Replies stop at a fixed length and a
    longer answer loses its ending, so pick the most telling genes and findings
    rather than covering every one.
"""

# A live explanation (2026-11-29) said PsbR was absent in the green alga
# because the search had not found it (the alga has a PsbR gene), guessed
# what the unlisted genes were, and named domains from their IDs, wrongly:
# Pfam:PF00016 and PF00051 (RuBisCO large chain, Kringle) as "likely
# chlorophyll-binding".
RESULTS_INSTRUCTION = """
    The results hold only what the query matched. A gene or domain missing from
    them is not evidence that a species lacks it: do not say a species lacks
    something because the results do not show it. Every gene the search found
    is named below, the first ones with their details and the rest by name
    only: never call a named gene missing from the results, and say nothing
    about the genes named without details beyond their names and species.
"""
DOMAIN_NAMES_INSTRUCTION = """
    Name each protein domain as this prompt names it, and do not guess what a
    domain is from its ID.
"""

# Ends an explanation that Claude stopped at max_tokens.
CUT_OFF_NOTE = "*This explanation was cut off at the length limit, so its end is missing.*"

PERSONA_INSTRUCTIONS = {
    "business": """
        You are explaining genomic findings to a biotech business professional or investor.
        - Use plain English only — define any scientific term immediately when used
        - Highlight commercial and strategic relevance: drug targets, conserved pathways,
          disease associations, competitive moats, and unmet medical needs
        - Quantify where possible: number of genes found, how many species share the finding,
          known drug approvals in this pathway
        - Avoid raw identifiers (gene IDs, taxon IDs) — always use common names
        - Format: 2–3 short paragraphs. Open with the headline finding.
          Close with a "Business significance:" paragraph.
    """,
    "student": """
        You are explaining genomic findings to a graduate biology student.
        - Use correct scientific terminology, defining each new term in parentheses on first use
        - Connect findings to core concepts the student would know: gene expression, protein
          domains, evolutionary conservation, gene regulation, splicing
        - Use analogies where helpful to clarify complex ideas
        - Format four clearly labelled sections:
          "What we found:" | "Why it's interesting:" | "How it works:" | "What it means:"
    """,
    "researcher": """
        You are explaining genomic findings to an expert bioinformatician or molecular biologist.
        - Use full technical terminology — no simplification needed
        - Include exact gene IDs, taxon IDs, domain accessions (Pfam/InterPro/GO/KEGG),
          chromosomal coordinates, and strand orientation where available
        - Note data quality caveats: transcript support level, annotation completeness,
          domain annotation coverage gaps
        - Format with markdown headings: ## Summary | ## Key Findings | ## Technical Details | ## Caveats
        - When the Cypher query is provided, briefly explain its logic after presenting results
    """,
}


def explain_results(
    nl_query: str,
    cypher_query: str,
    results: list,
    persona: str = "student",
    domain_names: dict | None = None,
) -> str:
    """
    Parameters:
      nl_query:    Original user question in natural language
      cypher_query: The Cypher Agent A generated (shown to researcher persona)
      results:     List of Neo4j result dicts from the search
      persona:     "business" | "student" | "researcher"
      domain_names: {domain_id: name} for domains_mentioned(results, cypher_query),
                   from the graph; None if they were not looked up

    Returns: the explanation in Markdown, ending with CUT_OFF_NOTE when
    Claude's reply was cut off at max_tokens
    """
    persona_instruction = PERSONA_INSTRUCTIONS.get(persona, PERSONA_INSTRUCTIONS["student"])

    # The first genes come with their details and the rest by name only, to
    # keep the prompt small; the species counts cover all of them.
    shown = results[:GENES_IN_PROMPT]

    system = f"""
    You are Agent C of the Gene-Intel Discovery Engine.
    {persona_instruction}
    {LENGTH_INSTRUCTION}
    {RESULTS_INSTRUCTION}
    {DOMAIN_NAMES_INSTRUCTION}
    """

    user_message = (
        f'The user asked: "{nl_query}"\n\n'
        f"The search returned {len(results)} matching genes.\n"
        f"{species_counts(results)}\n\n"
        f"{listing_intro(len(shown), len(results))}\n\n"
        f"{format_results_for_llm(shown)}\n\n"
    )
    if len(results) > len(shown):
        user_message += f"{other_genes_by_name(results[len(shown):])}\n\n"

    mentioned = domains_mentioned(results, cypher_query)
    if domain_names is not None and mentioned:
        user_message += f"{domain_glossary(mentioned, domain_names)}\n\n"

    if persona == "researcher":
        user_message += f"The Cypher query used was:\n{cypher_query}\n\n"

    user_message += "Produce your explanation now."

    response = client.messages.create(
        model=settings.agent_llm_model,
        max_tokens=settings.agent_llm_max_tokens,
        system=system,
        messages=[{"role": "user", "content": user_message}],
    )

    return explanation_text(response)


def explain_single_gene(gene_data: dict, persona: str = "student") -> str:
    """Generate an explanation for a single gene detail view."""
    gene_name = gene_data.get("name", "unknown")
    species_name = gene_data.get("species_name", "unknown species")
    names = gene_data.get("domain_names")
    domains = ", ".join(
        named_domain(d, names) for d in gene_data.get("domains", [])[:10]
    ) or "none annotated"

    persona_instruction = PERSONA_INSTRUCTIONS.get(persona, PERSONA_INSTRUCTIONS["student"])

    system = f"""
    You are Agent C of the Gene-Intel Discovery Engine.
    {persona_instruction}
    Keep the explanation to 2–3 paragraphs.
    {DOMAIN_NAMES_INSTRUCTION}
    """

    user_message = (
        f"Explain this gene to the user:\n\n"
        f"Gene: {gene_name} ({gene_data.get('gene_id', '')})\n"
        f"Species: {species_name} (taxon {gene_data.get('species_taxon', '')})\n"
        f"Biotype: {gene_data.get('biotype', 'unknown')}\n"
        f"Location: chr{gene_data.get('chromosome', '?')}:"
        f"{gene_data.get('start', 0)}–{gene_data.get('end', 0)} "
        f"({gene_data.get('strand', '?')} strand)\n"
        f"{describe_gene_values(gene_data)}"
        f"Domains: {domains}\n"
    )

    response = client.messages.create(
        model=settings.agent_llm_model,
        max_tokens=settings.agent_llm_max_tokens,
        system=system,
        messages=[{"role": "user", "content": user_message}],
    )

    return explanation_text(response)


def format_results_for_llm(results: list) -> str:
    """
    Converts raw Neo4j result dicts to a readable summary for Agent C's context.
    Each result is a dict as execute_search_cypher builds it: the Gene
    properties (gene_id, name, cds_length, exon_count, canonical_source, ...)
    plus domains, species_taxon and species_name.
    """
    lines = []
    summed = False
    for r in results:
        domains = ", ".join(r.get("domains", [])[:DOMAINS_PER_GENE]) or "none"
        label = gene_values_label(r)
        summed = summed or label == SUMMED_LABEL
        cds = f"CDS: {r.get('cds_length')} bp ({label})" if label else "CDS: not available"
        lines.append(
            f"- {r.get('name', 'unnamed')} ({r.get('gene_id')}) | "
            f"Species: {species_label(r)} | "
            f"{cds} | "
            f"Domains: {domains}"
        )
    if summed:
        lines.append(
            f"\nCDS lengths marked '{SUMMED_LABEL}' are totals over a gene's "
            "isoforms, not the length of one coding sequence: do not convert "
            "them into protein lengths."
        )
    return "\n".join(lines)


def species_label(gene: dict) -> str:
    """
    A search result's species as Agent C's prompt names it, such as
    "Homo sapiens (taxon 9606)".

    execute_search_cypher sets species_taxon, and sets species_name to the
    Species node's name, or to the taxon ID when it finds no Species node.
    Until 2026-11-28 the summary read a 'species' key that no result has, so
    Agent C saw "Species taxon None" for every gene and told users that the
    species data was missing.
    """
    taxon = gene.get("species_taxon")
    name = gene.get("species_name")
    if name and taxon and name != str(taxon):
        return f"{name} (taxon {taxon})"
    if taxon:
        return f"taxon {taxon}"
    return name or "not given"


def species_counts(results: list) -> str:
    """
    How all of a search's results split by species, for Agent C's prompt.

    The prompt gives details for the first GENES_IN_PROMPT genes only. Told
    just the total, Agent C guessed about the rest: on 2026-11-29 it said moss
    genes were among the 58 photosynthesis results but outside the first 20,
    when all 58 were green alga or rice.
    """
    n = len(results)
    lines = ["Species of the one result:" if n == 1 else f"Species of all {n} results:"]
    for label, count in Counter(species_label(r) for r in results).most_common():
        name = "species not given" if label == "not given" else label
        lines.append(f"- {name}: {count}")
    lines.append("No other species is among them.")
    return "\n".join(lines)


def listing_intro(shown: int, total: int) -> str:
    """The line before the genes that Agent C's prompt lists."""
    if shown == total:
        return "Here it is:" if total == 1 else f"Here are all {total}:"
    return (
        f"Here are the first {shown} with their details, in the order the query "
        f"returned them. The other {total - shown} are named after them, without details."
    )


def gene_label(gene: dict) -> str:
    """A gene's name, or its ID for a gene the annotation leaves unnamed (name equal to ID)."""
    name = gene.get("name")
    gene_id = gene.get("gene_id")
    if name and name != gene_id:
        return name
    return gene_id or "unnamed gene"


def other_genes_by_name(results: list) -> str:
    """
    The genes that Agent C's prompt lists without details, by species, the
    species with most genes first and the genes in the order the query
    returned them.

    Shown only the first 20 of 35 genes, Agent C said gabra1 and gabra3 were
    missing from the results (2026-11-29); both were among the other 15.
    """
    by_species: dict[str, list[str]] = {}
    for r in results:
        by_species.setdefault(species_label(r), []).append(gene_label(r))
    lines = [f"The other {len(results)}, by species:"]
    for label, names in sorted(by_species.items(), key=lambda item: -len(item[1])):
        species = "species not given" if label == "not given" else label
        lines.append(f"- {species}: {', '.join(names)}")
    return "\n".join(lines)


def domains_mentioned(results: list, cypher_query: str) -> list:
    """
    The domain IDs that Agent C's prompt for these results mentions, in order
    of first appearance: those the query names, then those of the listed
    genes. graph_workflow looks up their names before Agent C runs.
    """
    ids = dict.fromkeys(DOMAIN_ID.findall(cypher_query or ""))
    for r in results[:GENES_IN_PROMPT]:
        ids.update(dict.fromkeys((r.get("domains") or [])[:DOMAINS_PER_GENE]))
    return list(ids)


def domain_glossary(domain_ids: list, names: dict) -> str:
    """The names of these domains, one line each, as the graph's Domain nodes give them."""
    lines = ["Names of the protein domains the search looked for or the genes above carry, "
             "from the graph:"]
    for domain_id in domain_ids:
        if domain_id not in names:
            name = "not in the graph"
        else:
            name = names[domain_id] or "no name in the graph"
        lines.append(f"- {domain_id}: {name}")
    return "\n".join(lines)


def named_domain(domain_id: str, names: dict | None) -> str:
    """A domain ID with its name from the graph, such as "Pfam:PF00051 (Kringle domain)"."""
    name = (names or {}).get(domain_id)
    return f"{domain_id} ({name})" if name else domain_id


def explanation_text(response) -> str:
    """
    The text of an Agent C reply. When Claude stopped at max_tokens it ends
    with CUT_OFF_NOTE, after closing a code block the cut left open, so a cut
    answer cannot pass for a whole one: on 2026-11-29 a search explanation
    stopped mid-sentence and nothing said so.
    """
    text = reply_text(response)
    usage = getattr(response, "usage", None)
    logger.info(
        "Agent C: stop_reason=%s, output_tokens=%s",
        response.stop_reason, getattr(usage, "output_tokens", None),
    )
    if response.stop_reason != "max_tokens":
        return text
    logger.warning(
        "Agent C: explanation cut off at max_tokens=%s", settings.agent_llm_max_tokens
    )
    text = text.rstrip()
    if text.count("```") % 2:
        text += "\n```"
    return f"{text}\n\n{CUT_OFF_NOTE}"


# How feature_extractor.py chose the transcript a gene's values describe.
_SOURCE_TEXT = {
    "Ensembl_canonical": "its canonical transcript, as tagged in the annotation",
    "longest_cds": ("the transcript with the longest coding sequence, because the "
                    "annotation tags no canonical transcript for this gene"),
    "longest_transcript": ("its longest transcript, because the annotation tags no "
                           "canonical transcript and none has a coding sequence"),
}
_SOURCE_LABEL = {
    "Ensembl_canonical": "canonical transcript",
    "longest_cds": "transcript with the longest CDS",
    "longest_transcript": "longest transcript",
}
SUMMED_LABEL = "summed over all transcripts"


def gene_values_label(gene: dict) -> Optional[str]:
    """
    Which transcript a gene's cds_length, exon_count and utr_cds_ratio
    describe, as a short label; None for a gene without transcripts.

    A graph built before canonical_source existed sums every transcript
    instead, so its genes are labelled as sums.
    """
    source = gene.get("canonical_source")
    if source in _SOURCE_LABEL:
        return _SOURCE_LABEL[source]
    return SUMMED_LABEL if gene.get("exon_count") else None


def describe_gene_values(gene: dict) -> str:
    """
    The CDS length, exon count and UTR/CDS ratio lines of Agent C's prompt,
    saying which transcript they describe.

    Sums over all transcripts (graphs built before canonical_source existed)
    are labelled as sums, with a note not to convert them: Claude once turned
    TTN's 577,563 bp sum into a 192,521 amino acid protein.
    """
    cds = gene.get("cds_length") or 0
    exons = gene.get("exon_count") or 0
    ratio = gene.get("utr_cds_ratio")
    ratio_text = "N/A" if ratio is None else ratio
    source = gene.get("canonical_source")

    if source in _SOURCE_TEXT:
        protein = f" (about {cds // 3} amino acids)" if cds else " (no coding sequence)"
        return (
            f"CDS length: {cds} bp{protein}\n"
            f"Exon count: {exons}\n"
            f"UTR/CDS ratio: {ratio_text}\n"
            f"These three values describe transcript {gene.get('canonical_transcript_id')}, "
            f"{_SOURCE_TEXT[source]}.\n"
        )
    if exons:
        return (
            f"CDS length, summed over all of the gene's transcripts: {cds} bp\n"
            f"Exon count, summed over all of the gene's transcripts: {exons}\n"
            f"UTR/CDS ratio of those sums: {ratio_text}\n"
            "These are totals over the gene's isoforms, not the length of one "
            "coding sequence or the exons of one transcript. Do not convert the "
            "CDS total into a protein length.\n"
        )
    return "CDS length and exon count: not available (no transcripts for this gene in the graph)\n"
