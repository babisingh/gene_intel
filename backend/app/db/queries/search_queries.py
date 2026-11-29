"""
Executes Agent A-generated Cypher queries against Neo4j.
Results are normalised into GeneNode-compatible dicts.
"""

from typing import List, Optional
import logging

logger = logging.getLogger(__name__)

# Taxon ID → species name cache (avoids repeated lookups)
_species_name_cache: dict[str, str] = {}


def _get_species_name(session, taxon_id: str) -> str:
    if taxon_id in _species_name_cache:
        return _species_name_cache[taxon_id]
    result = session.run(
        "MATCH (s:Species {taxon_id: $tid}) RETURN s.name AS name",
        tid=taxon_id,
    )
    record = result.single()
    name = record["name"] if record else taxon_id
    _species_name_cache[taxon_id] = name
    return name


def execute_search_cypher(
    session,
    cypher: str,
    species_name_lookup: Optional[dict] = None,
) -> List[dict]:
    """
    Execute validated Cypher and return list of gene result dicts.

    Expected Cypher return shape (as specified in Agent A prompt):
        RETURN g as gene, collect(DISTINCT d.domain_id) as domains, g.species_taxon as species
    """
    results = []
    try:
        records = session.run(cypher)
        for record in records:
            gene = dict(record.get("gene", record.get("g", {})))
            domains = list(record.get("domains", []))
            taxon = record.get("species", gene.get("species_taxon", ""))

            species_name = ""
            if species_name_lookup:
                species_name = species_name_lookup.get(str(taxon), str(taxon))
            else:
                species_name = _get_species_name(session, str(taxon))

            gene["domains"] = domains
            gene["species_name"] = species_name
            gene.setdefault("species_taxon", str(taxon))
            results.append(gene)
    except Exception as exc:
        logger.error("Cypher execution error: %s | Query: %s", exc, cypher)
        raise

    return results


def relationship_type_exists(session, rel_type: str) -> bool:
    """
    True if the database lists rel_type among its relationship types.

    Used after a search finds no genes: a query that needs HAS_DOMAIN cannot
    match anything while no domain annotations are loaded.
    """
    records = session.run(
        "CALL db.relationshipTypes() YIELD relationshipType RETURN relationshipType"
    )
    return any(record["relationshipType"] == rel_type for record in records)


def graph_build_id(session) -> str | None:
    """
    An ID for the graph build the database serves: the database's own ID and
    creation time. Each graphdb/ image build imports a new database, so a
    rebuilt graph has a new ID, while a restart of the same image keeps it.
    api/search.py keeps the example buttons' answers for one build only.
    """
    records = list(session.run("CALL db.info() YIELD id, creationDate RETURN id, creationDate"))
    if not records or not records[0]["id"]:
        return None
    return f"{records[0]['id']} {records[0]['creationDate']}"


def domain_names(session, domain_ids) -> dict | None:
    """
    {domain_id: description} for the Domain nodes with these IDs, such as
    {"Pfam:PF00051": "Kringle domain"}, for Agent C's prompts; an ID with no
    Domain node is left out. One query, served by the domain_id constraint's
    index; none for no IDs.

    Returns None when the query fails: the names make an explanation more
    accurate, and a search or gene detail stands without them.

    Search results carry domain IDs only, and Agent C guessed what they
    were: on 2026-11-29 it called Pfam:PF00016 (the RuBisCO large chain
    catalytic domain) and Pfam:PF00051 (Kringle) "likely chlorophyll-binding".
    """
    ids = sorted(set(domain_ids))
    if not ids:
        return {}
    try:
        records = session.run(
            "MATCH (d:Domain) WHERE d.domain_id IN $ids "
            "RETURN d.domain_id AS domain_id, d.description AS description",
            ids=ids,
        )
        return {record["domain_id"]: record["description"] for record in records}
    except Exception as exc:
        logger.warning("Domain name lookup failed, explaining without names: %s", exc)
        return None


def build_edges_from_results(session, gene_ids: List[str]) -> List[dict]:
    """
    Given a list of gene_ids returned by a search, fetch CO_LOCATED_WITH
    edges between them to populate the graph view.
    """
    if len(gene_ids) < 2:
        return []

    result = session.run(
        """
        MATCH (a:Gene)-[r:CO_LOCATED_WITH]-(b:Gene)
        WHERE a.gene_id IN $ids AND b.gene_id IN $ids
        RETURN a.gene_id AS source, b.gene_id AS target, r.distance_bp AS distance_bp
        LIMIT 1000
        """,
        ids=gene_ids,
    )

    seen = set()
    edges = []
    for rec in result:
        key = tuple(sorted([rec["source"], rec["target"]]))
        if key not in seen:
            seen.add(key)
            edges.append({
                "source": rec["source"],
                "target": rec["target"],
                "type": "CO_LOCATED_WITH",
                "distance_bp": rec["distance_bp"],
            })
    return edges
