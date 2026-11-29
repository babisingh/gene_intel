"""
Tests for the gene values Agent C is given. They must say which transcript
they describe, and sums over all transcripts (what a graph built before
canonical_source existed holds) must be labelled as sums. Each gene's
species must reach Agent C too, with the species counts of all results,
listed or not. Agent C is asked for an answer that fits its length limit,
and an answer cut off at the limit must say so. The domains its prompts
mention come with their names from the graph. No Claude calls.
"""

import logging
from types import SimpleNamespace

import pytest
from app.agents import agent_c_explainer
from app.agents.agent_c_explainer import describe_gene_values, format_results_for_llm
from app.db.queries.search_queries import execute_search_cypher

BRCA2 = {
    "gene_id": "ENSG00000139618", "name": "BRCA2",
    "cds_length": 10254, "exon_count": 27, "utr_cds_ratio": 0.4,
    "canonical_transcript_id": "ENST00000380152",
    "canonical_source": "Ensembl_canonical",
}
# TTN as the graph before canonical_source stored it: sums over its isoforms
OLD_TTN = {
    "gene_id": "ENSG00000155657", "name": "TTN",
    "cds_length": 577563, "exon_count": 1700, "utr_cds_ratio": 0.0127,
}
# E. coli genes have no transcripts in the graph
THRA = {"gene_id": "b0002", "name": "thrA", "cds_length": 0, "exon_count": 0,
        "utr_cds_ratio": None}


def test_canonical_values_name_their_transcript_and_protein_length():
    text = describe_gene_values(BRCA2)
    assert "CDS length: 10254 bp (about 3418 amino acids)" in text
    assert "Exon count: 27" in text
    assert "ENST00000380152, its canonical transcript" in text
    assert "summed" not in text


def test_a_fallback_transcript_says_how_it_was_chosen():
    text = describe_gene_values({**BRCA2, "canonical_source": "longest_cds"})
    assert "the transcript with the longest coding sequence" in text


def test_sums_from_an_older_graph_are_labelled_as_sums():
    text = describe_gene_values(OLD_TTN)
    assert "summed over all of the gene's transcripts: 577563 bp" in text
    assert "Do not convert the CDS total into a protein length" in text
    assert "amino acids" not in text


def test_a_gene_without_transcripts_has_no_values():
    text = describe_gene_values(THRA)
    assert "not available" in text
    assert "0 bp" not in text


def reply(text="explanation", stop_reason="end_turn", output_tokens=150):
    """A stand-in for a Claude reply, with the SDK's fields."""
    return SimpleNamespace(
        stop_reason=stop_reason,
        content=[SimpleNamespace(type="text", text=text)],
        usage=SimpleNamespace(output_tokens=output_tokens),
    )


@pytest.fixture
def sent(monkeypatch):
    """
    Agent C's Claude client, mocked: keeps what would have been sent and
    answers with sent["reply"].
    """
    sent = {"reply": reply()}

    class FakeMessages:
        def create(self, **kwargs):
            sent.update(kwargs)
            return sent["reply"]

    class FakeClient:
        messages = FakeMessages()

    monkeypatch.setattr(agent_c_explainer, "client", FakeClient())
    return sent


def test_the_results_summary_labels_every_gene():
    summary = format_results_for_llm([
        {**BRCA2, "species_taxon": "9606", "domains": []},
        {**OLD_TTN, "species_taxon": "9606", "domains": []},
        {**THRA, "species_taxon": "511145", "domains": []},
    ])
    lines = summary.splitlines()
    assert "CDS: 10254 bp (canonical transcript)" in lines[0]
    assert "CDS: 577563 bp (summed over all transcripts)" in lines[1]
    assert "CDS: not available" in lines[2]
    assert "do not convert them into protein lengths" in summary


def test_a_summary_without_sums_has_no_warning():
    summary = format_results_for_llm([{**BRCA2, "species_taxon": "9606", "domains": []}])
    assert "summed" not in summary


def test_the_results_summary_names_each_gene_species():
    summary = format_results_for_llm([
        {**BRCA2, "species_taxon": "9606", "species_name": "Homo sapiens", "domains": []},
        # No Species node found: execute_search_cypher sets the name to the taxon ID
        {**THRA, "species_taxon": "511145", "species_name": "511145", "domains": []},
        {**OLD_TTN, "domains": []},
    ])
    lines = summary.splitlines()
    assert "| Species: Homo sapiens (taxon 9606) |" in lines[0]
    assert "| Species: taxon 511145 |" in lines[1]
    assert "| Species: not given |" in lines[2]
    assert "None" not in summary


def test_agent_c_gets_the_species_of_the_genes_a_search_found(sent):
    """
    Regression, 2026-11-28: every gene reached Agent C as "Species taxon
    None", because the summary read a key that execute_search_cypher never
    sets, and all five explanations of the example searches told users the
    species data was missing. The record goes through the real result
    shaping here, so the two functions cannot drift apart again.
    """
    record = {
        "gene": {**BRCA2, "species_taxon": "9606", "biotype": "protein_coding"},
        "domains": ["Pfam:PF09103"],
        "species": "9606",
    }

    class OneQuerySession:
        def run(self, query, **params):
            return [record]

    results = execute_search_cypher(
        OneQuerySession(),
        "MATCH (g:Gene) RETURN g AS gene",
        species_name_lookup={"9606": "Homo sapiens"},
    )
    explanation = agent_c_explainer.explain_results(
        nl_query="BRCA2 in human",
        cypher_query="MATCH (g:Gene) RETURN g AS gene",
        results=results,
        persona="researcher",
    )

    prompt = sent["messages"][0]["content"]
    assert explanation == "explanation"
    assert "BRCA2 (ENSG00000139618) | Species: Homo sapiens (taxon 9606) |" in prompt
    assert "taxon None" not in prompt


def test_the_single_gene_prompt_carries_the_described_values(sent):
    assert agent_c_explainer.explain_single_gene(dict(BRCA2)) == "explanation"
    assert describe_gene_values(BRCA2) in sent["messages"][0]["content"]


RICE = ("4530", "Oryza sativa")
ALGA = ("3055", "Chlamydomonas reinhardtii")


def gene(n, taxon, species_name):
    return {"gene_id": f"G{n}", "name": f"gene{n}", "species_taxon": taxon,
            "species_name": species_name, "domains": []}


def explain(results, persona="researcher", cypher="MATCH (g:Gene) RETURN g AS gene",
            domain_names=None):
    return agent_c_explainer.explain_results(
        nl_query="Compare photosynthesis genes between green alga, moss and rice",
        cypher_query=cypher,
        results=results,
        persona=persona,
        domain_names=domain_names,
    )


def test_agent_c_is_told_the_species_of_genes_it_is_not_shown(sent):
    """
    Regression, 2026-11-29: shown the first 20 of 58 photosynthesis genes
    and only the total, Agent C said moss genes were among the other 38.
    All 58 were green alga or rice. The counts must cover every result.
    """
    explain([gene(n, *RICE) for n in range(20)] + [gene(n, *ALGA) for n in range(20, 25)])

    prompt = sent["messages"][0]["content"]
    assert (
        "Species of all 25 results:\n"
        "- Oryza sativa (taxon 4530): 20\n"
        "- Chlamydomonas reinhardtii (taxon 3055): 5\n"
        "No other species is among them.\n"
    ) in prompt
    assert ("Here are the first 20 with their details, in the order the query returned them. "
            "The other 5 are named after them, without details.") in prompt
    assert prompt.count("| Species: Oryza sativa (taxon 4530) |") == 20
    assert "| Species: Chlamydomonas reinhardtii" not in prompt
    assert ("The other 5, by species:\n"
            "- Chlamydomonas reinhardtii (taxon 3055): gene20, gene21, gene22, gene23, gene24\n"
            ) in prompt


def test_agent_c_is_given_the_name_of_every_gene(sent):
    """
    Regression, 2026-11-29: shown the first 20 of 35 genes, Agent C said
    gabra1 and gabra3 were missing from the results. Both were among the
    other 15, which the prompt now names.
    """
    genes = [{**gene(n, "7955", "Danio rerio"), "name": f"gene{n}"} for n in range(33)]
    genes[25]["name"] = "gabra1"
    genes[30]["name"] = "gabra3"
    genes[31]["name"] = genes[31]["gene_id"]  # an unnamed gene: its name is its ID
    genes.append(gene(40, "8364", "Xenopus tropicalis"))
    genes.append({"gene_id": "G41", "name": "lone", "domains": []})  # no species

    explain(genes)

    prompt = sent["messages"][0]["content"]
    assert (
        "The other 15, by species:\n"
        "- Danio rerio (taxon 7955): gene20, gene21, gene22, gene23, gene24, gabra1, "
        "gene26, gene27, gene28, gene29, gabra3, G31, gene32\n"
        "- Xenopus tropicalis (taxon 8364): gene40\n"
        "- species not given: lone\n"
    ) in prompt
    assert "never call a named gene missing from the results" in " ".join(sent["system"].split())


def test_a_short_result_is_listed_whole(sent):
    explain([gene(1, "9606", "Homo sapiens"), gene(2, "9598", "Pan troglodytes")])

    prompt = sent["messages"][0]["content"]
    assert (
        "Species of all 2 results:\n"
        "- Homo sapiens (taxon 9606): 1\n"
        "- Pan troglodytes (taxon 9598): 1\n"
    ) in prompt
    assert "Here are all 2:" in prompt
    assert "The other" not in prompt


def test_a_result_without_species_is_counted_as_such(sent):
    explain([{"gene_id": None, "domains": []}])
    assert "Species of the one result:\n- species not given: 1\n" in sent["messages"][0]["content"]


@pytest.mark.parametrize("persona", ["business", "student", "researcher"])
def test_agent_c_is_asked_for_an_answer_that_fits(sent, persona):
    explain([gene(1, *ALGA)], persona=persona)
    assert "Keep the whole answer under 500 words." in sent["system"]


def test_a_whole_explanation_comes_back_unchanged(sent, caplog):
    sent["reply"] = reply("## Summary\n\nTen alga genes.", output_tokens=900)
    with caplog.at_level(logging.INFO, logger="app.agents.agent_c_explainer"):
        assert explain([gene(1, *ALGA)]) == "## Summary\n\nTen alga genes."
    assert "stop_reason=end_turn, output_tokens=900" in caplog.text


# How the live explanation of 2026-11-29 ended
LIVE_END = "## Caveats\n\n- Extend name pattern: `(?i).*(PSB|PSA|PET|"


@pytest.mark.parametrize("ask", [
    lambda: explain([gene(1, *ALGA)]),
    lambda: agent_c_explainer.explain_single_gene(dict(BRCA2)),
], ids=["search", "single gene"])
def test_a_cut_off_explanation_says_so(sent, caplog, ask):
    sent["reply"] = reply(LIVE_END, stop_reason="max_tokens", output_tokens=2048)
    with caplog.at_level(logging.WARNING, logger="app.agents.agent_c_explainer"):
        text = ask()
    assert text == LIVE_END + "\n\n" + agent_c_explainer.CUT_OFF_NOTE
    assert "explanation cut off at max_tokens" in caplog.text


def test_a_code_block_left_open_by_the_cut_is_closed_before_the_note(sent):
    # Otherwise the note would render as part of the code block.
    cut = "The query:\n\n```cypher\nMATCH (g:Gene)\nWHERE g.name =~ '(?i).*(PSB|"
    sent["reply"] = reply(cut + "\n", stop_reason="max_tokens")
    assert explain([gene(1, *RICE)]) == cut + "\n```\n\n" + agent_c_explainer.CUT_OFF_NOTE


# As graphdb/domains/names.tsv.gz gives them
NAMES = {
    "Pfam:PF00016": "Ribulose bisphosphate carboxylase large chain, catalytic domain",
    "Pfam:PF00051": "Kringle domain",
    "Pfam:PF02427": "Photosystem I reaction centre subunit IV / PsaE",
    "InterPro:IPR003375": "Photosystem I PsaE, reaction centre subunit IV",
}
# The live photosynthesis query of 2026-11-29
PHOTOSYNTHESIS_CYPHER = (
    "MATCH (g:Gene)-[:HAS_DOMAIN]->(d:Domain) "
    "WHERE g.species_taxon IN ['3055', '3218', '4530'] "
    "AND (d.domain_id IN ['Pfam:PF00016', 'Pfam:PF00051'] "
    "OR g.name =~ '(?i).*(PSB|PSA|RUB|RBCS).*') "
    "RETURN g as gene, collect(DISTINCT d.domain_id) as domains, "
    "g.species_taxon as species LIMIT 300"
)


def test_the_prompt_names_the_domains_of_the_query_and_the_listed_genes(sent):
    """
    Regression, 2026-11-29: given domain IDs only, Agent C called Pfam:PF00016
    and PF00051 "likely chlorophyll-binding", and PF02427 "PSI subunit III".
    """
    psae = {**gene(1, *ALGA), "name": "PSAE",
            "domains": ["Pfam:PF02427", "InterPro:IPR008990", "InterPro:IPR003375"]}
    # IPR008990 as a Domain node without a name
    explain([psae], cypher=PHOTOSYNTHESIS_CYPHER,
            domain_names={**NAMES, "InterPro:IPR008990": ""})

    assert (
        "Names of the protein domains the search looked for or the genes above carry, "
        "from the graph:\n"
        "- Pfam:PF00016: Ribulose bisphosphate carboxylase large chain, catalytic domain\n"
        "- Pfam:PF00051: Kringle domain\n"
        "- Pfam:PF02427: Photosystem I reaction centre subunit IV / PsaE\n"
        "- InterPro:IPR008990: no name in the graph\n"
        "- InterPro:IPR003375: Photosystem I PsaE, reaction centre subunit IV\n"
    ) in sent["messages"][0]["content"]


def test_a_domain_the_graph_lacks_is_named_as_such(sent):
    explain([gene(1, *RICE)], cypher="MATCH (d:Domain {domain_id: 'Pfam:PF99999'})",
            domain_names={})
    assert "- Pfam:PF99999: not in the graph\n" in sent["messages"][0]["content"]


def test_without_looked_up_names_the_prompt_lists_no_names(sent):
    explain([{**gene(1, *ALGA), "domains": ["Pfam:PF02427"]}], domain_names=None)
    assert "Names of the protein domains" not in sent["messages"][0]["content"]


def test_domains_mentioned_are_those_of_the_query_then_of_the_listed_genes():
    genes = [{**gene(n, *RICE), "domains": [f"Pfam:PF{n:05d}", "Pfam:PF00051"]}
             for n in range(1, 26)]
    genes[0]["domains"] = [f"Pfam:PF1000{k}" for k in range(1, 8)]  # 7: the line shows 5

    ids = agent_c_explainer.domains_mentioned(genes, "WHERE d.domain_id = 'Pfam:PF00051'")

    # Genes 21 to 25 are not listed, so their domains are not mentioned
    assert ids == (["Pfam:PF00051"]
                   + [f"Pfam:PF1000{k}" for k in range(1, 6)]
                   + [f"Pfam:PF{n:05d}" for n in range(2, 21)])


def test_agent_c_is_told_that_absence_from_the_results_is_not_absence_from_a_genome(sent):
    """
    Regression, 2026-11-29: Agent C called PsbR (Pfam:PF04725) absent in the
    green alga, which has a gene with it; the search had not found that gene.
    """
    explain([gene(1, *ALGA)])
    system = " ".join(sent["system"].split())
    assert "A gene or domain missing from them is not evidence that a species lacks it" in system
    assert "do not guess what a domain is from its ID" in system


def test_the_single_gene_prompt_names_its_domains(sent):
    brca2 = {**BRCA2, "domains": ["Pfam:PF09103", "InterPro:IPR015252"],
             "domain_names": {"Pfam:PF09103": "BRCA2, oligonucleotide/oligosaccharide-binding, "
                                              "domain 1"}}

    agent_c_explainer.explain_single_gene(brca2)

    assert ("Domains: Pfam:PF09103 (BRCA2, oligonucleotide/oligosaccharide-binding, "
            "domain 1), InterPro:IPR015252\n") in sent["messages"][0]["content"]
    assert "do not guess what a domain is from its ID" in " ".join(sent["system"].split())
