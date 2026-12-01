# Demo run

Two genuine open-access papers (both CC BY 4.0), independent publications:

| role | DOI | title |
|---|---|---|
| primary | 10.7717/peerj-cs.2311 | Effective sentence-level relation extraction model using entity-centric dependency tree |
| secondary | 10.3390/e28010069 | Prompt-Contrastive Learning for Zero-Shot Relation Extraction |

`input/` mirrors the case contract (case.json, task.md, corpus-manifest.json,
primary/secondary-publisher.xml). `results/` is the recorded run after the agent
refinement pass: result.json, graph.json, validation.json, queries.json,
alignment.json, conflicts.json, provenance.json, figures, manifest.json.

Reproduce:

```bash
python tools/build_demo_case.py --raw <raw jats> --out demo/input   # or reuse input/
python scripts/kg_tool.py run --case demo/input/case.json --input demo/input \
  --work /tmp/w --output /tmp/o
python tools/refine_demo.py          # needs work/graph_draft.json in place
python scripts/kg_tool.py finish --case demo/input/case.json --work /tmp/w \
  --output /tmp/o --graph /tmp/w/graph_refined.json
```

The demo is evidence that the workflow runs on real papers. It is not a benchmark
score and not a claim about any other corpus.
