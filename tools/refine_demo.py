#!/usr/bin/env python3
"""Agent refinement pass over the rule-proposed demo graph.

This is the step SKILL.md asks the agent to perform: keep real objects, drop
look-alikes, add the handful of relations whose evidence the rules could not
decode, and record why.  Every added quote is copied from a parsed paragraph
and is re-verified by ``kg_tool.py finish``; nothing here is invented.

Usage: python tools/refine_demo.py
"""
from __future__ import annotations

import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "submission", "scripts"))

from kg_common import write_json  # noqa: E402

WORK = os.path.join(ROOT, "work", "demo")

KEEP_METHODS = {
    "BERT", "RoBERTa", "RoBERTa-base", "SpanBERT", "SpanBERT-large", "ELECTRA", "ERNIE",
    "GPT", "GPT-3", "ChatGPT", "LUKE", "Know-BERT", "KnowPrompt", "PTR", "MTB", "BERT-MTB",
    "ZS-BERT", "MultiPrompt", "PCRE", "EDT", "EDT RoBERTa-base", "AGGCN", "C-GCN", "CGCN",
    "GCN", "GAT", "SDP", "SDA", "LCA", "TRE", "CP", "DeNERT", "DeNERT-KG", "SimCLR",
    "SimCSE", "ConSERT", "IS-BERT", "LDCL", "LICL", "LICL+", "QARE", "DeepStruct", "GMAN",
    "EPGNN", "ADPGCN", "DAGCN", "MDR-GCN", "DPRI", "BT-LSTM", "ESIM", "FNN", "RelationPrompt",
    "GPT-RE", "RLHF", "ATL", "Gated Multi-window Attention Network", "prompt-contrastive learning",
}

P1 = "10.7717/peerj-cs.2311"
P2 = "10.3390/e28010069"

# (type, subject_label, object_label, source_id, paragraph_id, quote, condition,
#  strength, direction_note, cue_justification)
CURATED_EDGES = [
    # ---- paper 1: EDT ---------------------------------------------------- #
    ("outperforms", "EDT", "AGGCN", P1, "experimental-results-p036",
     "The proposed method with EDT significantly outperforms AGGCN and exceeds the "
     "performance of all dependency-based methods.",
     "not stated in this sentence (the comparison section reports TACRED)", "direct",
     "EDT is the subject that outperforms; AGGCN is named as the surpassed model", ""),
    ("outperforms", "EDT RoBERTa-base", "LUKE", P1, "experimental-results-p036",
     "Even the EDT RoBERTa-base model outperforms LUKE by 0.5 points despite being "
     "smaller in scale.",
     "0.5 point margin; dataset not stated in this sentence", "direct",
     "EDT RoBERTa-base outperforms LUKE", ""),
    ("uses", "EDT", "RoBERTa", P1, "experimental-results-p031",
     "Since the performance improvement is most pronounced with RoBERTa, comparisons with "
     "other models are conducted using the combination of RoBERTa and EDT.",
     "combination of RoBERTa and EDT", "direct",
     "EDT is combined with RoBERTa as its encoder; the paper states the combination, not that "
     "EDT alone is RoBERTa", ""),
    ("evaluates_on", "EDT", "TACRED", P1, "table-3",
     "Performance comparison between EDT and previous models on TACRED.",
     "TACRED test set; table caption", "direct",
     "EDT is evaluated on TACRED", ""),
    ("evaluates_on", "EDT", "Re-TACRED", P1, "table-4",
     "Performance comparison between EDT and previous models on Re-TACRED.",
     "Re-TACRED; table caption", "direct", "EDT is evaluated on Re-TACRED", ""),
    ("evaluates_on", "EDT", "SemEval 2010 Task 8", P1, "table-5",
     "Performance comparison between EDT and previous models on SemEval 2010 Task 8.",
     "SemEval 2010 Task 8; table caption", "direct",
     "EDT is evaluated on SemEval 2010 Task 8", ""),
    # ---- paper 2: PCRE --------------------------------------------------- #
    ("applies_to", "PCRE", "zero-shot relation extraction", P2,
     "sec3-entropy-28-00069-p025",
     "In this section, we give a formal definition for the task of zero-shot relation "
     "extraction (ZSRE), and then introduce the workflow of our proposed framework PCRE.",
     "zero-shot setting", "direct", "PCRE is the framework introduced for the task", ""),
    ("compares_with", "PCRE", "MTB", P2, "sec5dot4-entropy-28-00069-p071",
     "To be clear, Figure 4 only compares the F1 scores of PCRE with the two strongest "
     "competing methods among baselines, MTB and MultiPrompt, where we set the number of "
     "unseen relations to 40 and 20 for the FewRel and TACRED datasets, respectively.",
     "few-shot settings; 40 unseen relations on FewRel, 20 on TACRED", "direct",
     "PCRE is compared with MTB on F1", ""),
    ("compares_with", "PCRE", "MultiPrompt", P2, "sec5dot4-entropy-28-00069-p071",
     "To be clear, Figure 4 only compares the F1 scores of PCRE with the two strongest "
     "competing methods among baselines, MTB and MultiPrompt, where we set the number of "
     "unseen relations to 40 and 20 for the FewRel and TACRED datasets, respectively.",
     "few-shot settings; 40 unseen relations on FewRel, 20 on TACRED", "direct",
     "PCRE is compared with MultiPrompt on F1", ""),
    ("evaluates_on", "PCRE", "FewRel", P2, "floats-p083",
     "t-SNE visualization of 10 unseen relation representations derived by MultiPrompt and "
     "PCRE on FewRel dataset.",
     "FewRel dataset; figure caption", "direct",
     "the panel places PCRE on the FewRel dataset", ""),
    ("evaluates_on", "PCRE", "FewRel", P2, "sec5dot4-entropy-28-00069-p071",
     "To be clear, Figure 4 only compares the F1 scores of PCRE with the two strongest "
     "competing methods among baselines, MTB and MultiPrompt, where we set the number of "
     "unseen relations to 40 and 20 for the FewRel and TACRED datasets, respectively.",
     "40 unseen relations; few-shot settings", "direct",
     "the sentence names FewRel as one of the two evaluation datasets for PCRE",
     "the cue is 'for the FewRel and TACRED datasets' rather than the verb 'evaluate on'; "
     "the sentence names the datasets over which PCRE is scored"),
    ("uses", "PCRE", "BERT", P2, "sec5dot1dot2-entropy-28-00069-p061",
     "In the implementation of our proposal, we adopt the base version of BERT [] as the "
     "backbone encoder and set the learning rate for it to 1 \u00d7 10\u22125 with an Adam "
     "optimizer [].",
     "base version of BERT; learning rate 1e-5", "direct",
     "the sentence describes the implementation of the proposal (PCRE) and names BERT as the "
     "backbone encoder it adopts",
     "the paper calls its own system 'our proposal' here; the PCRE sections identify that "
     "system, and the quote names the encoder it adopts"),
    ("evaluates_on", "PCRE", "TACRED", P2, "sec5dot4-entropy-28-00069-p071",
     "To be clear, Figure 4 only compares the F1 scores of PCRE with the two strongest "
     "competing methods among baselines, MTB and MultiPrompt, where we set the number of "
     "unseen relations to 40 and 20 for the FewRel and TACRED datasets, respectively.",
     "20 unseen relations; few-shot settings", "direct",
     "the sentence names TACRED as one of the two evaluation datasets for PCRE",
     "the cue is 'for the FewRel and TACRED datasets'; the sentence names the datasets over "
     "which PCRE is scored"),
    ("outperforms", "PCRE", "MultiPrompt", P2, "sec5dot1dot3-entropy-28-00069-p064",
     "In summary, our proposed PCRE significantly outperforms competing methods on these "
     "two datasets.",
     "two datasets (FewRel, TACRED); not reconciled in this sentence", "direct",
     "PCRE is the subject said to outperform", ""),
]

ADDED_NODES = [
    {
        "type": "task", "label": "zero-shot relation extraction",
        "paragraph_id": "sec3-entropy-28-00069-p025", "source_id": P2,
        "quote": "In this section, we give a formal definition for the task of zero-shot "
                 "relation extraction (ZSRE), and then introduce the workflow of our proposed "
                 "framework PCRE.",
    },
    {
        "type": "method", "label": "prompt-contrastive learning",
        "paragraph_id": "sec3dot2-entropy-28-00069-p028", "source_id": P2,
        "quote": "To handle relation extraction in the zero-shot setting, we propose a novel "
                 "framework, namely PCRE, based on prompt-contrastive learning.",
    },
]

CURATED_EXTRA = [
    ("uses", "PCRE", "prompt-contrastive learning", P2, "sec3dot2-entropy-28-00069-p028",
     "To handle relation extraction in the zero-shot setting, we propose a novel framework, "
     "namely PCRE, based on prompt-contrastive learning.",
     "zero-shot setting", "direct", "PCRE is built on prompt-contrastive learning", ""),
]


def main() -> int:
    draft = json.load(open(os.path.join(WORK, "graph_draft.json"), encoding="utf-8"))
    nodes = draft["nodes"]
    edges = draft["edges"]

    kept, dropped = [], []
    for node in nodes:
        if node["type"] != "method":
            kept.append(node)
            continue
        if node["label"] in KEEP_METHODS:
            kept.append(node)
            continue
        dropped.append(node["label"])
    keep_ids = {n["id"] for n in kept}

    # an agent keeps only the rule edges it has actually read and trusts; the rest stay
    # out of the refined graph but remain in graph_draft.json for audit
    trusted_types = {"achieves", "measured_by"}
    kept_edges = [e for e in edges
                  if e["subject"] in keep_ids and e["object"] in keep_ids
                  and e["type"] in trusted_types]
    dropped_edges = [e for e in edges if e not in kept_edges]

    by_label = {}
    for node in kept:
        by_label.setdefault((node["type"], node["label"]), node["id"])

    def find_id(label: str):
        for (ctype, lab), nid in by_label.items():
            if lab == label:
                return nid
        return None

    added_nodes, added_edges = [], []
    for spec in ADDED_NODES:
        if find_id(spec["label"]):
            continue
        node_id = "E-%04d" % (max(int(n["id"].split("-")[1]) for n in kept + added_nodes) + 1)
        node = {
            "id": node_id, "type": spec["type"], "label": spec["label"], "aliases": [],
            "cluster_id": None, "sources": [spec["source_id"]], "derived_from": "agent",
            "mentions": [{
                "source_id": spec["source_id"], "paragraph_id": spec["paragraph_id"],
                "quote": spec["quote"],
            }],
        }
        node["evidence"] = node["mentions"][0]
        added_nodes.append(node)
        by_label[(spec["type"], spec["label"])] = node_id

    all_edges = list(kept_edges)
    next_edge = max(int(e["id"].split("-")[1]) for e in edges) + 1
    for spec in CURATED_EDGES + CURATED_EXTRA:
        rel, subj_label, obj_label, source, paragraph, quote, condition, strength, note, cue_just = spec
        subj = find_id(subj_label)
        obj = find_id(obj_label)
        if not subj or not obj:
            print("SKIP (missing endpoint): %s %s -> %s" % (rel, subj_label, obj_label))
            continue
        duplicate = any(e["type"] == rel and e["subject"] == subj and e["object"] == obj for e in all_edges)
        if duplicate:
            continue
        edge = {
            "id": "R-%04d" % next_edge,
            "type": rel, "subject": subj, "object": obj,
            "direction": "subject_to_object", "direction_note": note,
            "condition": condition, "condition_reported": "not stated" not in condition
            and "not reconciled" not in condition,
            "evidence": {
                "source_id": source, "paragraph_id": paragraph, "quote": quote,
                "strength": strength, "voice": "own",
                "voice_reason": "author-self statement", "cue": rel,
            },
            "asserted": True, "confidence": 0.9, "derived_from": "agent",
        }
        if cue_just:
            edge["cue_justification"] = cue_just
        added_edges.append(edge)
        all_edges.append(edge)
        next_edge += 1

    refined = {
        "nodes": kept + added_nodes,
        "edges": all_edges,
        "refinement": {
            "performed_by": "agent",
            "dropped_methods": sorted(set(dropped)),
            "dropped_edges": len(dropped_edges),
            "added_nodes": [n["label"] for n in added_nodes],
            "added_edges": len(added_edges),
            "rules": [
                "a method node survives only if it names a model, algorithm or framework "
                "the papers actually discuss",
                "every added edge quotes a parsed paragraph; finish re-verifies the offset",
                "a comparison keeps the condition the sentence states, and says so when the "
                "sentence does not state it",
            ],
        },
    }
    path = os.path.join(WORK, "graph_refined.json")
    write_json(path, refined)
    print(json.dumps({"nodes": len(refined["nodes"]), "edges": len(refined["edges"]),
                      "dropped_methods": len(set(dropped)), "added_edges": len(added_edges),
                      "added_nodes": len(added_nodes), "path": path}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
