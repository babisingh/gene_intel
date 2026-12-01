"""
LangGraph StateGraph: Agent A → Neo4j → Agent C

Orchestrates the full search pipeline:
  1. Agent A converts NL query to Cypher
  2. Neo4j executes the Cypher
  3. Agent C generates a persona-aware explanation
  4. Results are assembled into a SearchResponse

If step 1 or 2 fails, the run ends there with success False, error set and
failed_step naming the step, and api/search.py turns that into an error status.
If Claude declines the question in step 1, the run ends the same way, with
DECLINED_MESSAGE as the error.

If Neo4j rejects the query itself (a Neo.ClientError.Statement error, such as
a variable the query never bound), step 1 runs once more with the error, and
step 2 runs the corrected query; if Neo4j rejects that one too, the error is
REJECTED_QUERY_MESSAGE. Other failures, such as an unreachable database, are
not retried, and their error is DATABASE_ERROR_MESSAGE. Neo4j's and the
driver's own text goes to the log only, never into the error.

If step 2 finds no genes, step 3 does not call Claude: the explanation is
NO_RESULTS_MESSAGE, or NO_DOMAINS_MESSAGE when the query needs protein domains
and the database has none loaded.

Connected to:
  - agent_a_semantic.py: NL → Cypher
  - agent_c_explainer.py: results → explanation
  - api/search.py: called from the POST /api/search endpoint
  - db/queries/search_queries.py: Cypher execution + edge building
"""

from typing import TypedDict, Optional, List
from langgraph.graph import StateGraph, END
from neo4j.exceptions import ClientError
import logging
import re

from app.agents.agent_a_semantic import generate_cypher_with_retry
from app.agents.agent_c_explainer import domains_mentioned, explain_results
from app.agents.cypher_validator import validate_cypher
from app.agents.example_queries import example_number, stored_query
from app.agents.llm_reply import LLMRefusalError
from app.db.queries.search_queries import (
    build_edges_from_results,
    domain_names,
    execute_search_cypher,
    relationship_type_exists,
)

logger = logging.getLogger(__name__)

# Shown to the user when Claude declines to turn the question into a query.
DECLINED_MESSAGE = (
    "The AI model declined to answer this question, so nothing was searched. "
    "Try rephrasing it."
)

# Shown instead of an explanation when Agent C fails; api/search.py does not
# keep an example button's answer that has it.
EXPLANATION_UNAVAILABLE = "Results retrieved. Explanation unavailable."

# Shown instead of an explanation when a search finds no genes.
NO_RESULTS_MESSAGE = (
    "No genes matched this search. Try a broader question, or fewer conditions."
)
NO_DOMAINS_MESSAGE = (
    "No genes matched this search. It looks for protein domains, and the "
    "database has no domain annotations loaded yet, so searches by domain "
    "(kinases, proteases, transcription factors and similar) cannot find "
    "anything for now."
)

# The errors a failed Neo4j step ends with. api/search.py sends the error to
# the browser, so it is one of these fixed messages and never the database's
# own text, which goes to the log only: for a connection failure the driver's
# text names the database's host and its private network address (checked
# with the real driver on 2026-11-27), and for a rejected query Neo4j's text
# carries its error code, GQL status and message.
#
# DATABASE_ERROR_MESSAGE: any failure other than Neo4j rejecting the query.
DATABASE_ERROR_MESSAGE = (
    "The gene database could not run this search, so nothing was searched. "
    "Try again in a minute."
)
# REJECTED_QUERY_MESSAGE: Neo4j rejected the query, and Agent A's rewrite too.
REJECTED_QUERY_MESSAGE = (
    "The gene database could not run the search written for this question, so "
    "nothing was searched. Try again, or ask the question another way."
)

# A query that needs domain annotations.
_USES_DOMAINS = re.compile(r"HAS_DOMAIN|:\s*Domain\b")

# How often a query that Neo4j rejected goes back to Agent A. On 2026-11-29
# two of the twelve example buttons failed with a 502 this way ("Variable `d`
# not defined", "Variable `r` not defined") and worked on another run.
MAX_REJECTED_QUERY_RETRIES = 1


def is_rejected_query(exc: Exception) -> bool:
    """True when Neo4j refused the query itself, which a rewrite can fix."""
    code = getattr(exc, "code", None) or ""
    return isinstance(exc, ClientError) and code.startswith("Neo.ClientError.Statement.")


class SearchState(TypedDict):
    # Inputs
    nl_query: str
    persona: str
    species_filter: Optional[List[str]]
    limit: int
    # Intermediate
    cypher: Optional[str]
    cypher_error: Optional[str]
    raw_results: List[dict]
    edges: List[dict]
    # {domain_id: name} for the domains Agent C's prompt mentions; None if not looked up
    domain_names: dict | None
    # Why Neo4j rejected Agent A's last query, for its next try; None before that
    retry_context: str | None
    rejected_queries: int
    # Output
    explanation: str
    success: bool
    error: Optional[str]
    failed_step: Optional[str]  # "agent_a" or "neo4j" if that step failed
    missing_data: Optional[str]  # "domains" if an empty result needed domains the database lacks


def agent_a_node(state: SearchState) -> SearchState:
    """
    Node 1: Generate Cypher from NL query.

    An example button's question runs its stored query (example_queries.py)
    without asking Claude, unless Neo4j has just rejected that query: then
    Agent A gets the error, as for any other query.
    """
    stored = stored_query(state["nl_query"], state.get("species_filter"))
    if stored is not None and not state.get("retry_context"):
        validation = validate_cypher(stored)
        if validation["valid"]:
            logger.info("Example question %d: running its stored query",
                        example_number(state["nl_query"]))
            return {**state, "cypher": validation["cypher"], "cypher_error": None}
        logger.warning("Example question %d: its stored query failed validation (%s); asking Agent A",
                       example_number(state["nl_query"]), validation["error"])

    query = state["nl_query"]

    # Append species filter hint if provided
    if state.get("species_filter"):
        taxon_list = str(state["species_filter"])
        query += f"\nRestrict results to species with taxon_ids: {taxon_list}"

    try:
        result = generate_cypher_with_retry(query, retry_context=state.get("retry_context") or "")
    except LLMRefusalError:
        # Not asked again: the same question would most likely be declined again.
        logger.warning("Agent A: Claude declined the question (stop_reason=refusal)")
        return {
            **state,
            "success": False,
            "error": DECLINED_MESSAGE,
            "failed_step": "agent_a",
        }
    if result["success"]:
        return {**state, "cypher": result["cypher"], "cypher_error": None}
    else:
        return {
            **state,
            "cypher": result["cypher"],
            "cypher_error": result["error"],
            "success": False,
            "error": f"Cypher generation failed: {result['error']}",
            "failed_step": "agent_a",
        }


def neo4j_node(state: SearchState, driver) -> SearchState:
    """Node 2: Execute Cypher against Neo4j."""
    if not state.get("cypher") or state.get("cypher_error"):
        return state  # Skip if Agent A failed

    try:
        with driver.session() as session:
            raw_results = execute_search_cypher(session, state["cypher"])
            gene_ids = [r.get("gene_id") for r in raw_results if r.get("gene_id")]
            edges = build_edges_from_results(session, gene_ids)

            missing_data = None
            if not raw_results and _USES_DOMAINS.search(state["cypher"]):
                if not relationship_type_exists(session, "HAS_DOMAIN"):
                    missing_data = "domains"

            # Names for the domains Agent C's prompt will mention
            names = None
            if raw_results:
                names = domain_names(session, domains_mentioned(raw_results, state["cypher"]))

        return {**state, "raw_results": raw_results, "edges": edges,
                "missing_data": missing_data, "domain_names": names}
    except Exception as exc:
        logger.error("Neo4j execution error: %s", exc)
        rejected = state.get("rejected_queries") or 0
        if is_rejected_query(exc) and rejected < MAX_REJECTED_QUERY_RETRIES:
            logger.warning("Neo4j rejected the query; asking Agent A to fix it")
            message = getattr(exc, "message", None) or str(exc)
            return {
                **state,
                "cypher": None,
                "retry_context": f"Neo4j rejected it with: {message}\nThe query was:\n{state['cypher']}",
                "rejected_queries": rejected + 1,
            }
        return {
            **state,
            "raw_results": [],
            "edges": [],
            "success": False,
            # A fixed message: the exception's text is in the log line above.
            "error": REJECTED_QUERY_MESSAGE if is_rejected_query(exc) else DATABASE_ERROR_MESSAGE,
            "failed_step": "neo4j",
        }


def agent_c_node(state: SearchState) -> SearchState:
    """Node 3: Generate explanation for results."""
    if not state["raw_results"]:
        # Nothing to explain. Asked about an empty result, Claude made up
        # biological reasons for it (2026-11-27), so say plainly what happened.
        if state.get("missing_data") == "domains":
            explanation = NO_DOMAINS_MESSAGE
        else:
            explanation = NO_RESULTS_MESSAGE
        return {**state, "explanation": explanation, "success": True, "error": None}

    try:
        explanation = explain_results(
            nl_query=state["nl_query"],
            cypher_query=state.get("cypher", ""),
            results=state["raw_results"],
            persona=state["persona"],
            domain_names=state.get("domain_names"),
        )
        return {**state, "explanation": explanation, "success": True, "error": None}
    except Exception as exc:
        logger.error("Agent C error: %s", exc)
        return {
            **state,
            "explanation": EXPLANATION_UNAVAILABLE,
            "success": True,
            "error": None,
        }


def continue_unless_failed(next_node: str):
    """
    Edge condition: go on to next_node, or end the run if the step that just
    ran set failed_step. Agent C used to run after a failed step and reset
    success and error, so a failed query reached the API as 0 results.
    """
    def route(state: SearchState) -> str:
        return END if state.get("failed_step") else next_node

    return route


def after_neo4j(state: SearchState) -> str:
    """
    Edge condition after the Neo4j step: end the run if it failed, go back to
    Agent A if Neo4j rejected the query and a retry is left (neo4j_node then
    clears cypher and sets retry_context), else go on to Agent C.
    """
    if state.get("failed_step"):
        return END
    if state.get("cypher") is None and state.get("retry_context"):
        return "agent_a"
    return "agent_c"


def build_workflow(driver):
    """
    Build and return a compiled LangGraph workflow.
    The driver is captured in closure for the neo4j_node.
    """
    def neo4j_with_driver(state):
        return neo4j_node(state, driver)

    graph = StateGraph(SearchState)
    graph.add_node("agent_a", agent_a_node)
    graph.add_node("neo4j", neo4j_with_driver)
    graph.add_node("agent_c", agent_c_node)

    graph.set_entry_point("agent_a")
    graph.add_conditional_edges("agent_a", continue_unless_failed("neo4j"), ["neo4j", END])
    graph.add_conditional_edges("neo4j", after_neo4j, ["agent_a", "agent_c", END])
    graph.add_edge("agent_c", END)

    return graph.compile()


async def run_search(
    nl_query: str,
    persona: str,
    species_filter: Optional[List[str]],
    limit: int,
    driver,
) -> SearchState:
    """
    Entry point for the search API endpoint.
    Returns the final SearchState with results + explanation.
    """
    workflow = build_workflow(driver)

    initial_state: SearchState = {
        "nl_query": nl_query,
        "persona": persona,
        "species_filter": species_filter,
        "limit": limit,
        "cypher": None,
        "cypher_error": None,
        "raw_results": [],
        "edges": [],
        "domain_names": None,
        "retry_context": None,
        "rejected_queries": 0,
        "explanation": "",
        "success": False,
        "error": None,
        "failed_step": None,
        "missing_data": None,
    }

    final_state = await workflow.ainvoke(initial_state)
    return final_state
