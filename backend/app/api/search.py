"""
POST /api/search — Main NL query endpoint.

Flow: SearchRequest → Agent A (Cypher) → Neo4j → Agent C (explanation) → SearchResponse

A failed step ends the flow with an error instead of an empty result:
422 if Agent A could not write a query that passes validation or Claude
declined the question, 502 if the Neo4j step failed (the database rejected
the query or could not be reached), 500 with SEARCH_FAILED_MESSAGE for
anything else. The database's and the driver's own text is logged, not sent:
a failed Neo4j step answers with REJECTED_QUERY_MESSAGE or
DATABASE_ERROR_MESSAGE from graph_workflow.py.
"""

import asyncio
import logging
from fastapi import APIRouter, Depends, HTTPException

from app.dependencies import get_neo4j_driver
from app.models.api_models import SearchRequest, SearchResponse, GeneNode, GraphEdge
from app.agents.agent_c_explainer import CUT_OFF_NOTE
from app.agents.example_queries import KEPT_PERSONAS, example_number, kept_answers, stored_query
from app.agents.graph_workflow import EXPLANATION_UNAVAILABLE, run_search
from app.db.queries.search_queries import graph_build_id

logger = logging.getLogger(__name__)
router = APIRouter()

# The 500 answer for a failure the pipeline did not expect. The exception's own
# text can name a host or an address, so it goes to the log, with its
# traceback, and not to the browser.
SEARCH_FAILED_MESSAGE = "The search failed unexpectedly. Try again in a minute."


def _to_gene_node(raw: dict) -> GeneNode:
    return GeneNode(
        gene_id=raw.get("gene_id", ""),
        name=raw.get("name", ""),
        species_taxon=str(raw.get("species_taxon", "")),
        species_name=raw.get("species_name", ""),
        biotype=raw.get("biotype", "unknown"),
        cds_length=raw.get("cds_length"),
        exon_count=raw.get("exon_count"),
        utr_cds_ratio=raw.get("utr_cds_ratio"),
        canonical_transcript_id=raw.get("canonical_transcript_id"),
        canonical_source=raw.get("canonical_source"),
        chromosome=str(raw.get("chromosome", "")),
        start=raw.get("start", 0),
        end=raw.get("end", 0),
        strand=raw.get("strand"),
        domains=raw.get("domains", []),
    )


def current_build(driver) -> str | None:
    """The graph build the database serves, or None if it cannot be read (then nothing is kept)."""
    try:
        with driver.session() as session:
            return graph_build_id(session)
    except Exception as exc:
        logger.warning("Could not read the graph build ID, so example answers are not kept: %s", exc)
        return None


def worth_keeping(response: SearchResponse) -> bool:
    """
    An example answer is kept only when it is whole: genes found and an
    explanation that Agent C wrote to the end. Otherwise the next click tries
    again.
    """
    return (
        response.result_count > 0
        and bool(response.explanation)
        and response.explanation != EXPLANATION_UNAVAILABLE
        and CUT_OFF_NOTE not in response.explanation
    )


@router.post("/search", response_model=SearchResponse)
async def search(
    request: SearchRequest,
    driver=Depends(get_neo4j_driver),
):
    """
    Convert a natural language genomic query into a graph result + explanation.

    An example button's answer is kept per persona for the graph build the
    database serves (example_queries.py), and a kept answer is sent again
    without running the search.
    """
    example = (stored_query(request.query, request.species_filter) is not None
               and request.persona in KEPT_PERSONAS)
    build = await asyncio.to_thread(current_build, driver) if example else None
    if example:
        kept = kept_answers.get(request.query, request.persona, build)
        if kept is not None:
            logger.info("Example question %d: sending its kept answer (%s)",
                        example_number(request.query), request.persona)
            return kept

    try:
        state = await run_search(
            nl_query=request.query,
            persona=request.persona,
            species_filter=request.species_filter,
            limit=request.limit,
            driver=driver,
        )
    except Exception:
        logger.exception("Search pipeline error")
        raise HTTPException(status_code=500, detail=SEARCH_FAILED_MESSAGE)

    if not state.get("success") and state.get("error"):
        status_code = 502 if state.get("failed_step") == "neo4j" else 422
        raise HTTPException(status_code=status_code, detail=state["error"])

    nodes = [_to_gene_node(r) for r in state["raw_results"]]
    edges = [
        GraphEdge(
            source=e["source"],
            target=e["target"],
            type=e["type"],
            distance_bp=e.get("distance_bp"),
        )
        for e in state["edges"]
    ]

    response = SearchResponse(
        query=request.query,
        cypher_used=state.get("cypher") if request.persona == "researcher" else None,
        nodes=nodes,
        edges=edges,
        explanation=state.get("explanation", ""),
        result_count=len(nodes),
    )
    if example and worth_keeping(response):
        kept_answers.keep(request.query, request.persona, build, response)
    return response
