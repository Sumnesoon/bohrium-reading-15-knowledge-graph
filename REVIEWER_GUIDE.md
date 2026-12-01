# Reviewer guide

The skill installs at `/skills/weekly-skill`; `SKILL_DIR` below is the directory that
holds `SKILL.md` (override it if you installed the package elsewhere).

This skill turns papers into an evidence-bound graph. The point of the design is that
you do not have to trust it: every claim can be re-derived from the supplied papers.

## 1. Check the package (1 minute)

```bash
python "$SKILL_DIR/scripts/self_test.py"        # 50 checks, synthetic fixtures, no paper content
python "$SKILL_DIR/scripts/kg_tool.py" check --package "$SKILL_DIR"
```

Expected: `50 passed, 0 failed` (the package check is one of them) and
`"status": "ok"` with no errors.

## 2. Re-run the real demo (2 minutes)

The demo used two genuine open-access papers (CC BY 4.0), shipped outside the skill
package because they are not part of it:

| Role | DOI | Title |
|---|---|---|
| primary | 10.7717/peerj-cs.2311 | Effective sentence-level relation extraction model using entity-centric dependency tree |
| secondary | 10.3390/e28010069 | Prompt-Contrastive Learning for Zero-Shot Relation Extraction |

```bash
python "$SKILL_DIR/scripts/kg_tool.py" run --case <demo>/input/case.json \
  --input <demo>/input --work /tmp/w --output /tmp/o
python tools/refine_demo.py     # the agent refinement pass, if the demo tree is present
python "$SKILL_DIR/scripts/kg_tool.py" finish --case <demo>/input/case.json \
  --work /tmp/w --output /tmp/o --graph /tmp/w/graph.json
```

Compare with the recorded run: `results/` in the submission bundle holds the same
artefacts (result.json, graph.json, validation.json, queries.json, alignment.json,
figures, and `results/run.log`).

## 3. Spot-check a claim

Pick any edge in `/tmp/o/graph.json`, take `evidence.source_id`,
`evidence.paragraph_id`, `evidence.quote`, `evidence.start`, `evidence.end`, then find
the paragraph in `work/paragraphs.jsonl` and check:

```
paragraph["text"][start:end] == quote
```

If that holds for every edge, the graph is quote-faithful. `validation.json` reports
the same check as `V08_edge_evidence_verifiable`.

## 4. Check the alignment decisions

`alignment.json` lists clusters. For a `merged` cluster you should see one member per
paper with its own evidence and the rule id (M1–M5). For a `kept_separate` cluster you
should see the reason (S1–S6) and, for acronym collisions, both expansions. Two
papers' numbers are never merged: look for `cross_paper_numeric` in `conflicts.json`.

## 5. Check the queries

`queries.json` holds every executed query with its subgraph, per-element evidence and
`undetermined` list. A query with `status=empty` must carry a `reason`; an answer
without evidence is a defect.

## 6. What this submission does not claim

- No benchmark score, no comparison against the platform's baseline was measured here;
  the platform runs the same cases with and without the skill.
- The demo corpus demonstrates the workflow on two real papers; it is not evidence that
  the results transfer to other literature.
- The rule layer proposes; the agent refines. Elements that were only proposed are
  marked `derived_from=rule`.

## 7. Where the interesting mechanics live

| Mechanism | File |
|---|---|
| conservative cue-gated relation proposal | `scripts/kg_extract.py` (`autograph`) |
| per-source alignment with merge/keep evidence | `scripts/kg_extract.py` (`align`) |
| quote binding, repair, offset proof | `scripts/kg_graph.py` (`bind_quote`, `bind`) |
| 22 validation checks | `scripts/kg_graph.py` (`validate`) |
| query operators | `scripts/kg_graph.py` (`run_query`) |
| deterministic exports and figures | `scripts/kg_graph.py`, `scripts/kg_render.py` |
| contract adaptation | `scripts/kg_graph.py` (`build_result`, `CONTRACT_MAP`) |
| incremental id stability | `scripts/kg_tool.py` (`cmd_update`) |
