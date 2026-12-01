---
name: literature-knowledge-graph
description: Turn one or more research papers (JATS XML or paragraph JSON) into an evidence-bound knowledge graph - typed entity nodes, typed and directed relations with conditions, a verbatim quote plus paragraph anchor on every node and edge, auditable cross-paper entity alignment, kept-separate conflict records, at least three executed queries, incremental addition of new papers without renumbering, and exports to JSON/JSONL/DOT/Mermaid/SVG/PNG/TriG/JSON-LD. Use for literature knowledge-graph construction, entity-relation extraction with provenance, alias normalisation, claim-evidence binding, graph querying, or evidence-grounded structured reading.
---

# Literature knowledge graph

Four questions decide whether a paper graph is worth anything. This skill answers
each with a mechanism, not a promise:

| Question | Mechanism |
|---|---|
| **抽得准** Is the entity a real scientific object in the paper? | closed node vocabulary (`assets/entity-types.json`), mention evidence for every node, label-groundedness check that re-derives the label from the quote |
| **连得对** Is the relation type, direction and condition what the paper says? | closed relation vocabulary with endpoint type constraints and cue patterns; a relation whose quote contains no cue for its own type is flagged; every edge carries `direction`, `condition`, `condition_reported`, `strength` |
| **对得齐** Are aliases merged and homonyms kept apart? | explicit per-source alignment members, merge rules M1–M5 and keep-separate rules S1–S6 with the evidence for both sides; results are always paper-scoped |
| **查得到、回得去** Can it answer questions and show the receipts? | query operators returning a subgraph + the evidence per element + what could not be decided; every quote re-verified against the parsed paragraph at bind time |

The skill does not invent content. A quote that cannot be found in the paragraph is
kept but marked `unverified` and fails validation; it is never silently repaired
into a claim.

---

## 1. When to use it

Use when the task asks for any of: a knowledge graph / entity-relation graph from
papers, entities and relations with provenance, alias or abbreviation alignment
across papers, claim-evidence binding, graph queries with supporting quotes, or an
incremental literature graph. It fits corpora of one to a few dozen papers in JATS
XML or paragraph JSON.

Not for: PDF-only input with no text layer (extract text first), figure
reproduction, free-form literature review, or translation.

## 2. Inputs

- `/input/case.json` — `case_id`, `materials`, and an `output_contract`
  (a JSON-Schema subset). **The contract is authoritative**: its field names differ
  between cases and the skill maps them (see §9).
- `/input/task.md` — statement, questions, evidence scope.
- Materials, in either flavour:
  - **JATS XML** (`primary-publisher.xml`, `secondary-publisher.xml`, any `*.xml`):
    authoritative paragraph inventory. Paragraph IDs come from `<p id="…">` when the
    publisher emitted one, otherwise from `<section> + ordinal`; the origin is
    recorded per paragraph as `paragraph_id_origin`. **These are paragraph IDs, not
    PDF pages** — never report them as page numbers.
  - **Paragraph JSON** (`material.json`, `*material.json`, or any list/dict of
    paragraph records): IDs are taken as given.
- `corpus-manifest.json` is used only to enrich DOI/title/authors/licence, matched by
  file name or index. A paper's DOI and authors are never copied onto another paper.

All work happens in `--work` (`/app/work`); deliverables go to `--output`
(`/app/output`). `scripts/kg_tool.py` is the only entry point.

## 3. Operating procedure

The evaluator installs this skill under `/skills/weekly-skill`. Every command below is
relative to the directory that holds this `SKILL.md`; set it once:

```bash
SKILL_DIR="${SKILL_DIR:-/skills/weekly-skill}"
TOOL="$SKILL_DIR/scripts/kg_tool.py"
ls "$TOOL" || echo "locate it: ls /skills; find /skills -name kg_tool.py"
```

If the skill lives somewhere else, point `SKILL_DIR` at the directory containing this
file. Run every command with this `TOOL`; never assume the shell's current directory is
the skill directory.

### Step 0 — probe (10 s)

```bash
python "$TOOL" doctor --work /app/work --input /input
```

Records which renderer exists (matplotlib / Pillow / SVG-only) and what the input
actually contains. Report this honestly: a Pillow figure is not a matplotlib figure.

### Step 1 — write an honest partial result, then build (1 command)

```bash
python "$TOOL" init \
  --case /input/case.json --input /input --work /app/work --output /app/output

python "$TOOL" run \
  --case /input/case.json --input /input --work /app/work --output /app/output
```

`init` writes `result.json` with `status=partial` immediately, so a truncated run
still leaves an inspectable deliverable. If the step budget is nearly gone: run `init`,
then `run`, and stop — that already produces a validated, evidence-bound graph and a
contract-shaped `result.json` without the refinement pass. `run` = parse → extract candidates → align →
draft graph → bind → validate → query → export → report. It is safe to stop here: the
result is a complete, validated, evidence-bound graph, just a conservative one.

### Step 2 — read the draft and refine it (this is the value you add)

The rule draft is in `work/graph_draft.json`. Copy it and edit:

```bash
cp /app/work/graph_draft.json /app/work/graph_refined.json
```

Six decisions, in this order:

1. **Drop look-alikes.** A method node survives only if it names something the paper
   actually discusses (a model, algorithm, framework, baseline). Drop adjectives,
   section words, table fragments, and names of entities used as *examples* of a task.
2. **Check types.** `dataset` for a named corpus/benchmark; `metric` for a measure
   (one node per measure, not per value); `task` for the problem; `result` for a
   number or an explicit comparative conclusion; `condition` for a named setting.
3. **Fix direction and type.** Keep only relations the sentence states. A caption
   "Performance comparison between A and B on X" supports `evaluates_on` (A→X), not
   `outperforms` (A→B) unless the text says so.
4. **Write the condition.** For `outperforms`, `compares_with`, `improves_over`,
   `achieves`, `has_condition`: fill `condition` with the split, dataset, shot setting
   or model size the sentence states. If the sentence does not state it, say so and set
   `condition_reported=false` — do not import it from the section title.
5. **Set the strength.** `direct` = the paper says this about its own work;
   `indirect` = it relays another group's work; `inferred` = a reading, not a
   statement — `inferred` edges must set `asserted=false`.
6. **Add the few relations the rules missed**, each with a quote copied from
   `work/paragraphs.jsonl` (source_id + paragraph_id + text). Quote verbatim; the
   binder re-verifies offsets and will repair or reject a paraphrase.

Node/edge records you may edit (all other fields are recomputed):

```json
{"id": "E-0001", "type": "method", "label": "EDT", "aliases": ["entity dependency tree"],
 "sources": ["10.7717/peerj-cs.2311"],
 "mentions": [{"source_id": "10.7717/peerj-cs.2311", "paragraph_id": "p-a-3",
               "quote": "The entity dependency tree (EDT) is attached to each sentence."}],
 "metric": null, "value": null, "attributes": {}}
```

```json
{"type": "outperforms", "subject": "E-0001", "object": "E-0042",
 "direction": "subject_to_object", "direction_note": "EDT is the outperforming system",
 "condition": "TACRED test set, base-scale encoder", "condition_reported": true,
 "evidence": {"source_id": "10.7717/peerj-cs.2311", "paragraph_id": "p-a-9",
              "quote": "EDT significantly outperforms AGGCN on TACRED.",
              "strength": "direct", "voice": "own"},
 "asserted": true, "confidence": 0.9,
 "cue_justification": "only when the quote really contains no cue for this relation type"}
```

### Step 3 — finish and verify

```bash
python "$TOOL" finish \
  --case /input/case.json --work /app/work --output /app/output \
  --graph /app/work/graph_refined.json
```

`finish` re-binds every quote (so a paraphrase is detectable), validates, runs the
queries, exports, renders figures and writes `result.json`. Then:

```bash
python "$TOOL" check --package "$SKILL_DIR"          # skill package limits
python "$SKILL_DIR/scripts/self_test.py"             # 50-check regression suite
```

Quality gates to require before accepting a run: `validation.counts.errors == 0`,
every executed query has a status, at least three queries are answered, and no node
is `unverified`.

### Step 4 — queries

Six queries are generated automatically and executed by `finish`. To answer the
case's own questions, pass a file:

```bash
python "$TOOL" finish ... --queries /app/work/queries.json
```

```json
[{"id": "Q1", "question": "Which methods use BERT, and on which datasets?",
  "op": "filter", "params": {"node_type": "method", "relation": "uses", "target": "BERT"}},
 {"id": "Q2", "question": "Do the papers agree on F1 for TACRED?"},
 {"op": "conflicts"}]
```

An entry with only a `question` is mapped to an operator automatically
(`op=conflicts` for agreement questions, `neighbors` for "which … use …", `path` for
"how is A connected to B", `coverage`/`cross_paper` otherwise). Operators:
`by_label`, `neighbors`, `edges_between`, `path`, `filter`, `conflicts`,
`evidence_audit`, `cross_paper`, `coverage`. See `references/query-cookbook.md`.

### Step 5 — incremental update (when the case adds a paper)

```bash
python "$TOOL" update --graph /app/output/graph.json \
  --add-source /app/work/new-paper --work /app/work --output /app/output
```

Existing node IDs and the `E-####`/`R-####` counters are preserved; new nodes
continue the sequence; merges into existing nodes are listed in
`work/update-log.json` with the reason; nothing is renumbered. Re-run `finish` to
refresh exports.

## 4. Outputs

`/app/output/result.json` (contract-shaped, with `case_id` and status) plus:

| File | Content |
|---|---|
| `graph.json` | nodes, edges, stats, id counters (deterministic across reruns) |
| `nodes.jsonl`, `edges.jsonl` | one record per line for pipelines |
| `graph.dot`, `graph.mmd` | Graphviz and Mermaid |
| `graph.svg`, `graph.png` | figure + `graph.caption.txt` (renderer named) |
| `graph.trig`, `graph.jsonld` | RDF-style provenance and JSON-LD |
| `evidence-panel.png` | evidence strength per source, query outcomes |
| `alignment.json` | clusters, decisions, rules, evidence for both sides |
| `conflicts.json` | cross-paper numeric conflicts and same-surface-different-object cases |
| `validation.json` | every check with pass/fail and counts |
| `queries.json` | executed queries with subgraph, evidence, undetermined items |
| `provenance.json` | per-source DOI/title/authors/licence/sha256/paragraph counts/id scheme |
| `manifest.json` | sha256 and size of every output |

`result.json` always contains `case_id`, `status` (`success|partial|unable`),
`summary`, `graph`, `queries`, `evidence`, `alignment`, `conflicts`, `incremental`,
`provenance`, `validation`, `uncertainty`, `change_records`, `artifacts`, and
`contract_fields` / `contract_unmapped`.

## 5. Evidence model

Every node mention and every edge evidence carries:

```json
{"source_id": "10.7717/peerj-cs.2311", "paragraph_id": "p-a-9",
 "quote": "EDT significantly outperforms AGGCN on TACRED.",
 "start": 142, "end": 194, "status": "verified",
 "strength": "direct", "voice": "own", "cue": "outperform"}
```

- `start`/`end` index the **whitespace-normalised paragraph text**, so
  `paragraph_text[start:end] == quote` is checkable (do it: `validate` does).
- `status`: `verified` (exact), `repaired` (only a verbatim fragment of a paraphrase
  was bound — say so), `unverified` (not found; counts as a validation error).
- `strength`: `direct` / `indirect` / `inferred`, with `asserted` false whenever
  `inferred`.
- `voice` separates the authors' own claims from relays of other groups' work.

## 6. Alignment policy

Merging is evidence-based and recorded. Merge when: identical normalised label and
type (M1), a documented expansion/acronym pair whose initials match (M2), a generic
suffix difference such as "TACRED" vs "TACRED dataset" (M3), an explicit alias table
(M4), or metric synonyms (M5). Keep separate when: the same surface names different
types (S1), the same acronym is expanded differently (S2), the node is a result (S3),
the term names a class but not the same instance, e.g. "our model" (S4), the numbers
belong to different conditions (S5), or nothing proves identity (S6, pending).

A shared term proves a shared **concept** — never a shared sample, dataset version,
model instance or experimental condition. Two papers' F1 on TACRED stay two results.

## 7. Conflict handling

`conflicts.json` holds both kinds: `cross_paper_numeric` (same metric, different
papers, different values — values are listed with their own quotes and conditions and
are **not** averaged, ranked or merged) and `same_surface_different_object` (an
alignment refused a merge, with both sides' evidence). An absence of conflicts is
reported as an absence, never as agreement.

## 8. Failure handling

| Situation | Behaviour |
|---|---|
| No usable source | `build`/`run` exit 2 with `code=no_sources`; `init` already wrote `status=partial` with the inventory |
| PDF only | named as out of scope in `uncertainty`; no text is guessed (run a PDF text step first and pass paragraph JSON) |
| Broken XML / JSON | `KGError` with `code=bad_xml` / `bad_json`, file named; other sources still parsed |
| Some sources unparsed | `status=partial`, one `uncertainty` entry per source with the reason |
| Quote not found | kept as `unverified`, `validation.counts.errors>0`, `status=partial` |
| Query with no answer | `status=empty` plus a `reason`; operators never fabricate |
| Homonym / conflicting evidence | kept as two nodes or two results, listed in `conflicts.json` |
| Repeated run | graph/nodes/edges/validation bytes are identical; only timings differ |

## 9. Contract adaptation

`init` reads `output_contract` and records the field list. `result.json` fills fields
by name (`nodes`, `entities`, `edges`, `relations`, `graph`, `queries`,
`query_results`, `evidence`, `citations`, `sources`, `alignment`, `conflicts`,
`uncertainty`, `validation`, `statistics`, `incremental`, …). Unknown fields are set
to `null` and listed in `contract_unmapped` — never invented.

## 10. Files and maintenance

```
SKILL.md  USAGE.md  REVIEWER_GUIDE.md  LICENSE.md  VERSION.txt  CHANGELOG.md  manifest.json
assets/     entity-types.json  relation-types.json  alignment-rules.json
            node.schema.json  edge.schema.json  graph.schema.json
            query-templates.json  result.template.json
scripts/    kg_common.py kg_parse.py kg_extract.py kg_graph.py kg_render.py
            kg_tool.py self_test.py
references/ data-model.md relation-vocabulary.md evidence-and-provenance.md
            alignment-policy.md query-cookbook.md limits-and-failures.md
examples/   minimal/  demo-run.md
```

Python 3.8+ standard library only; matplotlib/Pillow are optional (the SVG export
always works). To extend: add a node type to `assets/entity-types.json` and a relation
to `assets/relation-types.json` (endpoint types + cue regexes), then run
`python "$SKILL_DIR/scripts/self_test.py"`. Keep every asset UTF-8 JSON; the package
must stay within 50 text files / 500 KB per file / 2 MB total.

## 11. Minimal example (illustrative, not a case result)

```bash
python "$TOOL" run --case "$SKILL_DIR/examples/minimal/case.json" \
  --input "$SKILL_DIR/examples/minimal/input" --work /tmp/kg-work --output /tmp/kg-out
jq '{status, stats: .graph.stats, q: [.queries[] | {id, status}]}' /tmp/kg-out/result.json
```

See `examples/minimal/expected-result.md` for the shape (marked EXAMPLE) and
`examples/demo-run.md` for a full run over two real open-access papers.
