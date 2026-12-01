# Data model

## Node

| Field | Meaning |
|---|---|
| `id` | `E-####`, allocated once and never reused. Pruned ids stay retired so a later node cannot inherit them. |
| `type` | one of the closed types in `assets/entity-types.json` |
| `label` | the surface form the paper uses; the display name |
| `aliases` | other surface forms proven to name the same object (recorded, not guessed) |
| `cluster_id` | alignment cluster (`C-####`) |
| `sources` | every `source_id` that mentions it; more than one means a cross-paper concept |
| `mentions` | at least one; each with `source_id`, `paragraph_id`, verbatim `quote`, offsets, status |
| `attributes` | free-form facts that belong to the node itself (not to a claim) |
| `metric`, `value` | result nodes only: the measure and the reported number |
| `grounding_basis` | required when the label itself is not in the quote (e.g. a value grounded in a table cell whose metric comes from the header) |
| `derived_from` | `rule` (proposed by the extractor) or `agent` (added or repaired by the reading agent) |

Result nodes are always scoped to one paper. That is a hard rule, not a default.

## Edge

| Field | Meaning |
|---|---|
| `id` | `R-####`, same stability rule as nodes |
| `type` | closed relation vocabulary |
| `subject` / `object` | node ids; endpoint types must be allowed by the relation definition |
| `direction` | always `subject_to_object`; `direction_note` explains reversible wording |
| `condition` | the split / dataset / setting / model size the claim holds under; "not stated in the quoted sentence" when absent |
| `condition_reported` | `true` only when the quote states the condition |
| `evidence` | `source_id`, `paragraph_id`, verbatim `quote`, offsets, `strength`, `voice`, `cue` |
| `asserted` | `false` for inferred edges |
| `cue_justification` | required when the quote contains no cue for the relation type |

## Coordinates

`start`/`end` index the **whitespace-normalised paragraph text**. The invariant
`paragraph_text[start:end] == quote` is what `validate` checks; anything else is a
defect, not a formatting preference.

## Paragraph identity

| Origin | Meaning |
|---|---|
| `jats_p_id` | the publisher emitted `<p id="…">`; used verbatim |
| `synthesized_section_ordinal` | `<section-id>-p<NNN>`, derived from the enclosing section and the paragraph ordinal |
| `material_json_id` | the paragraph JSON supplied an id |
| `synthesized_sequence` | no id anywhere; a positional id was created and flagged |

None of these is a PDF page. `validate` fails a record that claims a `page` field.

## Exports

`graph.json` (canonical), `nodes.jsonl` / `edges.jsonl` (streaming), `graph.dot`,
`graph.mmd`, `graph.svg`, `graph.png` + `graph.caption.txt`, `graph.trig`,
`graph.jsonld`, `provenance.json`, `alignment.json`, `conflicts.json`,
`validation.json`, `queries.json`, `manifest.json`.
