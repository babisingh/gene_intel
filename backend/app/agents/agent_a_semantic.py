from __future__ import annotations

"""
Agent A: Semantic Architect

Responsibility: Convert natural language queries into valid, efficient Cypher.

Approach (hybrid mode):
  1. Receive user NL query
  2. Build system prompt embedding the full Bio-Dictionary
  3. Call Claude API — Claude generates Cypher using Bio-Dictionary fragments
  4. Pass generated Cypher to cypher_validator.py for whitelist check
  5. If validation passes → execute against Neo4j
  6. If validation fails → ask Claude to revise with error context (max 2 retries)

Connected to:
  - bio_dictionary.py: source of system prompt content and validation whitelist
  - cypher_validator.py: validates Cypher before execution
  - graph_workflow.py: called as a LangGraph node in the search pipeline
  - neo4j_client.py: executes validated Cypher
"""

import re

from anthropic import Anthropic
from app.agents.bio_dictionary import (
    BIO_DICTIONARY,
    GENE_PROPERTY_TYPES,
    LOADED_SPECIES,
    TRANSCRIPT_PROPERTY_TYPES,
)
from app.agents.cypher_validator import validate_cypher
from app.agents.llm_reply import reply_text
from app.config import settings

client = Anthropic(api_key=settings.anthropic_api_key)

SYSTEM_PROMPT = """
You are Agent A of the Gene-Intel Discovery Engine. Your sole job is to convert
natural language genomic queries into valid Neo4j Cypher.

## The Graph Schema
Nodes: :Species, :Gene, :Transcript, :Feature, :Domain
Relationships:
  (:Species)-[:HAS_GENE]->(:Gene)
  (:Gene)-[:HAS_TRANSCRIPT]->(:Transcript)
  (:Transcript)-[:HAS_FEATURE]->(:Feature)
  (:Gene)-[:HAS_DOMAIN]->(:Domain)
  (:Gene)-[:CO_LOCATED_WITH {{distance_bp: Int}}]-(:Gene)

## Valid Gene Properties (with their types)
{gene_props}

## Transcript and Domain Properties
Transcript: {transcript_props}. is_canonical is true for the one transcript
per gene that the gene values below come from.
Domain: domain_id (string), source (string), description (string). domain_id is
the source and the accession, as in 'Pfam:PF00069' or 'InterPro:IPR000719';
source is 'Pfam' or 'InterPro'; description is the domain's name, as in
'Protein kinase domain'. To find domains by what they are rather than by
accession, match the name: WHERE d.description =~ '(?i).*dehydrogenase.*'
CO_LOCATED_WITH: distance_bp (integer). For genes that do not overlap it is the
gap between them in base pairs, at most 10,000. Overlapping genes are linked
too, and for them it is how far the second one starts before the first one ends.

## What the Gene Values Describe
cds_length, exon_count, utr5_length, utr3_length and utr_cds_ratio describe one
transcript per gene, its canonical transcript (canonical_transcript_id), not a
sum over the gene's isoforms. cds_length is in base pairs and excludes the stop
codon, so a protein of N amino acids has a cds_length of about 3 * N. length is
the gene's genomic span, introns included. canonical_source says how the
transcript was chosen: 'Ensembl_canonical' (tagged in the annotation),
'longest_cds' or 'longest_transcript' (no tag, so the longest one).

## Taxon IDs Are Strings
Gene.species_taxon and Species.taxon_id store NCBI taxon IDs as strings, so
always quote a taxon ID: g.species_taxon = '9606'. Neo4j never treats a string
as equal to a number, so an unquoted 9606 matches no genes.
Species in the graph ('taxon ID': common name (scientific name)):
{species_list}

## Neighbour Links Have No Direction
Each pair of neighbouring genes has one CO_LOCATED_WITH relationship, pointing
from the gene that starts first on the chromosome, so a pattern with an arrow
finds only the neighbours on one side. Always match it without an arrow:
MATCH (g)-[r:CO_LOCATED_WITH]-(n:Gene)

## Comparing Species
Gene names are each annotation's own symbols: one gene can be HOXA1 in human,
Hoxa1 in mouse and hoxa1a in zebrafish, and genes of distant species, such as
yeast ADH1 and E. coli adhE, share no name at all. So to find genes conserved
between, shared by or common to species, compare the protein domains they
carry, never their names. Keep each gene whose domain a gene of the other
species also carries:
MATCH (g:Gene)-[:HAS_DOMAIN]->(d:Domain)
WHERE g.species_taxon IN ['4932', '511145']
  AND EXISTS {{ MATCH (d)<-[:HAS_DOMAIN]-(o:Gene)
                WHERE o.species_taxon IN ['4932', '511145'] AND o.species_taxon <> g.species_taxon }}
Compare names, ignoring case with toUpper(), only to follow one named gene
across close relatives such as human, chimpanzee and mouse.

## The Bio-Dictionary (use these fragments as building blocks)
{bio_dict}

## Rules
1. Always RETURN g as gene, collect(DISTINCT d.domain_id) as domains, g.species_taxon as species
   d must be bound before the RETURN: if the query does not already MATCH (g)-[:HAS_DOMAIN]->(d:Domain),
   add OPTIONAL MATCH (g)-[:HAS_DOMAIN]->(d:Domain) just before the RETURN.
   Bind every relationship you filter on, as in MATCH (g)-[r:CO_LOCATED_WITH]-(n:Gene) WHERE r.distance_bp < 5000
2. Always LIMIT results to 300 unless the user specifies otherwise
3. Use only property names from the Valid Gene Properties list above
4. Filter by species with quoted taxon IDs: WHERE g.species_taxon = '9606' for one species, WHERE g.species_taxon IN ['9606', '10090'] for several
5. Prefer MATCH + WHERE over complex sub-queries for readability; an EXISTS check, as in Comparing Species, is fine
6. Output ONLY the Cypher query — no explanation, no markdown, no backticks
7. Put every condition in a MATCH or in the WHERE right after a MATCH, never on an OPTIONAL MATCH:
   an OPTIONAL MATCH keeps the genes it does not match, so a WHERE or {{property: value}} on it filters nothing
8. Each row is one gene, and collect() already lists each gene once. Never compare two genes' IDs
   (as in g.gene_id < n.gene_id) to drop duplicate pairs: that drops genes from the answer
"""


def concept_fragment(entry: dict) -> str:
    """
    A Bio-Dictionary entry's Cypher as the prompt shows it: its MATCH, then its
    WHERE, on one line. Until 2026-11-29 the prompt showed only the WHERE, so a
    concept that needs a MATCH, such as a domain lookup, came without the
    pattern that binds its variables (d, r, g1, n1).
    """
    parts = []
    if entry.get("cypher_match"):
        parts.append(" ".join(entry["cypher_match"].split()))
    if entry.get("cypher_where"):
        parts.append(f"WHERE {' '.join(entry['cypher_where'].split())}")
    return " ".join(parts)


def build_system_prompt() -> str:
    bio_dict_text = "\n".join(
        f"- '{concept}': {concept_fragment(entry)} ({entry['description']})"
        for concept, entry in BIO_DICTIONARY.items()
    )
    gene_props = ", ".join(
        f"{name} ({GENE_PROPERTY_TYPES[name]})" for name in sorted(GENE_PROPERTY_TYPES)
    )
    transcript_props = ", ".join(
        f"{name} ({TRANSCRIPT_PROPERTY_TYPES[name]})" for name in sorted(TRANSCRIPT_PROPERTY_TYPES)
    )
    species_list = "\n".join(
        f"- '{taxon_id}': {common_name} ({scientific_name})"
        for taxon_id, (common_name, scientific_name) in LOADED_SPECIES.items()
    )
    return SYSTEM_PROMPT.format(
        gene_props=gene_props,
        transcript_props=transcript_props,
        species_list=species_list,
        bio_dict=bio_dict_text,
    )


# A markdown code fence, with or without a language tag such as "cypher".
_CODE_FENCE_RE = re.compile(r"```(?:[A-Za-z]*[ \t]*\r?\n)?(.*?)```", re.DOTALL)


def strip_code_fence(text: str) -> str:
    """
    Return the Cypher inside a markdown code fence, or the text unchanged.

    Rule 6 asks for bare Cypher, but Claude sometimes replies with a fenced
    block, and Neo4j rejects the fence as a syntax error.
    """
    match = _CODE_FENCE_RE.search(text)
    return match.group(1).strip() if match else text


def generate_cypher(nl_query: str, retry_context: str = "") -> dict:
    """
    Returns: {"cypher": str, "success": bool, "error": str | None}
    """
    user_message = nl_query
    if retry_context:
        user_message += (
            f"\n\nYour previous query failed: {retry_context}"
            "\nPlease fix it and reply with the corrected query only."
        )

    response = client.messages.create(
        model=settings.agent_llm_model,
        max_tokens=settings.agent_llm_max_tokens,
        system=build_system_prompt(),
        messages=[{"role": "user", "content": user_message}],
    )

    # Raises LLMRefusalError if Claude declined the question; graph_workflow.py
    # turns that into a clear message instead of retrying.
    cypher = strip_code_fence(reply_text(response).strip())

    # Validate before returning. The validator also quotes integer taxon IDs,
    # so the query to run is the one it hands back.
    validation = validate_cypher(cypher)
    cypher = validation["cypher"]
    if not validation["valid"]:
        return {"cypher": cypher, "success": False, "error": validation["error"]}

    return {"cypher": cypher, "success": True, "error": None}


def generate_cypher_with_retry(nl_query: str, max_retries: int = 2, retry_context: str = "") -> dict:
    """
    Wraps generate_cypher with up to max_retries revision attempts.

    retry_context, when given, says why an earlier query failed: graph_workflow
    passes the error when Neo4j rejected the query that this returned before.
    """
    result = generate_cypher(nl_query, retry_context=retry_context)
    for _ in range(max_retries):
        if result["success"]:
            return result
        result = generate_cypher(nl_query, retry_context=result["error"])
    return result  # Return last attempt even if failed — caller handles error
