"""
Tests for the example buttons' stored queries and kept answers
(app/agents/example_queries.py, graph_workflow.agent_a_node, POST /api/search).

Until 2026-11-29 every click on an example button asked Claude to write the
query and to explain the genes, so each click cost credit and a button could
return other genes from one click to the next.
"""

import re
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from app.agents import graph_workflow
from app.agents.agent_c_explainer import CUT_OFF_NOTE
from app.agents.cypher_validator import validate_cypher
from app.agents.example_queries import EXAMPLE_QUERIES, KeptAnswers, kept_answers, stored_query
from app.api.router import router as api_router
from app.db.queries import search_queries
from app.dependencies import get_neo4j_driver
from fastapi import FastAPI
from fastapi.testclient import TestClient
from neo4j.exceptions import ServiceUnavailable

CHIPS = Path(__file__).resolve().parents[2] / "frontend" / "src" / "components" / "SearchBar" / "DiscoveryChips.tsx"

GLUCAGON = "Find genes with the glucagon peptide hormone domain (Pfam PF00123) in all species"
BUILD = {"id": "6c1f0b52", "creationDate": "2026-11-28T19:44:10.123Z"}
GCG_RECORD = {
    "gene": {"gene_id": "ENSG00000115263", "name": "GCG", "species_taxon": "9606",
             "biotype": "protein_coding", "chromosome": "2"},
    "domains": ["Pfam:PF00123"],
    "species": "9606",
}
EXPLANATION = "## Summary\nThe glucagon family across six species."


def chip_queries() -> list:
    text = CHIPS.read_text(encoding="utf-8")
    return [q.replace("\\'", "'") for q in re.findall(r"query:\s*'((?:[^'\\]|\\.)*)'", text)]


# ── The stored queries ───────────────────────────────────────────────────────


def test_every_example_button_has_its_stored_query_in_the_same_order():
    assert chip_queries() == list(EXAMPLE_QUERIES)


@pytest.mark.parametrize("question", list(EXAMPLE_QUERIES))
def test_every_stored_query_passes_the_validator_unchanged(question):
    cypher = EXAMPLE_QUERIES[question]
    assert validate_cypher(cypher) == {"valid": True, "error": None, "cypher": cypher}


def test_only_an_unfiltered_example_question_has_a_stored_query():
    assert stored_query(GLUCAGON) == EXAMPLE_QUERIES[GLUCAGON]
    assert stored_query(f"  {GLUCAGON}\n") == EXAMPLE_QUERIES[GLUCAGON]
    assert stored_query(GLUCAGON, species_filter=["9606"]) is None
    assert stored_query(GLUCAGON.lower()) is None
    assert stored_query("human genes with the longest coding sequence") is None


def state(question, **extra):
    return {"nl_query": question, "persona": "researcher", "species_filter": None,
            "limit": 300, "retry_context": None, **extra}


def test_an_example_question_runs_its_stored_query_without_agent_a(monkeypatch):
    agent_a = MagicMock()
    monkeypatch.setattr(graph_workflow, "generate_cypher_with_retry", agent_a)

    result = graph_workflow.agent_a_node(state(GLUCAGON))

    assert result["cypher"] == EXAMPLE_QUERIES[GLUCAGON]
    assert result["cypher_error"] is None
    agent_a.assert_not_called()


@pytest.mark.parametrize("extra", [
    {"species_filter": ["9606"]},
    {"retry_context": "Neo4j rejected it with: Variable `d` not defined"},
], ids=["species filter", "stored query rejected"])
def test_agent_a_writes_the_query_for_a_filtered_or_rejected_example(monkeypatch, extra):
    agent_a = MagicMock(return_value={"cypher": "MATCH (g:Gene) RETURN g LIMIT 1",
                                      "success": True, "error": None})
    monkeypatch.setattr(graph_workflow, "generate_cypher_with_retry", agent_a)

    result = graph_workflow.agent_a_node(state(GLUCAGON, **extra))

    assert result["cypher"] == "MATCH (g:Gene) RETURN g LIMIT 1"
    agent_a.assert_called_once()


# ── Kept answers ─────────────────────────────────────────────────────────────


def test_kept_answers_belong_to_one_graph_build():
    kept = KeptAnswers()
    kept.keep(GLUCAGON, "student", "build-1", "answer 1")

    assert kept.get(GLUCAGON, "student", "build-1") == "answer 1"
    assert kept.get(GLUCAGON, "researcher", "build-1") is None
    assert kept.get(GLUCAGON, "student", "build-2") is None
    assert kept.get(GLUCAGON, "student", None) is None

    kept.keep(GLUCAGON, "researcher", "build-2", "answer 2")
    assert kept.get(GLUCAGON, "student", "build-1") is None  # dropped with build 1
    assert kept.get(GLUCAGON, "researcher", "build-2") == "answer 2"


def test_nothing_is_kept_without_a_build_or_for_another_persona():
    kept = KeptAnswers()
    kept.keep(GLUCAGON, "student", None, "answer")
    kept.keep(GLUCAGON, "pirate", "build-1", "answer")
    assert kept.get(GLUCAGON, "student", None) is None
    assert kept.get(GLUCAGON, "pirate", "build-1") is None


class ExampleSession:
    """
    Stands in for a neo4j Session: answers db.info() with the current build,
    the domain name lookup with nothing, the edge lookup with no edges and
    the search query with the records.
    """

    def __init__(self, records=(GCG_RECORD,)):
        self.records = list(records)
        self.build = dict(BUILD)
        self.build_error = None
        self.queries = []

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def run(self, query, **params):
        self.queries.append(query)
        if "db.info()" in query:
            if self.build_error is not None:
                raise self.build_error
            return [self.build]
        if "d.description" in query or "$ids" in query:
            return []
        return list(self.records)

    def searches(self):
        return [q for q in self.queries if q in EXAMPLE_QUERIES.values()]


class ExampleDriver:
    def __init__(self, session):
        self.fake_session = session

    def session(self, **config):
        return self.fake_session


@pytest.fixture
def session(monkeypatch):
    monkeypatch.setattr(search_queries, "_species_name_cache", {"9606": "Homo sapiens"})
    kept_answers.clear()
    yield ExampleSession()
    kept_answers.clear()


@pytest.fixture
def agent_a(monkeypatch):
    mock = MagicMock(side_effect=AssertionError("an example question must not reach Agent A"))
    monkeypatch.setattr(graph_workflow, "generate_cypher_with_retry", mock)
    return mock


@pytest.fixture
def agent_c(monkeypatch):
    mock = MagicMock(return_value=EXPLANATION)
    monkeypatch.setattr(graph_workflow, "explain_results", mock)
    return mock


def post(session, query=GLUCAGON, persona="student"):
    app = FastAPI()
    app.include_router(api_router)
    app.dependency_overrides[get_neo4j_driver] = lambda: ExampleDriver(session)
    return TestClient(app).post("/api/search", json={"query": query, "persona": persona})


def test_a_second_click_gets_the_kept_answer_without_claude_or_a_search(session, agent_a, agent_c):
    first = post(session)
    second = post(session)

    assert first.status_code == second.status_code == 200
    assert second.json() == first.json()
    assert first.json()["explanation"] == EXPLANATION
    assert first.json()["nodes"][0]["name"] == "GCG"
    assert agent_c.call_count == 1
    assert len(session.searches()) == 1


def test_each_persona_gets_its_own_answer(session, agent_a, agent_c):
    agent_c.side_effect = ["for students", "for researchers", "never asked"]

    assert post(session, persona="student").json()["explanation"] == "for students"
    researcher = post(session, persona="researcher").json()
    assert researcher["explanation"] == "for researchers"
    assert researcher["cypher_used"] == EXAMPLE_QUERIES[GLUCAGON]
    assert post(session, persona="student").json()["explanation"] == "for students"
    assert agent_c.call_count == 2


def test_a_rebuilt_graph_gets_a_new_answer(session, agent_a, agent_c):
    post(session)
    session.build = {"id": "9a77e310", "creationDate": "2026-12-02T10:00:00.000Z"}
    post(session)

    assert agent_c.call_count == 2
    assert len(session.searches()) == 2


def test_nothing_is_kept_when_the_build_cannot_be_read(session, agent_a, agent_c):
    session.build_error = ServiceUnavailable("Couldn't connect")

    assert post(session).status_code == 200
    assert post(session).status_code == 200
    assert agent_c.call_count == 2


@pytest.mark.parametrize("explanation", [
    graph_workflow.EXPLANATION_UNAVAILABLE,
    f"## Summary\nThe glucagon family\n\n{CUT_OFF_NOTE}",
], ids=["no explanation", "cut off"])
def test_an_answer_without_a_whole_explanation_is_not_kept(session, agent_a, agent_c, explanation):
    agent_c.return_value = explanation
    post(session)
    post(session)
    assert agent_c.call_count == 2


def test_an_empty_answer_is_not_kept(agent_a, agent_c, monkeypatch):
    monkeypatch.setattr(search_queries, "_species_name_cache", {})
    kept_answers.clear()
    empty = ExampleSession(records=())
    post(empty)
    post(empty)
    assert len(empty.searches()) == 2
    kept_answers.clear()


def test_any_other_question_is_not_kept_and_reads_no_build(session, agent_c, monkeypatch):
    agent_a = MagicMock(return_value={"cypher": EXAMPLE_QUERIES[GLUCAGON], "success": True, "error": None})
    monkeypatch.setattr(graph_workflow, "generate_cypher_with_retry", agent_a)

    post(session, query="glucagon family genes please")
    post(session, query="glucagon family genes please")

    assert agent_a.call_count == 2
    assert agent_c.call_count == 2
    assert not any("db.info()" in q for q in session.queries)
