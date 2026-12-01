#!/usr/bin/env python3
"""Build the demo case package from two real open-access JATS articles.

This mirrors the input shape described in the challenge runtime contract:

    case.json               case id, materials, output_contract
    task.md                 the instruction handed to the agent
    corpus-manifest.json    per-paper DOI, authors, source hash, licence
    material.json           paragraph index across BOTH papers
    primary-material.json   paper 1 paragraphs
    secondary-material.json paper 2 paragraphs
    primary-publisher.xml   original JATS of paper 1
    secondary-publisher.xml original JATS of paper 2

The two papers are genuinely independent publications; the only shared name
between them is the "primary"/"secondary" role, never the DOI or the authors.

Usage:  python tools/build_demo_case.py --raw demo/raw --out demo/input
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "submission", "scripts"))

import kg_parse  # noqa: E402
from kg_common import norm_ws, write_json, write_text  # noqa: E402

PAPERS = [
    ("pmc11419662.xml", "primary"),
    ("pmc12840248.xml", "secondary"),
]

OUTPUT_CONTRACT = {
    "type": "object",
    "required": ["case_id", "status", "graph", "queries", "evidence", "alignment", "conflicts", "uncertainty"],
    "properties": {
        "case_id": {"type": "string", "description": "identifier from the input case.json"},
        "status": {"type": "string", "enum": ["success", "partial", "unable"],
                   "description": "honest run status"},
        "graph": {"type": "object", "description": "nodes and edges with bound evidence"},
        "nodes": {"type": "array", "description": "entity nodes"},
        "edges": {"type": "array", "description": "typed relations"},
        "queries": {"type": "array", "description": "at least three executed queries with results"},
        "evidence": {"type": "array", "description": "one record per claim with source, paragraph and quote"},
        "alignment": {"type": "object", "description": "merge decisions with their justification"},
        "conflicts": {"type": "array", "description": "kept-separate or contradictory findings"},
        "sources": {"type": "array", "description": "provenance of each paper"},
        "uncertainty": {"type": "array", "description": "what the run could not establish"},
        "statistics": {"type": "object", "description": "counts by node and edge type"},
    },
}

TASK = """# Literature knowledge graph over two papers

Build one evidence-bound knowledge graph from the two supplied papers and answer
questions from it.

Requirements

1. Extract scientific objects (method, dataset, task, metric, result, researcher,
   condition) that really appear in the text. Keep the original wording.
2. Extract only relations the text supports, with a relation type, a direction and
   the conditions that apply. Co-occurrence is not a relation.
3. Bind every node and every edge to its paper (`source_id`), the JATS paragraph id
   (`paragraph_id`) and a short verbatim quote. Paragraph ids are paragraph ids,
   not PDF page numbers.
4. Align the same object across the two papers when the evidence allows it, and
   record when it does not. Do not merge two papers' numbers into one conclusion.
5. Answer at least three real questions, showing the result subgraph, the evidence,
   and the relations you cannot decide.
6. State honestly what the material does not report.
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw", default="demo/raw")
    parser.add_argument("--out", default="demo/input")
    args = parser.parse_args()

    os.makedirs(args.out, exist_ok=True)
    papers = []
    for file_name, role in PAPERS:
        path = os.path.join(args.raw, file_name)
        parsed = kg_parse.parse_jats(path)
        meta = parsed["meta"]
        papers.append({"role": role, "file": file_name, "parsed": parsed, "meta": meta,
                       "xml_name": "%s-publisher.xml" % role})
        shutil.copyfile(path, os.path.join(args.out, "%s-publisher.xml" % role))

    manifest = {"corpus_version": "demo-1.0", "papers": []}
    material = {"corpus_version": "demo-1.0",
                "note": "Paragraph index across both papers. IDs come from the JATS body; "
                        "the publisher emitted no <p id>, so IDs are section + ordinal and "
                        "that origin is recorded per paragraph.",
                "papers": []}
    for paper in papers:
        meta = paper["meta"]
        entry = {
            "role": paper["role"],
            "doi": meta.get("doi"),
            "title": meta.get("title"),
            "authors": meta.get("authors"),
            "year": meta.get("year"),
            "journal": meta.get("journal"),
            "license": meta.get("license"),
            "license_url": meta.get("license_url"),
            "source_sha256": paper["parsed"]["sha256"],
            "file": paper["xml_name"],
            "paragraph_count": len(paper["parsed"]["paragraphs"]),
        }
        manifest["papers"].append(entry)
        paragraphs = [
            {"paragraph_id": p["paragraph_id"], "section": p["section"], "kind": p["kind"],
             "text": p["text"]}
            for p in paper["parsed"]["paragraphs"]
        ]
        write_json(os.path.join(args.out, "%s-material.json" % paper["role"]), {
            "doi": entry["doi"], "title": entry["title"], "authors": entry["authors"],
            "license": entry["license"], "paragraphs": paragraphs,
        })
        material["papers"].append({
            "doi": entry["doi"], "title": entry["title"],
            "paragraphs": [
                {"source_id": entry["doi"], **p} for p in paragraphs
            ],
        })

    write_json(os.path.join(args.out, "corpus-manifest.json"), manifest)
    write_json(os.path.join(args.out, "material.json"), material)
    case = {
        "case_id": "demo-re-pair-2024",
        "title": "Two relation-extraction papers: shared benchmarks, different settings",
        "language": ["en"],
        "materials": [
            {"name": "primary-publisher.xml", "kind": "jats", "role": "primary"},
            {"name": "secondary-publisher.xml", "kind": "jats", "role": "secondary"},
            {"name": "material.json", "kind": "paragraph-index"},
            {"name": "primary-material.json", "kind": "paragraph-json", "role": "primary"},
            {"name": "secondary-material.json", "kind": "paragraph-json", "role": "secondary"},
            {"name": "corpus-manifest.json", "kind": "manifest"},
        ],
        "output_contract": OUTPUT_CONTRACT,
    }
    write_json(os.path.join(args.out, "case.json"), case)
    write_text(os.path.join(args.out, "task.md"), TASK)
    print(json.dumps({"out": os.path.abspath(args.out), "papers": [
        {"role": p["role"], "doi": p["meta"].get("doi"), "paragraphs": len(p["parsed"]["paragraphs"]),
         "title": (p["meta"].get("title") or "")[:70]} for p in papers]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
