"""
Tests for the search pipeline: app/agents/graph_workflow.py and POST /api/search.

The Neo4j driver and both agents are mocked, so these tests need no database
and make no Claude calls.

Regression covered: on 2026-11-27 Neo4j rejected a generated query with
Neo.ClientError.Statement.SyntaxError, and the API still answered 200 with
result_count 0, because Agent C ran after the failure and reset success and
error. A failed step must end the run, and the client must get an error.

Also covered: at 19:41 UTC the same day Claude declined a question, and the
API answered 500 "Empty response from LLM (stop_reason=refusal)". A declined
question must end the run at Agent A with a 422 and a message people can act on.

And: at 20:01 UTC a search for structural twins of insulin found no genes,
because its query needed HAS_DOMAIN and the database has no domains, and
Agent C called the empty result "scientifically meaningful rather than a
technical limitation". An empty result must get a plain message, not Claude.

And: until 2026-12-01 a query Neo4j rejected answered 502 with Neo4j's own
text (its error code, GQL status and message). A failed Neo4j step must send
a fixed message only, and keep the database's text in the log.
"""

import logging
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from neo4j.exceptions import Neo4jError, ServiceUnavailable

from app.agents import graph_workflow
from app.agents.llm_reply import LLMRefusalError
from app.api import search as search_api
from app.api.router import router as api_router
from app.db.queries import search_queries
from app.dependencies import get_neo4j_driver

QUERY = "human genes with the longest coding sequence"
CYPHER = (
    "MATCH (g:Gene) WHERE g.species_taxon = '9606' "
    "RETURN g AS gene, [] AS domains, g.species_taxon AS species "
    "ORDER BY gene.cds_length DESC LIMIT 10"
)
# The shape that failed on 2026-11-27: the query inside a markdown code fence,
# which the validator let through and Neo4j rejected at line 1, column 1.
FENCED_CYPHER = f"```cypher\n{CYPHER}\n```"
# A query that needs protein domains, which the live database did not have.
DOMAIN_CYPHER = (
    "MATCH (g:Gene)-[:HAS_DOMAIN]->(d:Domain) WHERE d.name CONTAINS 'kinase' "
    "RETURN g AS gene, collect(DISTINCT d.domain_id) AS domains, "
    "g.species_taxon AS species LIMIT 10"
)
EXPLANATION = "## Summary\nOne human gene matched."
BRCA2_RECORD = {
    "gene": {
        "gene_id": "ENSG00000139618",
        "name": "BRCA2",
        "species_taxon": "9606",
        "biotype": "protein_coding",
        "chromosome": "13",
    },
    "domains": [],
    "species": "9606",
}


def syntax_error() -> Neo4jError:
    """The exception the driver raises when Neo4j rejects a query's syntax.

    Built with the driver's own hydration, as it does for a server failure
    message, so str() has the same shape as in production. The message text
    is abbreviated.
    """
    return Neo4jError._hydrate_neo4j(
        code="Neo.ClientError.Statement.SyntaxError",
        message="Invalid input '```' (line 1, column 1 (offset: 0))",
    )


class FakeSession:
    """Stands in for a neo4j Session: returns canned records, or raises."""

    def __init__(self, records=(), error=None):
        self.records = list(records)
        self.error = error
        self.queries = []
        self.params = []

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def run(self, query, **params):
        self.queries.append(query)
        self.params.append(params)
        if self.error is not None:
            raise self.error
        return list(self.records)


# Names as graphdb/domains/names.tsv.gz gives them
DOMAIN_NAMES = {
    "Pfam:PF09103": "BRCA2, oligonucleotide/oligosaccharide-binding, domain 1",
    "Pfam:PF00051": "Kringle domain",
}
NAMED_CYPHER = (
    "MATCH (g:Gene)-[:HAS_DOMAIN]->(d:Domain) "
    "WHERE g.species_taxon = '9606' AND d.domain_id IN ['Pfam:PF09103', 'Pfam:PF00051'] "
    "RETURN g AS gene, collect(DISTINCT d.domain_id) AS domains, "
    "g.species_taxon AS species LIMIT 10"
)
BRCA2_WITH_DOMAINS = {**BRCA2_RECORD, "domains": ["Pfam:PF09103", "InterPro:IPR015252"]}


class NamingSession(FakeSession):
    """
    Answers the domain name query from DOMAIN_NAMES, or raises names_error,
    and every other query with the canned records.
    """

    def __init__(self, records=(), names_error=None):
        super().__init__(records)
        self.names_error = names_error

    def run(self, query, **params):
        if "d.description" not in query:
            return super().run(query, **params)
        self.queries.append(query)
        self.params.append(params)
        if self.names_error is not None:
            raise self.names_error
        return [{"domain_id": i, "description": DOMAIN_NAMES[i]}
                for i in params["ids"] if i in DOMAIN_NAMES]


def naming_driver(**session_args):
    driver = FakeDriver()
    driver.fake_session = NamingSession(**session_args)
    return driver


class FakeDriver:
    """Stands in for a neo4j Driver; counts the sessions it hands out."""

    def __init__(self, records=(), error=None):
        self.fake_session = FakeSession(records, error)
        self.sessions_opened = 0

    def session(self, **config):
        self.sessions_opened += 1
        return self.fake_session


@pytest.fixture
def agent_a(monkeypatch):
    """Agent A, mocked: returns CYPHER as a validated query unless a test says otherwise."""
    mock = MagicMock(return_value={"cypher": CYPHER, "success": True, "error": None})
    monkeypatch.setattr(graph_workflow, "generate_cypher_with_retry", mock)
    return mock


@pytest.fixture
def agent_c(monkeypatch):
    """Agent C, mocked: returns EXPLANATION."""
    mock = MagicMock(return_value=EXPLANATION)
    monkeypatch.setattr(graph_workflow, "explain_results", mock)
    return mock


@pytest.fixture(autouse=True)
def species_names(monkeypatch):
    """Seed the species-name cache, so FakeSession only sees the search query."""
    monkeypatch.setattr(search_queries, "_species_name_cache", {"9606": "Homo sapiens"})


# A query whose RETURN uses d without binding it, as Claude wrote for the
# kinase button on 2026-11-29
UNBOUND_CYPHER = (
    "MATCH (g:Gene) WHERE g.species_taxon = '9606' "
    "RETURN g as gene, collect(DISTINCT d.domain_id) as domains, "
    "g.species_taxon as species LIMIT 10"
)


def unbound_variable_error() -> Neo4jError:
    """What Neo4j answered to that query, abbreviated."""
    return Neo4jError._hydrate_neo4j(
        code="Neo.ClientError.Statement.SyntaxError",
        message="Variable `d` not defined (line 1, column 79 (offset: 78))",
    )


class RejectsFirstQuerySession(FakeSession):
    """Rejects the first query it gets, and answers later ones with the records."""

    def run(self, query, **params):
        if not self.queries:
            self.queries.append(query)
            self.params.append(params)
            raise unbound_variable_error()
        return super().run(query, **params)


async def run_workflow(driver):
    return await graph_workflow.run_search(
        nl_query=QUERY,
        persona="researcher",
        species_filter=None,
        limit=10,
        driver=driver,
    )


def post_search(driver):
    app = FastAPI()
    app.include_router(api_router)
    app.dependency_overrides[get_neo4j_driver] = lambda: driver
    return TestClient(app).post("/api/search", json={"query": QUERY, "persona": "researcher"})


# ── Workflow ──────────────────────────────────────────────────────────────────


async def test_neo4j_failure_ends_the_run_before_agent_c(agent_a, agent_c):
    agent_a.return_value = {"cypher": FENCED_CYPHER, "success": True, "error": None}

    state = await run_workflow(FakeDriver(error=syntax_error()))

    assert state["success"] is False
    assert state["failed_step"] == "neo4j"
    assert state["error"] == graph_workflow.REJECTED_QUERY_MESSAGE
    assert state["raw_results"] == []
    agent_c.assert_not_called()


async def test_cypher_generation_failure_skips_neo4j_and_agent_c(agent_a, agent_c):
    agent_a.return_value = {
        "cypher": "MATCH (g:Gene) RETURN g AS gene",
        "success": False,
        "error": "Query must contain a LIMIT clause (max 300)",
    }
    driver = FakeDriver()

    state = await run_workflow(driver)

    assert state["success"] is False
    assert state["failed_step"] == "agent_a"
    assert state["error"] == "Cypher generation failed: Query must contain a LIMIT clause (max 300)"
    assert driver.sessions_opened == 0
    agent_c.assert_not_called()


async def test_a_declined_question_ends_the_run_with_a_clear_message(agent_a, agent_c):
    agent_a.side_effect = LLMRefusalError("Claude declined to answer (stop_reason=refusal)")
    driver = FakeDriver()

    state = await run_workflow(driver)

    assert state["success"] is False
    assert state["failed_step"] == "agent_a"
    assert state["error"] == graph_workflow.DECLINED_MESSAGE
    assert driver.sessions_opened == 0
    agent_c.assert_not_called()


async def test_successful_search_runs_agent_c_on_the_results(agent_a, agent_c):
    driver = FakeDriver(records=[BRCA2_RECORD])

    state = await run_workflow(driver)

    assert state["success"] is True
    assert state["error"] is None
    assert state["failed_step"] is None
    assert driver.fake_session.queries == [CYPHER]
    assert [gene["name"] for gene in state["raw_results"]] == ["BRCA2"]
    assert state["explanation"] == EXPLANATION
    agent_c.assert_called_once()
    assert agent_c.call_args.kwargs["results"] == state["raw_results"]


async def test_agent_c_failure_still_returns_the_results(agent_a, agent_c):
    agent_c.side_effect = RuntimeError("Claude API unavailable")

    state = await run_workflow(FakeDriver(records=[BRCA2_RECORD]))

    assert state["success"] is True
    assert state["error"] is None
    assert state["explanation"] == "Results retrieved. Explanation unavailable."
    assert [gene["name"] for gene in state["raw_results"]] == ["BRCA2"]


async def test_an_empty_result_gets_a_plain_message_without_asking_claude(agent_a, agent_c):
    state = await run_workflow(FakeDriver())

    assert state["success"] is True
    assert state["raw_results"] == []
    assert state["missing_data"] is None
    assert state["explanation"] == graph_workflow.NO_RESULTS_MESSAGE
    agent_c.assert_not_called()


async def test_an_empty_domain_search_says_domains_are_not_loaded(agent_a, agent_c, monkeypatch):
    agent_a.return_value = {"cypher": DOMAIN_CYPHER, "success": True, "error": None}
    monkeypatch.setattr(graph_workflow, "relationship_type_exists", lambda session, rel_type: False)

    state = await run_workflow(FakeDriver())

    assert state["missing_data"] == "domains"
    assert state["explanation"] == graph_workflow.NO_DOMAINS_MESSAGE
    agent_c.assert_not_called()


async def test_an_empty_domain_search_with_domains_loaded_gets_the_plain_message(
    agent_a, agent_c, monkeypatch
):
    agent_a.return_value = {"cypher": DOMAIN_CYPHER, "success": True, "error": None}
    monkeypatch.setattr(graph_workflow, "relationship_type_exists", lambda session, rel_type: True)

    state = await run_workflow(FakeDriver())

    assert state["missing_data"] is None
    assert state["explanation"] == graph_workflow.NO_RESULTS_MESSAGE
    agent_c.assert_not_called()


def test_relationship_type_exists_reads_the_database_relationship_types():
    session = FakeSession(
        records=[{"relationshipType": "HAS_GENE"}, {"relationshipType": "CO_LOCATED_WITH"}]
    )

    assert search_queries.relationship_type_exists(session, "CO_LOCATED_WITH") is True
    assert search_queries.relationship_type_exists(session, "HAS_DOMAIN") is False
    assert "db.relationshipTypes()" in session.queries[0]


async def test_agent_c_gets_the_names_of_the_domains_its_prompt_mentions(agent_a, agent_c):
    """
    2026-11-29: given domain IDs only, Agent C called Pfam:PF00016 and
    PF00051 (RuBisCO large chain, Kringle) "likely chlorophyll-binding".
    The names of the domains in the query and the listed genes come from
    the graph, in one query after the search.
    """
    agent_a.return_value = {"cypher": NAMED_CYPHER, "success": True, "error": None}
    driver = naming_driver(records=[BRCA2_WITH_DOMAINS])

    state = await run_workflow(driver)

    assert state["success"] is True
    assert state["explanation"] == EXPLANATION
    assert agent_c.call_args.kwargs["domain_names"] == DOMAIN_NAMES
    session = driver.fake_session
    assert session.queries[0] == NAMED_CYPHER
    assert "MATCH (d:Domain) WHERE d.domain_id IN $ids" in session.queries[-1]
    assert session.params[-1] == {"ids": ["InterPro:IPR015252", "Pfam:PF00051", "Pfam:PF09103"]}


async def test_a_failed_domain_name_lookup_does_not_fail_the_search(agent_a, agent_c, caplog):
    agent_a.return_value = {"cypher": NAMED_CYPHER, "success": True, "error": None}
    driver = naming_driver(records=[BRCA2_WITH_DOMAINS],
                           names_error=ServiceUnavailable("Connection lost"))

    state = await run_workflow(driver)

    assert state["success"] is True
    assert state["failed_step"] is None
    assert state["explanation"] == EXPLANATION
    assert [gene["name"] for gene in state["raw_results"]] == ["BRCA2"]
    assert agent_c.call_args.kwargs["domain_names"] is None
    assert "Domain name lookup failed" in caplog.text


def test_domain_names_asks_once_for_the_distinct_ids():
    session = FakeSession(records=[{"domain_id": "Pfam:PF00051", "description": "Kringle domain"}])

    names = search_queries.domain_names(session, ["Pfam:PF00051", "Pfam:PF99999", "Pfam:PF00051"])

    assert names == {"Pfam:PF00051": "Kringle domain"}
    assert len(session.queries) == 1
    assert session.params[0] == {"ids": ["Pfam:PF00051", "Pfam:PF99999"]}


async def test_a_query_neo4j_rejects_goes_back_to_agent_a_once(agent_a, agent_c):
    """
    2026-11-29: the kinase and UTR-heavy example buttons answered 502,
    because Claude's query used a variable it never bound, and worked on
    another run. Agent A gets one more try, with Neo4j's error and the query.
    """
    agent_a.side_effect = [
        {"cypher": UNBOUND_CYPHER, "success": True, "error": None},
        {"cypher": CYPHER, "success": True, "error": None},
    ]
    driver = FakeDriver()
    driver.fake_session = RejectsFirstQuerySession(records=[BRCA2_RECORD])

    state = await run_workflow(driver)

    assert state["success"] is True
    assert state["failed_step"] is None
    assert state["cypher"] == CYPHER
    assert [gene["name"] for gene in state["raw_results"]] == ["BRCA2"]
    assert driver.fake_session.queries == [UNBOUND_CYPHER, CYPHER]
    assert agent_a.call_count == 2
    assert agent_a.call_args_list[0].kwargs["retry_context"] == ""
    context = agent_a.call_args_list[1].kwargs["retry_context"]
    assert "Variable `d` not defined" in context
    assert UNBOUND_CYPHER in context
    agent_c.assert_called_once()


async def test_a_query_neo4j_rejects_twice_ends_the_run(agent_a, agent_c, caplog):
    with caplog.at_level(logging.ERROR):
        state = await run_workflow(FakeDriver(error=unbound_variable_error()))

    assert state["success"] is False
    assert state["failed_step"] == "neo4j"
    assert state["error"] == graph_workflow.REJECTED_QUERY_MESSAGE
    assert "Variable `d` not defined" in caplog.text  # Neo4j's text, in the log only
    assert agent_a.call_count == 2
    agent_c.assert_not_called()


async def test_an_unreachable_database_is_not_retried(agent_a, agent_c):
    state = await run_workflow(FakeDriver(error=ServiceUnavailable("Couldn't connect to neo4j:7687")))

    assert state["success"] is False
    assert state["failed_step"] == "neo4j"
    assert state["error"] == graph_workflow.DATABASE_ERROR_MESSAGE
    assert agent_a.call_count == 1
    agent_c.assert_not_called()


def test_domain_names_without_ids_asks_nothing():
    session = FakeSession()

    assert search_queries.domain_names(session, []) == {}
    assert session.queries == []


# ── POST /api/search ──────────────────────────────────────────────────────────


def test_search_reports_a_rejected_query_as_502_without_neo4j_s_text(agent_a, agent_c, caplog):
    """Until 2026-12-01 the 502 detail was "Query execution error: " and
    Neo4j's text: its error code, GQL status and message."""
    agent_a.return_value = {"cypher": FENCED_CYPHER, "success": True, "error": None}

    with caplog.at_level(logging.ERROR):
        response = post_search(FakeDriver(error=syntax_error()))

    assert response.status_code == 502, response.json()
    assert response.json() == {"detail": graph_workflow.REJECTED_QUERY_MESSAGE}
    assert "Neo.ClientError" not in response.text
    assert "gql_status" not in response.text
    assert "Neo.ClientError.Statement.SyntaxError" in caplog.text  # kept in the log
    agent_c.assert_not_called()


# The driver's text for a failed connection, in the shape the real driver
# gave on 2026-11-27 (host and address made up here).
CONNECTION_ERROR = (
    "Couldn't connect to neo4j.example.internal:7687 (resolved to ('[fd12:3456::1]:7687',)):\n"
    "Failed to establish connection to ResolvedIPv6Address(('fd12:3456::1', 7687, 0, 0))"
)


def test_search_reports_an_unreachable_database_as_502_without_its_address(agent_a, agent_c, caplog):
    """Until 2026-11-29 the 502 detail was the driver's text, which names the
    database's host and its private address."""
    agent_a.return_value = {"cypher": FENCED_CYPHER, "success": True, "error": None}

    with caplog.at_level(logging.ERROR):
        response = post_search(FakeDriver(error=ServiceUnavailable(CONNECTION_ERROR)))

    assert response.status_code == 502, response.json()
    assert response.json() == {"detail": graph_workflow.DATABASE_ERROR_MESSAGE}
    assert "neo4j.example.internal" not in response.text
    assert "fd12:3456" not in response.text
    assert "neo4j.example.internal" in caplog.text  # kept in the log
    agent_c.assert_not_called()


def login_refused() -> Neo4jError:
    """What the driver raises when Neo4j refuses the app's credentials."""
    return Neo4jError._hydrate_neo4j(
        code="Neo.ClientError.Security.Unauthorized",
        message="The client is unauthorized due to authentication failure.",
    )


def database_unavailable() -> Neo4jError:
    """What the driver raises when the database is not serving queries."""
    return Neo4jError._hydrate_neo4j(
        code="Neo.TransientError.General.DatabaseUnavailable",
        message="Database 'neo4j' is unavailable.",
    )


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(login_refused(), id="login refused"),
        pytest.param(database_unavailable(), id="database unavailable"),
    ],
)
def test_other_neo4j_failures_answer_502_with_the_fixed_message_only(error, agent_a, agent_c, caplog):
    with caplog.at_level(logging.ERROR):
        response = post_search(FakeDriver(error=error))

    assert response.status_code == 502, response.json()
    assert response.json() == {"detail": graph_workflow.DATABASE_ERROR_MESSAGE}
    assert error.code in caplog.text  # kept in the log
    assert agent_a.call_count == 1  # not sent back to Agent A
    agent_c.assert_not_called()


def test_an_unexpected_failure_answers_500_without_its_text(monkeypatch, caplog):
    async def broken_search(**kwargs):
        raise RuntimeError("could not reach bolt://neo4j.example.internal:7687")

    monkeypatch.setattr(search_api, "run_search", broken_search)
    with caplog.at_level(logging.ERROR):
        response = post_search(FakeDriver())

    assert response.status_code == 500
    assert response.json() == {"detail": search_api.SEARCH_FAILED_MESSAGE}
    assert "neo4j.example.internal" in caplog.text
    assert "Traceback" in caplog.text


def test_search_reports_cypher_generation_failure_as_422(agent_a, agent_c):
    agent_a.return_value = {
        "cypher": "MATCH (g:Gene) RETURN g AS gene",
        "success": False,
        "error": "Query must contain a LIMIT clause (max 300)",
    }
    driver = FakeDriver()

    response = post_search(driver)

    assert response.status_code == 422, response.json()
    assert response.json() == {
        "detail": "Cypher generation failed: Query must contain a LIMIT clause (max 300)"
    }
    assert driver.sessions_opened == 0
    agent_c.assert_not_called()


def test_search_reports_a_declined_question_as_422_with_a_clear_message(agent_a, agent_c):
    agent_a.side_effect = LLMRefusalError("Claude declined to answer (stop_reason=refusal)")
    driver = FakeDriver()

    response = post_search(driver)

    assert response.status_code == 422, response.json()
    assert response.json() == {"detail": graph_workflow.DECLINED_MESSAGE}
    assert driver.sessions_opened == 0
    agent_c.assert_not_called()


def test_search_returns_genes_and_explanation(agent_a, agent_c):
    response = post_search(FakeDriver(records=[BRCA2_RECORD]))

    assert response.status_code == 200
    body = response.json()
    assert body["result_count"] == 1
    assert body["nodes"][0]["name"] == "BRCA2"
    assert body["nodes"][0]["species_name"] == "Homo sapiens"
    assert body["explanation"] == EXPLANATION
    assert body["cypher_used"] == CYPHER


def test_search_with_no_genes_answers_200_with_a_plain_message(agent_a, agent_c):
    response = post_search(FakeDriver())

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["result_count"] == 0
    assert body["explanation"] == graph_workflow.NO_RESULTS_MESSAGE
    agent_c.assert_not_called()
