#!/usr/bin/env python3
"""Regression suite for the literature-knowledge-graph skill.

Everything here runs on synthetic fixtures built in a temporary directory: no
paper text and no answer key from the real demo is used.  The suite is the way a
reviewer can check the mechanics without trusting the author's demo:

    python scripts/self_test.py            # human summary
    python scripts/self_test.py --json     # machine summary

Covered: JATS and paragraph-JSON parsing, paragraph-id provenance, sentence
offsets, quote binding and repair, entity typing, cross-paper alignment and
homonym refusal, relation cue gating, conflict detection, query operators,
contract adaptation, incremental id stability, deterministic reruns, and the
failure paths (missing input, PDF-only input, broken quotes).
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import traceback
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import kg_common  # noqa: E402
import kg_extract  # noqa: E402
import kg_graph  # noqa: E402
import kg_parse  # noqa: E402
import kg_tool  # noqa: E402
from kg_common import KGError, norm_ws, write_json, write_text  # noqa: E402

RESULTS: list[dict] = []


@contextlib.contextmanager
def quiet():
    """Silence the pipeline's JSON stdout while a test asserts on it internally."""
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        yield buffer


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append({"name": name, "ok": bool(ok), "detail": detail})


def _jats(title: str, doi: str, licence: str, paragraphs: list[dict],
          author: str = "Jane Doe") -> str:
    """Minimal JATS article; ``paragraphs`` items are {id?, sec, text}."""
    body = []
    current = None
    for para in paragraphs:
        if para["sec"] != current:
            if current is not None:
                body.append("</sec>")
            body.append('<sec id="%s"><title>%s</title>' % (para["sec"], para["sec"].title()))
            current = para["sec"]
        pid = ' id="%s"' % para["id"] if para.get("id") else ""
        body.append("<p%s>%s</p>" % (pid, para["text"]))
    if current is not None:
        body.append("</sec>")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<article article-type="research-article">'
        "<front><journal-meta><journal-title-group><journal-title>Fixture Journal</journal-title>"
        "</journal-title-group></journal-meta>"
        "<article-meta>"
        '<article-id pub-id-type="doi">%s</article-id>'
        "<title-group><article-title>%s</article-title></title-group>"
        '<contrib-group><contrib contrib-type="author"><name><surname>%s</surname>'
        "<given-names>%s</given-names></name></contrib></contrib-group>"
        "<pub-date><year>2024</year></pub-date>"
        "<permissions><license>%s</license></permissions>"
        "</article-meta></front>"
        "<body>%s</body></article>"
    ) % (doi, title, author.split()[-1], " ".join(author.split()[:-1]), licence, "".join(body))


PAPER_A = _jats(
    "Dependency trees for relation extraction",
    "10.5555/fixture.a",
    "CC BY 4.0",
    [
        {"sec": "abstract", "text":
         "We study sentence-level relation extraction. We propose EDT, an entity dependency "
         "tree encoder, and evaluate on TACRED."},
        {"sec": "method", "id": "p-a-3", "text":
         "Our model uses the BERT encoder. The entity dependency tree (EDT) is attached to "
         "each sentence."},
        {"sec": "results", "text":
         "On TACRED, EDT achieves an F1 score of 74.2 and outperforms AGGCN by 1.1 points."},
        {"sec": "results", "text":
         "An ablation removes the SDA module and reports an F1 score of 72.4 on the dev set."},
    ],
)

PAPER_B = _jats(
    "Prompt contrastive learning for zero-shot relation extraction",
    "10.5555/fixture.b",
    "CC BY 4.0",
    [
        {"sec": "abstract", "text":
         "We propose PCRE, a prompt-contrastive framework for zero-shot relation extraction, "
         "and evaluate it on the TACRED dataset and the FewRel benchmark."},
        {"sec": "method", "text":
         "PCRE uses the prompt-contrastive learning objective and a BERT encoder."},
        {"sec": "results", "text":
         "On TACRED, PCRE reports an F1 score of 68.5 and outperforms MTB by 2.3 points."},
        {"sec": "results", "text":
         "Efficient dependency transformer (EDT) is a different model from ours, so the two "
         "systems are not comparable."},
    ],
    author="John Roe",
)

CASE = {
    "case_id": "selftest-fixture",
    "title": "synthetic two-paper fixture",
    "output_contract": {
        "type": "object",
        "required": ["case_id", "status", "graph", "queries", "evidence"],
        "properties": {
            "case_id": {"type": "string"},
            "status": {"type": "string"},
            "graph": {"type": "object"},
            "queries": {"type": "array"},
            "evidence": {"type": "array"},
            "alignment": {"type": "object"},
            "conflicts": {"type": "array"},
            "uncertainty": {"type": "array"},
        },
    },
}


def build_fixture(root: str) -> str:
    input_dir = os.path.join(root, "input")
    os.makedirs(input_dir, exist_ok=True)
    write_text(os.path.join(input_dir, "primary-publisher.xml"), PAPER_A)
    write_text(os.path.join(input_dir, "secondary-publisher.xml"), PAPER_B)
    write_json(os.path.join(input_dir, "case.json"), CASE)
    write_text(os.path.join(input_dir, "task.md"), "# fixture task\n\nBuild a graph of the two papers.\n")
    write_json(os.path.join(input_dir, "corpus-manifest.json"), {
        "papers": [
            {"path": "primary-publisher.xml", "doi": "10.5555/fixture.a",
             "title": "Dependency trees for relation extraction", "authors": ["Jane Doe"],
             "license": "CC BY 4.0", "source_sha256": "0" * 8},
            {"path": "secondary-publisher.xml", "doi": "10.5555/fixture.b",
             "title": "Prompt contrastive learning for zero-shot relation extraction",
             "authors": ["John Roe"], "license": "CC BY 4.0", "source_sha256": "1" * 8},
        ]
    })
    return input_dir


# --------------------------------------------------------------------------- #
# individual checks
# --------------------------------------------------------------------------- #
def test_parse(root: str, input_dir: str) -> None:
    sources, notes = kg_parse.build_sources(kg_parse.discover(input_dir))
    check("parse: two sources", len(sources) == 2, "%d sources" % len(sources))
    ids = [p["paragraph_id"] for p in sources[0]["paragraphs"]]
    check("parse: jats p ids kept", "p-a-3" in ids, str(ids))
    origins = {p["paragraph_id_origin"] for p in sources[0]["paragraphs"]}
    check("parse: id origin recorded", origins == {"jats_p_id", "synthesized_section_ordinal"},
          str(origins))
    check("parse: doi resolved per paper",
          sources[0]["doi"] == "10.5555/fixture.a" and sources[1]["doi"] == "10.5555/fixture.b",
          "%s / %s" % (sources[0]["doi"], sources[1]["doi"]))
    check("parse: authors not shared across papers",
          sources[0]["authors"] == ["Jane Doe"] and sources[1]["authors"] == ["John Roe"],
          "%s / %s" % (sources[0]["authors"], sources[1]["authors"]))
    check("parse: licence carried", sources[0]["license"] == "CC BY 4.0", str(sources[0]["license"]))
    # sentence offsets must reproduce the text
    units = kg_extract.sentence_units(sources)
    ok = all(u["para_text"][u["start"]:u["end"]] == u["sentence"] for u in units)
    check("parse: sentence offsets round-trip", ok, "%d sentences" % len(units))


def test_sentences() -> None:
    text = "We used et al. style citations. The model uses BERT. It works."
    pieces = kg_common.split_sentences(norm_ws(text))
    joined = norm_ws(text)
    ok = all(joined[a:b] == s for a, b, s in pieces)
    check("sentences: abbreviation guard + offsets", ok and len(pieces) >= 2,
          "%d sentences" % len(pieces))


def test_binding() -> None:
    paragraph = "On TACRED, EDT achieves an F1 score of 74.2. It also beats AGGCN by 1.1 points."
    exact = kg_graph.bind_quote("EDT achieves an F1 score of 74.2", paragraph)
    check("bind: exact quote located", exact["status"] == "verified"
          and paragraph[exact["start"]:exact["end"]] == exact["quote"], exact["status"])
    paraphrased = kg_graph.bind_quote(
        "As reported earlier, it also beats AGGCN by 1.1 points. This is our main result.", paragraph)
    check("bind: paraphrase repaired to a verbatim sentence",
          paraphrased["status"] == "repaired" and paraphrased["quote"] in paragraph,
          paraphrased["status"])
    fully_paraphrased = kg_graph.bind_quote(
        "the model obtains a score of seventy four point two", paragraph)
    check("bind: full paraphrase is NOT accepted",
          fully_paraphrased["status"] == "unverified", fully_paraphrased["status"])
    missing = kg_graph.bind_quote("a sentence that is not in the paragraph at all", paragraph)
    check("bind: unknown quote rejected", missing["status"] == "unverified", missing["status"])


def test_typing_and_alignment(input_dir: str) -> None:
    sources, _ = kg_parse.build_sources(kg_parse.discover(input_dir))
    rules = kg_common.load_asset("alignment-rules.json")
    entity_types = kg_common.load_asset("entity-types.json")
    units = kg_extract.sentence_units(sources)
    book = kg_extract.CandidateBook(rules, entity_types)
    book.scan(units)
    candidates = book.finalize()
    by_label = {(c["type"], c["labels"].most_common(1)[0][0]): c for c in candidates}
    check("typing: TACRED is a dataset", ("dataset", "TACRED") in by_label,
          str(sorted(k[1] for k in by_label if k[1].lower() == "tacred")))
    check("typing: BERT is a method", ("method", "BERT") in by_label,
          str(sorted(k[1] for k in by_label if k[1].lower() == "bert")))
    check("typing: F1 is a metric", any(t == "metric" and "F1" in l for t, l in by_label),
          str([l for t, l in by_label if t == "metric"]))

    alignment = kg_extract.align(candidates, rules, entity_types)
    tacred = [c for c in alignment["clusters"]
              if c["canonical_label"].lower() == "tacred"]
    check("alignment: TACRED merged across papers",
          bool(tacred) and tacred[0]["decision"] == "merged"
          and len({s for m in tacred[0]["members"] for s in m["sources"]}) == 2,
          json.dumps(tacred[0]["decision"]) if tacred else "missing")
    edt = [c for c in alignment["clusters"] if c["canonical_label"].upper() == "EDT"]
    kept = [c for c in edt if c["decision"] == "kept_separate"]
    check("alignment: homonym acronym kept separate", bool(kept),
          "; ".join(c["reason"] for c in kept) or "no kept-separate EDT cluster")
    check("alignment: kept-separate carries both expansions",
          all(m["expansions"] for c in kept for m in c["members"]) if kept else False,
          json.dumps([m["expansions"] for c in kept for m in c["members"]])[:200] if kept else "")


def _run_pipeline(root: str, input_dir: str, output_dir: str) -> dict:
    with quiet():
        code = kg_tool.main([
            "run", "--case", os.path.join(input_dir, "case.json"), "--input", input_dir,
            "--work", os.path.join(root, "work"), "--output", output_dir,
        ])
    result_path = os.path.join(output_dir, "result.json")
    result = json.load(open(result_path, encoding="utf-8")) if os.path.isfile(result_path) else {}
    return {"code": code, "result": result}


def test_end_to_end(root: str, input_dir: str) -> None:
    output = os.path.join(root, "output")
    run = _run_pipeline(root, input_dir, output)
    result = run["result"]
    check("e2e: run produced result.json", bool(result), "code=%s" % run["code"])
    check("e2e: honest status", result.get("status") in ("success", "partial", "unable"),
          str(result.get("status")))
    check("e2e: contract fields present",
          all(k in result for k in CASE["output_contract"]["required"]),
          str([k for k in CASE["output_contract"]["required"] if k not in result]))
    check("e2e: queries executed", len(result.get("queries") or []) >= 3,
          "%d" % len(result.get("queries") or []))
    check("e2e: every edge carries source/paragraph/quote",
          all((e.get("evidence") or {}).get("source_id")
              and (e.get("evidence") or {}).get("paragraph_id")
              and (e.get("evidence") or {}).get("quote")
              for e in (result.get("graph") or {}).get("edges") or []),
          "%d edges" % len((result.get("graph") or {}).get("edges") or []))
    check("e2e: validation has no errors",
          (result.get("validation") or {}).get("counts", {}).get("errors") == 0,
          json.dumps((result.get("validation") or {}).get("counts")))
    conflicts = result.get("conflicts") or []
    numeric = [c for c in conflicts if c.get("kind") == "cross_paper_numeric"]
    check("e2e: cross-paper numeric conflict detected", bool(numeric),
          json.dumps([c.get("values") for c in numeric])[:240])
    values = {str(v.get("value")) for c in numeric for v in c.get("values") or []}
    check("e2e: conflicting values kept apart", len(values) >= 2, str(sorted(values)))
    # queries must be answerable and reproducible
    answered = [q for q in result.get("queries") or [] if q.get("status") == "answered"]
    check("e2e: at least three answered queries", len(answered) >= 3, str(len(answered)))
    check("e2e: answered queries carry evidence",
          all(q.get("evidence") or (q.get("subgraph") or {}).get("edges") for q in answered),
          str([q.get("id") for q in answered if not q.get("evidence")]))
    # figures or an explicit statement that rendering was unavailable
    figs = result.get("figures") or []
    check("e2e: figure or honest absence", bool(figs) or "renderer" in json.dumps(result.get("limitations") or {}) ,
          str(figs))
    # determinism: a second run must produce identical graph bytes
    first = open(os.path.join(output, "graph.json"), "rb").read()
    shutil.rmtree(os.path.join(root, "work"))
    shutil.rmtree(output)
    _run_pipeline(root, input_dir, output)
    second = open(os.path.join(output, "graph.json"), "rb").read()
    check("e2e: deterministic graph across reruns", first == second,
          "bytes %d vs %d" % (len(first), len(second)))


def test_validation_catches_defects(root: str, input_dir: str) -> None:
    sources, _ = kg_parse.build_sources(kg_parse.discover(input_dir))
    relation_vocab = kg_common.load_asset("relation-types.json")
    entity_vocab = kg_common.load_asset("entity-types.json")
    graph = json.load(open(os.path.join(root, "output", "graph.json"), encoding="utf-8"))
    # 1) a tampered quote
    tampered = json.loads(json.dumps(graph))
    if tampered["edges"]:
        tampered["edges"][0]["evidence"]["quote"] = "this sentence was never in the paper"
        report = kg_graph.validate(tampered, sources, relation_vocab, entity_vocab)
        failed = [c for c in report["checks"] if not c["ok"]]
        check("validate: tampered quote detected",
              any(c["check"] == "V08_edge_evidence_verifiable" for c in failed),
              str([c["check"] for c in failed]))
    else:
        check("validate: tampered quote detected", False, "fixture produced no edges")
    # 2) an ungrounded node label
    ungrounded = json.loads(json.dumps(graph))
    if ungrounded["nodes"]:
        node = ungrounded["nodes"][0]
        node["label"] = "A Concept That Never Appears"
        node["aliases"] = []
        report = kg_graph.validate(ungrounded, sources, relation_vocab, entity_vocab)
        check("validate: ungrounded label detected",
              any(c["check"] == "V09_labels_grounded" and not c["ok"] for c in report["checks"]),
              "")
    # 3) an unknown relation type
    bad_rel = json.loads(json.dumps(graph))
    if bad_rel["edges"]:
        bad_rel["edges"][0]["type"] = "vibes_with"
        report = kg_graph.validate(bad_rel, sources, relation_vocab, entity_vocab)
        check("validate: unknown relation type rejected",
              any(c["check"] == "V04_relations_closed" and not c["ok"] for c in report["checks"]), "")


def test_contract_adaptation(root: str, input_dir: str) -> None:
    alt = dict(CASE)
    alt["case_id"] = "alt-contract"
    alt["output_contract"] = {
        "type": "object",
        "required": ["case_id", "status", "entities", "relations", "query_results", "citations"],
        "properties": {
            "case_id": {}, "status": {}, "entities": {}, "relations": {},
            "query_results": {}, "citations": {}, "unknown_field": {},
        },
    }
    alt_dir = os.path.join(root, "alt-input")
    shutil.copytree(input_dir, alt_dir)
    write_json(os.path.join(alt_dir, "case.json"), alt)
    output = os.path.join(root, "alt-output")
    with quiet():
        kg_tool.main(["run", "--case", os.path.join(alt_dir, "case.json"), "--input", alt_dir,
                      "--work", os.path.join(root, "alt-work"), "--output", output])
    result = json.load(open(os.path.join(output, "result.json"), encoding="utf-8"))
    ok = (isinstance(result.get("entities"), list) and isinstance(result.get("relations"), list)
          and isinstance(result.get("query_results"), list) and isinstance(result.get("citations"), list))
    check("contract: alternative field names filled", ok,
          str({k: type(result.get(k)).__name__ for k in ("entities", "relations", "query_results", "citations")}))
    check("contract: unknown field reported, not invented",
          result.get("unknown_field") is None and "unknown_field" in (result.get("contract_unmapped") or []),
          str(result.get("contract_unmapped")))


def test_incremental(root: str, input_dir: str) -> None:
    work = os.path.join(root, "inc-work")
    output = os.path.join(root, "inc-output")
    with quiet():
        kg_tool.main(["run", "--case", os.path.join(input_dir, "case.json"), "--input", input_dir,
                      "--work", work, "--output", output])
    before = json.load(open(os.path.join(output, "graph.json"), encoding="utf-8"))
    ids_before = {n["label"]: n["id"] for n in before["nodes"]}

    new_dir = os.path.join(root, "new-paper")
    os.makedirs(new_dir, exist_ok=True)
    write_text(os.path.join(new_dir, "third-publisher.xml"), _jats(
        "A third relation extraction paper", "10.5555/fixture.c", "CC BY 4.0",
        [
            {"sec": "abstract", "text":
             "We benchmark on TACRED and compare with BERT based encoders. Our model achieves "
             "an F1 score of 70.1 on TACRED."},
            {"sec": "method", "text":
             "The system called NovaNet uses a BERT encoder and a prompt-contrastive objective."},
        ]))
    with quiet():
        code = kg_tool.main(["update", "--graph", os.path.join(output, "graph.json"),
                             "--add-source", new_dir, "--work", work, "--output", output])
    log = json.load(open(os.path.join(work, "update-log.json"), encoding="utf-8"))
    updated = json.load(open(os.path.join(work, "graph.json"), encoding="utf-8"))
    ids_after = {n["label"]: n["id"] for n in updated["nodes"]}
    check("incremental: command succeeded", code in (0,), "code=%s" % code)
    check("incremental: existing ids preserved",
          all(ids_after.get(label) == nid for label, nid in ids_before.items()),
          log.get("preserved_ids"))
    check("incremental: new nodes appended",
          len(updated["nodes"]) > len(before["nodes"]), "%d -> %d" % (len(before["nodes"]), len(updated["nodes"])))
    check("incremental: merge into existing recorded",
          isinstance(log.get("merged_into_existing"), list), str(len(log.get("merged_into_existing") or [])))
    new_ids = {n["id"] for n in updated["nodes"]} - set(ids_before.values())
    floor = max(int(v.split("-")[1]) for v in ids_before.values())
    check("incremental: new ids continue the sequence",
          all(int(nid.split("-")[1]) > floor for nid in new_ids), str(sorted(new_ids)[:5]))


def test_failure_paths(root: str) -> None:
    empty = os.path.join(root, "empty-input")
    os.makedirs(empty, exist_ok=True)
    write_json(os.path.join(empty, "case.json"), CASE)
    output = os.path.join(root, "empty-out")
    run = _run_pipeline(os.path.join(root, "empty-run"), empty, output)
    check("failure: empty input exits non-zero with a code", run["code"] == 2)
    check("failure: empty input preserves case contract and reports why",
          run["result"].get("status") == "unable"
          and all(key in run["result"] for key in CASE["output_contract"]["required"])
          and any(issue.get("code") == "no_sources" for issue in run["result"]["uncertainty"]))
    bom_case = os.path.join(empty, "bom-case.json")
    write_text(bom_case, "\ufeff" + json.dumps(CASE))
    check("parse: case JSON accepts UTF-8 BOM", kg_parse.load_case(bom_case)["case_id"] == CASE["case_id"])

    pdf_dir = os.path.join(root, "pdf-input")
    os.makedirs(pdf_dir, exist_ok=True)
    write_text(os.path.join(pdf_dir, "paper.pdf"), "%PDF-1.4 not really a pdf")
    discovery = kg_parse.discover(pdf_dir)
    sources, notes = kg_parse.build_sources(discovery)
    check("failure: pdf-only input explained, not guessed",
          sources == [] and any("PDF" in n for n in notes), str(notes))

    broken = os.path.join(root, "broken-json")
    os.makedirs(broken, exist_ok=True)
    write_text(os.path.join(broken, "material.json"), "{not json")
    try:
        kg_parse.parse_material_json(os.path.join(broken, "material.json"))
        check("failure: broken JSON raises KGError", False, "no exception")
    except KGError as exc:
        check("failure: broken JSON raises KGError", exc.code == "bad_json", exc.code)

    broken_xml = os.path.join(root, "broken-xml")
    os.makedirs(broken_xml, exist_ok=True)
    write_text(os.path.join(broken_xml, "primary-publisher.xml"), "<article><body><p>x</p>")
    try:
        kg_parse.parse_jats(os.path.join(broken_xml, "primary-publisher.xml"))
        check("failure: broken XML raises KGError", False, "no exception")
    except KGError as exc:
        check("failure: broken XML raises KGError", exc.code == "bad_xml", exc.code)


def test_renderer_failure(root: str, input_dir: str) -> None:
    work = os.path.join(root, "renderer-failure")
    output = os.path.join(work, "output")
    with patch("kg_render.render_graph", side_effect=RuntimeError("renderer unavailable")):
        run = _run_pipeline(work, input_dir, output)
    check("e2e: renderer failure preserves graph, queries and reason",
          run["code"] == 0 and os.path.isfile(os.path.join(output, "graph.json"))
          and len(run["result"].get("queries", [])) >= 3
          and any(issue.get("kind") == "figure_unavailable" and issue.get("figure") == "graph"
                  for issue in run["result"].get("uncertainty", [])))


def test_package() -> None:
    report = kg_tool.cmd_check(type("Args", (), {"package": None})())
    check("package: limits and frontmatter", report["status"] == "ok",
          json.dumps(report["errors"])[:300])
    check("package: python files compile", not any(e.get("check") == "python_syntax"
                                                  for e in report["errors"]), "")


def test_queries(root: str) -> None:
    graph = json.load(open(os.path.join(root, "output", "graph.json"), encoding="utf-8"))
    specs = [
        {"id": "Q-EMPTY", "question": "does a made-up concept exist?",
         "op": "neighbors", "params": {"node": "Nonexistent Widget"}},
        {"id": "Q-COVER", "op": "coverage", "params": {}},
        {"id": "Q-CROSS", "op": "cross_paper", "params": {}},
    ]
    out = kg_graph.run_queries(specs, graph)
    empty = out[0]
    check("query: no-result query is explicit",
          empty["status"] == "empty" and empty.get("reason"), json.dumps(empty.get("reason")))
    check("query: coverage operator", out[1]["status"] == "answered"
          and out[1]["answer"]["nodes"] > 0, "")
    check("query: cross-paper operator", out[2]["status"] in ("answered", "empty")
          and "reason" in out[2], out[2]["status"])
    inferred = kg_graph.run_queries([{"id": "Q-NL", "question": "which methods use BERT?"}], graph)[0]
    check("query: natural-language fallback picks an operator", bool(inferred.get("op")), inferred.get("op"))



def test_source_and_query_boundaries(root: str) -> None:
    folder = os.path.join(root, "source-revisions")
    os.makedirs(folder)
    primary = {"doi": "10.1000/primary", "authors": ["First Author"],
               "paragraphs": [{"paragraph_id": "p1", "text": "BERT was used by the first paper."}]}
    secondary = {"doi": "10.1000/secondary", "authors": ["Second Author"],
                 "paragraphs": [{"paragraph_id": "p1", "text": "BERT was used by the second paper."}]}
    write_json(os.path.join(folder, "material.json"), {**primary, "papers": [primary, secondary]})
    sources, _ = kg_parse.build_sources(kg_parse.discover(folder))
    check("parse: aggregate resolves independent papers despite shared paragraph IDs",
          [(source["source_id"], source["authors"]) for source in sources] ==
          [("10.1000/primary", ["First Author"]), ("10.1000/secondary", ["Second Author"])])
    _, report = kg_graph.bind({"nodes": [{"label": "BERT", "type": "method",
                                          "mentions": [{"paragraph_id": "p1", "quote": "BERT"}]}]},
                              sources)
    check("bind: ambiguous paragraph requires source ID",
          any(issue["check"] == "ambiguous_paragraph_source" for issue in report["errors"]))
    paper_file = os.path.join(folder, "primary-material.json")
    write_json(paper_file, primary)
    sources, _ = kg_parse.build_sources(kg_parse.discover(folder))
    check("parse: aggregate does not duplicate a separately indexed paper",
          len(sources) == 2 and sources[0]["file_name"] == "primary-material.json")

    nodes = [{"id": node_id, "label": "ABC", "type": "method",
              "mentions": [{"source_id": source}]}
             for node_id, source in (("E-1", "first"), ("E-2", "second"))]
    graph = {"nodes": nodes, "edges": []}
    result = kg_graph.run_query({"op": "by_label", "params": {"label": "ABC"}}, graph)
    check("query: homonyms return explicit alternatives", result["status"] == "undetermined"
          and result["undetermined"][0]["candidate_node_ids"] == ["E-1", "E-2"])
    result = kg_graph.run_query({"op": "by_label", "params": {"label": "E-2"}}, graph)
    check("query: exact node ID resolves the correct paper",
          result["status"] == "answered" and result["evidence"][0]["source_id"] == "second")
    check("contract: field list is preserved",
          kg_parse.contract_fields(["case_id", "queries"]) == ["case_id", "queries"])


# --------------------------------------------------------------------------- #
def main() -> int:
    as_json = "--json" in sys.argv
    root = tempfile.mkdtemp(prefix="kg-selftest-")
    try:
        input_dir = build_fixture(root)
        for name, fn in [
            ("parse", lambda: test_parse(root, input_dir)),
            ("sentences", test_sentences),
            ("binding", test_binding),
            ("typing+alignment", lambda: test_typing_and_alignment(input_dir)),
            ("end-to-end", lambda: test_end_to_end(root, input_dir)),
            ("validation", lambda: test_validation_catches_defects(root, input_dir)),
            ("contract", lambda: test_contract_adaptation(root, input_dir)),
            ("incremental", lambda: test_incremental(root, input_dir)),
            ("queries", lambda: test_queries(root)),
            ("failure-paths", lambda: test_failure_paths(root)),
            ("renderer-failure", lambda: test_renderer_failure(root, input_dir)),
            ("source and query boundaries", lambda: test_source_and_query_boundaries(root)),
            ("package", test_package),
        ]:
            try:
                fn()
            except Exception:
                check("suite: %s" % name, False, traceback.format_exc().splitlines()[-1])
    finally:
        shutil.rmtree(root, ignore_errors=True)

    passed = sum(1 for r in RESULTS if r["ok"])
    failed = [r for r in RESULTS if not r["ok"]]
    summary = {"passed": passed, "failed": len(failed), "total": len(RESULTS),
               "checks": RESULTS}
    if as_json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        for record in RESULTS:
            detail = str(record.get("detail") or "")[:160]
            print("%s  %s%s" % ("PASS" if record["ok"] else "FAIL", record["name"],
                               ("  -- " + detail) if detail and not record["ok"] else ""))
        print("\n%d passed, %d failed, %d checks" % (passed, len(failed), len(RESULTS)))
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
