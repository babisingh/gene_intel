"""
Streaming GTF/GFF3 parser.

Reads the file line by line — never loads the full file into memory.
Human GTF is ~1.4GB uncompressed; streaming is non-negotiable.

Yields: dict with keys matching the :Gene/:Transcript/:Feature schema
        (see graph_models.py for the full shape)

Connected to:
  - dialect_detector.py: determines which parse_col9() strategy to use
  - feature_extractor.py: consumes yielded records to build graph node dicts
"""

import gzip
import re
from typing import Generator, Dict


RELEVANT_FEATURE_TYPES = frozenset({
    "gene", "transcript", "CDS", "exon",
    "UTR", "five_prime_utr", "three_prime_utr",
    "start_codon", "stop_codon",
})

# NCBI GFF3 gives a non-coding gene's RNA a row of its own type, with the
# gene as Parent and the exons as its children. feature_extractor.py reads
# these rows as transcripts. Ensembl GTF calls every transcript "transcript".
# These are the types in E. coli's file, the only GFF3 one; it has no mRNA
# rows, as its CDS rows hang off the gene.
GFF3_RNA_TYPES = frozenset({"tRNA", "rRNA", "ncRNA"})

# NCBI GFF3 also gives a pseudogene a row type of its own, "pseudogene" in
# place of "gene", with an ID=gene-... like a gene row's and
# gene_biotype=pseudogene. feature_extractor.py reads it as a gene. Ensembl
# GTF has a "gene" row for a pseudogene, so this type is read from GFF3 only.
GFF3_PSEUDOGENE_TYPE = "pseudogene"


def parse_gtf_streaming(filepath: str, dialect: str) -> Generator[Dict, None, None]:
    """
    Yields one parsed record per GTF/GFF3 line.
    Handles both .gtf and .gtf.gz files transparently.
    """
    relevant = RELEVANT_FEATURE_TYPES
    if dialect == "ncbi_gff3":
        relevant = RELEVANT_FEATURE_TYPES | GFF3_RNA_TYPES | {GFF3_PSEUDOGENE_TYPE}
    opener = gzip.open if filepath.endswith(".gz") else open
    with opener(filepath, "rt") as f:
        for line in f:
            if line.startswith("#") or line.strip() == "":
                continue
            # maxsplit=8 so that col9 captures the full attribute string even
            # if it contains tab characters (non-standard but seen in practice).
            parts = line.rstrip("\n").split("\t", 8)
            if len(parts) < 9:
                continue

            chrom, source, f_type, start, end, score, strand, frame, col9 = parts

            # Only process feature types we care about
            if f_type not in relevant:
                continue

            attrs = (
                parse_ensembl_col9(col9)
                if dialect == "ensembl_gtf"
                else parse_ncbi_col9(col9)
            )

            yield {
                "feature_type": f_type,
                "chromosome":   chrom,
                "start":        int(start),
                "end":          int(end),
                "strand":       strand,
                "attributes":   attrs,
                # GTF and GFF3 coordinates are 1-based and include both
                # ends, so a CDS row from 100 to 102 is one 3 bp codon.
                "length":       int(end) - int(start) + 1,
            }


def parse_ensembl_col9(col9: str) -> Dict:
    """
    Parses Ensembl GTF attribute string.
    Example: gene_id "ENSG00000139618"; gene_name "BRCA2"; db_xref "Pfam:PF00082";

    Handles both space-separated (standard) and tab-separated (non-standard) key-value pairs.
    Falls back to a regex scan for gene_id and transcript_id if the split-based parse
    misses them (e.g. malformed whitespace in the attribute string).
    """
    attrs: Dict = {}
    for field in col9.split(";"):
        field = field.strip()
        if not field:
            continue
        # Try splitting on first whitespace (space or tab)
        parts = re.split(r'\s+', field, maxsplit=1)
        if len(parts) == 2:
            key = parts[0].strip()
            val = parts[1].strip().strip('"')
            if not key:
                continue
            # db_xref and tag can appear several times: collect them as
            # lists. A transcript's tags include "Ensembl_canonical", which
            # is often not its last tag.
            if key in ("db_xref", "tag"):
                attrs.setdefault(key, []).append(val)
            else:
                attrs[key] = val

    # Safety fallback: if gene_id or transcript_id were not captured by the loop
    # above (e.g. unusual whitespace), extract them via regex directly.
    if "gene_id" not in attrs:
        m = re.search(r'gene_id\s+"([^"]+)"', col9)
        if m:
            attrs["gene_id"] = m.group(1)
    if "transcript_id" not in attrs:
        m = re.search(r'transcript_id\s+"([^"]+)"', col9)
        if m:
            attrs["transcript_id"] = m.group(1)

    return attrs


def parse_ncbi_col9(col9: str) -> Dict:
    """
    Parses NCBI GFF3 attribute string.
    Example: ID=gene-b0001;Name=thrL;Dbxref=UniProtKB/Swiss-Prot:P0AD86,Pfam:PF01030

    ID and Parent become the keys a GTF line has. ID=gene-b0001 or
    Parent=gene-b0001 gives gene_id b0001, and ID=rna-b0202 or
    Parent=rna-b0202 gives transcript_id rna-b0202. So an RNA row gets
    transcript_id and gene_id, its exon gets transcript_id, and a CDS row of
    a bacterial gene, which hangs off the gene, gets gene_id and keeps its
    own ID (cds-...).
    """
    attrs: Dict = {}
    for field in col9.split(";"):
        field = field.strip()
        if "=" not in field:
            continue
        key, val = field.split("=", 1)
        if key == "Dbxref":
            attrs["db_xref"] = val.split(",")
        elif key in ("ID", "Parent") and val.startswith("gene-"):
            attrs["gene_id"] = val[len("gene-"):]
        elif key in ("ID", "Parent") and val.startswith("rna-"):
            attrs["transcript_id"] = val
        elif key == "Name":
            attrs["gene_name"] = val
        else:
            attrs[key] = val
    return attrs
