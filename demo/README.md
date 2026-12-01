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

Reproduce the automatic graph and its validation from the bundled papers:

```bash
python -B scripts/kg_tool.py run --case demo/input/case.json --input demo/input   --work work/demo --output work/demo-output
```

See the [paper audit](paper-audit/README.md) for experimental settings, source-table
verification and a comparison with published Figure 4.

The demo is evidence that the workflow runs on real papers. It is not a benchmark
score and not a claim about any other corpus.
