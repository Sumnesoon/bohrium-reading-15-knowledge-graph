# Evidence and provenance

## What a claim needs

Every node mention and every edge evidence needs three things that can be checked
independently:

1. **paper** — `source_id` (the DOI when the paper has one, otherwise a content hash);
2. **location** — `paragraph_id`, a JATS paragraph id, with its origin recorded;
3. **text** — a short verbatim quote, with character offsets into the normalised
   paragraph.

`validate` re-derives (3) from the paragraph text through the offsets. If
`paragraph_text[start:end] != quote`, the record fails `V07`/`V08` regardless of what
the record itself says.

## Binding states

| Status | Meaning | What to do |
|---|---|---|
| `verified` | the quote is an exact substring of the paragraph | nothing |
| `repaired` | the submitted quote was a paraphrase; the longest verbatim word window was bound and the reason recorded | read the bound quote; if it no longer supports the claim, replace the edge |
| `unverified` | nothing matched | an error: supply the sentence that actually states the relation |

Repair is deliberately conservative: it shortens to text that exists, it never
rewrites the paper's words, and the shortened quote is visible to the reviewer.

## Evidence strength

- **direct** — the paper states this about its own work: *we propose / our method /
  results show*, or a results table of the paper itself.
- **indirect** — the paper states it while relaying another group's work: *X et al.
  report / previous work*. The relation is real but the evidence belongs to a
  secondary statement.
- **inferred** — the entities co-occur and the relation is the reader's inference.
  Such an edge must set `asserted=false`; queries list it under `undetermined` and
  the report never counts it as a finding.

## Voice

`voice` (`own` / `other` / `neutral`) plus `voice_reason` records who is speaking.
It is what stops "Zhang et al. propose ZS-BERT" from becoming a claim of the authors
in front of you.

## Paragraph ids are not pages

The input package carries JATS paragraph ids. It does not carry PDF page numbers, and
the skill never invents them: `V17_no_pdf_page_claims` rejects a `page` field. When a
case also supplies a PDF, page numbers must come from that PDF's own text layer, and
the page must be recorded as a second anchor, not substituted for the paragraph id.

## Provenance file

`provenance.json` lists, per source: `source_id`, role, title, authors, DOI, year,
journal, licence, licence URL, file name, sha256, paragraph count, the distribution of
`paragraph_id_origin`, and parse status. That is the chain from a quote back to the
exact file the quote came from.
