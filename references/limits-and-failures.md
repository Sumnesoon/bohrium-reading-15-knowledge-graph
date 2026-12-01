# Limits and failure handling

## Boundaries of the skill

| Situation | What happens | Why it is honest |
|---|---|---|
| PDF only, no text layer | no source is built; `uncertainty` says PDF text extraction is out of scope | guessing text from a PDF is fabrication; run `pdf-text-tool`/OCR first and pass paragraph JSON |
| JATS table cells | table cells are not turned into numbers; table and figure **captions** are parsed and can carry evidence | a cell without its header cannot be attributed to a metric without inventing the header |
| Equations and subscripts | inline maths is linearised by the publisher (`1 × 10−5`); the quote keeps whatever the parsed text has | the raw XML is the reference; the skill never rewrites characters it cannot see |
| Scanned or broken XML | `code=bad_xml`, the file is named, other sources still parse | a partial graph with a stated gap beats a silent one |
| Missing DOI/authors | `source_id` falls back to a content hash; `provenance` shows `null` | identifiers are never invented |
| A quote that is a paraphrase | bound to the longest verbatim word window, marked `repaired` | the reviewer sees exactly which words were actually in the paper |
| A quote that is not in the paper | `unverified`, validation error, `status=partial` | the record stays visible so it can be fixed, not hidden |
| Homonym acronym | two nodes, `kept_separate` with both expansions | merging them would be silent data loss |
| Conflicting numbers | two paper-scoped results + a conflict record | averaging across conditions invents a result neither paper reports |

## Command failure contract

`kg_tool.py` returns `0` for `ok|success|partial|fail` payloads, `2` for a structured
`KGError` (`code`, `message`, `hint`) and `3` for an unexpected error (with the last
few traceback lines). It never exits 0 with a silent partial result.

| `code` | Meaning |
|---|---|
| `no_sources` | nothing parseable in the input directory |
| `input_missing` | the input directory does not exist |
| `not_found` | a required file is missing |
| `bad_json` / `bad_xml` | a file could not be parsed |
| `no_paragraphs` | the file parsed but carries no paragraph text |
| `asset_missing` | a vocabulary/schema asset is missing |
| `state_missing` | `build` was not run before `bind`/`finish` |

## Budget notes

The whole pipeline is CPU-only and takes seconds per paper: ~0.1 s to parse a
50-paragraph JATS article, well under a second for extraction, binding, validation,
queries and export. Rendering is the slowest step and is optional
(`--no-figures`).

## What the skill deliberately does not claim

- It does not measure a score against any benchmark, and it must not be described as
  having done so.
- It does not claim that a demo corpus's results transfer to another corpus.
- It does not replace a reader: the rule layer proposes, the agent decides, the
  validator checks. A graph accepted without reading the draft is a scaffold, and the
  report says `derived_from=rule` for every such element.
