#!/usr/bin/env python3
"""Command line interface for the literature-knowledge-graph skill.

Typical run (see SKILL.md):

    python kg_tool.py doctor  --work /app/work
    python kg_tool.py run     --case /input/case.json --input /input \
                              --work /app/work --output /app/output
    # optional semantic refinement
    python kg_tool.py finish  --work /app/work --output /app/output \
                              --graph /app/work/graph_refined.json

Every command writes JSON to stdout (``--pretty`` for humans) and keeps its
state in ``--work``.  A failing command exits non-zero with a structured error.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from kg_common import (  # noqa: E402
    DEFAULT_ARTIFACTS,
    KGError,
    SKILL_ROOT,
    VERSION,
    load_asset,
    log,
    norm_label,
    norm_ws,
    read_json,
    read_text,
    sha256_file,
    write_json,
    write_jsonl,
    write_text,
)
import kg_parse  # noqa: E402
import kg_extract  # noqa: E402
import kg_graph  # noqa: E402


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _state(work: str) -> dict:
    path = os.path.join(work, "run.json")
    if os.path.isfile(path):
        return read_json(path)
    return {}


def _save_state(work: str, **updates) -> dict:
    state = _state(work)
    state.update(updates)
    state["skill_version"] = VERSION
    write_json(os.path.join(work, "run.json"), state)
    return state


def _emit(payload, pretty: bool = False) -> None:
    if pretty:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(payload, ensure_ascii=False))


def _load_sources(work: str) -> list[dict]:
    path = os.path.join(work, "sources.json")
    if not os.path.isfile(path):
        raise KGError("no sources.json in %s; run `build` first" % work, code="state_missing")
    return read_json(path)["sources"]


def _vocab() -> tuple[dict, dict, dict]:
    return (load_asset("relation-types.json"), load_asset("entity-types.json"),
            load_asset("alignment-rules.json"))


def _registry(work: str) -> dict:
    path = os.path.join(work, "ids.json")
    if os.path.isfile(path):
        return read_json(path)
    return {"sequence": {"node": 0, "edge": 0}, "node_ids": [], "edge_ids": [], "labels": {}}


def _update_registry(work: str, graph: dict) -> dict:
    registry = _registry(work)
    ids = set(registry.get("node_ids") or [])
    edge_ids = set(registry.get("edge_ids") or [])
    for node in graph.get("nodes") or []:
        ids.add(node["id"])
    for edge in graph.get("edges") or []:
        edge_ids.add(edge["id"])
    registry["node_ids"] = sorted(ids)
    registry["edge_ids"] = sorted(edge_ids)
    sequence = registry.get("sequence") or {"node": 0, "edge": 0}
    for node in graph.get("nodes") or []:
        try:
            sequence["node"] = max(sequence.get("node", 0), int(node["id"].split("-")[-1]))
        except ValueError:
            continue
    for edge in graph.get("edges") or []:
        try:
            sequence["edge"] = max(sequence.get("edge", 0), int(edge["id"].split("-")[-1]))
        except ValueError:
            continue
    registry["sequence"] = sequence
    labels = registry.get("labels") or {}
    for node in graph.get("nodes") or []:
        labels[norm_label(node.get("label"))] = node["id"]
    registry["labels"] = labels
    write_json(os.path.join(work, "ids.json"), registry)
    return registry


# --------------------------------------------------------------------------- #
# commands
# --------------------------------------------------------------------------- #
def cmd_doctor(args) -> dict:
    report = {
        "skill": "literature-knowledge-graph",
        "version": VERSION,
        "skill_root": SKILL_ROOT,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "work": os.path.abspath(args.work),
        "renderers": [],
        "inputs": {},
    }
    for module in ("matplotlib", "PIL", "numpy"):
        try:
            __import__(module)
            report["renderers"].append({"module": module, "available": True})
        except Exception as exc:
            report["renderers"].append({"module": module, "available": False, "error": str(exc)})
    if args.input and os.path.isdir(args.input):
        discovery = kg_parse.discover(args.input)
        report["inputs"] = {
            "input_dir": discovery["input_dir"],
            "xml": [os.path.basename(p) for p in discovery["xml_sources"]],
            "json": [os.path.basename(p) for p in discovery["files"]["json"]],
            "pdf": [os.path.basename(p) for p in discovery["files"]["pdf"]],
            "text": [os.path.basename(p) for p in discovery["files"]["text"]],
        }
    elif args.input:
        report["inputs"] = {"error": "not a directory: %s" % args.input}
    report["notes"] = [
        "PNG figures need matplotlib or Pillow; without both the skill still writes graph.svg.",
        "No network access and no model calls are made by this skill.",
    ]
    return {"status": "ok", **report}


def cmd_init(args) -> dict:
    os.makedirs(args.work, exist_ok=True)
    os.makedirs(args.output, exist_ok=True)
    case = kg_parse.load_case(args.case) if args.case else {"case_id": "case", "output_contract": {}}
    discovery = kg_parse.discover(args.input, case)
    task_text = read_text(discovery["task_md"]) if discovery.get("task_md") else ""
    fields = kg_parse.contract_fields(case.get("output_contract") or {})
    required = kg_parse.contract_required(case.get("output_contract") or {})
    inventory = {
        "case_id": case.get("case_id"),
        "case_title": case.get("title"),
        "task_excerpt": norm_ws(task_text)[:1200],
        "contract_fields": fields,
        "contract_required": required,
        "materials_declared": discovery["declared_materials"],
        "files": {k: [os.path.basename(p) for p in v] for k, v in discovery["files"].items()},
        "input_dir": discovery["input_dir"],
    }
    write_json(os.path.join(args.work, "init.json"), inventory)
    sources, notes = kg_parse.build_sources(discovery)
    partial = {
        "case_id": case.get("case_id"),
        "challenge": "literature-knowledge-graph",
        "status": "partial",
        "summary": {"nodes": 0, "edges": 0, "sources": len(sources), "queries_executed": 0},
        "graph": {"nodes": [], "edges": [], "stats": {}},
        "queries": [],
        "evidence": [],
        "provenance": {
            "sources": [
                {"source_id": s["source_id"], "title": s.get("title"), "status": s.get("status"),
                 "file_name": s.get("file_name")}
                for s in sources
            ]
        },
        "uncertainty": [
            {"kind": "run_incomplete",
             "detail": "init only: no entities, relations or queries were produced yet. "
                       "Tree/paragraph inventory is reported so a truncated run is still inspectable."}
        ] + [{"kind": "input_note", "detail": note} for note in notes],
        "change_records": [],
        "artifacts": {},
        "contract_fields": fields,
        "skill": {"name": "literature-knowledge-graph", "version": VERSION},
    }
    for field in fields:
        partial.setdefault(field, None)
    write_json(os.path.join(args.output, "result.json"), partial, indent=None)
    _save_state(args.work, stage="init", case_id=case.get("case_id"),
                sources=len(sources), started_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    return {"status": "ok", "case_id": case.get("case_id"), "sources": [
        {"source_id": s["source_id"], "role": s["role"], "paragraphs": len(s["paragraphs"]),
         "title": s.get("title"), "status": s["status"]} for s in sources],
        "notes": notes, "contract_fields": fields}


def cmd_build(args) -> dict:
    os.makedirs(args.work, exist_ok=True)
    case = kg_parse.load_case(args.case) if args.case else {"case_id": "case", "output_contract": {}}
    discovery = kg_parse.discover(args.input, case)
    sources, notes = kg_parse.build_sources(discovery)
    if not sources:
        raise KGError("no usable source found in %s" % args.input, code="no_sources",
                      hint="pass paragraph JSON or JATS XML; PDF-only input needs a text layer step first")
    write_json(os.path.join(args.work, "sources.json"), {"sources": sources})
    write_jsonl(os.path.join(args.work, "paragraphs.jsonl"),
                [{"source_id": s["source_id"], **p} for s in sources for p in s["paragraphs"]])

    relation_vocab, entity_vocab, rules = _vocab()
    units = kg_extract.sentence_units(sources)
    book = kg_extract.CandidateBook(rules, entity_vocab)
    book.scan(units)
    candidates = [c for c in book.finalize() if c["type"] in {t["id"] for t in entity_vocab["types"]}]
    alignment = kg_extract.align(candidates, rules, entity_vocab)
    write_json(os.path.join(args.work, "alignment-proposals.json"), alignment)
    write_jsonl(os.path.join(args.work, "candidates.jsonl"), [
        {
            "key": c["key"], "type": c["type"], "labels": dict(c["labels"]),
            "aliases": dict(c["aliases"]), "expansions": sorted(c["expansions"]),
            "sources": sorted(c["sources"]), "mentions": c["mentions"][:5],
            "mention_count": len(c["mentions"]), "cluster_id": alignment["index"].get(c["key"]),
        }
        for c in candidates
    ])
    draft = kg_extract.autograph(candidates, alignment, units, sources, relation_vocab)
    result_stats = kg_extract.add_results(draft, units)
    draft["alignment_proposals"] = os.path.relpath(
        os.path.join(args.work, "alignment-proposals.json"), args.work)
    draft["provenance"] = {
        "case_id": case.get("case_id"),
        "sources": [{"source_id": s["source_id"], "role": s["role"], "title": s.get("title"),
                     "license": s.get("license"), "paragraphs": len(s["paragraphs"]),
                     "status": s["status"]} for s in sources],
    }
    draft["note"] = ("Rule-proposed draft. Every node carries mention evidence and every edge "
                     "carries the sentence that triggered it. Refine type/strength/condition here, "
                     "then run `finish`; `finish` re-verifies every quote and offset.")
    write_json(os.path.join(args.work, "graph_draft.json"), draft)
    _save_state(args.work, stage="build", sources=len(sources), sentences=len(units),
                candidates=len(candidates), draft_nodes=len(draft["nodes"]),
                draft_edges=len(draft["edges"]), notes=notes)
    return {"status": "ok", "sources": len(sources), "paragraphs": sum(len(s["paragraphs"]) for s in sources),
            "sentences": len(units), "candidates": len(candidates),
            "clusters": alignment["stats"], "draft": {"nodes": len(draft["nodes"]),
                                                       "edges": len(draft["edges"])},
            "artifacts": {"sources": "sources.json", "candidates": "candidates.jsonl",
                          "alignment": "alignment-proposals.json", "draft": "graph_draft.json"},
            "notes": notes}


DEFAULT_QUERY_SPECS = [
    {
        "id": "Q1",
        "question": "Which nodes are shared by both papers, and what evidence supports each side?",
        "op": "coverage",
        "params": {},
    },
    {
        "id": "Q2",
        "question": "Which methods reach a named dataset, and through which relations?",
        "op": "neighbors",
        "params": {"node": "@dataset", "direction": "in"},
    },
    {
        "id": "Q3",
        "question": "Do the two papers report the same metric with different values?",
        "op": "conflicts",
        "params": {},
    },
    {
        "id": "Q4",
        "question": "Which relations rest on indirect or inferred evidence only?",
        "op": "evidence_audit",
        "params": {},
    },
]


def _auto_queries(graph: dict) -> list[dict]:
    """Instantiate the default query set against whatever this graph contains."""
    degree: dict[str, int] = {}
    for edge in graph.get("edges") or []:
        degree[edge["subject"]] = degree.get(edge["subject"], 0) + 1
        degree[edge["object"]] = degree.get(edge["object"], 0) + 1
    nodes = graph.get("nodes") or []
    shared = [n for n in nodes if len(n.get("sources") or []) > 1]

    def best(predicate):
        pool = [n for n in nodes if predicate(n)]
        pool.sort(key=lambda n: (-degree.get(n["id"], 0), str(n.get("label"))))
        return pool[0] if pool else None

    dataset = best(lambda n: n.get("type") == "dataset" and degree.get(n["id"], 0) > 0) \
        or best(lambda n: n.get("type") == "dataset")
    method = best(lambda n: n.get("type") == "method")
    specs: list[dict] = []
    specs.append({
        "id": "Q1",
        "question": "Which concept nodes appear in both papers, and where is each mentioned?",
        "op": "cross_paper",
        "params": {},
    })
    if dataset:
        specs.append({
            "id": "Q2",
            "question": "Which methods are connected to %s, and on what evidence?" % dataset["label"],
            "op": "neighbors",
            "params": {"node": dataset["id"], "direction": "in"},
        })
    else:
        specs.append(dict(DEFAULT_QUERY_SPECS[1], params={"node": "@dataset", "direction": "in"}))
    # a path query needs two nodes that are genuinely connected; find the closest
    # pair at depth two rather than assuming the busiest method reaches the busiest dataset
    adjacency: dict[str, set] = {}
    for edge in graph.get("edges") or []:
        adjacency.setdefault(edge["subject"], set()).add(edge["object"])
        adjacency.setdefault(edge["object"], set()).add(edge["subject"])
    label_of = {n["id"]: n["label"] for n in nodes}
    pair = None
    for start_id in sorted(adjacency, key=lambda i: (-len(adjacency[i]), i)):
        for mid in sorted(adjacency[start_id]):
            for end in sorted(adjacency.get(mid, ())):
                if end != start_id and end not in adjacency[start_id]:
                    pair = (start_id, end)
                    break
            if pair:
                break
        if pair:
            break
    if pair:
        specs.append({
            "id": "Q3",
            "question": "How is %s connected to %s?" % (label_of.get(pair[0]), label_of.get(pair[1])),
            "op": "path",
            "params": {"from": pair[0], "to": pair[1], "max_depth": 3},
        })
    elif method and dataset:
        specs.append({
            "id": "Q3",
            "question": "How is %s connected to %s?" % (method["label"], dataset["label"]),
            "op": "path",
            "params": {"from": method["id"], "to": dataset["id"], "max_depth": 3},
        })
    specs.append({
        "id": "Q4",
        "question": "Do the papers report the same metric with different values?",
        "op": "conflicts",
        "params": {},
    })
    specs.append({
        "id": "Q5",
        "question": "Which relations rest on indirect or inferred evidence only?",
        "op": "evidence_audit",
        "params": {},
    })
    if shared:
        specs.append({
            "id": "Q6",
            "question": "Which evidence links the shared node %s to each paper?" % shared[0]["label"],
            "op": "by_label",
            "params": {"label": shared[0]["id"]},
        })
    return specs


def _load_queries(path: str | None, graph: dict) -> list[dict]:
    if path:
        data = read_json(path)
        if isinstance(data, dict):
            data = data.get("queries") or data.get("questions") or []
        if isinstance(data, list) and data and isinstance(data[0], str):
            data = [{"question": q} for q in data]
        if not data:
            raise KGError("query file has no queries: %s" % path, code="bad_queries")
        return data
    return _auto_queries(graph)


def cmd_bind(args) -> dict:
    sources = _load_sources(args.work)
    draft_path = args.graph or os.path.join(args.work, "graph_draft.json")
    draft = read_json(draft_path)
    alignment_path = os.path.join(args.work, "alignment-proposals.json")
    alignment = read_json(alignment_path) if os.path.isfile(alignment_path) else None
    graph, report = kg_graph.bind(draft, sources, alignment, _registry(args.work),
                                  load_asset("relation-types.json"))
    write_json(os.path.join(args.work, "graph.json"), graph)
    _update_registry(args.work, graph)
    _save_state(args.work, stage="bind", bound_nodes=len(graph["nodes"]), bound_edges=len(graph["edges"]),
                quote_report={k: report[k] for k in ("verified_quotes", "repaired_quotes", "unverified_quotes")})
    return {"status": "ok", "graph": {"nodes": len(graph["nodes"]), "edges": len(graph["edges"])},
            "quotes": {k: report[k] for k in ("verified_quotes", "repaired_quotes", "unverified_quotes")},
            "ungrounded": len(report["ungrounded"]), "errors": len(report["errors"]),
            "artifact": os.path.relpath(os.path.join(args.work, "graph.json"), args.work)}


def cmd_validate(args) -> dict:
    sources = _load_sources(args.work)
    graph = read_json(args.graph or os.path.join(args.work, "graph.json"))
    relation_vocab, entity_vocab, _ = _vocab()
    case = kg_parse.load_case(args.case) if args.case else {"output_contract": {}}
    existing_result = None
    result_path = os.path.join(args.output, "result.json") if args.output else None
    if result_path and os.path.isfile(result_path):
        existing_result = read_json(result_path)
    report = kg_graph.validate(graph, sources, relation_vocab, entity_vocab,
                               case.get("output_contract"), existing_result, _registry(args.work))
    write_json(os.path.join(args.work, "validation.json"), report)
    _save_state(args.work, stage="validate", validation=report["counts"])
    return {"status": "ok" if report["status"] == "pass" else "fail", **report["counts"],
            "errors": report["errors"][:10], "warnings": report["warnings"][:10]}


def cmd_query(args) -> dict:
    graph = read_json(args.graph or os.path.join(args.work, "graph.json"))
    alignment_path = os.path.join(args.work, "alignment-proposals.json")
    alignment = read_json(alignment_path) if os.path.isfile(alignment_path) else {"clusters": []}
    conflicts = kg_graph.find_conflicts(graph, alignment)
    specs = _load_queries(args.queries, graph)
    queries = kg_graph.run_queries(specs, graph, conflicts)
    write_json(os.path.join(args.work, "queries.json"), queries)
    summary = {
        "executed": len(queries),
        "answered": sum(1 for q in queries if q.get("status") == "answered"),
        "empty": sum(1 for q in queries if q.get("status") == "empty"),
        "undetermined_edges": sum(len(q.get("undetermined") or []) for q in queries),
    }
    _save_state(args.work, stage="query", queries=summary)
    return {"status": "ok", "summary": summary,
            "queries": [{"id": q.get("id"), "op": q.get("op"), "status": q.get("status"),
                         "reason": q.get("reason")} for q in queries]}


def _assemble(args, graph: dict, sources: list[dict], queries: list[dict],
              validation: dict, alignment: dict, conflicts: list[dict], figures: list[dict],
              incremental: dict | None = None) -> dict:
    case = kg_parse.load_case(args.case) if args.case else {"case_id": "case", "output_contract": {}}
    exported = kg_graph.export(graph, sources, args.output, alignment=alignment, queries=queries,
                               conflicts=conflicts, validation=validation)
    figure_records = []
    for figure in figures:
        if figure.get("figure"):
            figure_records.append({
                "path": os.path.relpath(figure["figure"], args.output).replace(os.sep, "/"),
                "renderer": figure.get("renderer"),
                "caption": (os.path.basename(figure["caption"]) if figure.get("caption") else None),
            })
    change_records = list((_state(args.work).get("change_records") or []))
    result = kg_graph.build_result(
        case, graph, sources, queries, validation, alignment, conflicts,
        exported["artifacts"], exported["provenance"],
        {"figures": figure_records, "change_records": change_records,
         "incremental": incremental or {"applied": False}, "version": VERSION},
    )
    write_json(os.path.join(args.output, "result.json"), result, indent=None)
    return result


def cmd_finish(args) -> dict:
    """bind -> validate -> query -> export -> render -> result.json"""
    started = time.time()
    sources = _load_sources(args.work)
    relation_vocab, entity_vocab, rules = _vocab()
    draft_path = args.graph or os.path.join(args.work, "graph_draft.json")
    draft = read_json(draft_path)
    alignment_path = os.path.join(args.work, "alignment-proposals.json")
    alignment = read_json(alignment_path) if os.path.isfile(alignment_path) else {"clusters": []}
    if args.alignment:
        alignment = read_json(args.alignment)
    graph, bind_report = kg_graph.bind(draft, sources, alignment, _registry(args.work),
                                       relation_vocab)
    write_json(os.path.join(args.work, "graph.json"), graph)
    _update_registry(args.work, graph)

    case = kg_parse.load_case(args.case) if args.case else {"case_id": "case", "output_contract": {}}
    queries = kg_graph.run_queries(_load_queries(args.queries, graph), graph,
                                   kg_graph.find_conflicts(graph, alignment))
    write_json(os.path.join(args.work, "queries.json"), queries)

    validation = kg_graph.validate(graph, sources, relation_vocab, entity_vocab,
                                   case.get("output_contract"), None, _registry(args.work))
    # contract check needs the assembled result; run a second, cheap pass below
    conflicts = kg_graph.find_conflicts(graph, alignment)
    figures, figure_issues = [], []
    if not args.no_figures:
        import kg_render
        renderers = (
            ("graph", lambda: kg_render.render_graph(graph, args.output)),
            ("evidence_panel", lambda: kg_render.render_evidence_panel(graph, queries, args.output)),
        )
        for name, render in renderers:
            try:
                figure = render()
            except (OSError, ValueError, RuntimeError, ImportError) as exc:
                figure = {"error": "%s: %s" % (type(exc).__name__, exc)}
            if figure.get("figure"):
                figures.append(figure)
            else:
                figure_issues.append({"kind": "figure_unavailable", "figure": name,
                                      "detail": figure.get("error") or figure.get("reason")
                                      or "no available renderer produced this figure"})
    result = _assemble(args, graph, sources, queries, validation, alignment, conflicts, figures)
    result["uncertainty"].extend(figure_issues)
    validation = kg_graph.validate(graph, sources, relation_vocab, entity_vocab,
                                   case.get("output_contract"), result, _registry(args.work))
    write_json(os.path.join(args.work, "binding-report.json"), bind_report)
    for issue in bind_report["errors"]:
        result["uncertainty"].append({"kind": "binding_error", **issue})
    if bind_report["repaired_quotes"]:
        result["uncertainty"].append({"kind": "repaired_quotes_review",
                                      "count": bind_report["repaired_quotes"]})
    result["validation"] = validation
    refreshed = kg_graph.export(graph, sources, args.output, alignment=alignment, queries=queries,
                                conflicts=conflicts, validation=validation)
    result["artifacts"] = refreshed["artifacts"]
    result["summary"]["validation_errors"] = len(validation.get("errors") or [])
    result["summary"]["validation_warnings"] = len(validation.get("warnings") or [])
    if not any(s.get("status") == "parsed" for s in sources):
        result["status"] = "unable"
    elif (validation["status"] != "pass" or bind_report["errors"]
          or any(s.get("status") != "parsed" for s in sources)):
        result["status"] = "partial"
    elif (len([q for q in queries if q.get("status") in ("answered", "empty")]) < 3
          or any(q.get("status") in ("error", "undetermined") for q in queries)
          or set(result["contract_unmapped"]) & set(kg_parse.contract_required(case.get("output_contract")))):
        result["status"] = "partial"
    else:
        result["status"] = "success"
    write_json(os.path.join(args.output, "result.json"), result, indent=None)
    write_json(os.path.join(args.work, "validation.json"), validation)
    manifest = {
        "skill": {"name": "literature-knowledge-graph", "version": VERSION},
        "case_id": case.get("case_id"),
        "files": [],
    }
    output_files = []
    for root, _dirs, names in os.walk(args.output):
        for name in sorted(names):
            path = os.path.join(root, name)
            if path == os.path.join(args.output, "manifest.json"):
                continue
            output_files.append({
                "path": os.path.relpath(path, args.output).replace(os.sep, "/"),
                "bytes": os.path.getsize(path),
                "sha256": sha256_file(path),
            })
    manifest["files"] = output_files
    write_json(os.path.join(args.output, "manifest.json"), manifest)
    _save_state(args.work, stage="finish", finished_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                elapsed_s=round(time.time() - started, 2), status=result["status"],
                quote_report={k: bind_report[k] for k in ("verified_quotes", "repaired_quotes", "unverified_quotes")},
                queries={"executed": len(queries),
                         "answered": sum(1 for q in queries if q.get("status") == "answered")})
    return {"status": result["status"],
            "graph": {"nodes": len(graph["nodes"]), "edges": len(graph["edges"])},
            "quotes": {k: bind_report[k] for k in ("verified_quotes", "repaired_quotes", "unverified_quotes")},
            "validation": validation["counts"],
            "queries": {"executed": len(queries),
                        "answered": sum(1 for q in queries if q.get("status") == "answered")},
            "conflicts": len(conflicts),
            "figures": [f.get("figure") for f in figures if f.get("figure")],
            "output": os.path.abspath(args.output)}


def cmd_run(args) -> dict:
    init = cmd_init(args) if args.case else {"status": "skipped"}
    try:
        build = cmd_build(args)
        finish = cmd_finish(args)
    except KGError as exc:
        result_file = os.path.join(args.output, "result.json")
        if args.case and os.path.isfile(result_file):
            result = read_json(result_file)
            result["status"] = "unable" if exc.code == "no_sources" else "partial"
            result.setdefault("uncertainty", []).append({"kind": "pipeline_error", **exc.as_dict()})
            write_json(result_file, result, indent=None)
        raise
    return {"status": finish["status"], "init": init, "build": build, "finish": finish}


def cmd_update(args) -> dict:
    """Add one or more sources to an existing graph without renumbering anything."""
    base = read_json(args.graph)
    existing_nodes = {norm_label(n.get("label")): n for n in base.get("nodes") or []}
    work = args.work
    os.makedirs(work, exist_ok=True)
    discovery = kg_parse.discover(args.add_source)
    sources, notes = kg_parse.build_sources(discovery)
    if not sources:
        raise KGError("nothing parseable in %s" % args.add_source, code="no_sources")
    relation_vocab, entity_vocab, rules = _vocab()
    units = kg_extract.sentence_units(sources)
    book = kg_extract.CandidateBook(rules, entity_vocab)
    book.scan(units)
    candidates = book.finalize()
    alignment = kg_extract.align(candidates, rules, entity_vocab)
    draft = kg_extract.autograph(candidates, alignment, units, sources, relation_vocab)
    kg_extract.add_results(draft, units)

    node_map = {n["id"]: n["id"] for n in base.get("nodes") or []}
    added_nodes, merged_nodes, new_ids = [], [], []
    sequence = dict(base.get("sequence") or {"node": 0, "edge": 0})
    used = {n["id"] for n in base.get("nodes") or []}
    for node in draft["nodes"]:
        key = norm_label(node["label"])
        target = existing_nodes.get(key)
        if target and target.get("type") == node.get("type") and node.get("type") != "result":
            node_map[node["id"]] = target["id"]
            merged_nodes.append({"new": node["label"], "into": target["id"],
                                 "reason": "identical label and type; existing id preserved",
                                 "sources": node.get("sources")})
            target_sources = set(target.get("sources") or [])
            target["sources"] = sorted(target_sources | set(node.get("sources") or []))
            target.setdefault("mentions", []).extend(node.get("mentions") or [])
            continue
        sequence["node"] = int(sequence.get("node", 0)) + 1
        new_id = "E-%04d" % sequence["node"]
        while new_id in used:
            sequence["node"] += 1
            new_id = "E-%04d" % sequence["node"]
        used.add(new_id)
        node_map[node["id"]] = new_id
        node["id"] = new_id
        added_nodes.append(node)
        new_ids.append(new_id)

    added_edges = []
    used_edges = {e["id"] for e in base.get("edges") or []}
    for edge in draft["edges"]:
        edge["subject"] = node_map.get(edge["subject"], edge["subject"])
        edge["object"] = node_map.get(edge["object"], edge["object"])
        sequence["edge"] = int(sequence.get("edge", 0)) + 1
        new_id = "R-%04d" % sequence["edge"]
        while new_id in used_edges:
            sequence["edge"] += 1
            new_id = "R-%04d" % sequence["edge"]
        edge["id"] = new_id
        used_edges.add(new_id)
        added_edges.append(edge)

    updated = {
        "schema_version": base.get("schema_version"),
        "nodes": (base.get("nodes") or []) + added_nodes,
        "edges": (base.get("edges") or []) + added_edges,
        "sequence": sequence,
    }
    updated["stats"] = {
        "nodes": len(updated["nodes"]),
        "edges": len(updated["edges"]),
    }
    preserved = all(n["id"] == old for n, old in zip(base.get("nodes") or [],
                                                     [n["id"] for n in base.get("nodes") or []]))
    log_record = {
        "schema_version": "kg-1.0",
        "added_sources": [s["source_id"] for s in sources],
        "preserved_ids": preserved,
        "added_nodes": [{"id": n["id"], "label": n["label"], "type": n["type"]} for n in added_nodes],
        "merged_into_existing": merged_nodes,
        "added_edges": [{"id": e["id"], "type": e["type"]} for e in added_edges],
        "conflicts": kg_graph.find_conflicts(updated),
        "notes": notes,
    }
    write_json(os.path.join(work, "update-log.json"), log_record)
    write_json(os.path.join(work, "graph.json"), updated)
    state = _state(work)
    changes = list(state.get("change_records") or [])
    changes.append({"kind": "incremental_add", "sources": log_record["added_sources"],
                    "added_nodes": len(added_nodes), "merged": len(merged_nodes),
                    "added_edges": len(added_edges)})
    _save_state(work, change_records=changes)
    return {"status": "ok", "preserved_ids": preserved, "added_nodes": len(added_nodes),
            "merged_into_existing": len(merged_nodes), "added_edges": len(added_edges),
            "graph": {"nodes": len(updated["nodes"]), "edges": len(updated["edges"])},
            "log": os.path.relpath(os.path.join(work, "update-log.json"), work)}


def cmd_check(args) -> dict:
    root = args.package or SKILL_ROOT
    errors, warnings = [], []
    files = []
    harbor = getattr(args, "harbor", False)
    for base, dirs, names in os.walk(root):
        for dirname in dirs[:]:
            path = os.path.join(base, dirname)
            if os.path.islink(path):
                errors.append({"check": "no_symlinks", "path": os.path.relpath(path, root)})
                dirs.remove(dirname)
            elif not harbor and dirname in (".git", "__pycache__"):
                dirs.remove(dirname)
        for name in sorted(names):
            path = os.path.join(base, name)
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            if os.path.islink(path):
                errors.append({"check": "no_symlinks", "path": rel})
                continue
            if harbor:
                if not name.lower().endswith((".md", ".py", ".json", ".txt")):
                    errors.append({"check": "worker_extension", "path": rel})
                try:
                    with open(path, encoding="utf-8") as stream:
                        stream.read()
                except UnicodeDecodeError:
                    errors.append({"check": "utf8", "path": rel})
            size = os.path.getsize(path)
            files.append({"path": rel, "bytes": size})
    text_files = [f for f in files if f["path"].lower().endswith(
        (".md", ".py", ".json", ".txt", ".yaml", ".yml", ".jsonl", ".trig", ".mmd", ".dot", ".svg", ".csv"))]
    total = sum(f["bytes"] for f in files)
    if len(text_files) > 50:
        errors.append({"check": "file_count", "detail": "%d text files (limit 50)" % len(text_files)})
    for f in text_files:
        if f["bytes"] > 500 * 1024:
            errors.append({"check": "file_size", "path": f["path"], "detail": "%d bytes (limit 512000)" % f["bytes"]})
    if total > 2 * 1024 * 1024:
        errors.append({"check": "total_size", "detail": "%d bytes (limit 2 MiB)" % total})
    skill_md = os.path.join(root, "SKILL.md")
    if not os.path.isfile(skill_md):
        errors.append({"check": "skill_md", "detail": "SKILL.md missing"})
    else:
        head = read_text(skill_md)[:600]
        if not head.startswith("---"):
            errors.append({"check": "frontmatter", "detail": "SKILL.md does not start with YAML frontmatter"})
        else:
            block = head.split("---", 2)[1]
            if "name:" not in block or "description:" not in block:
                errors.append({"check": "frontmatter", "detail": "name/description missing"})
    py_files = [f["path"] for f in files if f["path"].endswith(".py")]
    for rel in py_files:
        try:
            compile(read_text(os.path.join(root, rel)), rel, "exec")
        except (SyntaxError, UnicodeDecodeError) as exc:
            errors.append({"check": "python_syntax", "path": rel, "detail": str(exc)})
    if not py_files:
        warnings.append({"check": "python_scripts", "detail": "no .py file found"})
    return {"status": "ok" if not errors else "fail", "root": os.path.abspath(root),
            "text_files": len(text_files), "total_bytes": total,
            "errors": errors, "warnings": warnings,
            "files": sorted(files, key=lambda f: f["path"])}


# --------------------------------------------------------------------------- #
# argparse
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Literature knowledge graph skill")
    parser.add_argument("--pretty", action="store_true", help="pretty-print JSON output")
    sub = parser.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--case", default=None, help="path to case.json")
    common.add_argument("--input", default="/input", help="directory holding the case materials")
    common.add_argument("--work", default="/app/work", help="scratch directory")
    common.add_argument("--output", default="/app/output", help="deliverable directory")
    common.add_argument("--graph", default=None, help="graph or draft JSON to use")
    common.add_argument("--queries", default=None, help="query file (list or {queries:[...]})")
    common.add_argument("--alignment", default=None, help="alignment decisions JSON")
    common.add_argument("--no-figures", action="store_true", help="skip figure rendering")

    doctor = sub.add_parser("doctor", help="probe the environment and inputs")
    doctor.add_argument("--work", default="/app/work")
    doctor.add_argument("--input", default=None)

    init = sub.add_parser("init", parents=[common], help="read the case and write an honest partial result")
    build = sub.add_parser("build", parents=[common], help="parse sources, extract candidates, draft a graph")
    bind = sub.add_parser("bind", parents=[common], help="re-verify quotes and bind a draft into graph.json")
    validate = sub.add_parser("validate", parents=[common], help="check the graph against the evidence rules")
    query = sub.add_parser("query", parents=[common], help="execute queries against the graph")
    finish = sub.add_parser("finish", parents=[common], help="bind+validate+query+export+report")
    run = sub.add_parser("run", parents=[common], help="init+build+finish in one call")
    update = sub.add_parser("update", parents=[common], help="incrementally add new sources")
    update.add_argument("--add-source", required=True, help="directory or file with the new paper")
    check = sub.add_parser("check", help="validate the skill package limits")
    check.add_argument("--package", default=None)

    doctor.set_defaults(func=cmd_doctor)
    init.set_defaults(func=cmd_init)
    build.set_defaults(func=cmd_build)
    bind.set_defaults(func=cmd_bind)
    validate.set_defaults(func=cmd_validate)
    query.set_defaults(func=cmd_query)
    finish.set_defaults(func=cmd_finish)
    run.set_defaults(func=cmd_run)
    update.set_defaults(func=cmd_update)
    check.add_argument("--harbor", action="store_true", help="Require worker-compatible UTF-8 text files")
    check.set_defaults(func=cmd_check)
    return parser


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    pretty = "--pretty" in argv
    argv = [a for a in argv if a != "--pretty"]
    parser = build_parser()
    args = parser.parse_args(argv)
    args.pretty = pretty or getattr(args, "pretty", False)
    try:
        payload = args.func(args)
    except KGError as exc:
        _emit(exc.as_dict(), args.pretty)
        return 2
    except Exception as exc:  # structured failure instead of a traceback wall
        _emit({"status": "error", "code": "unhandled", "message": "%s: %s" % (type(exc).__name__, exc),
               "traceback": traceback.format_exc().splitlines()[-6:]}, args.pretty)
        return 3
    _emit(payload, args.pretty)
    return 1 if args.func is cmd_check and payload["status"] != "ok" else 0


if __name__ == "__main__":
    raise SystemExit(main())
