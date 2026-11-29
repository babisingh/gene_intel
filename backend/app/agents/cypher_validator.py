from __future__ import annotations

"""
Cypher Validator — Whitelist-based safety gate.

Prevents Agent A from executing Cypher that:
  - References hallucinated node labels (e.g. :Protein instead of :Domain)
  - References hallucinated property names (e.g. g.sequence_length)
  - Contains destructive operations (DELETE, DROP, SET on schema)
  - Exceeds safe LIMIT bounds
  - Filters on an OPTIONAL MATCH, which remove no genes

It also quotes integer taxon IDs and chromosomes (g.species_taxon = 9606
becomes g.species_taxon = '9606'), because the graph stores both as strings and
an integer never matches them, and it drops the arrow from CO_LOCATED_WITH
relationships, because each pair of neighbours has one, pointing from the gene
that starts first. validate_cypher returns the rewritten query.

This is NOT a full Cypher parser — it's a targeted safety net using regex.
A real Cypher AST parser would be overkill for MVP.

Connected to:
  - agent_a_semantic.py: all generated Cypher passes through here before execution
  - bio_dictionary.py: ALLOWED_* whitelists sourced from there
"""

import logging
import re
from app.agents.bio_dictionary import (
    ALLOWED_NODE_LABELS,
    ALLOWED_GENE_PROPERTIES,
    ALLOWED_DOMAIN_PROPERTIES,
    ALLOWED_RELATIONSHIP_TYPES,
    ALLOWED_TRANSCRIPT_PROPERTIES,
)

logger = logging.getLogger(__name__)

FORBIDDEN_PATTERNS = [
    (r"\bDELETE\b", "Destructive DELETE operation not allowed"),
    (r"\bDROP\b",   "Destructive DROP operation not allowed"),
    (r"\bREMOVE\b", "Destructive REMOVE operation not allowed"),
    (r"\bSET\s+[a-z]", "SET operations not allowed in search queries"),
    (r"\bCREATE\b", "CREATE operations not allowed in search queries"),
    (r"\bMERGE\b",  "MERGE operations not allowed in search queries"),
]

# A WHERE or a {property: value} map on an OPTIONAL MATCH removes no rows: a
# row it does not match is kept, with nulls. Agent A uses OPTIONAL MATCH to
# list each gene's domains, and on 2026-11-29 it put the species filter in a
# WHERE on it, so a search for Xenopus genes returned 300 human genes. The
# OPTIONAL MATCH ends at the next clause keyword; a WHERE or "{" before that
# belongs to it.
_OPTIONAL_MATCH_FILTER_RE = re.compile(
    r"\bOPTIONAL\s+MATCH\b(?:(?!\b(?:MATCH|WITH|RETURN|UNWIND|CALL|UNION)\b)[^{])*?(?:\bWHERE\b|\{)",
    re.IGNORECASE | re.DOTALL,
)
OPTIONAL_MATCH_FILTER_ERROR = (
    "A WHERE or {property: value} on an OPTIONAL MATCH removes no genes, because an "
    "OPTIONAL MATCH keeps the genes it does not match. Put every condition in a MATCH "
    "or in the WHERE right after a MATCH, and use OPTIONAL MATCH (g)-[:HAS_DOMAIN]->(d:Domain), "
    "with no filter, just before the RETURN, only to list each gene's domains."
)

# Transcript properties come from bio_dictionary: until 2026-11-29 this list
# had its own copy without is_canonical, so a query that kept to each gene's
# canonical transcript was rejected.
ALL_ALLOWED_PROPS = (
    ALLOWED_GENE_PROPERTIES
    | ALLOWED_DOMAIN_PROPERTIES
    | ALLOWED_TRANSCRIPT_PROPERTIES
    | {"distance_bp", "taxon_id", "name", "common_name", "kingdom"}
)

# ── Integer literals for string properties ───────────────────────────────────
# Gene.species_taxon and Species.taxon_id hold strings such as '9606', and
# Gene.chromosome strings such as '17' or 'X'. Neo4j never treats a string as
# equal to a number, so g.species_taxon = 9606 or g.chromosome = 17 matches
# nothing. Agent A's prompt gives these types, but Claude does not always
# follow them, so integer literals compared with these properties are quoted
# here before the query runs.

STRING_ID_PROPERTIES = ("species_taxon", "taxon_id", "chromosome")

# String literals, quoted identifiers and comments. They are hidden while the
# rewrites below run, so nothing inside them changes.
_OPAQUE_RE = re.compile(
    r"""
      '(?:[^'\\]|\\.)*'     # 'string'
    | "(?:[^"\\]|\\.)*"     # "string"
    | `[^`]*`               # `quoted identifier`
    | //[^\n]*              # line comment
    | /\*.*?\*/             # block comment
    """,
    re.VERBOSE | re.DOTALL,
)
_HIDDEN = "\x00"


def _rewrite_outside_opaque_text(cypher: str, rewrite) -> str:
    """
    Run rewrite on the query with its string literals, quoted identifiers and
    comments hidden, then put them back, so nothing inside them changes. A
    query that already holds the placeholder character comes back unchanged.
    """
    if _HIDDEN in cypher:
        return cypher

    hidden: list[str] = []

    def hide(match: re.Match) -> str:
        hidden.append(match.group(0))
        return _HIDDEN

    text = rewrite(_OPAQUE_RE.sub(hide, cypher))
    restore = iter(hidden)
    return re.sub(_HIDDEN, lambda _: next(restore), text)


_STRING_ID_KEY = "(?:" + "|".join(STRING_ID_PROPERTIES) + ")"
_STRING_ID_PROP = r"\b[A-Za-z_]\w*\s*\.\s*" + _STRING_ID_KEY + r"\b"   # g.species_taxon
_INTEGER = r"(?<![\w.'])\d+(?![\w.'])"                                  # 9606, not 9606.5
_EQUALITY = r"\s*(?:=|<>)\s*"

_STRING_ID_COMPARISONS = [
    # g.species_taxon = 9606, s.taxon_id <> 9606, g.chromosome = 17
    re.compile(rf"(?P<pre>{_STRING_ID_PROP}{_EQUALITY})(?P<num>{_INTEGER})"),
    # 9606 = g.species_taxon
    re.compile(rf"(?P<num>{_INTEGER})(?P<post>{_EQUALITY}{_STRING_ID_PROP})"),
    # (s:Species {taxon_id: 9606}), (g:Gene {species_taxon: 9606, chromosome: 17})
    re.compile(rf"(?P<pre>[{{,]\s*{_STRING_ID_KEY}\s*:\s*)(?P<num>{_INTEGER})"),
]
# g.species_taxon IN [9606, 10090], g.chromosome IN [1, 2]
_STRING_ID_IN_LIST_RE = re.compile(rf"(?P<pre>{_STRING_ID_PROP}\s+(?i:IN)\s*\[)(?P<items>[^\[\]]*)\]")
# List items that are all integers or (hidden) strings, e.g. 9606, '10090'
_LITERAL_ITEMS_RE = re.compile(rf"\s*(?:(?:\d+|{_HIDDEN})\s*(?:,\s*(?:\d+|{_HIDDEN})\s*)*)?")


def quote_integer_literals(cypher: str) -> str:
    """
    Quote integer literals that are compared with a taxon ID or a chromosome,
    which the graph stores as strings:

        g.species_taxon = 9606            ->  g.species_taxon = '9606'
        g.species_taxon IN [9606, 10090]  ->  g.species_taxon IN ['9606', '10090']
        (s:Species {taxon_id: 9606})      ->  (s:Species {taxon_id: '9606'})
        g.chromosome = 17                 ->  g.chromosome = '17'

    Text inside string literals, quoted identifiers and comments is not
    touched, and neither is anything other than a plain integer literal:
    toInteger(g.species_taxon) = 9606 already works, and a computed list
    is left as it is.
    """
    quoted = 0

    def quote(match: re.Match) -> str:
        nonlocal quoted
        quoted += 1
        parts = match.groupdict()
        return f"{parts.get('pre') or ''}'{parts['num']}'{parts.get('post') or ''}"

    def quote_items(match: re.Match) -> str:
        nonlocal quoted
        items = match.group("items")
        if not _LITERAL_ITEMS_RE.fullmatch(items):
            return match.group(0)
        quoted += len(re.findall(r"\d+", items))
        return match.group("pre") + re.sub(r"\d+", r"'\g<0>'", items) + "]"

    def rewrite(text: str) -> str:
        for pattern in _STRING_ID_COMPARISONS:
            text = pattern.sub(quote, text)
        return _STRING_ID_IN_LIST_RE.sub(quote_items, text)

    result = _rewrite_outside_opaque_text(cypher, rewrite)
    if quoted:
        logger.info("Quoted %d integer taxon ID or chromosome literal(s) in generated Cypher", quoted)
    return result


# ── Neighbour links have no direction ────────────────────────────────────────
# Each pair of neighbouring genes has one CO_LOCATED_WITH relationship, which
# points from the gene that starts first on the chromosome (the direction
# neighborhood_builder.py gives it), so a pattern with an arrow finds only the
# neighbours on one side. On 2026-11-29 Agent A wrote
# (g)-[r:CO_LOCATED_WITH]->(n:Gene) for the example search for homeobox genes
# next to another homeobox gene, and it returned 140 of the 199 genes.

# -[r:CO_LOCATED_WITH]->, <-[:CO_LOCATED_WITH {distance_bp: 500}]-,
# -[:CO_LOCATED_WITH*1..2]->, and the same without an arrow. A relationship
# that may also be another type, as in [:CO_LOCATED_WITH|HAS_DOMAIN], does not
# match.
_NEIGHBOUR_LINK_RE = re.compile(
    r"(?P<left><\s*)?-\s*\[(?P<body>\s*(?:[A-Za-z_]\w*\s*)?:\s*CO_LOCATED_WITH\b[^\[\]|]*)\]\s*-(?P<right>\s*>)?"
)


def undirect_neighbour_links(cypher: str) -> str:
    """
    Drop the arrow from CO_LOCATED_WITH relationships:

        (g)-[r:CO_LOCATED_WITH]->(n:Gene)  ->  (g)-[r:CO_LOCATED_WITH]-(n:Gene)
        (g)<-[:CO_LOCATED_WITH]-(n:Gene)   ->  (g)-[:CO_LOCATED_WITH]-(n:Gene)

    Text inside string literals, quoted identifiers and comments is not
    touched, and other relationships keep their arrows.
    """
    dropped = 0

    def drop_arrow(match: re.Match) -> str:
        nonlocal dropped
        if not (match.group("left") or match.group("right")):
            return match.group(0)
        dropped += 1
        return f"-[{match.group('body')}]-"

    result = _rewrite_outside_opaque_text(cypher, lambda text: _NEIGHBOUR_LINK_RE.sub(drop_arrow, text))
    if dropped:
        logger.info("Dropped the arrow from %d CO_LOCATED_WITH relationship(s) in generated Cypher", dropped)
    return result


def validate_cypher(cypher: str) -> dict:
    """
    Returns: {"valid": bool, "error": str | None, "cypher": str}

    "cypher" is the query to run: the input with integer taxon IDs and
    chromosomes quoted by quote_integer_literals and the arrows dropped from
    CO_LOCATED_WITH by undirect_neighbour_links. The checks below run on that
    text.
    """
    cypher = undirect_neighbour_links(quote_integer_literals(cypher))
    return {**_check(cypher), "cypher": cypher}


def _check(cypher: str) -> dict:
    """
    Returns: {"valid": bool, "error": str | None}
    """
    cypher_upper = cypher.upper()

    # 1. Block destructive operations
    for pattern, message in FORBIDDEN_PATTERNS:
        if re.search(pattern, cypher, re.IGNORECASE):
            return {"valid": False, "error": message}

    # 2. Check for RETURN clause (all queries must return something)
    if "RETURN" not in cypher_upper:
        return {"valid": False, "error": "Query must contain a RETURN clause"}

    # 3. Check LIMIT exists
    if "LIMIT" not in cypher_upper:
        return {"valid": False, "error": "Query must contain a LIMIT clause (max 300)"}

    # 4. Check node labels used in the query are in the whitelist
    # Strip string literals first to avoid false positives (e.g. 'Pfam:PF00069')
    cypher_no_strings = re.sub(r"'[^']*'", "''", cypher)
    cypher_no_strings = re.sub(r'"[^"]*"', '""', cypher_no_strings)
    # Extract node labels: patterns like (:Label) or (alias:Label) — inside round brackets
    # Exclude relationship types which appear inside square brackets [...]
    cypher_no_rel_types = re.sub(r'\[[^\]]*\]', '[]', cypher_no_strings)
    used_labels = set(re.findall(r':([A-Z][A-Za-z]+)', cypher_no_rel_types))
    all_allowed = ALLOWED_NODE_LABELS | ALLOWED_RELATIONSHIP_TYPES
    unknown_labels = used_labels - all_allowed
    if unknown_labels:
        return {"valid": False, "error": f"Unknown node label(s): {unknown_labels}"}

    # 5. Check property names (g.something, d.something, etc.)
    used_props = set(re.findall(r'\b[a-z]\.[a-z_]+\b', cypher))
    prop_names = {p.split(".")[1] for p in used_props if "." in p}
    unknown_props = prop_names - ALL_ALLOWED_PROPS
    if unknown_props:
        return {
            "valid": False,
            "error": (
                f"Unknown property name(s): {unknown_props}. "
                f"Allowed: {sorted(ALL_ALLOWED_PROPS)}"
            ),
        }

    # 6. No filter on an OPTIONAL MATCH; keywords inside strings and comments
    # do not count
    if _OPTIONAL_MATCH_FILTER_RE.search(_OPAQUE_RE.sub("''", cypher)):
        return {"valid": False, "error": OPTIONAL_MATCH_FILTER_ERROR}

    return {"valid": True, "error": None}
