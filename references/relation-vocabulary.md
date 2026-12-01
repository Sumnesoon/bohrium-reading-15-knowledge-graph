# Relation vocabulary

The machine-readable source is `assets/relation-types.json` (endpoint constraints,
cue regexes, `requires_condition`). This page explains the intent.

Every edge is directed `subject → object`. When the wording is reversible ("A is
compared with B"), `direction_note` must say why the arrow points that way.

| Relation | Subject → object | Meaning | Requires condition |
|---|---|---|---|
| `uses` | method/researcher/task → method/dataset/metric/condition | the subject employs, adopts or is built on the object | no |
| `evaluates_on` | method/researcher → dataset/task | the subject is measured on the object | no |
| `outperforms` | method/result → method/result | the subject performs better than the object | **yes** |
| `compares_with` | method/result/researcher → method/result | the subject is compared with the object; the outcome, if any, is a separate `outperforms` | **yes** |
| `improves_over` | method/result → method/result | the subject is an improvement over the object (often an ablation delta) | **yes** |
| `supports` | result/method/dataset → result/method/task | the subject is stated as consistent with or evidence for the object | no |
| `contradicts` | result/method/dataset → result/method/task | the subject is stated as inconsistent with the object | no |
| `proposed_by` | method → researcher | the object is credited with the method | no |
| `achieves` | method → result | the method reaches the reported value | **yes** |
| `measured_by` | result/method → metric | the value is expressed with this measure | no |
| `has_condition` | result/method/dataset → condition | the subject holds only under the condition | **yes** |
| `applies_to` | method/dataset → task/dataset | the subject targets the task or domain | no |
| `extends` | method → method | the subject builds on or varies the object | no |
| `part_of` | method/dataset/task/metric → method/dataset/task | the subject is a component of the object | no |

## Rules that are enforced

1. **Closed vocabulary.** An unknown type fails `V04_relations_closed`. To add one,
   edit the asset (endpoint types and cues) and re-run `scripts/self_test.py`.
2. **Endpoint types.** `V06_endpoint_types_allowed` warns when the endpoint types are
   not the ones the relation declares.
3. **Cue gating.** `V14_relation_cued` flags an edge whose quote contains no cue for
   its own relation type. The fix is either a better quote or a written
   `cue_justification`.
4. **Strength.** `direct` (the paper's own claim), `indirect` (relayed from another
   group), `inferred` (a reading, not a statement → `asserted=false`).
5. **Conditions.** Comparative and metric relations always carry a `condition`
   string. "not stated in the quoted sentence" is an acceptable value; an invented
   dataset is not.
6. **No co-occurrence edges.** Two entities in one sentence is not a relation. A cue
   must connect them, and the extractor additionally requires them to be within 160
   characters of each other.
