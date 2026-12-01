# Usage

Everything runs from this directory. Python 3.8+ standard library only; matplotlib or
Pillow are optional for PNG (the SVG export always works). No network access, no model
calls, no GPU.

```bash
SKILL=/path/to/literature-knowledge-graph       # this directory
TOOL=$SKILL/scripts/kg_tool.py
```

## Command reference

| Command | Purpose |
|---|---|
| `doctor --work W --input I` | probe python, renderers, and what the input directory contains |
| `init --case C --input I --work W --output O` | read the case contract, discover materials, write an honest `status=partial` result immediately |
| `build --case C --input I --work W --output O` | parse sources, extract candidates, align, draft the graph |
| `bind --work W [--graph G]` | re-verify quotes and bind a draft into `work/graph.json` |
| `validate --case C --work W --output O [--graph G]` | run the 22 evidence/contract checks |
| `query --work W [--graph G] [--queries Q]` | execute queries (defaults are generated from the graph) |
| `finish --case C --work W --output O [--graph G] [--queries Q] [--alignment A] [--no-figures]` | bind → validate → query → export → render → `result.json` |
| `run --case C --input I --work W --output O` | `init` + `build` + `finish` in one call |
| `update --graph G --add-source D --work W --output O` | add papers to an existing graph without renumbering ids |
| `check --package DIR` | validate the skill package (file count, sizes, frontmatter, python syntax) |

Every command prints one JSON object; `--pretty` anywhere in the arguments
pretty-prints it. Exit codes: `0` ok/partial, `2` structured `KGError`, `3` unexpected.

## Inputs

```
<input>/
  case.json               case_id, materials, output_contract   (required in practice)
  task.md                 the instruction
  corpus-manifest.json    optional: {papers:[{path|doi|title|authors|license|source_sha256}]}
  primary-publisher.xml   JATS of paper 1
  secondary-publisher.xml JATS of paper 2   (any number of *.xml is fine)
  primary-material.json   alternative/extra paragraph JSON
  secondary-material.json
  material.json           aggregate paragraph index (cross-check only)
```

If `case.json` is absent, pass `--case` with any JSON containing `output_contract`, or
run without it: the skill still produces `result.json` with the standard fields.

## Minimal example (illustrative, marked EXAMPLE)

`examples/minimal/` contains a three-paragraph synthetic paper, the matching
`case.json` and `task.md`. Run it:

```bash
python $TOOL run --case $SKILL/examples/minimal/case.json \
  --input $SKILL/examples/minimal/input \
  --work /tmp/kg-work --output /tmp/kg-out --pretty
```

Expected shape (yours will differ in ids and labels; this is an EXAMPLE, not a case
result):

```json
{"status": "success",
 "graph": {"nodes": 6, "edges": 3},
 "quotes": {"verified_quotes": 9, "repaired_quotes": 0, "unverified_quotes": 0},
 "validation": {"errors": 0, "warnings": 0, "checks": 22},
 "queries": {"executed": 4, "answered": 4},
 "figures": ["/tmp/kg-out/graph.png", "/tmp/kg-out/evidence-panel.png"]}
```

`examples/minimal/expected-result.md` shows the same run's `result.json` skeleton.

## Refinement workflow

```bash
cp /app/work/graph_draft.json /app/work/graph_refined.json
# edit graph_refined.json following SKILL.md §3 step 2
python $TOOL finish --case /input/case.json --work /app/work --output /app/output \
  --graph /app/work/graph_refined.json
```

`finish` re-binds every quote, so a paraphrase you introduced is either repaired to a
verbatim window or reported as `unverified` — you cannot accidentally ship a fabricated
quote.

## Custom queries

```bash
cat > /app/work/queries.json <<'JSON'
[{"id":"Q1","question":"Which methods use BERT?","op":"filter",
  "params":{"node_type":"method","relation":"uses","target":"BERT"}},
 {"id":"Q2","question":"Do the papers agree on F1?","op":"conflicts","params":{}}]
JSON
python $TOOL finish ... --queries /app/work/queries.json
```

See `references/query-cookbook.md` for every operator.

## Incremental update

```bash
python $TOOL update --graph /app/output/graph.json --add-source /app/work/new-paper \
  --work /app/work --output /app/output
python $TOOL finish --case /input/case.json --work /app/work --output /app/output \
  --graph /app/work/graph.json
```

`update` keeps every existing id, continues the `E-####` / `R-####` counters, records
merges into existing nodes in `work/update-log.json`, and prints `preserved_ids`.

## Self-check

```bash
python $SKILL/scripts/self_test.py           # 50 checks on synthetic fixtures
python $SKILL/scripts/self_test.py --json    # machine-readable
python $TOOL check --package $SKILL          # package limits, frontmatter, syntax
```

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `code=no_sources` | only PDFs, or empty input | extract text first, or pass paragraph JSON |
| `status=partial` with `input_note` | a source could not be parsed | read the note; fix or remove that file |
| `validation.errors > 0` | a quote is unverified or a label is ungrounded | open `validation.json`, find the id, replace the quote with the sentence that states it |
| Empty figure list | no matplotlib and no Pillow | the run still writes `graph.svg`; report the renderer honestly |
| `V14_relation_cued` warnings | the quote does not contain a cue for its relation type | better quote, or a written `cue_justification` |
| `V06_endpoint_types_allowed` | e.g. a dataset as the subject of `outperforms` | fix the node type or the edge |
