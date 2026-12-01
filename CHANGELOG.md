# Changelog

## 1.0.0 - 2026-11-30

First public release.

- Sources: JATS XML (`<p id>` when present, synthesised section-ordinal ids otherwise,
  origin recorded per paragraph) and paragraph JSON; per-paper DOI/title/authors/
  licence from the JATS front matter or the corpus manifest, never copied across papers.
- Extraction: closed node vocabulary (8 types), metric/condition/task recognisers,
  documented abbreviation pairs, cue-gated relation proposals capped per sentence and
  requiring mention proximity.
- Alignment: per-source cluster members, merge rules M1-M5, keep-separate rules S1-S6,
  conflict records for refused merges and cross-paper numeric differences.
- Evidence: verbatim quote binding with offset proof, conservative repair to the longest
  verbatim word window, `verified/repaired/unverified` states, evidence strength and
  voice.
- Queries: `by_label`, `neighbors`, `edges_between`, `path`, `filter`, `conflicts`,
  `evidence_audit`, `cross_paper`, `coverage`, plus a natural-language fallback.
- Exports: graph.json, nodes/edges JSONL, DOT, Mermaid, SVG, PNG (matplotlib/Pillow/SVG
  fallback chain), TriG, JSON-LD, provenance, alignment, conflicts, validation, manifest.
- Reporting: contract-adaptive `result.json` with `case_id`, honest status, uncertainty
  and change records; deterministic graph bytes across reruns.
- Verification: `scripts/self_test.py` (50 checks on synthetic fixtures) and
  `kg_tool.py check` for package limits.
