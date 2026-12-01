# Alignment policy

Rule ids are written into `alignment.json`, so any merge or refusal can be audited.

## Decision objects

`alignment.json` contains `clusters`. Each cluster has `canonical_label`, `type`,
`decision` (`merged` | `kept_separate` | `single`), `rule`, `reason`, `confidence`,
and `members`. Every member is **one paper's** view:

```json
{"key": "dataset:tacred", "label": "TACRED", "type": "dataset",
 "sources": ["10.7717/peerj-cs.2311"], "mention_count": 11,
 "expansions": [],
 "evidence": [{"source_id": "…", "paragraph_id": "table-3", "quote": "…"}]}
```

Splitting candidates per source is what makes a cross-paper merge an explicit
decision with evidence on both sides, instead of an implicit set union.

## Merge rules

| Id | Rule | Confidence |
|---|---|---|
| M1 | identical normalised label and identical type | 0.99 |
| M2 | documented expansion/acronym pair whose initials match (`entity dependency tree (EDT)`) | 0.95 |
| M3 | one label is the other plus a generic suffix token (`TACRED` / `TACRED dataset`) | 0.90 |
| M4 | explicit alias table supplied with the case | 0.90 |
| M5 | metric synonym (`F1` / `F1-score` / `F-measure`) | 0.95 |

Cross-paper merges are allowed only for `method`, `dataset`, `task`, `metric`,
`researcher`, `venue`, and require an identical key (not a substring), an identical
type, and no conflicting expansion.

## Keep-separate rules

| Id | Rule |
|---|---|
| S1 | same surface, different node type (a method called "Prompt" vs the task "prompting") |
| S2 | same acronym expanded differently in the two papers; both expansions are recorded |
| S3 | result nodes are always paper-scoped and never merged |
| S4 | instance guard: a shared term names a class, not the same instance ("our model" in two papers, "BERT-base" vs "BERT-large") |
| S5 | condition scope: numbers under different conditions stay different results |
| S6 | pending: visible similarity without proof of identity — shown, never merged |

## The line to hold

A shared term proves a shared **concept**. It never proves a shared sample, dataset
version, model instance or experimental condition. Two papers reporting F1 on TACRED
share a dataset node and nothing else; their numbers are two results, and a
`cross_paper_numeric` conflict record says so explicitly.

## Practical checks

- A merge without `members[].evidence` on both sides is a bug.
- A merge of two `result` nodes is a bug.
- The same acronym with two expansions must never merge; look at `expansions` in the
  cluster members.
- `V16_no_duplicate_labels` warns when two nodes share a canonical label — either a
  merge was missed or a homonym was not declared.
