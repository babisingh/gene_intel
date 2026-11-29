"""
Tests for cypher_validator.py
"""

import pytest

from app.agents.cypher_validator import (
    quote_integer_literals,
    undirect_neighbour_links,
    validate_cypher,
)


# ── Valid queries ────────────────────────────────────────────────────────────

def test_valid_simple_query():
    cypher = """
    MATCH (g:Gene)
    WHERE g.biotype = 'protein_coding'
    RETURN g as gene, collect(DISTINCT d.domain_id) as domains, g.species_taxon as species
    LIMIT 300
    """
    result = validate_cypher(cypher)
    assert result["valid"] is True


def test_valid_query_with_domain_match():
    cypher = """
    MATCH (g:Gene)-[:HAS_DOMAIN]->(d:Domain)
    WHERE d.domain_id = 'Pfam:PF00069'
    RETURN g as gene, collect(DISTINCT d.domain_id) as domains, g.species_taxon as species
    LIMIT 300
    """
    result = validate_cypher(cypher)
    assert result["valid"] is True


# ── Missing clauses ──────────────────────────────────────────────────────────

def test_missing_return_fails():
    cypher = "MATCH (g:Gene) WHERE g.biotype = 'protein_coding' LIMIT 300"
    result = validate_cypher(cypher)
    assert result["valid"] is False
    assert "RETURN" in result["error"]


def test_missing_limit_fails():
    cypher = "MATCH (g:Gene) RETURN g"
    result = validate_cypher(cypher)
    assert result["valid"] is False
    assert "LIMIT" in result["error"]


# ── Destructive operations ────────────────────────────────────────────────────

def test_delete_blocked():
    cypher = "MATCH (g:Gene) DELETE g"
    result = validate_cypher(cypher)
    assert result["valid"] is False


def test_drop_blocked():
    cypher = "DROP INDEX gene_name"
    result = validate_cypher(cypher)
    assert result["valid"] is False


def test_create_blocked():
    cypher = "CREATE (g:Gene {gene_id: 'fake'}) RETURN g LIMIT 1"
    result = validate_cypher(cypher)
    assert result["valid"] is False


def test_merge_blocked():
    cypher = "MERGE (g:Gene {gene_id: 'fake'}) RETURN g LIMIT 1"
    result = validate_cypher(cypher)
    assert result["valid"] is False


# ── Label whitelist ───────────────────────────────────────────────────────────

def test_unknown_label_fails():
    cypher = """
    MATCH (g:Gene)-[:HAS_DOMAIN]->(p:Protein)
    RETURN g, p LIMIT 10
    """
    result = validate_cypher(cypher)
    assert result["valid"] is False
    assert "Protein" in result["error"]


# ── Property whitelist ────────────────────────────────────────────────────────

def test_unknown_property_fails():
    cypher = """
    MATCH (g:Gene)
    WHERE g.sequence_length > 1000
    RETURN g LIMIT 10
    """
    result = validate_cypher(cypher)
    assert result["valid"] is False
    assert "sequence_length" in result["error"]


def test_allowed_properties_pass():
    cypher = """
    MATCH (g:Gene)
    WHERE g.cds_length > 500 AND g.exon_count > 5
    RETURN g as gene, [] as domains, g.species_taxon as species
    LIMIT 100
    """
    result = validate_cypher(cypher)
    assert result["valid"] is True


# ── Taxon IDs are strings in the graph ───────────────────────────────────────
# Gene.species_taxon and Species.taxon_id hold strings such as '9606', and an
# integer literal never equals them in Neo4j, so the validator quotes it.

# The query Claude wrote for "human genes with the longest coding sequence" on
# 2026-11-27 (Railway logs, 13:23 UTC), without the markdown fence around it.
REPRODUCTION_BEFORE = (
    "MATCH (g:Gene)\n"
    "WHERE g.species_taxon = 9606 AND g.biotype = 'protein_coding' AND g.cds_length IS NOT NULL\n"
    "RETURN g as gene, collect(DISTINCT null) as domains, g.species_taxon as species\n"
    "ORDER BY g.cds_length DESC\n"
    "LIMIT 300"
)
REPRODUCTION_AFTER = (
    "MATCH (g:Gene)\n"
    "WHERE g.species_taxon = '9606' AND g.biotype = 'protein_coding' AND g.cds_length IS NOT NULL\n"
    "RETURN g as gene, collect(DISTINCT null) as domains, g.species_taxon as species\n"
    "ORDER BY g.cds_length DESC\n"
    "LIMIT 300"
)


def test_reproduction_query_comes_back_with_a_quoted_taxon_id():
    result = validate_cypher(REPRODUCTION_BEFORE)
    assert result == {"valid": True, "error": None, "cypher": REPRODUCTION_AFTER}


def test_query_without_integer_taxon_ids_comes_back_unchanged():
    cypher = (
        "MATCH (g:Gene) WHERE g.species_taxon IN ['9606', '10090'] "
        "RETURN g as gene, [] as domains, g.species_taxon as species LIMIT 300"
    )
    assert validate_cypher(cypher) == {"valid": True, "error": None, "cypher": cypher}


@pytest.mark.parametrize("before, after", [
    ("WHERE g.species_taxon = 9606", "WHERE g.species_taxon = '9606'"),
    ("WHERE g.species_taxon=9606", "WHERE g.species_taxon='9606'"),
    ("WHERE g.species_taxon <> 9606", "WHERE g.species_taxon <> '9606'"),
    ("WHERE 9606 = g.species_taxon", "WHERE '9606' = g.species_taxon"),
    ("WHERE g.species_taxon IN [9606, 10090]", "WHERE g.species_taxon IN ['9606', '10090']"),
    ("WHERE g.species_taxon in [9606,'10090', 7955]",
     "WHERE g.species_taxon in ['9606','10090', '7955']"),
    ("WHERE g.species_taxon IN [\n  9606,\n  10090\n]",
     "WHERE g.species_taxon IN [\n  '9606',\n  '10090'\n]"),
    ("WHERE g1.species_taxon = 9606 AND g2.species_taxon = 7955",
     "WHERE g1.species_taxon = '9606' AND g2.species_taxon = '7955'"),
    ("WHERE s.taxon_id = 9606", "WHERE s.taxon_id = '9606'"),
    ("MATCH (s:Species {taxon_id: 9606})-[:HAS_GENE]->(g:Gene)",
     "MATCH (s:Species {taxon_id: '9606'})-[:HAS_GENE]->(g:Gene)"),
    ("MATCH (g:Gene {biotype: 'protein_coding', species_taxon: 9606})",
     "MATCH (g:Gene {biotype: 'protein_coding', species_taxon: '9606'})"),
])
def test_integer_taxon_ids_are_quoted(before, after):
    assert quote_integer_literals(before) == after


@pytest.mark.parametrize("cypher", [
    "WHERE g.species_taxon = '9606'",
    'WHERE g.species_taxon = "9606"',
    "WHERE g.species_taxon IN ['9606', '10090']",
    "WHERE toInteger(g.species_taxon) = 9606",              # compares numbers already
    "WHERE g.cds_length = 9606 AND g.exon_count IN [1, 2]",  # not taxon IDs
    "WHERE g.species_taxon_note = 9606",                     # a different property
    "WHERE g.name = 'g.species_taxon = 9606'",               # inside a string literal
    "WHERE g.species_taxon IN [toString(9606)]",             # a computed list
])
def test_other_literals_are_left_alone(cypher):
    assert quote_integer_literals(cypher) == cypher


def test_apostrophe_in_a_comment_does_not_hide_the_comparison():
    cypher = "// human's genes\nMATCH (g:Gene) WHERE g.species_taxon = 9606 RETURN g LIMIT 1"
    assert quote_integer_literals(cypher) == (
        "// human's genes\nMATCH (g:Gene) WHERE g.species_taxon = '9606' RETURN g LIMIT 1"
    )


# Gene.chromosome is a string too ('17', 'X', 'MT'), so g.chromosome = 17
# matched nothing until 2026-11-29.
@pytest.mark.parametrize("before, after", [
    ("WHERE g.chromosome = 17", "WHERE g.chromosome = '17'"),
    ("WHERE g.chromosome <> 1 AND g.species_taxon = 9606",
     "WHERE g.chromosome <> '1' AND g.species_taxon = '9606'"),
    ("WHERE g.chromosome IN [1, 2, 'X']", "WHERE g.chromosome IN ['1', '2', 'X']"),
    ("MATCH (g:Gene {chromosome: 17, species_taxon: 9606})",
     "MATCH (g:Gene {chromosome: '17', species_taxon: '9606'})"),
])
def test_integer_chromosomes_are_quoted(before, after):
    assert quote_integer_literals(before) == after


@pytest.mark.parametrize("cypher", [
    "WHERE g.chromosome = 'X'",
    "WHERE g.start > 17 AND g.chromosome = '17'",   # positions are integers
    "WHERE toInteger(g.chromosome) > 17",           # compares numbers already
])
def test_chromosome_strings_and_positions_are_left_alone(cypher):
    assert quote_integer_literals(cypher) == cypher


def test_a_query_on_canonical_transcripts_passes():
    """Regression, 2026-11-29: is_canonical was missing from the validator's own
    copy of the transcript properties, so this query was rejected."""
    cypher = (
        "MATCH (g:Gene)-[:HAS_TRANSCRIPT]->(t:Transcript)\n"
        "WHERE t.is_canonical = true AND t.cds_length > 3000 AND g.species_taxon = '9606'\n"
        "OPTIONAL MATCH (g)-[:HAS_DOMAIN]->(d:Domain)\n"
        "RETURN g as gene, collect(DISTINCT d.domain_id) as domains, g.species_taxon as species\n"
        "LIMIT 300"
    )
    assert validate_cypher(cypher) == {"valid": True, "error": None, "cypher": cypher}


def test_quoted_query_is_still_checked():
    result = validate_cypher("MATCH (g:Gene) WHERE g.species_taxon = 9606 DELETE g")
    assert result["valid"] is False
    assert "DELETE" in result["error"]
    assert result["cypher"] == "MATCH (g:Gene) WHERE g.species_taxon = '9606' DELETE g"


# ── Filters on an OPTIONAL MATCH ─────────────────────────────────────────────
# On 2026-11-29 the example searches for Xenopus genes and for human genes next
# to a transcription factor put their filters on an OPTIONAL MATCH, which
# removes no rows, and each returned the first 300 human genes in the graph.

XENOPUS_QUERY_2026_11_29 = """
MATCH (g:Gene)-[:HAS_TRANSCRIPT]->(t:Transcript)
OPTIONAL MATCH (g)-[:HAS_DOMAIN]->(d:Domain)
WHERE g.species_taxon = '8364'
  AND t.exon_count > 8
  AND d.domain_id = 'Pfam:PF02931'
RETURN g as gene, collect(DISTINCT d.domain_id) as domains, g.species_taxon as species
LIMIT 300
"""

ARABIDOPSIS_QUERY_2026_11_29 = """
MATCH (g:Gene)-[r:CO_LOCATED_WITH]-(neighbor:Gene)
OPTIONAL MATCH (neighbor)-[:HAS_DOMAIN]->(d:Domain)
WHERE g.species_taxon = '3702'
  AND g.utr_cds_ratio > 1.0
  AND (d.domain_id IN ['Pfam:PF00096', 'Pfam:PF00447', 'Pfam:PF00010'] OR neighbor.name =~ '(?i).*(transcription factor|TF).*')
RETURN g as gene, collect(DISTINCT d.domain_id) as domains, g.species_taxon as species
LIMIT 300
"""

RETURN_GENES = "RETURN g as gene, collect(DISTINCT d.domain_id) as domains, g.species_taxon as species LIMIT 300"


@pytest.mark.parametrize("cypher", [
    XENOPUS_QUERY_2026_11_29,
    ARABIDOPSIS_QUERY_2026_11_29,
    # A property map on it filters nothing either
    "MATCH (g:Gene) WHERE g.species_taxon = '8364' "
    "OPTIONAL MATCH (g)-[:HAS_DOMAIN]->(d:Domain {domain_id: 'Pfam:PF02931'}) " + RETURN_GENES,
    # The WITH in CO_LOCATED_WITH does not end the OPTIONAL MATCH
    "MATCH (g:Gene)-[:HAS_DOMAIN]->(d:Domain) "
    "optional match (g)-[r:CO_LOCATED_WITH]-(n:Gene) where r.distance_bp < 2000 " + RETURN_GENES,
])
def test_a_filter_on_an_optional_match_is_rejected(cypher):
    result = validate_cypher(cypher)
    assert result["valid"] is False
    assert result["error"].startswith("A WHERE or {property: value} on an OPTIONAL MATCH removes no genes")


@pytest.mark.parametrize("cypher", [
    # The shape Agent A's Rule 1 asks for
    "MATCH (g:Gene) WHERE g.species_taxon = '8364' AND g.exon_count > 8 "
    "OPTIONAL MATCH (g)-[:HAS_DOMAIN]->(d:Domain) " + RETURN_GENES,
    # A WHERE after a WITH filters rows
    "MATCH (g:Gene) WHERE g.species_taxon = '4932' "
    "OPTIONAL MATCH (g)-[:HAS_DOMAIN]->(d:Domain) WITH g, d WHERE d IS NULL " + RETURN_GENES,
    # The keywords inside a string are not clauses
    "MATCH (g:Gene) WHERE g.name <> 'OPTIONAL MATCH (x) WHERE {' "
    "OPTIONAL MATCH (g)-[:HAS_DOMAIN]->(d:Domain) " + RETURN_GENES,
])
def test_an_optional_match_without_a_filter_passes(cypher):
    assert validate_cypher(cypher) == {"valid": True, "error": None, "cypher": cypher}


# ── Neighbour links have no direction ────────────────────────────────────────
# Each pair of neighbouring genes has one CO_LOCATED_WITH relationship, pointing
# from the gene that starts first. On 2026-11-29 the example search for homeobox
# genes next to another homeobox gene matched it with an arrow and returned 140
# of the 199 genes.

HOX_QUERY_2026_11_29 = """
MATCH (g:Gene)-[:HAS_DOMAIN]->(d:Domain)
WHERE d.domain_id = 'Pfam:PF00046' AND g.species_taxon IN ['9606', '10090', '7955', '7227']
MATCH (g)-[r:CO_LOCATED_WITH]->(n:Gene)-[:HAS_DOMAIN]->(d2:Domain)
WHERE d2.domain_id = 'Pfam:PF00046'
OPTIONAL MATCH (g)-[:HAS_DOMAIN]->(d3:Domain)
RETURN g as gene, collect(DISTINCT d3.domain_id) as domains, g.species_taxon as species
LIMIT 300
"""


def test_the_hox_query_comes_back_without_the_arrow():
    undirected = HOX_QUERY_2026_11_29.replace(
        "(g)-[r:CO_LOCATED_WITH]->(n:Gene)", "(g)-[r:CO_LOCATED_WITH]-(n:Gene)"
    )
    assert undirected != HOX_QUERY_2026_11_29
    assert validate_cypher(HOX_QUERY_2026_11_29) == {"valid": True, "error": None, "cypher": undirected}


@pytest.mark.parametrize("before, after", [
    ("MATCH (g:Gene)-[r:CO_LOCATED_WITH]->(n:Gene)", "MATCH (g:Gene)-[r:CO_LOCATED_WITH]-(n:Gene)"),
    ("MATCH (g:Gene)<-[r:CO_LOCATED_WITH]-(n:Gene)", "MATCH (g:Gene)-[r:CO_LOCATED_WITH]-(n:Gene)"),
    ("MATCH (g)-[:CO_LOCATED_WITH]->(n)", "MATCH (g)-[:CO_LOCATED_WITH]-(n)"),
    ("MATCH (g)-[:CO_LOCATED_WITH {distance_bp: 500}]->(n)",
     "MATCH (g)-[:CO_LOCATED_WITH {distance_bp: 500}]-(n)"),
    ("MATCH (g)-[:CO_LOCATED_WITH*1..2]->(n)", "MATCH (g)-[:CO_LOCATED_WITH*1..2]-(n)"),
    ("MATCH (a)-[:CO_LOCATED_WITH]->(b)<-[:CO_LOCATED_WITH]-(c)",
     "MATCH (a)-[:CO_LOCATED_WITH]-(b)-[:CO_LOCATED_WITH]-(c)"),
])
def test_arrows_are_dropped_from_neighbour_links(before, after):
    assert undirect_neighbour_links(before) == after


@pytest.mark.parametrize("cypher", [
    "MATCH (g)-[r:CO_LOCATED_WITH]-(n:Gene) WHERE r.distance_bp < 5000",  # no arrow
    "MATCH (g:Gene)-[:HAS_DOMAIN]->(d:Domain)",                            # another relationship
    "MATCH (g)-[:CO_LOCATED_WITH|HAS_DOMAIN]->(x)",                        # may be another type
    "MATCH (g:Gene) WHERE g.name <> '(a)-[:CO_LOCATED_WITH]->(b)'",        # inside a string
    "// (a)-[:CO_LOCATED_WITH]->(b)\nMATCH (g:Gene)",                      # inside a comment
])
def test_other_relationships_keep_their_arrows(cypher):
    assert undirect_neighbour_links(cypher) == cypher
