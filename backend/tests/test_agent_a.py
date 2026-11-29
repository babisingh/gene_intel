"""
Tests for agent_a_semantic.py

Note: These tests mock the Claude API to avoid API calls in CI.
Integration tests (marked with @pytest.mark.integration) require a real API key.
"""

import pytest
from unittest.mock import patch, MagicMock

from app.agents.agent_a_semantic import (
    build_system_prompt,
    generate_cypher,
    generate_cypher_with_retry,
    strip_code_fence,
)
from app.agents.llm_reply import LLMRefusalError
from app.agents.bio_dictionary import BIO_DICTIONARY, LOADED_SPECIES
from app.agents.cypher_validator import validate_cypher


def test_system_prompt_contains_bio_dictionary_concepts():
    prompt = build_system_prompt()
    for concept in list(BIO_DICTIONARY.keys())[:5]:  # Spot-check first 5 concepts
        assert concept in prompt


def test_system_prompt_contains_gene_properties():
    prompt = build_system_prompt()
    assert "cds_length" in prompt
    assert "species_taxon" in prompt
    assert "exon_count" in prompt


def test_system_prompt_states_property_types():
    prompt = build_system_prompt()
    assert "species_taxon (string)" in prompt
    assert "chromosome (string)" in prompt
    assert "cds_length (integer)" in prompt
    assert "utr_cds_ratio (float)" in prompt


def test_system_prompt_lists_every_loaded_species_with_a_quoted_taxon_id():
    prompt = build_system_prompt()
    assert len(LOADED_SPECIES) == 15
    for taxon_id, (common_name, scientific_name) in LOADED_SPECIES.items():
        assert f"- '{taxon_id}': {common_name} ({scientific_name})" in prompt


def test_system_prompt_filter_examples_quote_taxon_ids():
    prompt = build_system_prompt()
    assert "g.species_taxon = '9606'" in prompt
    assert "g.species_taxon IN ['9606', '10090']" in prompt
    assert "[list_of_taxon_ids]" not in prompt


def _make_mock_response(cypher_text: str):
    mock_content = MagicMock()
    mock_content.text = cypher_text
    mock_response = MagicMock()
    mock_response.content = [mock_content]
    return mock_response


def test_generate_cypher_returns_success_for_valid_cypher():
    valid_cypher = (
        "MATCH (g:Gene) WHERE g.biotype = 'protein_coding' "
        "RETURN g as gene, collect(DISTINCT d.domain_id) as domains, "
        "g.species_taxon as species LIMIT 300"
    )
    with patch("app.agents.agent_a_semantic.client") as mock_client:
        mock_client.messages.create.return_value = _make_mock_response(valid_cypher)
        result = generate_cypher("Find all protein coding genes")

    assert result["success"] is True
    assert result["cypher"] == valid_cypher
    assert result["error"] is None


def test_generate_cypher_returns_failure_for_invalid_cypher():
    invalid_cypher = "MATCH (g:Gene) DELETE g"
    with patch("app.agents.agent_a_semantic.client") as mock_client:
        mock_client.messages.create.return_value = _make_mock_response(invalid_cypher)
        result = generate_cypher("Delete all genes")

    assert result["success"] is False
    assert result["error"] is not None


def test_generate_cypher_strips_whitespace():
    cypher_with_whitespace = (
        "\n\n  MATCH (g:Gene) RETURN g as gene, [] as domains, "
        "g.species_taxon as species LIMIT 10  \n"
    )
    with patch("app.agents.agent_a_semantic.client") as mock_client:
        mock_client.messages.create.return_value = _make_mock_response(cypher_with_whitespace)
        result = generate_cypher("test query")

    # The cypher should be stripped
    assert not result["cypher"].startswith("\n")
    assert not result["cypher"].endswith("\n")


def test_generate_cypher_returns_the_query_with_taxon_ids_quoted():
    claude_cypher = (
        "MATCH (g:Gene) WHERE g.species_taxon = 9606 "
        "RETURN g as gene, [] as domains, g.species_taxon as species LIMIT 300"
    )
    with patch("app.agents.agent_a_semantic.client") as mock_client:
        mock_client.messages.create.return_value = _make_mock_response(claude_cypher)
        result = generate_cypher("human genes")

    assert result == {
        "cypher": (
            "MATCH (g:Gene) WHERE g.species_taxon = '9606' "
            "RETURN g as gene, [] as domains, g.species_taxon as species LIMIT 300"
        ),
        "success": True,
        "error": None,
    }


# ── Markdown code fences ─────────────────────────────────────────────────────

BARE = "MATCH (g:Gene) RETURN g as gene, [] as domains, g.species_taxon as species LIMIT 10"


@pytest.mark.parametrize("reply", [
    f"```cypher\n{BARE}\n```",
    f"```Cypher\n{BARE}\n```",
    f"```\n{BARE}\n```",
    f"```{BARE}```",
    f"Here is the query:\n```cypher\n{BARE}\n```\nIt lists genes.",
    BARE,
])
def test_strip_code_fence_returns_the_bare_query(reply):
    assert strip_code_fence(reply) == BARE


# The reply Claude gave for "human genes with the longest coding sequence" on
# 2026-11-27. Neo4j rejected it with a SyntaxError at line 1, column 1 because
# of the fence (Railway logs, 13:23 UTC), and the search reported 0 results.
CLAUDE_REPLY_2026_11_27 = (
    "```cypher\n"
    "MATCH (g:Gene)\n"
    "WHERE g.species_taxon = 9606 AND g.biotype = 'protein_coding' AND g.cds_length IS NOT NULL\n"
    "RETURN g as gene, collect(DISTINCT null) as domains, g.species_taxon as species\n"
    "ORDER BY g.cds_length DESC\n"
    "LIMIT 300\n"
    "```"
)


def test_generate_cypher_fixes_the_reply_from_the_reproduction():
    with patch("app.agents.agent_a_semantic.client") as mock_client:
        mock_client.messages.create.return_value = _make_mock_response(CLAUDE_REPLY_2026_11_27)
        result = generate_cypher("human genes with the longest coding sequence")

    assert result == {
        "cypher": (
            "MATCH (g:Gene)\n"
            "WHERE g.species_taxon = '9606' AND g.biotype = 'protein_coding' AND g.cds_length IS NOT NULL\n"
            "RETURN g as gene, collect(DISTINCT null) as domains, g.species_taxon as species\n"
            "ORDER BY g.cds_length DESC\n"
            "LIMIT 300"
        ),
        "success": True,
        "error": None,
    }


def test_a_declined_question_raises_after_one_call():
    """On 2026-11-27 Claude declined a question with no text, and the search
    answered 500. The refusal must reach the workflow as LLMRefusalError, and
    the question must not be sent again: the retries are for invalid Cypher."""
    declined = MagicMock(stop_reason="refusal", content=[])
    with patch("app.agents.agent_a_semantic.client") as mock_client:
        mock_client.messages.create.return_value = declined
        with pytest.raises(LLMRefusalError):
            generate_cypher_with_retry("a question Claude declines")

    assert mock_client.messages.create.call_count == 1


def test_system_prompt_says_how_to_bind_d_when_no_domain_is_matched():
    """On 2026-11-29 a query that matched no domain still returned
    collect(DISTINCT d.domain_id), as Rule 1 asks, and Neo4j rejected it:
    "Variable `d` not defined"."""
    prompt = build_system_prompt()
    assert "add OPTIONAL MATCH (g)-[:HAS_DOMAIN]->(d:Domain) just before the RETURN" in prompt
    assert "MATCH (g)-[r:CO_LOCATED_WITH]-(n:Gene) WHERE r.distance_bp < 5000" in prompt


def test_generate_cypher_with_retry_tells_claude_why_the_last_query_failed():
    valid = "MATCH (g:Gene) RETURN g as gene, [] as domains, g.species_taxon as species LIMIT 10"
    with patch("app.agents.agent_a_semantic.client") as mock_client:
        mock_client.messages.create.return_value = _make_mock_response(valid)
        result = generate_cypher_with_retry(
            "Find genes", retry_context="Neo4j rejected it with: Variable `d` not defined"
        )

    assert result["success"] is True
    assert mock_client.messages.create.call_count == 1
    sent = mock_client.messages.create.call_args.kwargs["messages"][0]["content"]
    assert sent.startswith(
        "Find genes\n\nYour previous query failed: Neo4j rejected it with: Variable `d` not defined"
    )


def test_system_prompt_says_an_optional_match_filters_nothing():
    """On 2026-11-29 a search for Xenopus genes put its filters in a WHERE on
    an OPTIONAL MATCH and returned 300 human genes, and a search for homeobox
    neighbours kept only the gene with the lower ID of each pair."""
    prompt = build_system_prompt()
    assert "never on an OPTIONAL MATCH" in prompt
    assert "a WHERE or {property: value} on it filters nothing" in prompt
    assert "Never compare two genes' IDs" in prompt


def test_a_filter_on_an_optional_match_is_sent_back_to_claude():
    filtered = (
        "MATCH (g:Gene) OPTIONAL MATCH (g)-[:HAS_DOMAIN]->(d:Domain) WHERE g.species_taxon = '8364' "
        "RETURN g as gene, collect(DISTINCT d.domain_id) as domains, g.species_taxon as species LIMIT 300"
    )
    fixed = (
        "MATCH (g:Gene) WHERE g.species_taxon = '8364' OPTIONAL MATCH (g)-[:HAS_DOMAIN]->(d:Domain) "
        "RETURN g as gene, collect(DISTINCT d.domain_id) as domains, g.species_taxon as species LIMIT 300"
    )
    with patch("app.agents.agent_a_semantic.client") as mock_client:
        mock_client.messages.create.side_effect = [_make_mock_response(filtered), _make_mock_response(fixed)]
        result = generate_cypher_with_retry("Xenopus genes")

    assert result == {"cypher": fixed, "success": True, "error": None}
    retry = mock_client.messages.create.call_args_list[1].kwargs["messages"][0]["content"]
    assert retry.startswith(
        "Xenopus genes\n\nYour previous query failed: A WHERE or {property: value} on an OPTIONAL MATCH"
    )


def test_system_prompt_says_neighbour_links_have_no_direction():
    """On 2026-11-29 a search for homeobox genes next to another homeobox gene
    matched CO_LOCATED_WITH with an arrow, as the schema line showed it, and
    returned 140 of the 199 genes."""
    prompt = build_system_prompt()
    assert "(:Gene)-[:CO_LOCATED_WITH {distance_bp: Int}]-(:Gene)" in prompt
    assert "CO_LOCATED_WITH {distance_bp: Int}]->" not in prompt
    assert "Always match it without an arrow" in prompt


def test_a_neighbour_link_with_an_arrow_runs_without_it():
    directed = (
        "MATCH (g:Gene)-[r:CO_LOCATED_WITH]->(n:Gene) WHERE g.species_taxon = '9606' "
        "OPTIONAL MATCH (g)-[:HAS_DOMAIN]->(d:Domain) "
        "RETURN g as gene, collect(DISTINCT d.domain_id) as domains, g.species_taxon as species LIMIT 300"
    )
    with patch("app.agents.agent_a_semantic.client") as mock_client:
        mock_client.messages.create.return_value = _make_mock_response(directed)
        result = generate_cypher_with_retry("Human genes with a neighbour")

    assert result == {
        "cypher": directed.replace("-[r:CO_LOCATED_WITH]->", "-[r:CO_LOCATED_WITH]-"),
        "success": True,
        "error": None,
    }
    assert mock_client.messages.create.call_count == 1


# ── Transcript and Domain properties, and the dictionary's MATCH fragments ──

def test_system_prompt_lists_transcript_and_domain_properties():
    """Until 2026-11-29 the prompt named no Domain property, so a question about
    "dehydrogenase domains" was matched against domain IDs and found nothing."""
    prompt = build_system_prompt()
    assert "is_canonical (boolean)" in prompt
    assert "cds_length (integer), exon_count (integer)" in prompt
    assert "Domain: domain_id (string), source (string), description (string)" in prompt
    assert "WHERE d.description =~ '(?i).*dehydrogenase.*'" in prompt


def test_every_dictionary_concept_is_shown_with_its_match_and_where():
    """Until 2026-11-29 the prompt showed only each concept's WHERE, so a domain
    concept came without the MATCH that binds d."""
    lines = {line.split("': ", 1)[0][3:]: line.split("': ", 1)[1]
             for line in build_system_prompt().splitlines() if line.startswith("- '")}
    for concept, entry in BIO_DICTIONARY.items():
        expected = " ".join(
            part for part in (
                " ".join(entry.get("cypher_match", "").split()),
                f"WHERE {' '.join(entry['cypher_where'].split())}" if entry.get("cypher_where") else "",
            ) if part
        )
        assert lines[concept] == f"{expected} ({entry['description']})", concept
    assert lines["kinases"].startswith("MATCH (g)-[:HAS_DOMAIN]->(d:Domain) WHERE d.domain_id IN")
    assert lines["functional team"].startswith("MATCH (g:Gene)-[r:CO_LOCATED_WITH]-(n:Gene) (")


def test_every_dictionary_fragment_passes_the_validator():
    """Each concept, made into a whole query, uses only labels and properties
    the validator accepts, so Agent A is never taught a fragment that fails."""
    for concept, entry in BIO_DICTIONARY.items():
        match = entry.get("cypher_match") or "MATCH (g:Gene)"
        where = f" WHERE {entry['cypher_where']}" if entry.get("cypher_where") else ""
        cypher = f"{match}{where} RETURN g as gene, [] as domains, g.species_taxon as species LIMIT 300"
        result = validate_cypher(" ".join(cypher.split()))
        assert result["valid"], (concept, result["error"])


def test_photosynthesis_genes_no_longer_include_the_kringle_domain():
    entry = BIO_DICTIONARY["photosynthesis genes"]
    assert "PF00051" not in entry["cypher_where"]  # Kringle: animal proteases
    assert "Pfam:PF00504" in entry["cypher_where"]  # chlorophyll a/b binding
    assert "=~" not in entry["cypher_where"]  # the name pattern matched human PSAP and RPSA


def test_metabolic_enzymes_match_domain_names_not_a_kegg_source():
    entry = BIO_DICTIONARY["metabolic enzymes"]
    assert "KEGG" not in entry["cypher_where"]
    assert entry["cypher_where"].startswith("d.description =~ ")


def test_conserved_neighbourhoods_compare_species_through_gene_names():
    """CO_LOCATED_WITH links genes of one species only, so the fragment pairs
    each neighbour link with a same-named one in another species."""
    entry = BIO_DICTIONARY["conserved neighbourhood"]
    assert entry["cypher_match"].count("CO_LOCATED_WITH") == 2
    assert "g1.species_taxon <> g2.species_taxon" in entry["cypher_where"]
    assert "toUpper(g2.name) = toUpper(g1.name)" in entry["cypher_where"]
    assert "toUpper(n2.name) = toUpper(n1.name)" in entry["cypher_where"]


def test_the_prompt_says_to_name_the_gene_of_a_conserved_neighbourhood():
    """Without a named gene the fragment compares every pair of neighbours in the graph."""
    line = next(line for line in build_system_prompt().splitlines()
                if line.startswith("- 'conserved neighbourhood': "))
    assert "always name the gene, as in g1.name = 'INS'" in line


# ── Comparing species ─────────────────────────────────────────────────────────
# On 2026-11-29 the live search "metabolic enzymes conserved between yeast and
# E. coli" came back empty: Agent A grouped genes by g.name and kept the names
# found in both species. Yeast and E. coli name their genes differently (ADH1,
# adhE), so none of the 943 candidates qualified, while 654 of them carry an
# enzyme domain that the other species also has.

YEAST_AND_E_COLI_BY_NAME_2026_11_29 = (
    "MATCH (g:Gene)-[:HAS_DOMAIN]->(d:Domain)\n"
    "WHERE g.species_taxon IN ['4932', '511145']\n"
    "  AND d.description =~ '(?i).*(dehydrogenase|synthase|reductase).*'\n"
    "WITH g.name as gene_name, collect(DISTINCT g.species_taxon) as species_list, collect(DISTINCT g) as genes\n"
    "WHERE size(species_list) = 2\n"
    "UNWIND genes as g\n"
    "OPTIONAL MATCH (g)-[:HAS_DOMAIN]->(d:Domain)\n"
    "RETURN g as gene, collect(DISTINCT d.domain_id) as domains, g.species_taxon as species\n"
    "LIMIT 300"
)


def test_system_prompt_says_to_compare_species_by_domain_not_by_name():
    prompt = build_system_prompt()
    flat = " ".join(prompt.split())
    assert "## Comparing Species" in prompt
    assert "yeast ADH1 and E. coli adhE, share no name at all" in flat
    assert "compare the protein domains they carry, never their names" in flat
    # .format() turned the doubled braces of the template into single ones
    assert "AND EXISTS { MATCH (d)<-[:HAS_DOMAIN]-(o:Gene)" in prompt
    assert "{{" not in prompt


def test_the_prompt_s_species_comparison_makes_a_query_the_validator_accepts():
    prompt = build_system_prompt()
    start = prompt.index("MATCH (g:Gene)-[:HAS_DOMAIN]->(d:Domain)\nWHERE g.species_taxon IN ['4932', '511145']")
    end = prompt.index("Compare names, ignoring case")
    cypher = (
        prompt[start:end].strip()
        + "\n  AND d.description =~ '(?i).*(dehydrogenase|synthase|reductase).*'\n"
        "WITH DISTINCT g\n"
        "OPTIONAL MATCH (g)-[:HAS_DOMAIN]->(d2:Domain)\n"
        "RETURN g as gene, collect(DISTINCT d2.domain_id) as domains, g.species_taxon as species\n"
        "LIMIT 300"
    )
    assert validate_cypher(cypher) == {"valid": True, "error": None, "cypher": cypher}


def test_the_query_that_found_nothing_still_validates():
    """The validator cannot tell a name comparison from a fair one; the prompt has to."""
    assert validate_cypher(YEAST_AND_E_COLI_BY_NAME_2026_11_29)["valid"] is True
