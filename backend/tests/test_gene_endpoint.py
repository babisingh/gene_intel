"""
Tests for GET /api/gene/{gene_id} and its Agent C explanation.

The Neo4j query and Agent C are mocked, so these tests need no database and
make no Claude calls. A declined explanation used to fail the whole request
with a 500; the gene must still come back.
"""

import copy

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agents.llm_reply import LLMRefusalError
from app.api import gene
from app.api.router import router as api_router
from app.dependencies import get_neo4j_driver

DETAIL = {
    "gene": {
        "gene_id": "ENSG00000139618",
        "name": "BRCA2",
        "species_taxon": "9606",
        "biotype": "protein_coding",
        "chromosome": "13",
        "start": 32315508,
        "end": 32400268,
        "strand": "+",
    },
    "domains": [],
    "species_name": "Homo sapiens",
    "transcripts": [],
    "features": [],
}


class FakeDriver:
    """Stands in for a neo4j Driver and its Session; get_gene_detail is mocked."""

    def session(self, **config):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


class NamingDriver(FakeDriver):
    """Also answers the domain name query, knowing a name for Pfam:PF09103 only."""

    def run(self, query, **params):
        assert "MATCH (d:Domain) WHERE d.domain_id IN $ids" in query
        return [{"domain_id": "Pfam:PF09103",
                 "description": "BRCA2, oligonucleotide/oligosaccharide-binding, domain 1"}]


def get_gene(monkeypatch, explain, driver=None):
    monkeypatch.setattr(gene, "get_gene_detail", lambda session, gene_id: copy.deepcopy(DETAIL))
    monkeypatch.setattr(gene, "explain_single_gene", explain)
    app = FastAPI()
    app.include_router(api_router)
    app.dependency_overrides[get_neo4j_driver] = lambda: driver or FakeDriver()
    return TestClient(app).get("/api/gene/ENSG00000139618")


def test_gene_detail_gives_agent_c_the_names_of_its_domains(monkeypatch):
    monkeypatch.setitem(DETAIL, "domains", ["Pfam:PF09103", "InterPro:IPR015252"])
    seen = {}

    def explain(gene_data, persona="student"):
        seen.update(gene_data)
        return "ok"

    response = get_gene(monkeypatch, explain, driver=NamingDriver())

    assert response.status_code == 200, response.json()
    assert seen["domain_names"] == {
        "Pfam:PF09103": "BRCA2, oligonucleotide/oligosaccharide-binding, domain 1"
    }
    assert response.json()["gene"]["domains"] == ["Pfam:PF09103", "InterPro:IPR015252"]


def test_gene_detail_includes_the_explanation(monkeypatch):
    response = get_gene(monkeypatch, lambda gene_data, persona="student": "BRCA2 repairs DNA.")

    assert response.status_code == 200, response.json()
    assert response.json()["explanation"] == "BRCA2 repairs DNA."


def test_gene_detail_names_the_transcript_its_values_describe(monkeypatch):
    for key, value in {"cds_length": 10254, "exon_count": 27,
                       "canonical_transcript_id": "ENST00000380152",
                       "canonical_source": "Ensembl_canonical"}.items():
        monkeypatch.setitem(DETAIL["gene"], key, value)

    response = get_gene(monkeypatch, lambda gene_data, persona="student": "ok")

    assert response.status_code == 200, response.json()
    body = response.json()["gene"]
    assert body["cds_length"] == 10254
    assert body["exon_count"] == 27
    assert body["canonical_transcript_id"] == "ENST00000380152"
    assert body["canonical_source"] == "Ensembl_canonical"


def test_gene_detail_from_an_older_graph_has_no_canonical_transcript(monkeypatch):
    response = get_gene(monkeypatch, lambda gene_data, persona="student": "ok")

    assert response.status_code == 200, response.json()
    body = response.json()["gene"]
    assert body["canonical_transcript_id"] is None
    assert body["canonical_source"] is None


def test_gene_detail_comes_back_when_claude_declines_to_explain_it(monkeypatch):
    def declined(gene_data, persona="student"):
        raise LLMRefusalError("Claude declined to answer (stop_reason=refusal)")

    response = get_gene(monkeypatch, declined)

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["gene"]["name"] == "BRCA2"
    assert body["explanation"] == gene.DECLINED_EXPLANATION
