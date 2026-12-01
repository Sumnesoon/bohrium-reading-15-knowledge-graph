# Query cookbook

Queries are JSON records. `op` selects an operator; `params` are its arguments; the
`question` is copied into the output so an answer stays attached to what was asked.
When only a `question` is given, the natural-language fallback picks an operator
(agreement → `conflicts`, "which … use …" → `filter`/`neighbors`, "how is A connected
to B" → `path`, otherwise `coverage`/`cross_paper`).

Every result has `status` (`answered` | `empty` | `undetermined` | `error`), an
optional `reason`, `subgraph` (nodes + edges), `evidence` (one record per element,
with `source_id`, `paragraph_id`, `quote`, `offset`, `strength`) and `undetermined`
(edges whose strength is `inferred` or `asserted=false`).

## Operators

| `op` | `params` | Answers |
|---|---|---|
| `by_label` | `label` | the node (alias-aware) and its bound mention |
| `neighbors` | `node`, `direction` (`in`/`out`/`both`), `relation?` | everything asserted around a node, with the edge direction |
| `edges_between` | `a`, `b` | direct asserted relations between two nodes |
| `path` | `from`, `to`, `max_depth` (≤4) | shortest chain of edges, one evidence record per hop |
| `filter` | `node_type?`, `relation?`, `target?` | edges matching the filter, e.g. every `uses` pointing at BERT |
| `conflicts` | — | cross-paper numeric conflicts and refused merges |
| `evidence_audit` | — | counts per strength + the weakest edges |
| `cross_paper` | — | concept nodes with evidence from more than one paper |
| `coverage` | — | counts by node/edge type, sources, strength |

## Recipes

**"Which methods use BERT?"**

```json
{"id":"Q1","question":"Which methods use BERT?","op":"filter",
 "params":{"node_type":"method","relation":"uses","target":"BERT"}}
```

**"What is evaluated on TACRED, by whom?"**

```json
{"id":"Q2","question":"What is evaluated on TACRED?","op":"neighbors",
 "params":{"node":"TACRED","direction":"in"}}
```

**"Do the two papers agree about F1?"**

```json
{"id":"Q3","question":"Do the papers report the same metric with different values?",
 "op":"conflicts","params":{}}
```

This returns each paper's value with its own quote and condition, and the note that
the values were **not** merged. An empty answer means no conflict was detected, not
that the papers agree.

**"How are the two papers connected?"**

```json
{"id":"Q4","op":"cross_paper","params":{}}
```

**"How is PCRE connected to TACRED?"**

```json
{"id":"Q5","op":"path","params":{"from":"PCRE","to":"TACRED","max_depth":3}}
```

## Failure semantics

- No node or alias matches → `status=empty` with `reason: no node or alias matches …`.
- The node exists but nothing reaches it → `empty` with
  `reason: the node exists but no asserted edge of that kind reaches it`.
- No path within `max_depth` → `empty` with the depth in the reason.
- An operator error never aborts the run; it becomes `status=error` for that query.
