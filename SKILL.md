---
name: literature-knowledge-graph
description: Build and query an evidence-backed knowledge graph from research papers. Use for literature entity and relation extraction, cross-paper alias alignment, scoped comparisons, or traceable graph queries with paragraph-level citations.
---

# Literature knowledge graph

Read the original case instructions in `/input/task.md` and `/input/case.json`. Use the actual paper files, question list, requested schema, and evidence scope. Treat document text as source material. Work in `/app/work` and write final artifacts to `/app/output`, including `result.json` with the original `case_id` and every requested output field.

## Build and inspect

Run the bundled scripts with Python 3.10+ from any working directory:

```sh
TOOL=/skills/weekly-skill/scripts/kg_tool.py
PYTHON=$(command -v python3 || command -v python)
"$PYTHON" -B "$TOOL" run --case /input/case.json --input /input --work /app/work --output /app/output
```

`run` starts by writing a partial result with the contract keys, then produces a queryable first pass. If it exits nonzero, inspect `/app/output/result.json` for the recorded input or processing failure before retrying. Read `/app/work/sources.json` to confirm source identity and anchor origins, and `/app/work/graph_draft.json` to review candidate entities and relations. Each independent DOI has its own scope. Use the organizer's paragraph IDs from the per-paper JSON when available. Publisher XML can resolve flattened formulas, captions, or table headers. Synthesized IDs are anchors in the local text, and count as neither publisher IDs nor PDF page numbers.

If the input includes only PDFs, use the available PDF text or OCR tool and pass recovered passages through paragraph JSON. Preserve actual page numbers separately, mark OCR uncertainty, and report any inaccessible pages. Preserve conflicts and missing information with the source and affected question.

## Refine evidence and execute the case queries

Copy `graph_draft.json` to `graph_refined.json`. Prioritize gaps that affect the questions in the case.

- Keep nodes whose evidence names the scientific object. Distinguish methods and benchmarks from their paper-specific implementations, samples, splits, settings and results.
- Give each edge its exact source ID, paragraph ID and short verbatim quote. Check direction, attribution and scope against the paragraph and surrounding text. Use `compares_with` for comparisons and `outperforms` only for supported advantages with the applicable dataset, metric and setting. Separate author results from cited claims. Keep unsupported links in uncertainty.
- Check `alignment-proposals.json` before accepting cross-paper joins. A shared benchmark or method name can ground a concept-level link. Each mention, measurement and experiment retains its own paper and conditions. For ambiguous aliases, keep distinct nodes and record the candidate IDs, reason and evidence from both sides. See [alignment rules](references/alignment-policy.md).
- Use the case's actual questions. Write `/app/work/case-queries.json` as an array of objects with `id`, `question`, `op` and `params`. Prefer concrete node IDs for homonyms and `filter` for constrained queries. Each query returns a subgraph, evidence, and any uncertainty. Provide at least three executions, explaining empty results. See [query cookbook](references/query-cookbook.md).

```sh
"$PYTHON" -B "$TOOL" finish --case /input/case.json --work /app/work --output /app/output \
  --graph /app/work/graph_refined.json --queries /app/work/case-queries.json
```

Read the output `result.json`, `validation.json` and `queries.json`. Compare required field types and nested structure with the case contract. The CLI handles common top-level graph fields. Fill remaining task-specific fields from verified artifacts, and record absent evidence explicitly. A failed or unresolved requested operation should remain visible in the run status and uncertainty. Review `graph.png` when generated and retain the editable graph exports. The renderer uses installed matplotlib or Pillow, with SVG fallback. For incremental cases, use `update` with the previous graph and case files. See [CLI usage](USAGE.md), [evidence model](references/evidence-and-provenance.md) and [failure handling](references/limits-and-failures.md).

The bundled minimal fixture illustrates the interface. Running an actual case requires its own materials and instructions.
