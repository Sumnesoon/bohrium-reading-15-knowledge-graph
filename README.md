# literature-knowledge-graph

A skill that turns papers into an evidence-bound knowledge graph: typed nodes, typed and
directed relations with conditions, a verbatim quote and paragraph anchor on every node
and edge, auditable cross-paper alignment, kept-separate conflict records, executed
queries, incremental updates, and JSON/JSONL/DOT/Mermaid/SVG/PNG/TriG/JSON-LD exports.

- Read [SKILL.md](SKILL.md) first: it is the operating procedure an agent follows.
- [USAGE.md](USAGE.md): command reference, minimal example, troubleshooting.
- [REVIEWER_GUIDE.md](REVIEWER_GUIDE.md): how to re-derive any claim from the papers.
- `assets/`: closed vocabularies, JSON schemas, query templates.
- `scripts/`: the pipeline (`kg_tool.py`), library modules, and the 50-check self test.
- `references/`: data model, relation vocabulary, evidence rules, alignment policy,
  query cookbook, limits.
- `examples/`: a minimal fixture and the demo run description.

Requirements: Python 3.8+ standard library. matplotlib or Pillow optional (SVG always
works). No network, no model calls.

```bash
python scripts/kg_tool.py run --case /input/case.json --input /input \
  --work /app/work --output /app/output
python scripts/self_test.py
```

License: MIT.
