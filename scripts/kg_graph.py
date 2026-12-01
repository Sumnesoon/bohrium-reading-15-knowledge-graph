"""Evidence binding, validation, querying and export for the knowledge graph.

The contract of this module: a node or an edge is only ever as good as the quote
attached to it.  ``bind`` resolves quotes against the parsed paragraph text and
stores the offsets it actually found; ``validate`` re-derives every claim from
those offsets instead of trusting the record.  Anything that cannot be verified
stays in the output as an explicit, status-tagged defect.
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter, defaultdict

from kg_parse import contract_fields, contract_required

from kg_common import (
    DEFAULT_ARTIFACTS,
    KGError,
    SCHEMA_VERSION,
    find_all_occurrences,
    norm_label,
    norm_ws,
    write_json,
    write_jsonl,
    write_text,
)

STRENGTHS = ("direct", "indirect", "inferred")


# --------------------------------------------------------------------------- #
# indices
# --------------------------------------------------------------------------- #
def paragraph_index(sources: list[dict]) -> dict[tuple[str, str], dict]:
    index: dict[tuple[str, str], dict] = {}
    for src in sources:
        for para in src.get("paragraphs") or []:
            index[(src["source_id"], para["paragraph_id"])] = {
                "text": norm_ws(para.get("text") or ""),
                "section": para.get("section"),
                "kind": para.get("kind"),
                "origin": para.get("paragraph_id_origin"),
                "source": src,
            }
    return index


def _sentence_window(text: str, start: int, end: int, limit: int = 400) -> tuple[int, int]:
    """Grow a span to the sentence that contains it (bounded)."""
    left = max(0, start - limit)
    right = min(len(text), end + limit)
    seg = text[left:right]
    rel_start = start - left
    rel_end = end - left
    before = max(seg.rfind(". ", 0, rel_start), seg.rfind("? ", 0, rel_start), seg.rfind("! ", 0, rel_start))
    after_candidates = [i for i in (seg.find(". ", rel_end), seg.find("? ", rel_end), seg.find("! ", rel_end)) if i != -1]
    s = left + (before + 2 if before != -1 else 0)
    e = left + (min(after_candidates) + 1 if after_candidates else len(seg))
    return s, min(e, len(text))


def bind_quote(quote: str, paragraph_text: str) -> dict:
    """Locate ``quote`` inside a paragraph; repair by widening to a sentence.

    Returns ``{status, start, end, quote, repaired}`` where status is one of
    ``verified`` (exact match), ``repaired`` (a longer/short sentence window was
    used) or ``unverified`` (nothing matched).
    """
    paragraph_text = norm_ws(paragraph_text)
    candidate = norm_ws(quote)
    if not candidate:
        return {"status": "unverified", "start": None, "end": None, "quote": "", "repaired": False,
                "reason": "empty quote"}
    hits = find_all_occurrences(paragraph_text, candidate, limit=1)
    if hits:
        return {"status": "verified", "start": hits[0][0], "end": hits[0][1],
                "quote": candidate, "repaired": False}
    # try the longest sentence of the quote that does appear verbatim
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", candidate) if len(s.strip()) > 20]
    sentences.sort(key=len, reverse=True)
    for sent in sentences[:4]:
        hits = find_all_occurrences(paragraph_text, sent, limit=1)
        if hits:
            return {"status": "repaired", "start": hits[0][0], "end": hits[0][1],
                    "quote": sent, "repaired": True,
                    "reason": "quote was paraphrased; the longest verbatim sentence was used instead"}
    # second resort: a verbatim word window inside the paraphrase, longest first
    words = candidate.split()
    if len(words) >= 6:
        for size in range(min(len(words), 24), 4, -1):
            for start in range(0, len(words) - size + 1):
                window = " ".join(words[start:start + size])
                if len(window) < 25:
                    continue
                hits = find_all_occurrences(paragraph_text, window, limit=1)
                if hits:
                    return {"status": "repaired", "start": hits[0][0], "end": hits[0][1],
                            "quote": paragraph_text[hits[0][0]:hits[0][1]], "repaired": True,
                            "reason": "the quote was paraphrased; the longest verbatim word window "
                                      "of the quote was bound instead"}
    # last resort: anchor on the first 6 words
    head = " ".join(candidate.split()[:6])
    if len(head) > 15:
        hits = find_all_occurrences(paragraph_text, head, limit=1)
        if hits:
            start, end = _sentence_window(paragraph_text, hits[0][0], hits[0][1])
            return {"status": "repaired", "start": start, "end": end,
                    "quote": paragraph_text[start:end], "repaired": True,
                    "reason": "only a 6-word prefix matched; the containing sentence was used"}
    return {"status": "unverified", "start": None, "end": None, "quote": candidate,
            "repaired": False, "reason": "quote not found in the paragraph text"}


def _grounded(node: dict, quote: str) -> tuple[bool, str]:
    low = quote.lower()
    if node.get("type") == "result":
        basis = node.get("grounding_basis")
        if basis:
            return True, "explicit grounding basis recorded: %s" % basis
        metric = str(node.get("metric") or "").lower()
        value = str(node.get("value") or "")
        metric_ok = bool(metric) and metric in low
        value_ok = bool(value) and value in quote
        if metric_ok and value_ok:
            return True, "metric and value both appear in the quote"
        return False, "result node needs both its metric and its value in the quote"
    for label in [node.get("label")] + list(node.get("aliases") or []):
        if label and label.lower() in low:
            return True, "label appears verbatim in the quote"
    return False, "no label or alias of this node appears in the quote"


# --------------------------------------------------------------------------- #
# binding
# --------------------------------------------------------------------------- #
def _resolve_node_ref(ref: str, nodes: list[dict], label_index: dict[str, str | None]) -> str | None:
    if not ref:
        return None
    for node in nodes:
        if node.get("id") == ref:
            return node["id"]
    return label_index.get(norm_label(ref))


def bind(draft: dict, sources: list[dict], alignment: dict | None = None,
         registry: dict | None = None, relation_vocab: dict | None = None) -> tuple[dict, dict]:
    """Turn a draft into a verified graph.

    Accepts the draft produced by ``autograph`` or by an agent.  Node references in
    edges may be ids or labels.  Quote offsets are recomputed here, never trusted.
    """
    paragraphs = paragraph_index(sources)
    report = {"nodes": 0, "edges": 0, "verified_quotes": 0, "repaired_quotes": 0,
              "unverified_quotes": 0, "ungrounded": [], "errors": [], "warnings": []}

    nodes: list[dict] = []
    node_by_id: dict[str, dict] = {}
    label_index: dict[str, str | None] = {}
    used_ids: set[str] = set()
    sequence = {"node": 0, "edge": 0}
    if registry:
        sequence = dict(registry.get("sequence") or sequence)
        used_ids.update(registry.get("node_ids") or [])

    def alloc(prefix: str) -> str:
        sequence_key = "node" if prefix == "E" else "edge"
        n = int(sequence.get(sequence_key, len(used_ids) + 1))
        while True:
            n += 1
            candidate = "%s-%04d" % (prefix, n)
            if candidate not in used_ids:
                used_ids.add(candidate)
                sequence[sequence_key] = n
                return candidate

    for raw in draft.get("nodes") or []:
        if not isinstance(raw, dict):
            continue
        label = norm_ws(raw.get("label") or "")
        if not label:
            report["errors"].append({"check": "node_label_missing", "detail": raw})
            continue
        node = {
            "id": raw.get("id") or alloc("E"),
            "type": raw.get("type") or "method",
            "label": label,
            "aliases": [norm_ws(a) for a in (raw.get("aliases") or []) if norm_ws(a)],
            "cluster_id": raw.get("cluster_id"),
            "sources": list(raw.get("sources") or []),
            "mentions": [],
            "attributes": dict(raw.get("attributes") or {}),
            "derived_from": raw.get("derived_from") or "agent",
        }
        for extra_key in ("metric", "value", "table_id", "table_header", "grounding_basis",
                          "definition", "notes"):
            if extra_key in raw:
                node[extra_key] = raw[extra_key]
        if node["id"] in node_by_id:
            node["id"] = alloc("E")
        # mentions: keep only those that can be bound
        for mention in raw.get("mentions") or []:
            bound = _bind_mention(mention, paragraphs, report)
            if bound:
                node["mentions"].append(bound)
        primary = raw.get("evidence") or {}
        if primary and not node["mentions"]:
            bound = _bind_mention(primary, paragraphs, report)
            if bound:
                node["mentions"].append(bound)
        if not node["mentions"] and raw.get("paragraph_id") and raw.get("quote"):
            bound = _bind_mention({"paragraph_id": raw["paragraph_id"], "quote": raw["quote"],
                                   "source_id": raw.get("source_id")}, paragraphs, report)
            if bound:
                node["mentions"].append(bound)
        node["evidence"] = node["mentions"][0] if node["mentions"] else None
        if not node["sources"]:
            node["sources"] = sorted({m["source_id"] for m in node["mentions"]})
        if alignment:
            if not node["cluster_id"]:
                for cluster in alignment.get("clusters", []):
                    if any(norm_label(m["label"]) == norm_label(label) for m in cluster.get("members", [])):
                        node["cluster_id"] = cluster["cluster_id"]
                        break
        for alias in [label] + node["aliases"]:
            key = norm_label(alias)
            if label_index.setdefault(key, node["id"]) != node["id"]:
                label_index[key] = None
        grounded, why = _grounded(node, node["mentions"][0]["quote"]) if node["mentions"] else (False, "no bound mention")
        node["grounding"] = {"ok": grounded, "detail": why}
        if not grounded:
            report["ungrounded"].append({"id": node["id"], "label": label, "detail": why})
        nodes.append(node)
        node_by_id[node["id"]] = node
        report["nodes"] += 1

    edges: list[dict] = []
    seen_edges: dict[tuple, dict] = {}
    for raw in draft.get("edges") or []:
        if not isinstance(raw, dict):
            continue
        subject = _resolve_node_ref(raw.get("subject") or "", nodes, label_index)
        obj = _resolve_node_ref(raw.get("object") or "", nodes, label_index)
        if not subject or not obj or subject == obj:
            report["errors"].append({
                "check": "edge_endpoint_unresolved",
                "detail": {"subject": raw.get("subject"), "object": raw.get("object"),
                           "type": raw.get("type")},
            })
            continue
        evidence = _bind_mention(raw.get("evidence") or raw, paragraphs, report)
        if not evidence:
            report["errors"].append({"check": "edge_evidence_unbound",
                                     "detail": {"subject": subject, "object": obj, "type": raw.get("type")}})
            continue
        strength = (raw.get("evidence") or {}).get("strength") or raw.get("strength") or "direct"
        if strength not in STRENGTHS:
            report["warnings"].append({"check": "unknown_strength", "detail": strength})
            strength = "indirect"
        edge = {
            "id": raw.get("id") or alloc("R"),
            "type": raw.get("type"),
            "subject": subject,
            "object": obj,
            "direction": raw.get("direction") or "subject_to_object",
            "direction_note": raw.get("direction_note") or "",
            "condition": norm_ws(raw.get("condition") or ""),
            "condition_reported": bool(raw.get("condition_reported", bool(raw.get("condition")))),
            "evidence": {
                **evidence,
                "strength": strength,
                "voice": (raw.get("evidence") or {}).get("voice") or "neutral",
                "voice_reason": (raw.get("evidence") or {}).get("voice_reason") or "",
                "cue": (raw.get("evidence") or {}).get("cue") or "",
            },
            "asserted": bool(raw.get("asserted", strength in ("direct", "indirect"))),
            "confidence": float(raw.get("confidence") or (0.85 if strength == "direct" else 0.6)),
            "derived_from": raw.get("derived_from") or "agent",
        }
        relation_def = ((relation_vocab or {}).get("relations") or [])
        required = any(r.get("id") == edge["type"] and r.get("requires_condition")
                       for r in relation_def)
        if raw.get("cue_justification"):
            edge["cue_justification"] = raw["cue_justification"]
        if raw.get("notes"):
            edge["notes"] = raw["notes"]
        if required and not edge["condition"]:
            edge["condition"] = "not stated in the quoted sentence"
            edge["condition_reported"] = False
        if edge["id"] in {e["id"] for e in edges}:
            edge["id"] = alloc("R")
        signature = (edge["type"], edge["subject"], edge["object"],
                     edge["evidence"]["source_id"], edge["evidence"]["paragraph_id"],
                     edge["evidence"]["start"], edge["evidence"]["end"], edge["condition"])
        if signature in seen_edges:
            keep = seen_edges[signature]
            if edge["confidence"] > keep["confidence"]:
                seen_edges[signature] = edge
            continue
        seen_edges[signature] = edge
    edges = list(seen_edges.values())
    report["edges"] = len(edges)

    graph = {
        "schema_version": SCHEMA_VERSION,
        "nodes": nodes,
        "edges": edges,
        "stats": {
            "nodes": len(nodes),
            "edges": len(edges),
            "node_types": dict(Counter(n["type"] for n in nodes)),
            "edge_types": dict(Counter(e["type"] for e in edges)),
            "sources": sorted({e["evidence"]["source_id"] for e in edges}
                              | {s for n in nodes for s in n["sources"]}),
            "strength": dict(Counter(e["evidence"]["strength"] for e in edges)),
        },
        "sequence": sequence,
    }
    return graph, report


def _bind_mention(mention: dict, paragraphs: dict, report: dict) -> dict | None:
    if not isinstance(mention, dict):
        return None
    source_id = mention.get("source_id")
    paragraph_id = mention.get("paragraph_id")
    quote = mention.get("quote") or ""
    if not paragraph_id:
        return None
    candidates = []
    if source_id:
        candidates.append((source_id, paragraph_id))
    else:
        candidates.extend([k for k in paragraphs if k[1] == paragraph_id])
    if len(candidates) > 1:
        report["errors"].append({"check": "ambiguous_paragraph_source",
                                 "detail": {"paragraph_id": paragraph_id}})
        return None
    for key in candidates:
        para = paragraphs.get(key)
        if not para:
            continue
        bound = bind_quote(quote, para["text"])
        if bound["status"] == "unverified":
            report["unverified_quotes"] += 1
            return {
                "source_id": key[0], "paragraph_id": key[1], "quote": norm_ws(quote)[:400],
                "start": None, "end": None, "status": "unverified",
                "reason": bound.get("reason"), "section": para.get("section"),
            }
        if bound["status"] == "verified":
            report["verified_quotes"] += 1
        else:
            report["repaired_quotes"] += 1
        return {
            "source_id": key[0],
            "paragraph_id": key[1],
            "quote": bound["quote"],
            "start": bound["start"],
            "end": bound["end"],
            "status": bound["status"],
            "section": para.get("section"),
            "paragraph_id_origin": para.get("origin"),
            "surface": mention.get("surface") or "",
        }
    report["errors"].append({"check": "paragraph_not_found",
                             "detail": {"source_id": source_id, "paragraph_id": paragraph_id}})
    return None


# --------------------------------------------------------------------------- #
# validation
# --------------------------------------------------------------------------- #
def validate(graph: dict, sources: list[dict], relation_vocab: dict, entity_vocab: dict,
             contract: dict | None = None, result: dict | None = None,
             registry: dict | None = None) -> dict:
    errors: list[dict] = []
    warnings: list[dict] = []
    checks: list[dict] = []

    def check(check_id: str, ok: bool, detail: str = "", severity: str = "error",
              subject: str | None = None) -> None:
        record = {"check": check_id, "ok": bool(ok), "detail": detail}
        if subject:
            record["subject"] = subject
        if not ok:
            bucket = errors if severity == "error" else warnings
            bucket.append(dict(record))
        checks.append(record)

    relation_defs = {r["id"]: r for r in relation_vocab.get("relations", [])}
    type_defs = {t["id"] for t in entity_vocab.get("types", [])}
    nodes = graph.get("nodes") or []
    edges = graph.get("edges") or []
    paragraphs = paragraph_index(sources)
    node_by_id = {n["id"]: n for n in nodes}

    check("V01_node_ids_unique", len(node_by_id) == len(nodes),
          "%d nodes, %d unique ids" % (len(nodes), len(node_by_id)))
    edge_ids = [e.get("id") for e in edges]
    check("V02_edge_ids_unique", len(set(edge_ids)) == len(edge_ids),
          "%d edges, %d unique ids" % (len(edges), len(set(edge_ids))))
    bad_types = sorted({n.get("type") for n in nodes if n.get("type") not in type_defs})
    check("V03_node_types_closed", not bad_types, "unknown node types: %s" % bad_types)
    bad_rels = sorted({e.get("type") for e in edges if e.get("type") not in relation_defs})
    check("V04_relations_closed", not bad_rels, "unknown relation types: %s" % bad_rels)

    dangling = [e["id"] for e in edges if e.get("subject") not in node_by_id or e.get("object") not in node_by_id]
    check("V05_endpoints_exist", not dangling, "dangling edges: %s" % dangling[:5])

    type_violations = []
    for edge in edges:
        rel = relation_defs.get(edge.get("type")) or {}
        subj = node_by_id.get(edge.get("subject")) or {}
        obj = node_by_id.get(edge.get("object")) or {}
        if rel and (subj.get("type") not in rel.get("subject_types", []) or
                    obj.get("type") not in rel.get("object_types", [])):
            type_violations.append({
                "edge": edge["id"], "type": edge["type"],
                "subject_type": subj.get("type"), "object_type": obj.get("type"),
            })
    check("V06_endpoint_types_allowed", not type_violations,
          "type violations: %s" % json.dumps(type_violations[:5], ensure_ascii=False),
          severity="warning")

    # evidence verification
    unverified_nodes = []
    for node in nodes:
        for mention in node.get("mentions") or []:
            key = (mention.get("source_id"), mention.get("paragraph_id"))
            para = paragraphs.get(key)
            if not para:
                unverified_nodes.append({"node": node["id"], "reason": "paragraph missing"})
                continue
            if mention.get("status") == "unverified" or mention.get("start") is None:
                unverified_nodes.append({"node": node["id"], "reason": "quote unverified"})
                continue
            start, end = mention.get("start"), mention.get("end")
            if not (isinstance(start, int) and isinstance(end, int) and para["text"][start:end] == mention.get("quote")):
                unverified_nodes.append({"node": node["id"], "reason": "offset does not reproduce the quote"})
    check("V07_node_evidence_verifiable", not unverified_nodes,
          "%d node mentions fail verification: %s" % (len(unverified_nodes), unverified_nodes[:3]))

    unverified_edges = []
    for edge in edges:
        ev = edge.get("evidence") or {}
        para = paragraphs.get((ev.get("source_id"), ev.get("paragraph_id")))
        if not para:
            unverified_edges.append({"edge": edge["id"], "reason": "paragraph missing"})
            continue
        if ev.get("status") == "unverified" or ev.get("start") is None:
            unverified_edges.append({"edge": edge["id"], "reason": "quote unverified"})
            continue
        if para["text"][ev["start"]:ev.get("end")] != ev.get("quote"):
            unverified_edges.append({"edge": edge["id"], "reason": "offset mismatch"})
    check("V08_edge_evidence_verifiable", not unverified_edges,
          "%d edges fail verification: %s" % (len(unverified_edges), unverified_edges[:3]))

    # grounding
    ungrounded = []
    for node in nodes:
        quote = ((node.get("mentions") or [{}])[0]).get("quote") or ""
        ok, _why = _grounded(node, quote) if quote else (False, "no quote")
        node["grounding"] = {"ok": ok, "detail": _why}
        if not ok:
            ungrounded.append(node["id"])
    check("V09_labels_grounded", not ungrounded,
          "nodes whose label is absent from their own quote: %s" % ungrounded[:8])

    # edge hints
    bad_strength = [e["id"] for e in edges if (e.get("evidence") or {}).get("strength") not in STRENGTHS]
    check("V10_strength_vocabulary", not bad_strength, "bad strength values: %s" % bad_strength[:5])
    inferred_asserted = [e["id"] for e in edges
                         if (e.get("evidence") or {}).get("strength") == "inferred" and e.get("asserted")]
    check("V11_inferred_not_asserted", not inferred_asserted,
          "inferred edges must set asserted=false: %s" % inferred_asserted[:5])
    missing_direction = [e["id"] for e in edges if not e.get("direction")]
    check("V12_direction_present", not missing_direction, "edges without direction: %s" % missing_direction[:5])

    # conditions for comparative relations
    no_condition = []
    for edge in edges:
        rel = relation_defs.get(edge.get("type")) or {}
        if rel.get("requires_condition") and not edge.get("condition"):
            no_condition.append(edge["id"])
    check("V13_condition_for_comparative", not no_condition,
          "comparative/metric edges without a condition string (condition_reported=false is acceptable, "
          "the field must still say what is known): %s" % no_condition[:8], severity="warning")

    # cue gating
    uncued = []
    for edge in edges:
        rel = relation_defs.get(edge.get("type")) or {}
        quote = (edge.get("evidence") or {}).get("quote") or ""
        cues = rel.get("cues") or []
        matched = False
        for cue in cues:
            try:
                if re.search(cue, quote, re.I):
                    matched = True
                    break
            except re.error:
                continue
        if not matched and not (edge.get("cue_justification") or "").strip():
            uncued.append(edge["id"])
    check("V14_relation_cued", not uncued,
          "edges whose quote contains no cue for their own relation type: %s" % uncued[:8],
          severity="warning")

    # results stay source scoped
    cross = []
    for node in nodes:
        if node.get("type") == "result" and len(node.get("sources") or []) > 1:
            cross.append(node["id"])
    check("V15_result_not_cross_paper", not cross,
          "result nodes spanning more than one paper: %s" % cross)

    # no duplicate canonical labels after merging
    label_counts = Counter(norm_label(n.get("label")) for n in nodes)
    duplicate_labels = [label for label, count in label_counts.items() if count > 1]
    check("V16_no_duplicate_labels", not duplicate_labels,
          "labels used by more than one node (alignment missed a merge or a homonym): %s"
          % duplicate_labels[:8], severity="warning")

    # paragraph origin is never presented as a PDF page
    bad_claims = []
    for node in nodes:
        for mention in node.get("mentions") or []:
            for field in ("page", "pdf_page", "page_number"):
                if field in mention:
                    bad_claims.append({"node": node["id"], "field": field})
    check("V17_no_pdf_page_claims", not bad_claims,
          "records claim a PDF page although the input has JATS paragraph ids only: %s" % bad_claims[:3])

    # contract coverage
    if contract and result is not None:
        required = contract_required(contract)
        payload = result or {}
        missing = [k for k in required if k not in payload]
        check("V18_contract_required_fields", not missing, "missing required fields: %s" % missing)

    # stable ids across runs
    if registry:
        # renumbering means a label that had an id now wears a different one; ids that were
        # merged away or pruned are a recorded decision, not a stability failure
        previous_labels = registry.get("labels") or {}
        renumbered = []
        for label, old_id in previous_labels.items():
            current = next((n for n in nodes if norm_label(n.get("label")) == label), None)
            if current and current.get("id") != old_id:
                renumbered.append({"label": label, "was": old_id, "now": current.get("id")})
        check("V19_ids_stable", not renumbered,
              "labels that changed id between runs: %s" % renumbered[:5])

    # queries
    if result is not None:
        queries = result.get("queries") or []
        executed = [q for q in queries if q.get("status") in ("answered", "empty", "undetermined")]
        check("V20_queries_executed", len(executed) >= 3,
              "%d executed queries (>=3 required)" % len(executed),
              severity="error" if len(executed) < 3 and contract else "warning")
        no_evidence = [q.get("id") for q in executed
                       if q.get("status") == "answered"
                       and not (q.get("evidence") or q.get("subgraph", {}).get("edges"))]
        check("V21_queries_have_evidence", not no_evidence,
              "answered queries without evidence: %s" % no_evidence, severity="warning")
        empty = [q.get("id") for q in executed if q.get("status") == "empty"]
        check("V22_empty_queries_explained", all(
            (q.get("reason") or "").strip() for q in executed if q.get("status") == "empty"),
            "empty queries must state why: %s" % empty, severity="warning")

    return {
        "schema_version": SCHEMA_VERSION,
        "status": "pass" if not errors else "fail",
        "errors": errors,
        "warnings": warnings,
        "checks": checks,
        "counts": {
            "errors": len(errors),
            "warnings": len(warnings),
            "checks": len(checks),
            "passed": sum(1 for c in checks if c["ok"]),
        },
    }


# --------------------------------------------------------------------------- #
# conflicts
# --------------------------------------------------------------------------- #
def find_conflicts(graph: dict, alignment: dict | None = None) -> list[dict]:
    """Cross-paper numeric conflicts and acronym collisions.

    A conflict is not an error: both statements stay in the graph, marked as
    paper-scoped, and are reported together.  They are never averaged or merged.
    """
    conflicts: list[dict] = []
    results = [n for n in graph.get("nodes") or [] if n.get("type") == "result"]
    by_metric = defaultdict(list)
    for node in results:
        metric = norm_label(node.get("metric") or "")
        if metric and node.get("value") is not None:
            by_metric[metric].append(node)
    counter = 0
    for key, group in by_metric.items():
        by_source = defaultdict(list)
        for node in group:
            for source in node.get("sources") or []:
                by_source[source].append(node)
        if len(by_source) < 2 or len({str(node["value"]) for node in group}) < 2:
            continue
        counter += 1
        conflicts.append({
            "id": "X-%04d" % counter,
            "kind": "cross_paper_numeric",
            "metric": group[0].get("metric"),
            "statement": "papers report different values under the same metric name",
            "comparability": "undetermined unless dataset, split, units and experimental conditions agree",
            "values": [
                {
                    "source_id": source,
                    "node_id": node["id"],
                    "value": node.get("value"),
                    "quote": (node.get("mentions") or [{}])[0].get("quote"),
                    "paragraph_id": (node.get("mentions") or [{}])[0].get("paragraph_id"),
                    "condition": node.get("attributes", {}).get("condition"),
                }
                for source, nodes_ in by_source.items() for node in nodes_
            ],
            "resolution": "kept paper-scoped; values are not averaged, ranked or merged into one claim",
        })
    counter = len(conflicts)
    for cluster in (alignment or {}).get("clusters", []):
        if cluster.get("decision") != "kept_separate":
            continue
        counter += 1
        conflicts.append({
            "id": "X-%04d" % counter,
            "kind": "same_surface_different_object",
            "metric": None,
            "statement": "the same surface form names different objects and was NOT merged",
            "cluster_id": cluster.get("cluster_id"),
            "labels": [m.get("label") for m in cluster.get("members", [])],
            "values": [
                {"source_id": (m.get("sources") or [None])[0], "label": m.get("label"),
                 "evidence": m.get("evidence")}
                for m in cluster.get("members", [])
            ],
            "resolution": cluster.get("reason"),
        })
    return conflicts


# --------------------------------------------------------------------------- #
# query
# --------------------------------------------------------------------------- #
def _node_view(node: dict) -> dict:
    return {
        "id": node.get("id"), "type": node.get("type"), "label": node.get("label"),
        "aliases": node.get("aliases"), "sources": node.get("sources"),
        "evidence": (node.get("mentions") or [None])[0],
    }


def _edge_view(edge: dict, node_by_id: dict) -> dict:
    return {
        "id": edge.get("id"), "type": edge.get("type"),
        "subject": edge.get("subject"),
        "subject_label": (node_by_id.get(edge.get("subject")) or {}).get("label"),
        "object": edge.get("object"),
        "object_label": (node_by_id.get(edge.get("object")) or {}).get("label"),
        "condition": edge.get("condition"),
        "asserted": edge.get("asserted"),
        "strength": (edge.get("evidence") or {}).get("strength"),
        "evidence": edge.get("evidence"),
    }


def _match_label(graph: dict, text: str) -> list[dict]:
    exact_id = [node for node in graph.get("nodes") or [] if node["id"] == text]
    if exact_id:
        return exact_id
    key = norm_label(text)
    exact, partial = [], []
    for node in graph.get("nodes") or []:
        labels = [node.get("label")] + list(node.get("aliases") or [])
        if any(norm_label(l) == key for l in labels if l):
            exact.append(node)
        elif key and any(key in norm_label(l) or norm_label(l) in key for l in labels if l and len(norm_label(l)) > 2):
            partial.append(node)
    return exact or partial


def infer_query(question: str, graph: dict) -> dict:
    """Map a natural-language question onto one of the executable operators."""
    low = (question or "").lower()
    nodes = graph.get("nodes") or []
    # prefer exact label mentions, longest first
    mentions: list[dict] = []
    for node in sorted(nodes, key=lambda n: -len(str(n.get("label") or ""))):
        label = str(node.get("label") or "")
        if len(label) >= 3 and label.lower() in low:
            if all(m["id"] != node["id"] for m in mentions):
                mentions.append(node)
    if any(word in low for word in ("conflict", "disagree", "agree", "difference", "矛盾", "一致", "差异")):
        return {"op": "conflicts", "params": {}}
    if any(word in low for word in ("path", "connect", "relation between", "路径", "关系链")) and len(mentions) >= 2:
        return {"op": "path", "params": {"from": mentions[0]["label"], "to": mentions[1]["label"]}}
    if any(word in low for word in ("evidence", "support", "strength", "证据", "支撑")):
        return {"op": "evidence_audit", "params": {}}
    if any(word in low for word in ("which method", "who use", "uses", "using", "使用")) and mentions:
        return {"op": "neighbors", "params": {"node": mentions[0]["label"], "direction": "in"}}
    if len(mentions) >= 2:
        return {"op": "edges_between", "params": {"a": mentions[0]["label"], "b": mentions[1]["label"]}}
    if len(mentions) == 1:
        return {"op": "neighbors", "params": {"node": mentions[0]["label"]}}
    if any(word in low for word in ("type", "types", "分布", "类型")):
        return {"op": "coverage", "params": {}}
    return {"op": "coverage", "params": {}}


def run_query(spec: dict, graph: dict, conflicts: list[dict] | None = None) -> dict:
    node_by_id = {n["id"]: n for n in graph.get("nodes") or []}
    edges = graph.get("edges") or []
    op = spec.get("op") or "coverage"
    params = spec.get("params") or {}

    def subgraph_of(edge_list: list[dict], extra_nodes: list[str] | None = None) -> dict:
        node_ids = set(extra_nodes or [])
        for edge in edge_list:
            node_ids.add(edge["subject"])
            node_ids.add(edge["object"])
        return {
            "nodes": [_node_view(node_by_id[i]) for i in sorted(node_ids) if i in node_by_id],
            "edges": [_edge_view(e, node_by_id) for e in edge_list],
        }

    def evidence_of(edge_list: list[dict]) -> list[dict]:
        out = []
        for edge in edge_list:
            ev = edge.get("evidence") or {}
            out.append({
                "edge_id": edge["id"],
                "type": edge["type"],
                "source_id": ev.get("source_id"),
                "paragraph_id": ev.get("paragraph_id"),
                "quote": ev.get("quote"),
                "offset": [ev.get("start"), ev.get("end")],
                "strength": ev.get("strength"),
            })
        return out

    def undetermined_of(edge_list: list[dict]) -> list[dict]:
        out = []
        for edge in edge_list:
            if (edge.get("evidence") or {}).get("strength") == "inferred" or not edge.get("asserted"):
                out.append({"edge_id": edge["id"],
                            "reason": "inferred/not asserted; co-occurrence is not a stated relation"})
        return out

    selectors = {"by_label": ("label",), "neighbors": ("node",),
                 "edges_between": ("a", "b"), "path": ("from", "to"), "filter": ("target",)}
    for selector in selectors.get(op, ()):
        matches = _match_label(graph, params.get(selector) or "")
        if len(matches) > 1:
            ids = [node["id"] for node in matches]
            return {"status": "undetermined", "answer": None,
                    "reason": "Multiple nodes match %r. Select a node ID." % params.get(selector),
                    "subgraph": subgraph_of([], ids), "evidence": [],
                    "undetermined": [{"param": selector, "candidate_node_ids": ids}]}

    if op == "by_label":
        matches = _match_label(graph, params.get("label") or "")
        if not matches:
            return {"status": "empty", "answer": None, "reason": "no node or alias matches %r" % params.get("label"),
                    "subgraph": {"nodes": [], "edges": []}, "evidence": [], "undetermined": []}
        node = matches[0]
        return {"status": "answered",
                "answer": {"node": _node_view(node)},
                "subgraph": subgraph_of([], [node["id"]]),
                "evidence": [{"node_id": node["id"], **mention}
                             for mention in node.get("mentions") or []],
                "undetermined": []}

    if op == "neighbors":
        matches = _match_label(graph, params.get("node") or "")
        if not matches:
            return {"status": "empty", "answer": None,
                    "reason": "no node or alias matches %r" % params.get("node"),
                    "subgraph": {"nodes": [], "edges": []}, "evidence": [], "undetermined": []}
        node = matches[0]
        direction = params.get("direction") or "both"
        relation = params.get("relation")
        picked = []
        for edge in edges:
            if relation and edge.get("type") != relation:
                continue
            if direction in ("out", "both") and edge["subject"] == node["id"]:
                picked.append(edge)
            elif direction in ("in", "both") and edge["object"] == node["id"]:
                picked.append(edge)
        neighbors = []
        for edge in picked:
            other = edge["object"] if edge["subject"] == node["id"] else edge["subject"]
            neighbors.append({
                "edge_type": edge["type"],
                "direction": "out" if edge["subject"] == node["id"] else "in",
                "node": _node_view(node_by_id[other]) if other in node_by_id else None,
            })
        status = "answered" if picked else "empty"
        return {"status": status,
                "answer": {"node": _node_view(node), "neighbors": neighbors,
                           "count": len(neighbors)} if picked else None,
                "reason": None if picked else "the node exists but no asserted edge of that kind reaches it",
                "subgraph": subgraph_of(picked, [node["id"]]),
                "evidence": evidence_of(picked),
                "undetermined": undetermined_of(picked)}

    if op == "edges_between":
        a = _match_label(graph, params.get("a") or "")
        b = _match_label(graph, params.get("b") or "")
        if not a or not b:
            return {"status": "empty", "answer": None,
                    "reason": "endpoint missing: %r / %r" % (params.get("a"), params.get("b")),
                    "subgraph": {"nodes": [], "edges": []}, "evidence": [], "undetermined": []}
        picked = [e for e in edges if {e["subject"], e["object"]} == {a[0]["id"], b[0]["id"]}]
        return {"status": "answered" if picked else "empty",
                "answer": {"pairs": [_edge_view(e, node_by_id) for e in picked]} if picked else None,
                "reason": None if picked else "no asserted edge links these two nodes directly",
                "subgraph": subgraph_of(picked, [a[0]["id"], b[0]["id"]]),
                "evidence": evidence_of(picked),
                "undetermined": undetermined_of(picked)}

    if op == "path":
        a = _match_label(graph, params.get("from") or "")
        b = _match_label(graph, params.get("to") or "")
        if not a or not b:
            return {"status": "empty", "answer": None,
                    "reason": "endpoint missing: %r / %r" % (params.get("from"), params.get("to")),
                    "subgraph": {"nodes": [], "edges": []}, "evidence": [], "undetermined": []}
        start, goal = a[0]["id"], b[0]["id"]
        adjacency = defaultdict(list)
        for edge in edges:
            adjacency[edge["subject"]].append(edge)
            adjacency[edge["object"]].append(edge)
        frontier = [(start, [])]
        visited = {start}
        found_path = None
        max_depth = int(params.get("max_depth") or 4)
        while frontier and not found_path:
            next_frontier = []
            for current, trail in frontier:
                if current == goal:
                    found_path = trail
                    break
                if len(trail) >= max_depth:
                    continue
                for edge in adjacency.get(current, []):
                    other = edge["object"] if edge["subject"] == current else edge["subject"]
                    if other in visited:
                        continue
                    visited.add(other)
                    next_frontier.append((other, trail + [edge]))
            frontier = next_frontier
        if found_path is None:
            return {"status": "empty", "answer": None,
                    "reason": "no path of <=%d edges connects these nodes" % max_depth,
                    "subgraph": subgraph_of([], [start, goal]), "evidence": [], "undetermined": []}
        return {"status": "answered",
                "answer": {"hops": len(found_path),
                           "steps": [_edge_view(e, node_by_id) for e in found_path]},
                "subgraph": subgraph_of(found_path, [start, goal]),
                "evidence": evidence_of(found_path),
                "undetermined": undetermined_of(found_path)}

    if op == "conflicts":
        conflicts = conflicts if conflicts is not None else find_conflicts(graph)
        return {"status": "answered" if conflicts else "empty",
                "answer": {"conflicts": conflicts} if conflicts else None,
                "reason": None if conflicts else "no cross-paper numeric conflict detected",
                "subgraph": {"nodes": [], "edges": []},
                "evidence": [{"conflict_id": c["id"], "values": c["values"]} for c in conflicts],
                "undetermined": []}

    if op == "evidence_audit":
        weak = [e for e in edges if (e.get("evidence") or {}).get("strength") != "direct"]
        return {"status": "answered",
                "answer": {
                    "direct": sum(1 for e in edges if (e.get("evidence") or {}).get("strength") == "direct"),
                    "indirect": sum(1 for e in edges if (e.get("evidence") or {}).get("strength") == "indirect"),
                    "inferred": sum(1 for e in edges if (e.get("evidence") or {}).get("strength") == "inferred"),
                    "weakest_edges": [_edge_view(e, node_by_id) for e in weak][:10],
                },
                "subgraph": subgraph_of(weak) if weak else subgraph_of(edges[:10]),
                "evidence": evidence_of(weak) or evidence_of(edges[:10]),
                "undetermined": undetermined_of(weak)}

    if op == "filter":
        node_type = params.get("node_type")
        relation = params.get("relation")
        target = params.get("target")
        picks = []
        target_matches = _match_label(graph, target) if target else []
        target_ids = {n["id"] for n in target_matches}
        if target and not target_ids:
            return {"status": "empty", "answer": None, "reason": "no target matches %r" % target,
                    "subgraph": subgraph_of([]), "evidence": [], "undetermined": []}
        for edge in edges:
            if relation and edge["type"] != relation:
                continue
            if target_ids and edge["object"] not in target_ids:
                continue
            subject = node_by_id.get(edge["subject"])
            if node_type and (not subject or subject.get("type") != node_type):
                continue
            picks.append(edge)
        return {"status": "answered" if picks else "empty",
                "answer": {"count": len(picks)} if picks else None,
                "reason": None if picks else "no edge satisfies the filter",
                "subgraph": subgraph_of(picks),
                "evidence": evidence_of(picks),
                "undetermined": undetermined_of(picks)}

    if op == "cross_paper":
        nodes = graph.get("nodes") or []
        shared = [n for n in nodes if len(n.get("sources") or []) > 1]
        shared.sort(key=lambda n: (n.get("type"), str(n.get("label"))))
        evidence = []
        for node in shared:
            for mention in node.get("mentions") or []:
                evidence.append({
                    "node_id": node["id"], "label": node["label"], "type": node["type"],
                    "source_id": mention.get("source_id"),
                    "paragraph_id": mention.get("paragraph_id"),
                    "quote": mention.get("quote"),
                    "offset": [mention.get("start"), mention.get("end")],
                    "strength": "direct",
                })
        kept = [n for n in nodes
                if not n.get("sources") or len(n.get("sources") or []) == 1]
        return {
            "status": "answered" if shared else "empty",
            "answer": {
                "shared_concepts": [
                    {"id": n["id"], "label": n["label"], "type": n["type"],
                     "sources": n.get("sources"),
                     "mention_count": len(n.get("mentions") or [])}
                    for n in shared
                ],
                "single_paper_nodes": len(kept),
                "note": "a shared node means a shared concept, never a shared sample, "
                        "model instance, dataset version or experimental condition",
            } if shared else None,
            "reason": None if shared else "no concept node carries evidence from both papers",
            "subgraph": {"nodes": [_node_view(n) for n in shared], "edges": []},
            "evidence": evidence,
            "undetermined": [],
        }

    # coverage
    nodes = graph.get("nodes") or []
    stats = {
        "nodes": len(nodes),
        "edges": len(edges),
        "node_types": dict(Counter(n.get("type") for n in nodes)),
        "edge_types": dict(Counter(e.get("type") for e in edges)),
        "sources": sorted({s for n in nodes for s in (n.get("sources") or [])}),
        "strength": dict(Counter((e.get("evidence") or {}).get("strength") for e in edges)),
        "cross_paper_nodes": sorted(
            n["id"] for n in nodes if len(n.get("sources") or []) > 1
        ),
    }
    return {"status": "answered", "answer": stats,
            "subgraph": {"nodes": [_node_view(n) for n in nodes], "edges": []},
            "evidence": [], "undetermined": []}


def run_queries(specs: list[dict], graph: dict, conflicts: list[dict] | None = None) -> list[dict]:
    out = []
    for index, spec in enumerate(specs, start=1):
        record = dict(spec)
        record.setdefault("id", "Q%d" % index)
        if not record.get("op"):
            inferred = infer_query(record.get("question") or "", graph)
            record["op"] = inferred["op"]
            record.setdefault("params", inferred["params"])
            record["operator_inferred"] = True
        try:
            result = run_query(record, graph, conflicts)
        except Exception as exc:  # a query must never break the run
            result = {"status": "error", "answer": None, "reason": "%s: %s" % (type(exc).__name__, exc),
                      "subgraph": {"nodes": [], "edges": []}, "evidence": [], "undetermined": []}
        record.update(result)
        out.append(record)
    return out


# --------------------------------------------------------------------------- #
# export
# --------------------------------------------------------------------------- #
def _dot(graph: dict) -> str:
    lines = ["digraph KG {", "  graph [rankdir=LR, fontname=\"Helvetica\"];",
             "  node [shape=box, style=\"rounded,filled\", fontname=\"Helvetica\", fontsize=10];",
             "  edge [fontname=\"Helvetica\", fontsize=8];"]
    palette = {
        "method": "#dbeafe", "dataset": "#dcfce7", "task": "#fef9c3", "metric": "#fae8ff",
        "result": "#ffe4e6", "researcher": "#ffedd5", "condition": "#e0e7ff", "venue": "#f1f5f9",
    }
    for node in graph.get("nodes") or []:
        fill = palette.get(node.get("type"), "#f8fafc")
        label = "%s\\n(%s)" % (str(node.get("label")).replace('"', "'"),
                               node.get("type"))
        lines.append('  "%s" [label="%s", fillcolor="%s"];' % (node["id"], label, fill))
    for edge in graph.get("edges") or []:
        style = "solid" if edge.get("asserted") else "dashed"
        lines.append('  "%s" -> "%s" [label="%s", style=%s];'
                     % (edge["subject"], edge["object"], edge.get("type"), style))
    lines.append("}")
    return "\n".join(lines) + "\n"


def _mermaid(graph: dict) -> str:
    lines = ["flowchart LR"]
    for node in graph.get("nodes") or []:
        safe = str(node.get("label")).replace('"', "'").replace("(", "[").replace(")", "]")
        lines.append('  %s["%s<br/><small>%s</small>"]' % (node["id"].replace("-", "_"), safe, node.get("type")))
    for edge in graph.get("edges") or []:
        arrow = "-->" if edge.get("asserted") else "-.->"
        lines.append("  %s %s|%s| %s" % (edge["subject"].replace("-", "_"), arrow,
                                         edge.get("type"), edge["object"].replace("-", "_")))
    return "\n".join(lines) + "\n"


def _trig(graph: dict, sources: list[dict]) -> str:
    lines = [
        "@prefix kg: <https://w3id.org/litkg/ontology#> .",
        "@prefix prov: <http://www.w3.org/ns/prov#> .",
        "@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .",
        "",
        "<https://w3id.org/litkg/graph> {",
    ]
    for node in graph.get("nodes") or []:
        subject = "<https://w3id.org/litkg/node/%s>" % node["id"]
        lines.append('  %s a kg:%s ;' % (subject, node.get("type")))
        lines.append('    kg:label "%s" .' % str(node.get("label")).replace('"', '\\"'))
        for mention in (node.get("mentions") or [])[:3]:
            evidence = "<https://w3id.org/litkg/evidence/%s-%s-%s>" % (
                node["id"], mention.get("source_id", "s").replace("/", "_"), mention.get("paragraph_id"))
            lines.append("  %s prov:wasDerivedFrom %s ." % (subject, evidence))
            lines.append('  %s prov:value "%s" ;' % (evidence, str(mention.get("quote")).replace('"', '\\"')[:400]))
            lines.append('    kg:sourceId "%s" ;' % mention.get("source_id"))
            lines.append('    kg:paragraphId "%s" ;' % mention.get("paragraph_id"))
            lines.append("    kg:charStart %d ;" % (mention.get("start") or 0))
            lines.append("    kg:charEnd %d ." % (mention.get("end") or 0))
    for edge in graph.get("edges") or []:
        subject = "<https://w3id.org/litkg/edge/%s>" % edge["id"]
        lines.append("  %s a kg:Relation ;" % subject)
        lines.append("    kg:relationType kg:%s ;" % edge.get("type"))
        lines.append("    kg:subject <https://w3id.org/litkg/node/%s> ;" % edge["subject"])
        lines.append("    kg:object <https://w3id.org/litkg/node/%s> ;" % edge["object"])
        lines.append('    kg:condition "%s" ;' % str(edge.get("condition") or "").replace('"', '\\"'))
        lines.append('    kg:evidenceStrength "%s" .' % (edge.get("evidence") or {}).get("strength"))
    lines.append("}")
    lines.append("")
    for source in sources:
        lines.append("<https://w3id.org/litkg/source/%s> a prov:Entity ;"
                     % str(source.get("source_id")).replace("/", "_"))
        lines.append('  kg:title "%s" ;' % str(source.get("title") or "").replace('"', '\\"'))
        lines.append('  kg:license "%s" ;' % str(source.get("license") or "").replace('"', '\\"'))
        lines.append('  kg:sha256 "%s" .' % source.get("sha256"))
    return "\n".join(lines) + "\n"


def _jsonld(graph: dict, sources: list[dict]) -> dict:
    context = {
        "@vocab": "https://w3id.org/litkg/ontology#",
        "prov": "http://www.w3.org/ns/prov#",
        "label": "https://w3id.org/litkg/ontology#label",
        "sourceId": "https://w3id.org/litkg/ontology#sourceId",
        "paragraphId": "https://w3id.org/litkg/ontology#paragraphId",
        "quote": "https://w3id.org/litkg/ontology#quote",
    }
    items = []
    for node in graph.get("nodes") or []:
        item = {
            "@id": "https://w3id.org/litkg/node/%s" % node["id"],
            "@type": node.get("type"),
            "label": node.get("label"),
            "aliases": node.get("aliases"),
            "mentions": [
                {
                    "sourceId": m.get("source_id"),
                    "paragraphId": m.get("paragraph_id"),
                    "quote": m.get("quote"),
                    "charStart": m.get("start"),
                    "charEnd": m.get("end"),
                }
                for m in (node.get("mentions") or [])[:5]
            ],
        }
        items.append(item)
    for edge in graph.get("edges") or []:
        items.append({
            "@id": "https://w3id.org/litkg/edge/%s" % edge["id"],
            "@type": "Relation",
            "relationType": edge.get("type"),
            "subject": {"@id": "https://w3id.org/litkg/node/%s" % edge["subject"]},
            "object": {"@id": "https://w3id.org/litkg/node/%s" % edge["object"]},
            "condition": edge.get("condition"),
            "asserted": edge.get("asserted"),
            "evidence": edge.get("evidence"),
        })
    for source in sources:
        items.append({
            "@id": "https://w3id.org/litkg/source/%s" % str(source.get("source_id")).replace("/", "_"),
            "@type": "Source",
            "title": source.get("title"),
            "authors": source.get("authors"),
            "license": source.get("license"),
            "sha256": source.get("sha256"),
        })
    return {"@context": context, "@graph": items}


def export(graph: dict, sources: list[dict], outdir: str, alignment: dict | None = None,
           queries: list[dict] | None = None, conflicts: list[dict] | None = None,
           validation: dict | None = None, figures: list[str] | None = None) -> dict:
    os.makedirs(outdir, exist_ok=True)
    artifacts: dict[str, dict] = {}

    def emit(name: str, path: str) -> None:
        if os.path.isfile(path):
            artifacts[name] = {
                "path": os.path.relpath(path, outdir).replace(os.sep, "/"),
                "bytes": os.path.getsize(path),
            }

    graph_payload = {
        "schema_version": SCHEMA_VERSION,
        "nodes": graph.get("nodes") or [],
        "edges": graph.get("edges") or [],
        "stats": graph.get("stats") or {},
        "sequence": graph.get("sequence") or {},
    }
    emit("graph", write_json(os.path.join(outdir, "graph.json"), graph_payload))
    emit("nodes", write_jsonl(os.path.join(outdir, "nodes.jsonl"), graph_payload["nodes"]))
    emit("edges", write_jsonl(os.path.join(outdir, "edges.jsonl"), graph_payload["edges"]))
    emit("graph_dot", write_text(os.path.join(outdir, "graph.dot"), _dot(graph)))
    emit("graph_mermaid", write_text(os.path.join(outdir, "graph.mmd"), _mermaid(graph)))
    emit("graph_trig", write_text(os.path.join(outdir, "graph.trig"), _trig(graph, sources)))
    emit("graph_jsonld", write_json(os.path.join(outdir, "graph.jsonld"), _jsonld(graph, sources)))
    if alignment is not None:
        emit("alignment", write_json(os.path.join(outdir, "alignment.json"), alignment))
    if queries is not None:
        emit("queries", write_json(os.path.join(outdir, "queries.json"), queries))
    if validation is not None:
        emit("validation", write_json(os.path.join(outdir, "validation.json"), validation))
    if conflicts is not None:
        emit("conflicts", write_json(os.path.join(outdir, "conflicts.json"), conflicts))
    provenance = {
        "schema_version": SCHEMA_VERSION,
        "paragraph_id_scheme": "JATS <p id> when the publisher provides one; otherwise "
                               "<section> + paragraph ordinal. These are not PDF page numbers.",
        "offsets": "charStart/charEnd index into the whitespace-normalised paragraph text.",
        "sources": [
            {
                "source_id": source.get("source_id"),
                "role": source.get("role"),
                "title": source.get("title"),
                "authors": source.get("authors"),
                "doi": source.get("doi"),
                "year": source.get("year"),
                "journal": source.get("journal"),
                "license": source.get("license"),
                "license_url": source.get("license_url"),
                "sha256": source.get("sha256"),
                "file_name": source.get("file_name"),
                "kind": source.get("kind"),
                "paragraph_count": len(source.get("paragraphs") or []),
                "paragraph_id_origins": dict(Counter(p.get("paragraph_id_origin") for p in source.get("paragraphs") or [])),
                "status": source.get("status"),
            }
            for source in sources
        ],
    }
    emit("provenance", write_json(os.path.join(outdir, "provenance.json"), provenance))
    return {"artifacts": artifacts, "provenance": provenance}


# --------------------------------------------------------------------------- #
# result assembly
# --------------------------------------------------------------------------- #
def compact_node(node: dict) -> dict:
    """A result.json-sized projection of a node: identity, sources, first mention."""
    mention = (node.get("mentions") or [None])[0] or {}
    out = {
        "id": node.get("id"), "type": node.get("type"), "label": node.get("label"),
        "aliases": node.get("aliases") or [], "sources": node.get("sources") or [],
        "mention_count": len(node.get("mentions") or []),
        "evidence": {k: mention.get(k) for k in
                     ("source_id", "paragraph_id", "quote", "start", "end", "status")},
    }
    if node.get("type") == "result":
        out["metric"] = node.get("metric")
        out["value"] = node.get("value")
    if node.get("grounding_basis"):
        out["grounding_basis"] = node.get("grounding_basis")
    return out


def compact_edge(edge: dict) -> dict:
    ev = edge.get("evidence") or {}
    return {
        "id": edge.get("id"), "type": edge.get("type"),
        "subject": edge.get("subject"), "object": edge.get("object"),
        "direction": edge.get("direction"), "condition": edge.get("condition"),
        "condition_reported": edge.get("condition_reported"),
        "asserted": edge.get("asserted"),
        "evidence": {k: ev.get(k) for k in
                     ("source_id", "paragraph_id", "quote", "start", "end", "status",
                      "strength", "voice")},
    }


CONTRACT_MAP = {
    "nodes": lambda ctx: ctx["nodes"],
    "entities": lambda ctx: ctx["nodes"],
    "entity_list": lambda ctx: ctx["nodes"],
    "edges": lambda ctx: ctx["edges"],
    "relations": lambda ctx: ctx["edges"],
    "relation_list": lambda ctx: ctx["edges"],
    "graph": lambda ctx: {"nodes": ctx["nodes"], "edges": ctx["edges"],
                          "stats": ctx["graph"].get("stats")},
    "knowledge_graph": lambda ctx: {"nodes": ctx["nodes"], "edges": ctx["edges"]},
    "queries": lambda ctx: ctx["queries"],
    "query_results": lambda ctx: ctx["queries"],
    "answers": lambda ctx: ctx["queries"],
    "evidence": lambda ctx: ctx["evidence"],
    "citations": lambda ctx: ctx["evidence"],
    "sources": lambda ctx: ctx["provenance"]["sources"],
    "materials": lambda ctx: ctx["provenance"]["sources"],
    "provenance": lambda ctx: ctx["provenance"],
    "status": lambda ctx: ctx["status"],
    "run_status": lambda ctx: ctx["status"],
    "summary": lambda ctx: ctx["summary"],
    "alignment": lambda ctx: ctx["alignment"],
    "entity_alignment": lambda ctx: ctx["alignment"],
    "conflicts": lambda ctx: ctx["conflicts"],
    "uncertainty": lambda ctx: ctx["uncertainty"],
    "uncertainties": lambda ctx: ctx["uncertainty"],
    "limitations": lambda ctx: ctx["uncertainty"],
    "validation": lambda ctx: ctx["validation"],
    "change_records": lambda ctx: ctx["change_records"],
    "changes": lambda ctx: ctx["change_records"],
    "incremental": lambda ctx: ctx["incremental"],
    "artifacts": lambda ctx: ctx["artifacts"],
    "statistics": lambda ctx: ctx["graph"].get("stats"),
    "stats": lambda ctx: ctx["graph"].get("stats"),
    "case_id": lambda ctx: ctx["case_id"],
    "figures": lambda ctx: ctx.get("figures") or [],
}


def build_result(case: dict, graph: dict, sources: list[dict], queries: list[dict],
                 validation: dict, alignment: dict, conflicts: list[dict],
                 artifacts: dict, provenance: dict, extra: dict | None = None) -> dict:
    fields = contract_fields(case.get("output_contract"))

    evidence = []
    for edge in graph.get("edges") or []:
        ev = edge.get("evidence") or {}
        evidence.append({
            "claim_id": edge["id"],
            "type": "edge",
            "relation": edge.get("type"),
            "source_id": ev.get("source_id"),
            "paragraph_id": ev.get("paragraph_id"),
            "quote": ev.get("quote"),
            "char_start": ev.get("start"),
            "char_end": ev.get("end"),
            "strength": ev.get("strength"),
        })

    unparsed = [s for s in sources if s.get("status") != "parsed"]
    error_count = len(validation.get("errors") or [])
    answered = [q for q in queries if q.get("status") == "answered"]
    if not sources or all(s.get("status") != "parsed" for s in sources):
        status = "unable"
    elif error_count or unparsed or len(answered) < 3:
        status = "partial"
    else:
        status = "success"

    uncertainty = []
    for source in sources:
        if source.get("status") != "parsed":
            uncertainty.append({"kind": "source_unparsed", "source_id": source.get("source_id"),
                                "detail": "; ".join(source.get("notes") or []) or "no paragraph text extracted"})
    if error_count:
        uncertainty.append({"kind": "validation_errors", "count": error_count,
                            "detail": "; ".join(e.get("check", "") for e in validation["errors"][:6])})
    for edge in graph.get("edges") or []:
        if (edge.get("evidence") or {}).get("strength") != "direct":
            uncertainty.append({
                "kind": "non_direct_evidence", "edge_id": edge["id"],
                "detail": "strength=%s" % (edge.get("evidence") or {}).get("strength"),
            })
    for cluster in (alignment or {}).get("clusters", []):
        if cluster.get("decision") == "kept_separate":
            uncertainty.append({"kind": "kept_separate", "cluster_id": cluster["cluster_id"],
                                "detail": cluster.get("reason")})
    for node in graph.get("nodes") or []:
        if node.get("type") == "result":
            uncertainty.append({
                "kind": "paper_scoped_result", "node_id": node["id"],
                "detail": "value %s belongs to %s only; it is not a cross-paper consensus"
                          % (node.get("value"), ", ".join(node.get("sources") or [])),
            })

    merged = [c for c in (alignment or {}).get("clusters", []) if c.get("decision") == "merged"]
    compact_nodes = [compact_node(n) for n in graph.get("nodes") or []]
    compact_edges = [compact_edge(e) for e in graph.get("edges") or []]
    context = {
        "case_id": case.get("case_id"),
        "graph": graph,
        "nodes": compact_nodes,
        "edges": compact_edges,
        "queries": queries,
        "evidence": evidence,
        "provenance": provenance,
        "alignment": alignment,
        "conflicts": conflicts,
        "validation": validation,
        "uncertainty": uncertainty,
        "change_records": (extra or {}).get("change_records") or [],
        "incremental": (extra or {}).get("incremental") or {"applied": False},
        "artifacts": artifacts,
        "status": status,
        "summary": {
            "nodes": len(graph.get("nodes") or []),
            "edges": len(graph.get("edges") or []),
            "sources": len(sources),
            "queries_executed": len(queries),
            "queries_answered": len(answered),
            "merged_clusters": len(merged),
            "kept_separate": len([c for c in (alignment or {}).get("clusters", [])
                                  if c.get("decision") == "kept_separate"]),
            "conflicts": len(conflicts),
            "validation_errors": error_count,
            "validation_warnings": len(validation.get("warnings") or []),
        },
        "figures": (extra or {}).get("figures") or [],
    }

    payload = {
        "case_id": case.get("case_id"),
        "challenge": case.get("challenge") or "literature-knowledge-graph",
        "status": status,
        "summary": context["summary"],
        "graph": {"nodes": compact_nodes, "edges": compact_edges,
                  "stats": graph.get("stats") or {},
                  "note": "compact projection; the full records with every mention are in graph.json"},
        "queries": queries,
        "evidence": evidence,
        "alignment": alignment,
        "conflicts": conflicts,
        "incremental": context["incremental"],
        "provenance": provenance,
        "validation": validation,
        "uncertainty": uncertainty,
        "change_records": context["change_records"],
        "artifacts": artifacts,
    }
    if (extra or {}).get("figures"):
        payload["figures"] = extra["figures"]

    unmapped = []
    for field in fields:
        if field in payload:
            continue
        filler = CONTRACT_MAP.get(field)
        if filler is None:
            unmapped.append(field)
            payload[field] = None
        else:
            payload[field] = filler(context)
    payload["contract_fields"] = fields
    payload["contract_unmapped"] = unmapped
    payload["skill"] = {"name": "literature-knowledge-graph", "version": extra.get("version") if extra else None}
    return payload
